"""协作式「停止采集」回归：事件注册表 / 取消接口 / run_crawl 取消收尾。

覆盖本轮新增的 4 个取消原语、POST /crawl/tasks/{id}/cancel 的三态判定与
脱敏日志，以及 run_crawl 在收到停止信号后把任务写为 cancelled、保留已入库
数据、注销事件、不泄漏槽位的完整链路。内存 SQLite + 把后台线程内联执行，
不连 PostgreSQL、不发起任何真实网络请求。
"""
import os
import sys
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.api import poi_routes as routes  # noqa: E402
from app.api.poi_routes import router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.models.poi import CrawlTask  # noqa: E402
from app.services import crawler  # noqa: E402

import app.models.poi  # noqa: E402,F401  注册模型


@pytest.fixture(autouse=True)
def _clean_cancel_registry():
    """每个用例前后清空注册表，避免跨用例残留停止信号。"""
    with crawler._cancel_registry_lock:
        crawler._cancel_events.clear()
    yield
    with crawler._cancel_registry_lock:
        crawler._cancel_events.clear()


@pytest.fixture(autouse=True)
def _reset_slots():
    """槽位与 test_crawler_flow 一致地复位，避免内联线程异常污染后续用例。"""
    yield
    while True:
        try:
            crawler._crawl_slots.release()
        except ValueError:
            break


# ============ 取消原语（纯内存，供 POI / 房价模块共用）============
def test_cancel_registry_register_request_is_cancelled_unregister():
    event = crawler.register_cancel(101)
    assert isinstance(event, threading.Event)
    assert event.is_set() is False
    assert crawler.is_cancelled(101) is False

    assert crawler.request_cancel(101) is True
    assert event.is_set() is True
    assert crawler.is_cancelled(101) is True

    # 未登记的任务：request_cancel 返回 False，is_cancelled 恒为 False
    assert crawler.is_cancelled(999) is False
    assert crawler.request_cancel(999) is False
    assert crawler.is_cancelled(None) is False

    crawler.unregister_cancel(101)
    assert crawler.is_cancelled(101) is False
    assert crawler.request_cancel(101) is False
    # 重复注销是幂等的
    crawler.unregister_cancel(101)


def test_cancel_events_are_independent_per_task():
    crawler.register_cancel(1)
    crawler.register_cancel(2)
    assert crawler.request_cancel(1) is True
    assert crawler.is_cancelled(1) is True
    assert crawler.is_cancelled(2) is False
    assert crawler.request_cancel(2) is True
    assert crawler.is_cancelled(2) is True


# ============ 取消接口 ============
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
    routes._reset_crawl_rate_limit()
    routes._reset_correction_rate_limit()
    with TestClient(app) as c:
        yield c, factory
    app.dependency_overrides.clear()
    engine.dispose()


def _task(factory, status="done", category="bank", log_json="[]"):
    db = factory()
    try:
        task = CrawlTask(
            category=category, city="深圳", district="", keyword="",
            trigger_type="manual", status=status, source="web",
            log_json=log_json, config_json="{}",
        )
        db.add(task)
        db.commit()
        return task.id
    finally:
        db.close()


def test_cancel_rejects_finished_task_with_409(client):
    c, factory = client
    tid = _task(factory, status="done")
    r = c.post(f"/api/poi/crawl/tasks/{tid}/cancel", json={"reason": "误触发"})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert "仅排队" in detail and "执行中" in detail
    # 已完成任务不应被置标志
    db = factory()
    assert not db.get(CrawlTask, tid).cancel_requested
    db.close()

    for status in ("failed", "cancelled"):
        tid2 = _task(factory, status=status)
        assert c.post(f"/api/poi/crawl/tasks/{tid2}/cancel").status_code == 409


def test_cancel_running_task_marks_flag_writes_log_and_calls_engine(client, monkeypatch):
    c, factory = client
    tid = _task(factory, status="running")
    calls = {}

    def fake_request_cancel(task_id):
        calls["id"] = task_id
        return True

    monkeypatch.setattr(crawler, "request_cancel", fake_request_cancel)
    r = c.post(f"/api/poi/crawl/tasks/{tid}/cancel", json={"reason": "配额紧张"})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "task_id": tid, "status": "cancelling"}
    assert calls["id"] == tid

    db = factory()
    task = db.get(CrawlTask, tid)
    assert task.cancel_requested is True
    assert "请求停止采集" in task.log_json
    assert "配额紧张" in task.log_json
    db.close()


def test_cancel_allows_pending_missing_404_and_requires_admin(client, monkeypatch):
    c, factory = client
    pending = _task(factory, status="pending")
    assert c.post(f"/api/poi/crawl/tasks/{pending}/cancel").status_code == 200
    assert c.post("/api/poi/crawl/tasks/99999/cancel").status_code == 404
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "secret-token")
    assert c.post(f"/api/poi/crawl/tasks/{pending}/cancel").status_code == 401
    assert c.post(f"/api/poi/crawl/tasks/{pending}/cancel",
                  headers={"X-Admin-Token": "secret-token"}).status_code == 200


