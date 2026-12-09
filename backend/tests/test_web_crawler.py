"""合规网页爬虫与多源采集编排的回归。

守的是老师点名的四件事：数据从哪来、爬虫能不能配置、抓取过程能不能看见、
抓取是否合规（禁止暴力抓取）。与 ``test_crawler_flow.py`` 的分工是：那份守
原有高德链路的槽位 / 配额 / 自愈，这份守新加的多源与合规护栏。
"""
import asyncio
import json
import os
import sys
import threading

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.config import settings  # noqa: E402
from app.core.database import Base  # noqa: E402
from app.models.poi import Bank, Community, CrawlTask, DataVersion  # noqa: E402
from app.services import crawler  # noqa: E402
from app.services.sources import registry  # noqa: E402
from app.services.sources import web_crawler as wc  # noqa: E402
from app.services.sources.base import CrawlConfig  # noqa: E402

import app.models.poi  # noqa: E402,F401  注册模型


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
    """把后台线程变同步执行，断言不必 sleep 等待。"""

    def __init__(self, target=None, daemon=None, **_kw):
        self.t = target

    def start(self):
        self.t()


@pytest.fixture(autouse=True)
def _fast_sleep(monkeypatch):
    """去掉页间真实等待，但保留「确实调用了带间隔的 sleep」这一行为。"""
    async def _noop(_delay):
        return None
    monkeypatch.setattr(wc.asyncio, "sleep", _noop)


@pytest.fixture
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


# ---------- HTML 解析与合规护栏 ----------

def test_parse_page_extracts_pois_and_next_link():
    page = wc.DEMO_ROOT / "banks" / "index.html"
    result = wc.parse_page(page.read_text(encoding="utf-8"), page.as_uri())
    assert len(result.pois) == 5
    assert result.pois[0]["name"] == "招商银行深圳科技园支行"
    assert result.pois[0]["adname"] == "南山区"
    assert result.pois[0]["location"].startswith("113.")
    assert result.next_url and result.next_url.endswith("page-2.html")


def test_robots_allows_public_and_blocks_disallowed():
    guard = wc.ComplianceGuard(CrawlConfig(source="web", category="bank"))
    public = (wc.DEMO_ROOT / "banks" / "index.html").as_uri()
    private = (wc.DEMO_ROOT / "banks" / "private" / "secret.html").as_uri()

    async def probe():
        async with httpx.AsyncClient() as client:
            ok, delay, note = await guard.robots(public, client)
            ok2, _, _ = await guard.robots(private, client)
            return ok, delay, note, ok2

    ok, delay, note, ok2 = asyncio.run(probe())
    assert ok is True
    assert ok2 is False, "robots.txt 的 Disallow 必须拦住 private 目录"
    assert delay >= 1000, "Crawl-delay: 1 必须转成 >=1000ms 的页间间隔"
    assert "robots" in note


def test_whitelist_blocks_unlisted_domain_and_bad_scheme():
    guard = wc.ComplianceGuard(CrawlConfig(source="web", category="bank"))
    with pytest.raises(wc.ComplianceError, match="白名单"):
        guard.check("https://example.com/banks.html")
    with pytest.raises(wc.ComplianceError, match="协议"):
        guard.check("javascript:alert(1)")


def test_private_host_detection_and_domain_matching():
    assert wc._is_private_host("127.0.0.1")
    assert wc._is_private_host("192.168.1.1")
    assert wc._is_private_host("localhost")
    assert not wc._is_private_host("8.8.8.8")
    assert wc._domain_allowed("a.example.com", {"example.com"})
    assert not wc._domain_allowed("evil.com", {"example.com"})


def test_guard_cannot_be_tuned_into_aggressive_crawl():
    """界面把间隔调到 0、页数调到 999，也必须被服务端合规下限兜住。"""
    guard = wc.ComplianceGuard(
        CrawlConfig(source="web", category="bank", interval_ms=0, max_pages=999)
    )
    assert guard.min_interval_ms >= settings.WEB_CRAWL_MIN_INTERVAL_MS
    assert guard.min_interval_ms >= 500
    assert guard.max_pages <= settings.WEB_CRAWL_MAX_PAGES


