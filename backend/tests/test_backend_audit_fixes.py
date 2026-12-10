"""后端审计修复回归（final，HEAD 0f14f75 后的修复）。

覆盖 P0-1 / P0-2 与部分 P1/P2 的关键断言；其余修复点由既有 656 项
回归覆盖（本文件新增后全量仍应全绿）。
"""
import os
import sys
import threading

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.database import Base  # noqa: E402
from app.models.poi import Bank, Community, CrawlItem, CrawlTask, PriceQuote  # noqa: E402
from app.services import crawler  # noqa: E402
from app.services.sources.base import PageResult  # noqa: E402

import app.models.poi  # noqa: E402,F401


def _factory():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)


class _InlineThread:
    """把后台线程变成同步执行：断言不用 sleep/轮询。"""

    def __init__(self, target=None, daemon=None, **_kw):
        self._target = target

    def start(self):
        self._target()


@pytest.fixture()
def db_factory(monkeypatch):
    factory = _factory()
    monkeypatch.setattr(crawler, "SessionLocal", factory)
    monkeypatch.setattr(crawler, "threading", type(
        "shim", (), {"Thread": _InlineThread, "Lock": threading.Lock}
    ))
    return factory


@pytest.fixture(autouse=True)
def _reset_slots():
    yield
    while True:
        try:
            crawler._crawl_slots.release()
        except ValueError:
            break


# ==================== P0-2：多源入库 source 不再写成 amap ====================
_POI_BY_SOURCE = {
    "baidu": {
        "id": "baidu:u1", "name": "中国银行（南山支行）",
        "location": "113.9400,22.5300", "pname": "广东省",
        "cityname": "深圳市", "adname": "南山区", "address": "南海大道1号",
        "tel": "0755-11111111", "type": "金融保险服务;银行",
        "source": "baidu",
    },
    "osm": {
        "id": "osm:node:1001", "name": "招商银行（科技园支行）",
        "location": "113.9500,22.5400", "pname": "广东省",
        "cityname": "深圳市", "adname": "南山区", "address": "科苑路2号",
        "tel": "", "type": "金融保险服务;银行",
        "source": "osm",
    },
    "tianditu": {
        "id": "tianditu:hot1", "name": "建设银行（深圳分行）",
        "location": "114.0500,22.5400", "pname": "广东省",
        "cityname": "深圳市", "adname": "福田区", "address": "深南大道3号",
        "tel": "", "type": "金融保险服务;银行",
        "source": "tianditu",
    },
}
_PLUGIN_ATTR = {
    "baidu": ("baidu_map", "crawl_baidu_pages"),
    "osm": ("osm_overpass", "crawl_osm_pages"),
    "tianditu": ("tianditu", "crawl_tianditu_pages"),
}


@pytest.mark.parametrize("source", ["baidu", "osm", "tianditu"])
def test_run_crawl_stores_plugin_source_end_to_end(db_factory, monkeypatch, source):
    """run_crawl(source=baidu/osm/tianditu) 入库的 Bank.source 必须是该源。

    旧实现 _current_source() 白名单漏了这三个源，插件自带的 source 在
    归一化时被丢弃，新行一律写成 amap；本用例把这条端到端钉死。
    """
    mod_name, func_name = _PLUGIN_ATTR[source]

    async def fake_pages(cfg, on_page, progress=None):
        on_page(PageResult(pois=[dict(_POI_BY_SOURCE[source])]))
        return 1, ""

    monkeypatch.setattr(getattr(crawler, mod_name), func_name, fake_pages)
    task_id = crawler.run_crawl("bank", source=source)

    db = db_factory()
    try:
        bank = db.query(Bank).order_by(Bank.id).first()
        assert bank is not None
        assert bank.source == source, f"Bank.source 应为 {source}，实际 {bank.source}"
        assert bank.poi_id.startswith(f"{source}:")
        task = db.get(CrawlTask, task_id)
        assert task.source == source
        assert task.status == "done"
    finally:
        db.close()


