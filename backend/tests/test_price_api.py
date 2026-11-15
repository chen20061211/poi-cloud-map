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
import app.api.price_routes as price_routes  # noqa: E402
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
    assert len(body["items"]) == 3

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
