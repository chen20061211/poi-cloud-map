"""抓取编排与启动自愈的回归。

为什么单独补这一层：``crawler.py`` 里真正决定「闭环会不会断」的不是字段清洗
（那部分已有测试），而是 ``run_crawl`` 的编排——槽位有界并发、配额耗尽快速失败、
后台线程异常后任务不能永远卡在 running、服务重启要把上次残留的 running 任务收尾。
这些路径以前一行自动化都没有，全靠人工触发验证；其中「配额快速失败路径漏释放槽位」
和「异常后不 rollback 导致任务永远 running」都是真出过的事故形态。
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
from app.models.poi import CrawlTask, DataVersion  # noqa: E402
from app.services import crawler  # noqa: E402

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
    """把后台线程变成同步执行：断言就不用 sleep/轮询去等线程跑完。"""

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
    # 每个用例前后都把槽位还干净，避免上一例的泄漏污染下一例
    yield
    while True:
        try:
            crawler._crawl_slots.release()
        except ValueError:
            break


def _tasks(factory):
    db = factory()
    try:
        return db.query(CrawlTask).order_by(CrawlTask.id).all()
    finally:
        db.close()


def test_run_crawl_end_to_end_writes_counts_and_version(db_factory, monkeypatch):
    calls = []

    async def fake_crawl(db, keyword, city, category, district=None, poi_types=None):
        calls.append((district, keyword, poi_types))
        return 7, 3, None

    monkeypatch.setattr(crawler, "_crawl_keyword", fake_crawl)
    task_id = crawler.run_crawl("bank")

    tasks = _tasks(db_factory)
    assert len(tasks) == 1
    task = tasks[0]
    assert task.id == task_id
    assert task.status == "done"
    assert task.new_count == 3 * len(calls)
    assert task.total_count == 7 * len(calls)
    assert task.error in ("", None)
    assert task.version_id is not None
    assert len(calls) == len(crawler.BANK_KEYWORDS)


def test_deep_crawl_splits_shenzhen_bank_by_district(db_factory, monkeypatch):
    """deep=True 时深圳银行任务按区县逐一检索（覆盖度优先）。

    背景：高德单次检索约 250 条上限，全城一轮会被福田 / 南山占满，
    光明 / 盐田 / 坪山几乎取不到数据 → 覆盖补齐必须拆区县。
    """
    calls = []

    async def fake_crawl(db, keyword, city, category, district=None, poi_types=None):
        calls.append((district, keyword))
        return 1, 0, None

    monkeypatch.setattr(crawler, "_crawl_keyword", fake_crawl)
    crawler.run_crawl("bank", city="深圳", deep=True)

    assert len(calls) == len(crawler.DISTRICTS) * len(crawler.BANK_KEYWORDS)
    assert {d for d, _ in calls} == set(crawler.DISTRICTS)


def test_deep_crawl_ignored_for_city_without_adcode_table(db_factory, monkeypatch):
    """非深圳城市没有 adcode 表，拆区县只会重复请求 → 仍只跑一轮城市级。"""
    calls = []

    async def fake_crawl(db, keyword, city, category, district=None, poi_types=None):
        calls.append((district, keyword))
        return 1, 0, None

    monkeypatch.setattr(crawler, "_crawl_keyword", fake_crawl)
    crawler.run_crawl("bank", city="广州", deep=True)

    assert len(calls) == len(crawler.BANK_KEYWORDS)
    assert all(d is None for d, _ in calls)


def test_run_crawl_partial_errors_do_not_mark_failed(db_factory, monkeypatch):
    async def fake_crawl(db, keyword, city, category, district=None, poi_types=None):
        if keyword == crawler.BANK_KEYWORDS[0]:
            return 0, 0, "网络错误"
        return 4, 1, None

    monkeypatch.setattr(crawler, "_crawl_keyword", fake_crawl)
    crawler.run_crawl("bank")

    task = _tasks(db_factory)[0]
    # 只失败一路、但有数据入库 → 任务仍算 done，错误留在 error 里
    assert task.status == "done"
    assert "网络错误" in task.error
    assert task.new_count > 0


def test_run_crawl_all_empty_with_error_marks_failed(db_factory, monkeypatch):
    async def fake_crawl(db, keyword, city, category, district=None, poi_types=None):
        return 0, 0, "返回格式异常"

    monkeypatch.setattr(crawler, "_crawl_keyword", fake_crawl)
    crawler.run_crawl("community", district="南山区")

    task = _tasks(db_factory)[0]
    assert task.status == "failed"
    assert "返回格式异常" in task.error


def test_run_crawl_exception_is_redacted_and_task_not_stuck(db_factory, monkeypatch):
    async def boom(db, keyword, city, category, district=None, poi_types=None):
        raise RuntimeError("https://restapi.amap.com/v3/place?key=SECRETKEY123 超时")

    monkeypatch.setattr(crawler, "_crawl_keyword", boom)
    crawler.run_crawl("bank")

    task = _tasks(db_factory)[0]
    assert task.status == "failed"
    # 原始 URL 与 Key 绝不进库：脱敏后只留可解释原因
    assert "SECRETKEY123" not in (task.error or "")
    assert "超时" in (task.error or "")

    db = db_factory()
    try:
        versions = db.query(DataVersion).all()
    finally:
        db.close()
    assert any(v.status == "failed" for v in versions)


def test_quota_exhausted_short_circuits_without_thread(db_factory, monkeypatch):
    monkeypatch.setattr(crawler, "_quota_block_remaining", lambda: 7200)
    started = {"thread": False}

    def fake_thread(**kw):
        started["thread"] = True
        return _InlineThread(**kw)

    monkeypatch.setattr(crawler, "threading", type("shim", (), {"Thread": fake_thread, "Lock": threading.Lock}))

    crawler.run_crawl("bank")

    task = _tasks(db_factory)[0]
    assert task.status == "failed"
    assert "配额" in task.error
    assert started["thread"] is False
    # 关键：快速失败路径必须归还槽位，否则下一次抓取永远拿到 CrawlBusy
    crawler.run_crawl("bank")


def test_quota_block_only_applies_to_official_api(db_factory, monkeypatch):
    """配额冷却只挡官方 API：web / seed 不发高德请求，不应被一起按死。

    线上真实故障：高德 10044 触发冷却后，连离线网页镜像抓取都直接 failed，
    演示与合规采集全部瘫痪。此用例把这条回归钉死。
    """
    monkeypatch.setattr(crawler, "_quota_block_remaining", lambda: 7200)
    monkeypatch.setattr(crawler, "threading",
                        type("shim", (), {"Thread": _InlineThread, "Lock": threading.Lock}))
    ran = {"web": 0}

    async def fake_web(db, cfg, prog):
        ran["web"] += 1
        return 0, 0, None

    monkeypatch.setattr(crawler, "_crawl_web", fake_web)
    crawler.run_crawl("bank", source="web")
    web_task = _tasks(db_factory)[-1]
    assert ran["web"] == 1, "网页爬虫必须真正执行，而不是被配额快速失败"
    assert web_task.source == "web"
    assert web_task.status == "done"
    assert "配额" not in (web_task.error or "")

    # 种子模式同样不消耗配额，冷却期内仍可确定性演示
    crawler.run_crawl("bank", source="seed")
    seed_task = _tasks(db_factory)[-1]
    assert seed_task.source == "seed"
    assert "配额" not in (seed_task.error or "")


def test_crawl_slot_is_bounded(db_factory, monkeypatch):
    monkeypatch.setattr(crawler, "_crawl_slots", threading.BoundedSemaphore(1))
    monkeypatch.setattr(crawler, "_quota_block_remaining", lambda: 0)
    crawler._crawl_slots.acquire(blocking=False)
    try:
        with pytest.raises(crawler.CrawlBusy):
            crawler.run_crawl("bank")
    finally:
        crawler._crawl_slots.release()


def test_recover_interrupted_tasks_only_once(db_factory, monkeypatch):
    db = db_factory()
    try:
        db.add(CrawlTask(category="bank", city="深圳", district="", keyword="",
                         trigger_type="manual", status="running", source="amap"))
        db.commit()
    finally:
        db.close()

    assert crawler.recover_interrupted_crawl_tasks() == 1
    db = db_factory()
    try:
        task = db.query(CrawlTask).order_by(CrawlTask.id).first()
        version_count = db.query(DataVersion).count()
    finally:
        db.close()
    assert task.status == "failed"
    assert "服务重启" in task.error
    assert version_count == 1

    # 正常重启不制造版本噪音
    assert crawler.recover_interrupted_crawl_tasks() == 0
    db = db_factory()
    try:
        assert db.query(DataVersion).count() == 1
    finally:
        db.close()