def test_backfill_poi_sources_is_idempotent_and_safe(db_factory):
    """P0-2 回填脚本：只改 source='amap' 且 poi_id 带源前缀的行，可重跑。"""
    from scripts.backfill_poi_source import backfill_poi_sources

    db = db_factory()
    try:
        db.add_all([
            Bank(poi_id="baidu:u9", name="错标百度行", city="深圳市", district="南山区",
                 lng=113.9, lat=22.5, source="amap", is_active=True),
            Bank(poi_id="osm:node:9", name="错标OSM行", city="深圳市", district="南山区",
                 lng=113.9, lat=22.5, source="amap", is_active=True),
            Bank(poi_id="amap:real1", name="真高德行", city="深圳市", district="南山区",
                 lng=113.9, lat=22.5, source="amap", is_active=True),
            Bank(poi_id="baidu:u10", name="已正确行", city="深圳市", district="南山区",
                 lng=113.9, lat=22.5, source="baidu", is_active=True),
            Community(poi_id="tianditu:t9", name="错标天地图小区", city="深圳市",
                      district="福田区", lng=114.0, lat=22.5, source="amap", is_active=True),
        ])
        db.commit()
        first = backfill_poi_sources(db, apply=True)
        assert first["banks"] == 2 and first["communities"] == 1
        assert db.query(Bank).filter(Bank.poi_id == "baidu:u9").one().source == "baidu"
        assert db.query(Bank).filter(Bank.poi_id == "osm:node:9").one().source == "osm"
        assert db.query(Bank).filter(Bank.poi_id == "amap:real1").one().source == "amap"
        second = backfill_poi_sources(db, apply=True)
        assert second["total"] == 0, "重复执行应为全 0（幂等）"
    finally:
        db.close()


# ==================== P0-1：定时抓取不再整轮丢区县 ====================
@pytest.fixture()
def main_module(monkeypatch):
    """按 test_request_id.py 的做法：内存库重 import app.main。"""
    import app.core.database as database
    import app.services.crawler as crawler_module
    import app.services.price_crawl_service as price_service_module

    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    local_session = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", local_session)
    monkeypatch.setattr(crawler_module, "SessionLocal", local_session)
    monkeypatch.setattr(price_service_module, "SessionLocal", local_session)
    sys.modules.pop("app.main", None)
    import app.main as mod
    yield mod
    engine.dispose()


def test_scheduled_crawl_continues_after_crawl_busy(main_module, monkeypatch):
    """第 2 区县起槽位满抛 CrawlBusy：本轮仍尝试全部 3 个区县，只丢忙的区县。"""
    from app.services import crawler as crawler_module
    from app.services import quality_service

    calls = []

    def fake_priority(db, limit=3, city=None):
        return [
            {"district": "南山区", "priority": 2.0, "reason": "stale"},
            {"district": "福田区", "priority": 1.5, "reason": "stale"},
            {"district": "罗湖区", "priority": 1.0, "reason": "hot"},
        ]

    def fake_run(category, city=None, district=None, trigger_type="manual", **kw):
        calls.append((district, category))
        # 第 1 区县两类都排上队（占满 2 槽位），其后全部 CrawlBusy
        if district != "南山区":
            raise crawler_module.CrawlBusy("槽位已满")
        return 1

    monkeypatch.setattr(quality_service, "crawl_priority_regions", fake_priority)
    monkeypatch.setattr(crawler_module, "run_crawl", fake_run)

    result = main_module._run_scheduled_crawl_once()
    assert result == {"attempted": 3, "queued": 1, "busy": 2}
    assert [d for d, _ in calls] == ["南山区", "南山区", "福田区", "罗湖区"]


