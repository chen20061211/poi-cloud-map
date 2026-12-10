"""房价采集 / 溯源 / 统计 / CSV 导出接口的路由级回归。

只挂 price_router 的轻量 FastAPI 应用 + 内存 SQLite，不触发 main.py 的
建表与调度器，CI 里可毫秒级复现。采集触发用桩函数，重点验证参数透传、
鉴权限流接线、任务详情结构与导出文件的安全边界。
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.api.poi_routes as poi_routes  # noqa: E402
from app.api.price_routes import router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.models.poi import Bank, Community, CrawlTask, PriceQuote  # noqa: E402
from app.services import crawler, price_crawl_service as svc  # noqa: E402

import app.models.poi  # noqa: E402,F401


@pytest.fixture
def client(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True)

    app = FastAPI()
    app.include_router(router, prefix="/api")

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "")
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", True)
    monkeypatch.setattr(crawler, "SessionLocal", factory)
    monkeypatch.setattr(svc, "SessionLocal", factory)
    poi_routes._reset_crawl_rate_limit()
    with TestClient(app) as c:
        yield c, factory
    app.dependency_overrides.clear()


def _task(factory, **kwargs):
    db = factory()
    data = dict(category="price", source="price_web",
                source_label="公开房价汇总页（合规爬虫）", status="done",
                progress=100, total_count=16, new_count=15,
                config_json=json.dumps({"max_pages": 6}),
                items_json=json.dumps(["万科城 5.2万/㎡"]),
                log_json=json.dumps(["合规预检通过"]))
    data.update(kwargs)
    t = CrawlTask(**data)
    db.add(t)
    db.commit()
    tid = t.id
    db.close()
    return tid


def _community(factory, **kwargs):
    db = factory()
    data = dict(poi_id="C-TEST", name="测试小区", city="深圳市", district="南山区",
                lng=113.95, lat=22.54, avg_price=52000.0,
                source="crawled", price_origin="crawled", price_as_of="2026-10",
                price_ref_url="file://prices/index.html", price_sample_count=36,
                is_active=True)
    data.update(kwargs)
    c = Community(**data)
    db.add(c)
    db.commit()
    cid = c.id
    db.close()
    return cid


# ==================== 来源说明与统计 ====================
def test_price_sources_and_empty_stats(client):
    c, _ = client
    r = c.get("/api/poi/prices/sources")
    assert r.status_code == 200
    body = r.json()
    assert body["priority"] == ["user_verified", "crawled", "estimated", "none"]
    keys = [it["key"] for it in body["items"]]
    assert len(keys) == 5
    assert set(keys) == {"gov_reference", "assoc_report", "price_web", "estimated", "user_verified"}

    cov = c.get("/api/poi/stats/price-coverage").json()
    assert cov["total"] == 0 and cov["real_price_ratio"] == 0.0
    trend = c.get("/api/poi/stats/price-trend").json()
    assert trend["items"] == []
    quotes = c.get("/api/poi/prices/quotes").json()
    assert quotes["total"] == 0 and quotes["items"] == []


def test_price_coverage_and_quotes_with_data(client):
    c, factory = client
    cid = _community(factory)
    db = factory()
    db.add(PriceQuote(community_id=cid, name="测试小区", city="深圳市",
                      district="南山区", avg_price=52000.0, as_of="2026-10",
                      source_url="file://prices/index.html", matched=True,
                      applied=True, signature="sig-test-1"))
    db.commit()
    db.close()

    cov = c.get("/api/poi/stats/price-coverage").json()
    assert cov["total"] == 1 and cov["buckets"]["crawled"] == 1
    assert cov["real_price_ratio"] == 1.0

    trend = c.get("/api/poi/stats/price-trend").json()
    assert len(trend["items"]) == 1 and trend["items"][0]["as_of"] == "2026-10"

    page = c.get("/api/poi/prices/quotes", params={"as_of": "2026-10"}).json()
    assert page["total"] == 1
    assert page["items"][0]["source_url"] == "file://prices/index.html"


def test_price_schedule_toggle_persists_and_deploy_gate_wins(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(settings, "PRICE_SCHEDULE_ENABLED", True)
    body = c.get("/api/poi/prices/schedule").json()
    assert body["enabled"] is True and body["deploy_gate"] is True
    assert body["interval_hours"] == 24

    assert c.put("/api/poi/prices/schedule", json={"enabled": False}).json()["enabled"] is False
    assert c.get("/api/poi/prices/schedule").json()["enabled"] is False
    assert c.put("/api/poi/prices/schedule", json={"enabled": True}).json()["enabled"] is True
    assert c.get("/api/poi/prices/schedule").json()["enabled"] is True

    # 部署级硬闸门（HA 备副本）优先于界面开关，避免双副本重复采集
    monkeypatch.setattr(settings, "PRICE_SCHEDULE_ENABLED", False)
    gated = c.get("/api/poi/prices/schedule").json()
    assert gated["enabled"] is False and gated["deploy_gate"] is False


# ==================== 采集触发与任务详情 ====================
def test_trigger_price_crawl_passes_all_config(client, monkeypatch):
    c, _ = client
    captured = {}

    def fake_run(**kwargs):
        captured.update(kwargs)
        return 77

    monkeypatch.setattr(svc, "run_price_crawl", fake_run)
    r = c.post("/api/poi/prices/crawl", params={
        "city": "深圳", "district": "南山区", "keyword": "房价汇总",
        "max_pages": 7, "interval_ms": 1500, "targets": "https://example.com/a.html",
    })
    assert r.status_code == 200 and r.json() == {"task_id": 77, "status": "started"}
    assert captured["max_pages"] == 7 and captured["interval_ms"] == 1500
    assert captured["targets"] == "https://example.com/a.html"
    assert captured["trigger_type"] == "manual"


def test_trigger_price_crawl_maps_busy_to_409(client, monkeypatch):
    c, _ = client

    def busy(**_kwargs):
        raise crawler.CrawlBusy("已有抓取任务在执行")

    monkeypatch.setattr(svc, "run_price_crawl", busy)
    poi_routes._reset_crawl_rate_limit()
    r = c.post("/api/poi/prices/crawl")
    assert r.status_code == 409 and "已有抓取任务" in r.json()["detail"]


def test_price_tasks_only_price_category_and_detail(client):
    c, factory = client
    tid = _task(factory)
    _task(factory, category="bank", source="web", status="done")

    items = c.get("/api/poi/prices/tasks").json()["items"]
    assert len(items) == 1 and items[0]["id"] == tid
    assert items[0]["source_label"] == "公开房价汇总页（合规爬虫）"

    detail = c.get(f"/api/poi/prices/tasks/{tid}").json()
    assert detail["config"] == {"max_pages": 6}
    assert detail["items"] == ["万科城 5.2万/㎡"]
    assert detail["logs"] == ["合规预检通过"]
    assert c.get("/api/poi/prices/tasks/99999").status_code == 404


# ==================== 溯源 ====================
def test_price_trace_404_and_full_voucher(client):
    c, factory = client
    assert c.get("/api/poi/community/99999/price-trace").status_code == 404
    cid = _community(factory)
    db = factory()
    db.add(PriceQuote(community_id=cid, name="测试小区", avg_price=51000.0,
                      as_of="2026-09", source_url="file://prices/page-3.html",
                      matched=True, applied=False, signature="sig-trace-1"))
    db.commit()
    db.close()

    body = c.get(f"/api/poi/community/{cid}/price-trace").json()
    assert body["price_origin"] == "crawled" and body["avg_price"] == 52000.0
    assert body["price_as_of"] == "2026-10" and body["price_sample_count"] == 36
    assert len(body["quotes"]) == 1 and body["quotes"][0]["applied"] is False
    assert body["priority"][0] == "user_verified" and body["caveats"]


# ==================== CSV 导出 ====================
def test_export_communities_csv_has_bom_header_and_origin_fields(client):
    c, factory = client
    _community(factory)
    r = c.get("/api/poi/export/communities.csv")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    text = r.content.decode("utf-8-sig")
    assert text.startswith("id,poi_id,名称")
    assert "均价来源" in text and "crawled" in text
    assert "2026-10" in text


def test_export_csv_blocks_formula_injection(client):
    c, factory = client
    _community(factory, name="=HYPERLINK(\"http://evil\")")
    text = c.get("/api/poi/export/communities.csv").content.decode("utf-8-sig")
    assert "'=HYPERLINK" in text
    assert ",=HYPERLINK" not in text


def test_export_banks_and_quotes_csv(client):
    c, factory = client
    db = factory()
    db.add(Bank(poi_id="B-1", name="=CMD()", city="深圳市", district="南山区",
                lng=113.9, lat=22.5, is_active=True))
    db.add(PriceQuote(name="测试小区", avg_price=52000.0, as_of="2026-10",
                      source_url="file://prices/index.html", signature="sig-csv-1"))
    db.commit()
    db.close()

    banks = c.get("/api/poi/export/banks.csv").content.decode("utf-8-sig")
    assert banks.startswith("id,poi_id,名称") and "'=CMD()" in banks
    quotes = c.get("/api/poi/export/price-quotes.csv").content.decode("utf-8-sig")
    assert "数据期" in quotes and "2026-10" in quotes
    assert c.get("/api/poi/export/price-quotes.csv",
                 params={"as_of": "2026-10"}).status_code == 200


def test_multi_source_price_crawl_and_cross_reference(client, monkeypatch):
    c, factory = client
    from app.services.sources.base import CrawlConfig
    from app.services.sources import price_crawler as pc

    # 验证 demo_price_targets 与 resolve_price_targets_with_source 支持三路源
    all_pairs, is_demo = pc.resolve_price_targets_with_source(
        CrawlConfig(source="all", category="price"))
    assert is_demo is True
    assert [sk for _, sk in all_pairs] == ["price_web", "gov_reference", "assoc_report"]

    # 写入一个深圳真实名称小区（万科城），验证多源采集 + source_key 过滤 + 交叉印证
    cid = _community(factory, name="万科城", district="龙岗区", avg_price=None, price_origin="")
    # 直接同步执行 _persist_page 写入 3 源凭证（避免后台线程依赖异步测试夹具）
    db = factory()
    from app.services import price_crawl_service as svc
    idx = svc.build_community_index(db.query(Community).all())
    stats = svc._Collector()
    for src_key, html_path in [
        ("price_web", pc.PRICE_DEMO_ROOT / "index.html"),
        ("gov_reference", pc.PRICE_GOV_DEMO_ROOT / "index.html"),
        ("assoc_report", pc.PRICE_ASSOC_DEMO_ROOT / "index.html"),
    ]:
        page = pc.parse_price_page(html_path.read_text(encoding="utf-8"), html_path.as_uri())
        svc._persist_page(db, page, {"url": html_path.as_uri(), "source_key": src_key, "page_sha256": f"sha-{src_key}"}, 1, idx, stats)
    db.close()

    # 按 source_key 过滤查询凭证
    gov_q = c.get("/api/poi/prices/quotes", params={"source_key": "gov_reference", "name": "万科城"}).json()
    assert gov_q["total"] == 1
    assert gov_q["items"][0]["source_key"] == "gov_reference"
    assert gov_q["items"][0]["avg_price"] == 47000.0

    # 溯源接口返回 3 源交叉印证摘要
    trace = c.get(f"/api/poi/community/{cid}/price-trace").json()
    xref = trace["cross_reference"]
    assert xref["source_count"] == 3
    assert xref["min_avg"] == 47000.0 and xref["max_avg"] == 52000.0
    assert xref["consensus_avg"] == round((52000.0 + 47000.0 + 49800.0) / 3, 2)
    assert "3 源交叉印证" in xref["verdict"]

    # 接口层支持 source=all 参数透传
    captured = {}
    monkeypatch.setattr(svc, "run_price_crawl", lambda **kw: (captured.update(kw), 77)[1])
    res = c.post("/api/poi/prices/crawl", params={"source": "all"})
    assert res.status_code == 200
    assert res.json() == {"task_id": 77, "status": "started"}
    assert captured["source"] == "all"