def test_safe_url_strips_query_never_leaks_keys():
    assert wc._safe_url("https://a.example.com/banks?page=2&key=SECRET") == \
        "https://a.example.com/banks"


def test_crawl_web_pages_reports_progress_and_content():
    cfg = CrawlConfig(source="web", category="bank", max_pages=5, interval_ms=0)
    seen, progresses = [], []

    def on_page(page, meta):
        seen.append((meta["page_no"], [p["name"] for p in page.pois]))
        return len(page.pois), [p["name"] for p in page.pois]

    total, err = asyncio.run(wc.crawl_web_pages(cfg, on_page, progresses.append))
    assert total == 10 and err == ""
    assert len(seen) == 2, "应沿 rel=next 翻到第 2 页并在末页收尾"
    assert all("robots" in p["log"] for p in progresses), "逐页日志必须体现合规预检"
    assert progresses[-1]["items"], "界面要能看到抓到了什么"


# ---------- 端到端：真实入库 + 进度落表 ----------

def test_run_crawl_web_writes_pois_progress_and_version(db_factory):
    task_id = crawler.run_crawl("bank", source="web", max_pages=5, interval_ms=0)
    db = db_factory()
    try:
        task = db.get(CrawlTask, task_id)
        assert task.status == "done"
        assert task.source == "web" and task.source_label
        assert task.progress == 100 and task.current_step == "抓取完成"
        assert task.total_count == 10 and task.new_count == 10
        items = json.loads(task.items_json)
        logs = json.loads(task.log_json)
        cfg = json.loads(task.config_json)
        assert len(items) == 10 and cfg["source"] == "web"
        assert any("合规预检" in line for line in logs)
        assert any("Crawl-delay" in line or "合规下限" in line for line in logs)
        assert db.query(Bank).count() == 10
        assert all(b.source == "web" for b in db.query(Bank).all())
        assert db.query(DataVersion).filter(DataVersion.source == "web").count() == 1
    finally:
        db.close()


def test_run_crawl_web_community_uses_same_pipeline(db_factory):
    crawler.run_crawl("community", source="web", max_pages=5, interval_ms=0)
    db = db_factory()
    try:
        assert db.query(Community).count() == 10
        assert all(c.source == "web" for c in db.query(Community).all())
    finally:
        db.close()


def test_non_web_source_keeps_legacy_plan(db_factory, monkeypatch):
    """amap / seed 仍走原 plan 与 _crawl_keyword 签名，升级零回归。"""
    calls = []

    async def fake(db, keyword, city, category, district=None, poi_types=None):
        calls.append(keyword)
        return 2, 1, None

    monkeypatch.setattr(crawler, "_crawl_keyword", fake)
    crawler.run_crawl("bank", source="seed")
    assert len(calls) == len(crawler.BANK_KEYWORDS)
    db = db_factory()
    try:
        task = db.get(CrawlTask, 1)
        assert task.source == "seed" and task.progress == 100
        assert task.new_count == len(calls)
    finally:
        db.close()


def test_schedule_switch_persists(db_factory, monkeypatch):
    monkeypatch.setattr(settings, "SCHEDULE_CRAWL_ENABLED", True)
    assert isinstance(crawler.get_schedule_enabled(), bool)
    assert crawler.set_schedule_enabled(False) is False
    assert crawler.get_schedule_enabled() is False
    assert crawler.set_schedule_enabled(True) is True
    assert crawler.get_schedule_enabled() is True


def test_deployment_hard_switch_overrides_ui(db_factory, monkeypatch):
    """HA 备副本用 SCHEDULE_CRAWL_ENABLED=false 硬关停，界面开关不能越过。"""
    crawler.set_schedule_enabled(True)
    monkeypatch.setattr(settings, "SCHEDULE_CRAWL_ENABLED", False)
    assert crawler.get_schedule_enabled() is False


def test_registry_payload_declares_compliance():
    payload = registry.as_payload()
    assert [x["key"] for x in payload["items"]] == ["amap", "baidu", "tianditu", "osm", "web", "seed", "manual"]
    assert payload["default"] == "web"
    web = next(x for x in payload["items"] if x["key"] == "web")
    assert any("robots" in c for c in web["compliance"])
    assert any("白名单" in c for c in web["compliance"])
    with pytest.raises(ValueError):
        registry.validate_source("unknown")