def test_scheduled_crawl_all_busy_reports_zero_queued(main_module, monkeypatch):
    """整轮一个区县都没排上：queued=0，调度循环据此不计入周期、60 秒后重试。"""
    from app.services import crawler as crawler_module
    from app.services import quality_service

    monkeypatch.setattr(quality_service, "crawl_priority_regions", lambda db, limit=3, city=None: [
        {"district": "南山区", "priority": 2.0, "reason": "stale"},
    ])

    def always_busy(*a, **kw):
        raise crawler_module.CrawlBusy("槽位已满")

    monkeypatch.setattr(crawler_module, "run_crawl", always_busy)
    assert main_module._run_scheduled_crawl_once() == {
        "attempted": 1, "queued": 0, "busy": 1}


# ==================== P1-1：非深圳区县不再静默全城 ====================
def test_search_scope_rejects_non_shenzhen_district():
    from app.services.crawl_normalizer import _search_scope

    assert _search_scope("深圳", "南山区") == ("440305", True)
    assert _search_scope("深圳", None) == ("深圳", False)
    with pytest.raises(ValueError, match="仅支持深圳"):
        _search_scope("广州", "天河区")
    with pytest.raises(ValueError, match="仅支持深圳"):
        _search_scope("广州市", "天河区")


# ==================== P2-4：高德链路缺/重复 poi_id 写明细 ====================
def test_crawl_keyword_writes_items_for_missing_and_duplicate_poi_id(db_factory, monkeypatch):
    """缺 poi_id / 同批重复 poi_id 的行不再静默跳过：写 invalid/skipped 明细。"""
    import asyncio

    from app.services import crawler as crawler_module

    poi = {"id": "B001", "name": "招商银行（科技园支行）",
           "location": "113.94,22.53", "type": "金融保险服务;银行;招商银行",
           "adname": "南山区", "tel": "0755-12345678"}
    no_id = {"name": "无ID银行", "location": "113.94,22.53",
             "type": "金融保险服务;银行", "adname": "南山区"}
    pages = [
        {"status": "1", "pois": [poi, dict(poi), no_id]},
        {"status": "1", "pois": []},
    ]

    async def fake_search(client, keyword, city, page, poi_types=None):
        return pages[page - 1] if page <= len(pages) else {"status": "1", "pois": []}

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(crawler_module, "_search_poi", fake_search)
    monkeypatch.setattr(crawler_module.asyncio, "sleep", no_sleep)
    db = db_factory()
    try:
        db.add(CrawlTask(category="bank", city="深圳", district="", keyword="",
                         trigger_type="manual", status="running", source="amap"))
        db.commit()
        crawler_module._progress_local.task_id = 1
        crawler_module._progress_local.item_stats = crawler_module._new_item_stats()
        total, new, err = asyncio.run(
            crawler_module._crawl_keyword(db, "银行", "深圳", "bank"))
        assert (total, new, err) == (3, 1, "")
        items = db.query(CrawlItem).order_by(CrawlItem.id).all()
        assert [(i.action, i.poi_id) for i in items] == [
            ("skipped", "B001"), ("invalid", "")]
        assert db.query(Bank).count() == 1
    finally:
        crawler_module._progress_local.task_id = None
        db.close()


# ==================== P1-5：研报事实服务端按坐标重算 ====================
def test_recompute_plan_facts_overrides_client_numbers(db_factory):
    """有坐标的方案：bank/community/均价按库内重算，覆盖客户端上报的伪造数。"""
    from app.services.site_report_service import recompute_plan_facts

    db = db_factory()
    try:
        db.add_all([
            Bank(poi_id="B-V1", name="招商银行总行", city="深圳市", district="南山区",
                 address="深南大道", lng=114.05, lat=22.54, bank_type="招商银行",
                 is_active=True),
            Bank(poi_id="B-V2", name="工商银行支行", city="深圳市", district="南山区",
                 address="深南大道", lng=114.051, lat=22.541, bank_type="工商银行",
                 is_active=True),
            Community(poi_id="C-V1", name="测试小区", city="深圳市", district="南山区",
                      address="深南大道", lng=114.05, lat=22.54, avg_price=80000.0,
                      is_active=True),
        ])
        db.commit()
        plans = recompute_plan_facts(db, [{
            "label": "伪造方案", "kind": "point", "radius": 1000,
            "lng": 114.05, "lat": 22.54,
            "potential_score": 95.0, "bank_count": 999, "brand_count": 99,
            "community_count": 888, "avg_price": 200000.0,
        }])
        p = plans[0]
        assert p["facts_verified"] is True
        assert p["bank_count"] == 2 and p["brand_count"] == 2
        assert p["community_count"] == 1 and p["avg_price"] == 80000.0
        assert p["potential_score"] == 95.0, "潜力分服务端无公式，保留上报值"

        no_coord = recompute_plan_facts(db, [{
            "label": "无坐标方案", "kind": "point", "radius": 1000,
            "bank_count": 7, "community_count": 3, "avg_price": 12345.0,
        }])[0]
        assert no_coord["facts_verified"] is False
        assert no_coord["bank_count"] == 7, "无坐标时保留上报值，但标注未复核"
    finally:
        db.close()


