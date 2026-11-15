"""合规房价爬虫与三层价格优先级的回归。

守的是本次升级的核心承诺：
- 房价真的能从公开汇总页采集，且逐条留有原始凭证；
- 合规护栏（白名单 / robots / 限速 / 合理性清洗）确实生效；
- 三层优先级 user_verified > crawled > estimated 互不覆盖；
- 采集进度、抓取内容、合规日志、版本留痕全部可见可核对。
"""
import asyncio
import json
import os
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.database import Base  # noqa: E402
from app.models.poi import Community, CrawlTask, DataVersion, PriceQuote  # noqa: E402
from app.services import crawler, estate_service  # noqa: E402
from app.services import price_crawl_service as svc  # noqa: E402
from app.services.sources import price_crawler as pc  # noqa: E402
from app.services.sources.base import CrawlConfig  # noqa: E402
from app.services.sources.web_crawler import ComplianceError  # noqa: E402

import app.models.poi  # noqa: E402,F401  注册模型

NAMES = ["万科城", "华润城润府", "招商雍景湾", "香蜜湖一号", "星河丹堤",
         "桃源村", "宝能太古城", "龙光玖龙台", "中海康城花园", "壹海城"]


class _InlineThread:
    def __init__(self, target=None, daemon=None, **_kw):
        self.t = target

    def start(self):
        self.t()


def _factory():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)


@pytest.fixture(autouse=True)
def _fast_sleep(monkeypatch):
    """去掉页间真实等待，但保留限速调用这一行为。"""
    async def _noop(_delay):
        return None
    monkeypatch.setattr(pc.asyncio, "sleep", _noop)


@pytest.fixture
def db_factory(monkeypatch):
    factory = _factory()
    monkeypatch.setattr(svc, "SessionLocal", factory)
    monkeypatch.setattr(crawler, "SessionLocal", factory)
    monkeypatch.setattr(svc, "threading", type(
        "shim", (), {"Thread": _InlineThread}
    ))
    return factory


@pytest.fixture(autouse=True)
def _release_slots():
    yield
    while True:
        try:
            svc._SLOTS.release()
        except ValueError:
            break


def _seed_communities(factory):
    db = factory()
    for i, name in enumerate(NAMES):
        verified = name == "万科城"
        db.add(Community(
            poi_id=f"C{i}", name=name, city="深圳市", district="南山区",
            lng=113.95, lat=22.54, avg_price=88888.0,
            source="user_verified" if verified else "estimated",
            price_origin="user_verified" if verified else "estimated",
            is_active=True,
        ))
    db.commit()
    db.close()


# ==================== 数据清洗与解析 ====================
def test_clean_quote_accepts_valid_and_builds_stable_signature():
    row = {"name": "万科城", "city": "深圳市", "district": "龙岗区",
           "price": "52000", "price_low": "48000", "price_high": "57000",
           "listing_count": "36", "built_year": "2005", "as_of": "2026-10",
           "kind": "listing", "site": "公开汇总", "lng": "114.06", "lat": "22.64"}
    item, reason = pc.clean_quote(row)
    assert reason == "" and item["avg_price"] == 52000.0
    assert item["price_low"] == 48000.0 and item["built_year"] == 2005
    assert item["price_kind"] == "listing" and item["signature"]
    assert pc.clean_quote(row)[0]["signature"] == item["signature"]


@pytest.mark.parametrize("price,reason", [
    ("999999", "单价"), ("0", "单价"), ("abc", "单价"),
])
def test_clean_quote_rejects_unreasonable_price(price, reason):
    item, why = pc.clean_quote({"name": "测试盘", "price": price})
    assert item is None and reason in why


def test_clean_quote_rejects_empty_name_and_fixes_inverted_band():
    assert pc.clean_quote({"name": " ", "price": "50000"})[0] is None
    item, why = pc.clean_quote({
        "name": "桃源村", "price": "70000",
        "price_low": "76000", "price_high": "64000",
        "built_year": "1899", "as_of": "bad-date", "kind": "unknown",
    })
    assert why == ""
    assert item["price_low"] == 64000.0 and item["price_high"] == 76000.0
    assert item["built_year"] is None and item["as_of"] == ""
    assert item["price_kind"] == "reference"


def test_parse_demo_pages_and_pagination():
    root = pc.PRICE_DEMO_ROOT
    p1 = pc.parse_price_page((root / "index.html").read_text(encoding="utf-8"),
                             (root / "index.html").as_uri())
    p2 = pc.parse_price_page((root / "page-2.html").read_text(encoding="utf-8"),
                             (root / "page-2.html").as_uri())
    p3 = pc.parse_price_page((root / "page-3.html").read_text(encoding="utf-8"),
                             (root / "page-3.html").as_uri())
    assert len(p1.quotes) == 5 and p1.next_url
    assert len(p2.quotes) == 5 and p2.next_url
    assert len(p3.quotes) == 6 and p3.next_url is None
    assert len(p3.rejected) == 1 and "异常测试盘" in p3.rejected[0]["name"]


