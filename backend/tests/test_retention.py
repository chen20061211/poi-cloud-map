"""数据保留期清理（retention）回归测试。

用内存 SQLite 造三类数据，验四件事：
1. 过期的 crawl_items / query_logs 被删除，未过期的一行不少；
2. crawl_tasks 只保留最近 N 个，且其明细同步删除（不留孤儿明细）；
3. 返回值计数与实际删除数一致；
4. price_quotes / data_versions 只统计、绝不删除——它们是可追溯凭证。

不连 PostgreSQL、不启调度器、不发起网络请求。
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.models.poi  # noqa: E402,F401
from app.core.database import Base  # noqa: E402
from app.models.poi import (CrawlItem, CrawlTask, DataVersion, PriceQuote,  # noqa: E402
                            QueryLog)
from app.services import retention  # noqa: E402


def _utcnow() -> datetime:
    """与模型一致：naive UTC。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _ago(days: float) -> datetime:
    return _utcnow() - timedelta(days=days)


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, future=True, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


def _task(db, **kwargs) -> int:
    task = CrawlTask(category=kwargs.pop("category", "bank"),
                     city="深圳市", district="南山区", status="done", **kwargs)
    db.add(task)
    db.flush()
    return task.id


def _item(db, task_id: int, created_at: datetime, name: str = "测试网点") -> None:
    db.add(CrawlItem(task_id=task_id, category="bank", name=name,
                     action="inserted", created_at=created_at))


# ============ 过期行删除 ============
def test_expired_items_and_logs_are_purged_fresh_rows_kept(db):
    keep_task = _task(db)
    # 3 条过期明细（120 天前）+ 2 条新明细
    for i in range(3):
        _item(db, keep_task, _ago(120), f"旧-{i}")
    for i in range(2):
        _item(db, keep_task, _ago(1), f"新-{i}")
    # 4 条过期查询日志 + 2 条新日志
    for _ in range(4):
        db.add(QueryLog(query_type="list", district="南山区", created_at=_ago(120)))
    for _ in range(2):
        db.add(QueryLog(query_type="list", district="福田区", created_at=_ago(1)))
    db.commit()

    result = retention.purge_old_rows(db)

    assert result["crawl_items"] == 3
    assert result["crawl_items_expired"] == 3
    assert result["crawl_items_with_purged_tasks"] == 0
    assert result["query_logs"] == 4
    assert result["crawl_tasks"] == 0  # 任务数远小于 keep_tasks，不应误删

    assert db.query(CrawlItem).count() == 2
    assert {r.name for r in db.query(CrawlItem).all()} == {"新-0", "新-1"}
    assert db.query(QueryLog).count() == 2
    assert {r.district for r in db.query(QueryLog).all()} == {"福田区"}


# ============ 任务裁剪 + 明细同步删除 ============
def test_tasks_kept_latest_n_and_their_items_removed(db):
    ids = []
    for i in range(60):
        tid = _task(db)
        _item(db, tid, _ago(1), f"网点-{i}")
        ids.append(tid)
    db.commit()

    result = retention.purge_old_rows(db, keep_tasks=50)

    assert result["crawl_tasks"] == 10
    assert result["crawl_tasks_kept"] == 50
    assert result["crawl_items_with_purged_tasks"] == 10
    assert result["crawl_items"] == 10
    assert result["crawl_items_expired"] == 0

    kept = {r.id for r in db.query(CrawlTask).all()}
    assert kept == set(ids[-50:]), "保留的应是 id 最大的 50 个（即最近创建）"
    # 明细不能留孤儿：只剩被保留任务的明细
    assert db.query(CrawlItem).count() == 50
    assert {r.task_id for r in db.query(CrawlItem).all()} == kept


def test_purge_is_reentrant_and_does_not_accumulate(db):
    for i in range(55):
        _item(db, _task(db), _ago(200), f"旧-{i}")
    db.commit()

    first = retention.purge_old_rows(db, keep_tasks=50)
    assert first["crawl_items"] == 55
    second = retention.purge_old_rows(db, keep_tasks=50)
    assert second["crawl_items"] == 0
    assert second["query_logs"] == 0
    assert second["crawl_tasks"] == 0


# ============ 凭证 / 版本表只统计不删 ============
def test_price_quotes_and_data_versions_are_counted_not_deleted(db):
    for i in range(3):
        db.add(PriceQuote(name=f"小区-{i}", avg_price=80000.0 + i,
                          as_of="2026-10", signature=f"sig-{i}", captured_at=_ago(400)))
    for i in range(2):
        db.add(DataVersion(source="web", category="bank", record_count=i,
                           created_at=_ago(400)))
    db.commit()

    result = retention.purge_old_rows(db, item_days=1, log_days=1, keep_tasks=1)

    assert result["price_quotes"] == 3
    assert result["data_versions"] == 2
    # 即使时间久远也不删——可追溯卖点不能靠删证据换来
    assert db.query(PriceQuote).count() == 3
    assert db.query(DataVersion).count() == 2


def test_zero_days_is_clamped_to_one_day(db):
    """item_days<=0 按 1 天处理：配置失误不能变成「清空整表」。"""
    tid = _task(db)
    _item(db, tid, _ago(2), "两天前")
    _item(db, tid, _ago(0.1), "两小时前")
    db.commit()

    result = retention.purge_old_rows(db, item_days=0, log_days=0)

    assert result["crawl_items"] == 1
    assert [r.name for r in db.query(CrawlItem).all()] == ["两小时前"]


# ============ 调度入口不抛异常 ============
def test_run_daily_retention_swallows_errors(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("数据库暂时不可用")

    monkeypatch.setattr(retention, "purge_old_rows", boom)

    result = retention.run_daily_retention()

    assert "数据库暂时不可用" in result["error"]
    assert result["crawl_items"] == 0 and result["query_logs"] == 0


def test_run_daily_retention_returns_counts(monkeypatch):
    """调度入口把 purge 的返回值原样透出，供循环写日志。"""
    monkeypatch.setattr(retention, "purge_old_rows",
                        lambda **kw: {"crawl_items": 7, "query_logs": 8, "crawl_tasks": 9})
    assert retention.run_daily_retention()["query_logs"] == 8
