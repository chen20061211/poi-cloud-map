"""抓取槽位不泄漏回归：后台线程启动失败必须立刻归还槽位。

历史缺陷：``run_price_crawl`` 先 ``_SLOTS.acquire(blocking=False)``，但
``_SLOTS.release()`` 只写在 ``_execute()`` 的 finally 里，而
``Thread(...).start()`` 在 try 之外。一旦 start() 抛
``RuntimeError: can't start new thread``（线程资源耗尽 / 单进程线程数上限），
``_execute`` 根本没执行过，槽位永不归还 —— 之后**所有** POI 与房价采集都
返回 409（CrawlBusy），只能重启进程才能恢复。

这里直接构造「start() 必炸」的线程替身，断言：异常照旧上抛、槽位容量回到
初始值、紧接着的下一次调用不会再被判成忙。
"""
import os
import sys
import types

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.database import Base  # noqa: E402
from app.services import crawler  # noqa: E402
from app.services import price_crawl_service as svc  # noqa: E402
from app.services.sources import price_crawler as pc  # noqa: E402

import app.models.poi  # noqa: E402,F401  注册模型

SLOT_CAPACITY = 2  # 1 执行 + 1 等待，见 crawler._crawl_slots


class _BoomThread:
    """start() 直接抛 RuntimeError，模拟线程资源耗尽。"""

    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        raise RuntimeError("can't start new thread")


class _InlineThread:
    """同步执行目标：用来确认「修好之后下一次调用真的能跑」。"""

    def __init__(self, target=None, daemon=None, **kwargs):
        self._target = target

    def start(self):
        self._target()


@pytest.fixture(autouse=True)
def _slots_at_capacity():
    """把槽位补满到初始容量，避免其他用例的残留影响断言。"""
    while True:
        try:
            crawler._crawl_slots.release()
        except ValueError:
            break
    yield
    while True:
        try:
            crawler._crawl_slots.release()
        except ValueError:
            break


@pytest.fixture
def db_factory(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True, expire_on_commit=False)
    monkeypatch.setattr(svc, "SessionLocal", factory)
    monkeypatch.setattr(crawler, "SessionLocal", factory)

    async def _noop(_delay):
        return None
    monkeypatch.setattr(pc.asyncio, "sleep", _noop)
    yield factory
    engine.dispose()


def test_thread_start_failure_releases_slot(db_factory, monkeypatch):
    """start() 失败：异常上抛 + 槽位立刻归还（容量回到 SLOT_CAPACITY）。"""
    monkeypatch.setattr(svc, "threading",
                        types.SimpleNamespace(Thread=_BoomThread))

    before = crawler._crawl_slots._value
    assert before == SLOT_CAPACITY

    with pytest.raises(RuntimeError):
        svc.run_price_crawl(max_pages=1, interval_ms=0)

    # P0：槽位必须归还，否则后续所有采集永久 409
    assert crawler._crawl_slots._value == SLOT_CAPACITY


def test_crawl_gate_reopens_after_start_failure(db_factory, monkeypatch):
    """启动失败之后再调用一次：不得被判成 CrawlBusy（槽位没被吃掉）。"""
    monkeypatch.setattr(svc, "threading",
                        types.SimpleNamespace(Thread=_BoomThread))
    with pytest.raises(RuntimeError):
        svc.run_price_crawl(max_pages=1, interval_ms=0)

    # 线程恢复正常，同一进程内必须能继续采集
    monkeypatch.setattr(svc, "threading",
                        types.SimpleNamespace(Thread=_InlineThread))
    task_id = svc.run_price_crawl(max_pages=1, interval_ms=0)
    assert isinstance(task_id, int) and task_id > 0
    assert crawler._crawl_slots._value == SLOT_CAPACITY