# ==================== 合规护栏 ====================
def test_compliance_guard_rejects_non_whitelisted_domain_and_private_host():
    cfg = CrawlConfig(source="price_web", category="price", max_pages=3)
    guard = pc.PriceComplianceGuard(cfg)
    with pytest.raises(ComplianceError, match="白名单"):
        guard.check("https://unknown-example.com/prices.html")
    with pytest.raises(ComplianceError, match="不支持的协议"):
        guard.check("javascript:alert(1)")
    assert guard.min_interval_ms >= 500
    assert 1 <= guard.max_pages <= 100


def test_robots_disallow_protects_private_price_page():
    cfg = CrawlConfig(source="price_web", category="price", max_pages=3)
    guard = pc.PriceComplianceGuard(cfg)
    target = (pc.PRICE_DEMO_ROOT / "index.html").as_uri()
    private = (pc.PRICE_DEMO_ROOT / "private/secret.html").as_uri()

    async def probe():
        import httpx
        async with httpx.AsyncClient(follow_redirects=False) as client:
            ok, delay, _ = await guard.robots(target, client)
            blocked, _, _ = await guard.robots(private, client)
            return ok, delay, blocked

    allowed, delay_ms, blocked = asyncio.run(probe())
    assert allowed is True and blocked is False
    assert delay_ms >= 1000  # robots.txt 的 Crawl-delay: 1 生效


def test_crawl_price_pages_reports_progress_items_and_compliance_logs():
    cfg = CrawlConfig(source="price_web", category="price", max_pages=6)
    seen, frames = set(), []

    def on_page(page, meta):
        new, samples = 0, []
        for q in page.quotes:
            if q["signature"] in seen:
                continue
            seen.add(q["signature"])
            new += 1
            samples.append(f'{q["name"]} {q["avg_price"] / 10000:.1f}万/㎡')
        assert meta["robots_note"] and meta["interval_ms"] >= 1000
        return new, samples

    total, errors = asyncio.run(pc.crawl_price_pages(cfg, on_page, frames.append))
    assert total == 16 and errors == ""
    assert len(seen) == 15  # 1 条重复被去重
    assert len([f for f in frames if "progress" in f]) == 3
    assert any("剔除异常" in f.get("log", "") for f in frames)
    assert any("合规预检通过" in f.get("log", "") for f in frames)
    assert any("万/㎡" in str(f.get("items")) for f in frames)


# ==================== 名称匹配与三层优先级 ====================
def test_normalize_name_and_match_community():
    assert svc.normalize_name("万科城（一期）") == svc.normalize_name("万科城 一期")
    db = _factory()()
    a = Community(id=1, name="万科城", district="龙岗区", is_active=True)
    b = Community(id=2, name="万科城", district="南山区", is_active=True)
    db.close()
    index = svc.build_community_index([a, b])
    assert svc.match_community("万科城", "南山区", index) is b
    assert svc.match_community("完全不存在的小区", "南山区", index) is None
    single = svc.build_community_index([a])
    assert svc.match_community("万科城（一期）", "", single) is None  # 不做模糊猜测


def test_can_apply_enforces_priority_and_fresh_period():
    quote = {"as_of": "2026-10", "avg_price": 52000}
    verified = Community(avg_price=90000, source="user_verified", price_origin="user_verified")
    ok, why = svc._can_apply(verified, quote)
    # 用常量精确比对：跳过原因同时被采集统计器用来计 skipped_verified，
    # 不能再靠中文子串匹配（文案一改统计会悄悄归零）。
    assert ok is False and why == svc.VERIFIED_SKIP_REASON

    estimated = Community(avg_price=80000, source="estimated", price_origin="estimated")
    assert svc._can_apply(estimated, quote)[0] is True

    fresh = Community(avg_price=51000, source="crawled", price_origin="crawled",
                      price_as_of="2026-11")
    ok, why = svc._can_apply(fresh, quote)
    assert ok is False and "历史期" in why


# ==================== 端到端采集 ====================
def test_run_price_crawl_end_to_end(db_factory):
    _seed_communities(db_factory)
    task_id = svc.run_price_crawl(max_pages=6, interval_ms=0)
    db = db_factory()

    task = db.get(CrawlTask, task_id)
    assert task.status == "done" and task.progress == 100
    assert task.source == "price_web" and task.category == "price"
    assert task.total_count == 16 and task.new_count == 15
    assert json.loads(task.config_json)["source"] == "price_web"
    assert len(json.loads(task.items_json)) >= 10
    assert any("采集完成" in x for x in json.loads(task.log_json))

    quotes = db.query(PriceQuote).all()
    assert len(quotes) == 15
    assert sum(1 for q in quotes if q.matched) == 14
    assert sum(1 for q in quotes if q.applied) == 9
    assert {q.as_of for q in quotes} == {"2026-09", "2026-10"}
    assert all(q.source_url.startswith("file://prices/") for q in quotes)

    # 人工核实价分毫不动；其余升级为实采价
    rows = {c.name: c for c in db.query(Community).all()}
    assert rows["万科城"].avg_price == 88888.0
    assert rows["万科城"].price_origin == "user_verified"
    assert rows["华润城润府"].avg_price == 118000.0
    assert rows["华润城润府"].price_origin == "crawled"
    assert rows["华润城润府"].price_as_of == "2026-10"
    assert rows["华润城润府"].confidence == 1.0
    assert rows["华润城润府"].price_sample_count == 52

    versions = db.query(DataVersion).all()
    assert len(versions) == 1 and versions[0].source == "crawled"
    assert versions[0].detail["skipped_verified"] == 2
    assert versions[0].detail["unmatched"] == 1

    # 估算 force 重估不得回滚真实采集价
    estate_service.run_estimation(db, force=True)
    db.expire_all()
    assert db.query(Community).filter(Community.name == "华润城润府").first().avg_price == 118000.0
    db.close()


