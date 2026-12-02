"""连接池参数与方言分支的回归测试（不真连 PostgreSQL）。

背景：uvicorn 单 worker + anyio 40 线程，SQLAlchemy 默认池是 5+10=15，
并发超过 15 时第 16 个请求排队 30 秒超时，期间连 ``/health`` 一起挂。
现在 PG 显式 10+10 / pool_timeout=5 / pool_recycle=1800，并给语句加 5 秒超时。

这里只断言「参数怎么算出来的」，不建真连接：``engine_kwargs`` 是纯函数，
PG 分支可以放心断言，SQLite 分支则用真实 engine 验证不会被 ``options`` 打挂。
"""
import os
import sys

from sqlalchemy import create_engine

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core import database  # noqa: E402

PG_URL = "postgresql://postgres:postgres@localhost:5432/messagehub"
SQLITE_URL = "sqlite+pysqlite:///:memory:"


def test_sqlite_branch_has_no_pool_or_options():
    """SQLite 不能收到 pool_size / connect_args.options，否则直接 TypeError。"""
    kwargs = database.engine_kwargs(SQLITE_URL)
    assert kwargs == {"pool_pre_ping": True}
    assert "connect_args" not in kwargs
    assert "pool_size" not in kwargs

    # 真建一个 engine 再连一下，确认没有被拒绝的参数
    eng = database.build_engine(SQLITE_URL)
    with eng.connect() as conn:
        conn.exec_driver_sql("SELECT 1")


def test_postgres_branch_pool_matches_thread_pool():
    """PG 池参数：10 + 10 = 20，覆盖 anyio 线程池的一半以上并发。"""
    kwargs = database.engine_kwargs(PG_URL)
    assert kwargs["pool_size"] == database.PG_POOL_SIZE == 10
    assert kwargs["max_overflow"] == database.PG_MAX_OVERFLOW == 10
    assert kwargs["pool_timeout"] == 5, "池满要快速失败，不能沿用默认 30 秒"
    assert kwargs["pool_recycle"] == 1800
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["connect_args"] == {
        "options": "-c statement_timeout=5000 -c idle_in_transaction_session_timeout=15000",
    }


def test_postgres_branch_keeps_statement_timeout_under_a_minute():
    """语句超时与空闲事务超时必须显著受控，避免慢查询或挂起事务长期占连接。"""
    kwargs = database.engine_kwargs(PG_URL)
    assert database.PG_STATEMENT_TIMEOUT_MS == 5000
    assert database.PG_IDLE_IN_TX_TIMEOUT_MS == 15000
    assert "statement_timeout=5000" in kwargs["connect_args"]["options"]
    assert "idle_in_transaction_session_timeout=15000" in kwargs["connect_args"]["options"]


def test_build_engine_uses_dialect_branch():
    """``build_engine`` 走同一套分支：SQLite engine 不挂 PG 的池参数。"""
    eng = database.build_engine(SQLITE_URL)
    assert eng.dialect.name == "sqlite"
    # 内存 SQLite 仍是 SingletonThreadPool：若把 PG 的 pool_size / max_overflow
    # 塞给它，create_engine 会直接抛 TypeError，这里断言池类型即可证伪。
    assert type(eng.pool).__name__ == "SingletonThreadPool"
    with eng.connect() as conn:
        conn.exec_driver_sql("SELECT 1")

    # 用 PG URL 建 engine 不会真连库，只检查参数被接受
    pg_engine = create_engine(PG_URL, **database.engine_kwargs(PG_URL))
    assert pg_engine.pool.size() == 10
    assert pg_engine.pool._max_overflow == 10
    pg_engine.dispose()
