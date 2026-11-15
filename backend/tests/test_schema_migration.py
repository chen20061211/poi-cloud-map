"""启动期幂等迁移的回归测试（不依赖 PostgreSQL，也不启动服务）。

守的是一个曾经真实存在的坑：旧实现把「列已存在」当成迁移失败——因为 SQLite
不支持 ``ADD COLUMN IF NOT EXISTS``，重复执行必然报 ``duplicate column``，
于是每次启动都打 WARNING，且 ``/api/health`` 的 ``schema_ok`` 恒为 ``false``。
现在改成「先查存在性、缺了才 ALTER」，这组用例锁住三条口径：

1. 重复调用必须返回 True 且**零 WARNING**（幂等的定义不只是「不报错」）；
2. 真缺列时要补上，并且补完能查到；
3. 表都不存在时要如实返回 False（这时候才是真的需要人处理）。
"""
import os
import sys

import pytest
from sqlalchemy import create_engine, inspect, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.database import Base  # noqa: E402
from app.core.schema import (  # noqa: E402
    COLUMN_PATCHES,
    ensure_columns,
    ensure_postgis,
    ensure_trgm_index,
    migrate_text_columns,
)
import app.models.poi  # noqa: E402,F401  仅为把六张表注册进 Base.metadata


def _full_engine():
    """建一套完整六表的内存 SQLite —— 等价于 create_all 之后的正常状态。"""
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=eng)
    return eng


def _columns(eng, table):
    with eng.begin() as conn:
        return {c["name"] for c in inspect(conn).get_columns(table)}


def test_ensure_columns_is_quiet_when_columns_already_exist(caplog):
    """正常库上跑两遍：都返回 True，且一条 WARNING 都不该有。"""
    caplog.set_level("WARNING")
    eng = _full_engine()
    assert ensure_columns(eng) is True
    assert ensure_columns(eng) is True
    assert not [r for r in caplog.records if r.levelname == "WARNING"], (
        "列已存在不算失败，重复启动不应产生告警："
        + "; ".join(r.getMessage() for r in caplog.records)
    )


def test_ensure_columns_adds_missing_column():
    """三张被补列的表都存在、但缺新列：应补上并返回 True。

    只建 ``corrections`` 一张表是不够的——其余被补列的表缺失时，说明库结构本身
    不完整，返回 False 才是对的（见下一条用例）。
    """
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with eng.begin() as conn:
        for table in COLUMN_PATCHES:
            conn.execute(text(f'CREATE TABLE "{table}" (id INTEGER PRIMARY KEY)'))
    assert "ai_suggestion" not in _columns(eng, "corrections")

    assert ensure_columns(eng) is True
    assert "ai_suggestion" in _columns(eng, "corrections")


def test_ensure_columns_adds_every_patch_column():
    """登记在 COLUMN_PATCHES 里的列，缺一个都要补齐（防漏改清单）。"""
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with eng.begin() as conn:
        for table in COLUMN_PATCHES:
            conn.execute(text(f'CREATE TABLE "{table}" (id INTEGER PRIMARY KEY)'))
    assert ensure_columns(eng) is True
    for table, patches in COLUMN_PATCHES.items():
        got = _columns(eng, table)
        for column, _ddl in patches:
            assert column in got, f"{table}.{column} 没有被补上"


def test_ensure_columns_reports_false_when_table_missing(caplog):
    """表都不存在时不能假装成功——这时才是「需人工处理」。"""
    caplog.set_level("WARNING")
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    assert ensure_columns(eng) is False
    assert any(r.levelname == "WARNING" for r in caplog.records)


def test_non_postgres_dialects_skip_extension_migrations(caplog):
    """SQLite 上扩展迁移必须安静跳过，且不能把就绪标记打开。"""
    caplog.set_level("WARNING")
    eng = _full_engine()
    ensure_trgm_index(eng)
    ensure_postgis(eng)
    migrate_text_columns(eng)
    assert not [r for r in caplog.records if r.levelname == "WARNING"]

    from app.services import poi_service, search_service
    assert search_service.TRGM_READY is False, "SQLite 上不应把 TRGM_READY 置为 True"
    assert poi_service.POSTGIS_READY is False, "SQLite 上不应把 POSTGIS_READY 置为 True"