def test_run_price_crawl_is_idempotent_on_second_run(db_factory):
    _seed_communities(db_factory)
    svc.run_price_crawl(max_pages=6, interval_ms=0)
    svc.run_price_crawl(max_pages=6, interval_ms=0)
    db = db_factory()
    assert db.query(PriceQuote).count() == 15  # 全部被 signature 去重
    tasks = db.query(CrawlTask).order_by(CrawlTask.id).all()
    assert [t.new_count for t in tasks] == [15, 0]
    db.close()


# ==================== 溯源 / 覆盖率 / 趋势 ====================
def test_trace_coverage_trend_and_quote_listing(db_factory):
    _seed_communities(db_factory)
    svc.run_price_crawl(max_pages=6, interval_ms=0)
    db = db_factory()

    target = db.query(Community).filter(Community.name == "华润城润府").first()
    trace = svc.price_trace(db, target.id)
    assert trace["price_origin"] == "crawled" and trace["avg_price"] == 118000.0
    assert len(trace["quotes"]) == 2
    assert trace["priority"][0] == "user_verified"
    assert svc.price_trace(db, 99999) is None

    cov = svc.price_coverage(db)
    assert cov["total"] == 10 and cov["quotes"] == 15
    assert cov["buckets"]["user_verified"] == 1
    assert cov["buckets"]["crawled"] == 9
    assert cov["real_price_ratio"] == 1.0

    trend = svc.price_trend(db)
    assert [x["as_of"] for x in trend["items"]] == ["2026-09", "2026-10"]
    assert trend["items"][0]["mom_pct"] is None
    assert isinstance(trend["items"][1]["mom_pct"], float)

    page = svc.list_quotes(db, as_of="2026-10", matched=True, page=1, page_size=5)
    assert page["total"] == 10 and len(page["items"]) == 5
    db.close()


def test_price_schedule_switch_persists_and_gate_wins(db_factory, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "PRICE_SCHEDULE_ENABLED", False)
    assert svc.get_price_schedule_enabled() is False
    monkeypatch.setattr(settings, "PRICE_SCHEDULE_ENABLED", True)
    assert svc.set_price_schedule_enabled(True) is True
    assert svc.get_price_schedule_enabled() is True
    assert svc.set_price_schedule_enabled(False) is False
    assert svc.get_price_schedule_enabled() is False
    # 界面设 true 后，部署闸门关掉仍必须返回 False
    svc.set_price_schedule_enabled(True)
    monkeypatch.setattr(settings, "PRICE_SCHEDULE_ENABLED", False)
    assert svc.get_price_schedule_enabled() is False


def test_price_sources_payload_declares_priority_and_compliance():
    payload = pc.price_sources_payload()
    assert payload["priority"] == ["user_verified", "crawled", "estimated", "none"]
    web = next(x for x in payload["items"] if x["key"] == "price_web")
    assert any("robots" in c for c in web["compliance"])
    assert any("个人信息" in c for c in web["compliance"])


def test_quotes_keep_raw_snippet_and_page_fingerprint(db_factory):
    """凭证必须能逐条复核：原始片段（页面原文）+ 整页 SHA256 一起落库。

    「页面上的数字 → 清洗后的入库值」如果没有原文可对照，留痕就只是自说自话。
    """
    _seed_communities(db_factory)
    svc.run_price_crawl(max_pages=6, interval_ms=0)
    db = db_factory()
    quotes = db.query(PriceQuote).all()
    assert quotes, "端到端采集应产生凭证"

    for q in quotes:
        assert q.raw_snippet, f"{q.name} 缺少原始片段"
        assert len(q.raw_snippet) <= pc.RAW_SNIPPET_LIMIT
        # 片段里必须能读到该条的页面属性，而不是空壳
        assert "data-name=" in q.raw_snippet
        assert "data-price=" in q.raw_snippet
        # 整页指纹：64 位十六进制，同一页的多条凭证必须同指纹
        assert len(q.page_sha256) == 64
        int(q.page_sha256, 16)
        assert q.name in q.raw_snippet

    by_page = {}
    for q in quotes:
        by_page.setdefault(q.source_url, set()).add(q.page_sha256)
    # 同一来源页的多条凭证指纹一致（本项目每个来源页各自一份 HTML）
    assert all(len(v) == 1 for v in by_page.values())

    listed = svc.list_quotes(db, page=1, page_size=200)["items"]
    assert all(item["raw_snippet"] and item["page_sha256"] for item in listed)
    db.close()