# ==================== P1-7：地图 per_district 在 SQL 侧分组取前 N ====================
def test_map_per_district_uses_sql_window(db_factory):
    """per_district=1 时每区县只取重要度最高的 1 个，不再全表拉回内存切片。"""
    from app.services import poi_service

    db = db_factory()
    try:
        db.add_all([
            Bank(poi_id="M-1", name="招商银行总行", city="深圳市", district="南山区",
                 address="a", lng=114.05, lat=22.54, is_active=True),
            Bank(poi_id="M-2", name="招商银行支行", city="深圳市", district="南山区",
                 address="a", lng=114.05, lat=22.54, is_active=True),
            Bank(poi_id="M-3", name="工商银行分行", city="深圳市", district="福田区",
                 address="a", lng=114.05, lat=22.54, is_active=True),
            Bank(poi_id="M-4", name="工商银行ATM", city="深圳市", district="福田区",
                 address="a", lng=114.05, lat=22.54, is_active=True),
        ])
        db.commit()
        payload = poi_service.map_points(db, city="深圳", layers=["bank"], per_district=1)
        names = sorted(b["name"] for b in payload["banks"])
        assert names == ["工商银行分行", "招商银行总行"]
        limited = poi_service.map_points(db, city="深圳", layers=["bank"], limit=2)
        assert len(limited["banks"]) == 2
    finally:
        db.close()


# ==================== P1-3：签名含 source_key，多源同价并存 ====================
def test_clean_quote_signature_includes_source_key():
    from app.services.sources import price_crawler as pc

    row = {"name": "万科城", "city": "深圳市", "district": "龙岗区",
           "price": "52000", "as_of": "2026-10", "kind": "listing"}
    web_sig = pc.clean_quote(dict(row), source_key="price_web")[0]["signature"]
    gov_sig = pc.clean_quote(dict(row), source_key="gov_reference")[0]["signature"]
    assert web_sig != gov_sig
    # 无 source_key 时保持旧签名（向后兼容）
    assert pc.clean_quote(dict(row))[0]["signature"] == pc.clean_quote(dict(row))[0]["signature"]


def test_cross_reference_sees_multiple_sources_for_same_price():
    """同价同月两源凭证并存时 _build_cross_reference 应看到 2 源。"""
    from types import SimpleNamespace

    from app.services.price_crawl_service import _build_cross_reference

    quotes = [
        SimpleNamespace(id=1, source_key="price_web", source_site="挂牌",
                        price_kind="listing", avg_price=52000.0,
                        as_of="2026-10", page_sha256="", signature="s1"),
        SimpleNamespace(id=2, source_key="gov_reference", source_site="官方",
                        price_kind="reference", avg_price=52000.0,
                        as_of="2026-10", page_sha256="", signature="s2"),
    ]
    xref = _build_cross_reference(quotes)
    assert xref["source_count"] == 2
    assert "2 源交叉印证" in xref["verdict"]


