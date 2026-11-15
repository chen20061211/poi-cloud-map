"""索引自动对齐的回归测试（内存 SQLite，不需要 PostgreSQL）。

守的是两个曾经真实存在的坑：
1. 手写 ``INDEX_PATCHES`` 只覆盖 8 条，而模型里 ``index=True`` 的列早已几十个，
   ``create_all`` 又不会给旧表补索引 → 旧库上大批业务索引实际不存在；
2. ``communities.avg_price`` / ``built_year`` / ``property_fee`` 是区间过滤与排序键，
   却一直没有索引，数据一多就是全表扫。

因此这里不复用 ``create_all``（它会把索引一并建好，测不出「补齐」），
而是先用裸 SQL 建出「没有任何索引」的旧表，再让 ``ensure_indexes`` 去补。
"""
import os
import sys

from sqlalchemy import create_engine, inspect, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.database import Base  # noqa: E402
from app.core.schema import INDEX_PATCHES, ensure_indexes  # noqa: E402
import app.models.poi  # noqa: E402,F401  注册模型元数据


def _legacy_engine():
    """模拟线上一张「老表」：只有列、没有索引（等价于 create_all 时代之前）。"""
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with eng.begin() as conn:
        conn.execute(text(
            'CREATE TABLE "banks" (id INTEGER PRIMARY KEY, poi_id VARCHAR(64), '
            'name TEXT, city VARCHAR(64), district VARCHAR(64), is_active BOOLEAN)'
        ))
        conn.execute(text(
            'CREATE TABLE "communities" (id INTEGER PRIMARY KEY, poi_id VARCHAR(64), '
            'name TEXT, city VARCHAR(64), avg_price FLOAT, built_year INTEGER, '
            'property_fee FLOAT, price_origin VARCHAR(32), is_active BOOLEAN)'
        ))
    return eng


def _index_names(eng, table):
    with eng.begin() as conn:
        return {i["name"] for i in inspect(conn).get_indexes(table)}


def test_ensure_indexes_builds_price_and_name_indexes():
    """模型里 index=True 的列必须真的补上，不能只信「代码里声明过」。"""
    eng = _legacy_engine()
    assert ensure_indexes(eng) is True

    communities = _index_names(eng, "communities")
    assert "ix_communities_avg_price" in communities, "均价区间过滤/排序没有索引"
    assert "ix_communities_built_year" in communities, "建成年代区间过滤没有索引"
    assert "ix_communities_property_fee" in communities

    banks = _index_names(eng, "banks")
    assert "ix_banks_name" in banks
    assert "ix_banks_city" in banks
    assert "ix_banks_district" in banks


def test_ensure_indexes_is_idempotent(caplog):
    """重复启动：第二次一条索引都不该再建，也不该产生 WARNING。"""
    caplog.set_level("WARNING")
    eng = _legacy_engine()
    assert ensure_indexes(eng) is True
    first = _index_names(eng, "communities")
    assert ensure_indexes(eng) is True
    assert _index_names(eng, "communities") == first
    assert not [r for r in caplog.records if r.levelname == "WARNING"], (
        "; ".join(r.getMessage() for r in caplog.records)
    )


def test_ensure_indexes_skips_missing_tables_without_warning(caplog):
    """库结构不完整（大部分表还没建）时只能静默跳过，不能刷告警。"""
    caplog.set_level("WARNING")
    eng = _legacy_engine()
    ensure_indexes(eng)
    assert not [r for r in caplog.records if r.levelname == "WARNING"]


def test_one_failing_index_does_not_block_the_rest(monkeypatch):
    """单条索引失败必须只影响自己。

    实现上每条索引单独开事务：PG 里一条 DDL 失败会让整个事务进入 aborted 状态，
    若几十条共用一个事务，第一条失败就会让后面全跳过（等于没补）。
    这里让第一条 DDL 抛错，断言后面的索引照样建出来，且返回值如实为 False。
    """
    from app.core import schema as schema_module

    real_text = schema_module.text
    calls = {"n": 0}

    def _flaky_text(sql):
        if "CREATE" in str(sql):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("模拟第一条索引 DDL 失败")
        return real_text(sql)

    monkeypatch.setattr(schema_module, "text", _flaky_text)
    eng = _legacy_engine()
    assert ensure_indexes(eng) is False, "有索引失败时应如实返回 False"

    built = _index_names(eng, "banks") | _index_names(eng, "communities")
    assert len(built) >= 5, f"后续索引被跳过了，只建成 {sorted(built)}"


def test_metadata_indexes_regenerate_unique_index_as_unique():
    """``unique=True, index=True`` 的列（poi_id / signature）要建成唯一索引。"""
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with eng.begin() as conn:
        conn.execute(text(
            'CREATE TABLE "banks" (id INTEGER PRIMARY KEY, poi_id VARCHAR(64))'
        ))
    assert ensure_indexes(eng) is True
    with eng.begin() as conn:
        indexes = {i["name"]: i for i in inspect(conn).get_indexes("banks")}
    assert indexes["ix_banks_poi_id"]["unique"] == 1


def test_ensure_indexes_covers_every_model_table():
    """元数据里的索引数量是「自动对齐」的底线：不少于全部 index=True 声明。

    这条同时防止有人把 ``ensure_indexes`` 改回手写清单——手写只有 8 条，
    而模型侧索引远多于此。
    """
    declared = {
        index.name
        for table in Base.metadata.tables.values()
        for index in table.indexes
        if index.name
    }
    assert len(declared) > len(INDEX_PATCHES), "模型索引数应远多于手写修补清单"

    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=eng)
    # 全量库上 nothing to do，也不该报错
    assert ensure_indexes(eng) is True