def test_cancel_reason_is_redacted_before_written_to_log(client, monkeypatch):
    c, factory = client
    tid = _task(factory, status="running")
    monkeypatch.setattr(crawler, "request_cancel", lambda _tid: True)
    secret = "https://restapi.amap.com/v3/place/text?key=SECRET_TOKEN_9&city=x"
    c.post(f"/api/poi/crawl/tasks/{tid}/cancel", json={"reason": secret})
    db = factory()
    log_text = db.get(CrawlTask, tid).log_json
    db.close()
    assert "SECRET_TOKEN_9" not in log_text
    assert "restapi.amap.com" not in log_text


def test_corrections_stays_public_but_is_rate_limited(client, monkeypatch):
    """提交纠错保持无需管理令牌，但进程内滑动窗口 10 次/60 秒生效。"""
    c, _ = client
    # 配了 ADMIN_TOKEN 也不影响该接口的公开性
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "secret-token")
    routes._reset_correction_rate_limit()
    payload = {"target_type": "new_bank", "poi_name": "限流测试网点",
               "field": "phone", "new_value": "0755-00000000"}
    for _ in range(10):
        assert c.post("/api/poi/corrections", json=payload).status_code != 429
    limited = c.post("/api/poi/corrections", json=payload)
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers
    assert "纠错过于频繁" in limited.json()["detail"]
    routes._reset_correction_rate_limit()
    assert c.post("/api/poi/corrections", json=payload).status_code != 429


# ============ run_crawl 收到停止信号后的收尾 ============
class _InlineThread:
    """把后台线程变同步执行，断言不用 sleep / 轮询等线程跑完。"""

    def __init__(self, target=None, daemon=None, **_kw):
        self._target = target

    def start(self):
        self._target()


@pytest.fixture
def crawl_db(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True)
    monkeypatch.setattr(crawler, "SessionLocal", factory)
    monkeypatch.setattr(crawler, "threading", type(
        "shim", (), {"Thread": _InlineThread, "Lock": threading.Lock}
    ))
    yield factory
    engine.dispose()


def test_task_list_and_detail_share_the_same_category_scope(client):
    """列表只列 POI 任务，详情也只认 POI 任务——两者口径必须一致。

    早期列表把 category=price 的任务一并返回，而详情接口按类别拒绝房价任务，
    结果是运营页任务历史里点任何一条房价任务都 404（只能靠价格面板自救）。
    """
    c, factory = client
    poi_id = _task(factory, status="done", category="bank")
    price_id = _task(factory, status="done", category="price")

    ids = [item["id"] for item in c.get("/api/poi/crawl/tasks").json()["items"]]
    assert poi_id in ids
    assert price_id not in ids, "房价任务应在 GET /poi/prices/tasks 里，不混进 POI 列表"

    # 直接按 id 查房价任务仍如实拒绝，且提示里给的是可直接用的路径
    r = c.get(f"/api/poi/crawl/tasks/{price_id}")
    assert r.status_code == 404
    assert "/api/poi/prices/tasks/{id}" in r.json()["detail"]


def test_run_crawl_cancellation_writes_cancelled_keeps_data_and_unregisters(
        crawl_db, monkeypatch):
    """运营点停止后：状态 cancelled / progress=100 / 日志写明已入库保留 /
    事件被注销 / 槽位归还，且不写 done 版本、不回滚已入库数据。"""
    async def fake_crawl(db, keyword, city, category, district=None, poi_types=None):
        # 模拟第一批抓取完成后运营点了「停止采集」
        crawler.request_cancel(crawler._current_task_id())
        return 5, 3, None

    monkeypatch.setattr(crawler, "_crawl_keyword", fake_crawl)
    task_id = crawler.run_crawl("bank")

    db = crawl_db()
    try:
        task = db.get(CrawlTask, task_id)
        assert task.status == "cancelled"
        assert task.cancelled_at is not None
        assert task.progress == 100
        assert task.current_step == "已停止采集"
        assert task.total_count == 5
        assert task.new_count == 3
        assert "已入库 3 条保留" in task.log_json
        assert "不回滚" in task.log_json
        # 取消不走正常的 done/failed 版本留痕
        from app.models.poi import DataVersion
        assert db.query(DataVersion).count() == 0
    finally:
        db.close()

    # _run().finally 注销了事件：注册表里不再有该任务
    assert crawler.is_cancelled(task_id) is False
    assert crawler.request_cancel(task_id) is False
    # 槽位已归还：下一次抓取仍能拿到槽位（不回归）
    assert crawler._crawl_slots.acquire(blocking=False) is True
    crawler._crawl_slots.release()