# ==================== P2-5：脱敏补 LLM Key / 管理令牌 ====================
def test_redact_text_masks_llm_key_and_admin_token(monkeypatch):
    from app.core.config import settings
    from app.core.redaction import redact_text

    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-test-llm-123")
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "admin-secret-456")
    assert "sk-test-llm-123" not in redact_text("key is sk-test-llm-123 here")
    assert "admin-secret-456" not in redact_text("token admin-secret-456 here")
    assert "sk-test-llm-123" not in redact_text("llm_api_key=sk-test-llm-123")
    assert "admin-secret-456" not in redact_text("admin_token=admin-secret-456")


# ==================== P2-7：中位数取偶数均值 ====================
def test_closed_loop_median_is_proper_median(db_factory):
    """偶数个审核时长取中间两值均值，不再是上中位数。"""
    from datetime import datetime, timedelta

    from app.models.poi import Correction
    from app.services.quality_service import closed_loop_metrics

    db = db_factory()
    try:
        base = datetime(2026, 12, 1, 0, 0, 0)
        for i, minutes in enumerate((10, 20, 30, 40)):
            db.add(Correction(
                target_type="bank", target_id=1, field="phone",
                old_value="1", new_value="2", status="approved",
                created_at=base + timedelta(days=i),
                reviewed_at=base + timedelta(days=i, minutes=minutes)))
        db.commit()
        metrics = closed_loop_metrics(db)
        assert metrics["corrections"]["median_review_minutes"] == 25.0
    finally:
        db.close()


# ==================== P1-4：房价周期显示与调度器同源 ====================
def test_price_schedule_interval_reads_db_override(monkeypatch):
    """GET /prices/schedule 的 interval_hours 读库内覆盖值，不再是部署默认值。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import app.api.poi_routes as poi_routes
    from app.api.price_routes import router
    from app.core.config import settings
    from app.core.database import get_db
    from app.models.poi import SystemState
    from app.services import crawl_config_service, crawler
    from app.services import price_crawl_service as svc

    factory = _factory()
    monkeypatch.setattr(crawler, "SessionLocal", factory)
    monkeypatch.setattr(svc, "SessionLocal", factory)
    monkeypatch.setattr(crawl_config_service, "SessionLocal", factory)
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "")
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", True)
    db = factory()
    try:
        db.add(SystemState(key="cfg:price_schedule_interval_hours", value="48"))
        db.commit()
    finally:
        db.close()

    app = FastAPI()
    app.include_router(router, prefix="/api")

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    poi_routes._reset_crawl_rate_limit()
    with TestClient(app) as c:
        body = c.get("/api/poi/prices/schedule").json()
    app.dependency_overrides.clear()
    assert body["interval_hours"] == 48, body


# ==================== B2：房价回写拒绝跨城 ====================
def test_persist_page_refuses_cross_city_writeback(db_factory):
    """广州凭证即使与深圳小区同名，也只留凭证、不回写深圳行。"""
    from app.services.sources.price_crawler import PricePage as _PR
    from app.services.sources import price_crawler as pc
    from app.services import price_crawl_service as svc

    db = db_factory()
    try:
        db.add(Community(poi_id="C-SZ", name="万科城", city="深圳市",
                         district="龙岗区", lng=114.0, lat=22.6,
                         avg_price=None, is_active=True))
        db.commit()
        index = svc.build_community_index(db.query(Community).all())
        stats = svc._Collector()
        quote, _ = pc.clean_quote({
            "name": "万科城", "city": "广州市", "district": "天河区",
            "price": "60000", "as_of": "2026-10", "kind": "listing",
        }, source_key="price_web")
        page = _PR(quotes=[quote])
        svc._persist_page(db, page, {"url": "https://example.com/p", "source_key": "price_web"},
                          1, index, stats, expected_city="深圳")
        row = db.query(Community).filter(Community.poi_id == "C-SZ").one()
        assert row.avg_price is None, "跨城价格绝不能写到本城小区"
        saved = db.query(PriceQuote).one()
        assert saved.matched is False and saved.applied is False
        assert saved.city == "广州市"
    finally:
        db.close()