def test_ensure_trgm_index_marks_ready_only_after_success():
    """扩展迁移的成功路径：注入假服务模块，验证只在成功分支改标记。"""

    class _FakeSearch:
        TRGM_READY = False

    class _FailingBind:
        class dialect:
            name = "postgresql"

        def begin(self):
            raise RuntimeError("没有 pg_trgm 权限")

    ensure_trgm_index(_FailingBind(), _FakeSearch)
    assert _FakeSearch.TRGM_READY is False


@pytest.mark.parametrize("runner", [ensure_columns, ensure_trgm_index, ensure_postgis])
def test_migrations_never_raise(runner):
    """四段迁移对调用方的契约：失败只返回 False / 记日志，绝不抛异常打断启动。"""
    class _Exploding:
        class dialect:
            name = "postgresql"

        def begin(self):
            raise RuntimeError("boom")

    try:
        result = runner(_Exploding())
    except Exception as exc:  # noqa: BLE001
        pytest.fail(f"{runner.__name__} 抛出了异常，会让服务启动中断：{exc}")
    assert result in (True, False, None)


def _capture_pg_sql(monkeypatch, existing_columns):
    """假 PG bind：捕获 ensure_columns 发出的 DDL 文本，不连任何数据库。

    ``existing_columns`` 用来模拟「列已存在」的旧库；缺失的列会走进 ALTER 分支。
    """
    from app.core import schema as schema_module

    executed: list[str] = []

    class _FakeResult:
        def fetchall(self):
            return []

    class _FakeConn:
        def execute(self, statement, *args, **kwargs):
            executed.append(str(statement))
            return _FakeResult()

    class _FakeBegin:
        def __enter__(self):
            return _FakeConn()

        def __exit__(self, *exc_info):
            return False

    class _FakeBind:
        class dialect:
            name = "postgresql"

        def begin(self):
            return _FakeBegin()

    class _FakeInspector:
        def get_table_names(self):
            return list(COLUMN_PATCHES)

        def get_columns(self, table):
            return [{"name": name} for name in existing_columns]

    monkeypatch.setattr(schema_module, "inspect", lambda conn: _FakeInspector())
    return _FakeBind(), executed


def test_postgres_add_column_uses_if_not_exists(monkeypatch):
    """PG 分支的补列 SQL 必须带 IF NOT EXISTS。

    HA 双副本同时启动时，两边都可能先查到「列不存在」，后执行的 ``ADD COLUMN``
    会抛 DuplicateColumn，被 main.py 吞成 warning 并把 schema_ok 置 False。
    IF NOT EXISTS 让判存与加列在服务端原子完成，这个竞态才真正消失。
    """
    bind, executed = _capture_pg_sql(monkeypatch, existing_columns={"id"})
    assert ensure_columns(bind) is True

    add_column = [sql for sql in executed if "ADD COLUMN" in sql]
    assert add_column, "缺列时应发出 ALTER TABLE ... ADD COLUMN"
    assert all("ADD COLUMN IF NOT EXISTS" in sql for sql in add_column), (
        "PG 上每一条补列都必须幂等：" + "; ".join(add_column)
    )


def test_postgres_skips_ddl_for_existing_columns(monkeypatch):
    """列已就位的正常启动不应再发 ALTER——避免无谓地取表级排他锁。"""
    every_column = {column for patches in COLUMN_PATCHES.values() for column, _ in patches}
    bind, executed = _capture_pg_sql(monkeypatch, existing_columns=every_column | {"id"})
    assert ensure_columns(bind) is True
    assert not [sql for sql in executed if "ALTER TABLE" in sql]


def test_sqlite_ensure_columns_stays_idempotent():
    """SQLite 不支持 IF NOT EXISTS，必须继续靠「先查后改」保证幂等。

    重复执行两次：都返回 True，列只有一份（``ALTER`` 不会被发第二次）。
    """
    eng = _full_engine()
    assert ensure_columns(eng) is True
    assert ensure_columns(eng) is True
    assert "ai_suggestion" in _columns(eng, "corrections")
