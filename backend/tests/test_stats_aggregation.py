"""统计接口下沉为 SQL 聚合后的等价性回归。

这组测试守的是「重构不改结果」：统计口径全部下沉成 ``count(*)`` /
``sum(case(...))`` 之后，返回结构（字段名、层级、数值类型）必须与旧实现逐项
一致。做法是把旧算法（全量进内存再逐行统计）写成测试内的参考实现，用它和新
实现逐桶 / 逐字段 / 逐指标比对，而不是拿新实现自己和自己比。

用内存 SQLite 真实建表，不 mock ORM：SQL 里刻意只用 ``CASE`` / ``count`` /
``trim`` 这类通用函数，PostgreSQL 与 SQLite 结果应当完全一致。
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services import poi_service  # noqa: E402
from app.services import quality_service as q  # noqa: E402

NOW = datetime(2026, 11, 13, 10, 0, 0)

# 旧实现的桶定义（与 poi_service.PRICE_BUCKETS 同源，故意在测试里重抄一份，
# 避免「实现改了、测试跟着改」把回归测试变成自证）
REF_BUCKETS = [
    ("<2万", 0, 20000), ("2-3万", 20000, 30000), ("3-5万", 30000, 50000),
    ("5-8万", 50000, 80000), (">8万", 80000, None),
]


def _db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.core.database import Base
    import app.models.poi  # noqa: F401  注册模型

    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)()


def _community(name, *, price=None, district="南山区", address="地址",
               built_year=2008, property_fee=2.5, source="amap",
               price_origin="", updated=None):
    from app.models.poi import Community
    return Community(poi_id=name, name=name, city="深圳市", district=district,
                     lng=114.0, lat=22.5, source=source, is_active=True,
                     address=address, built_year=built_year, avg_price=price,
                     property_fee=property_fee, price_origin=price_origin,
                     created_at=NOW - timedelta(days=30),
                     updated_at=updated or NOW - timedelta(days=30))


def _bank(name, *, district="南山区", address="地址", phone="0755-111",
          business_hours="9-17", bank_type="招商银行", source="amap", updated=None):
    from app.models.poi import Bank
    return Bank(poi_id=name, name=name, city="深圳市", district=district,
                lng=114.0, lat=22.5, source=source, is_active=True,
                address=address, bank_type=bank_type, business_hours=business_hours,
                phone=phone, created_at=NOW - timedelta(days=30),
                updated_at=updated or NOW - timedelta(days=30))


# ============ 参考实现（旧算法） ============
def _ref_price_distribution(prices):
    """旧算法：全量价格进内存，对每个桶各遍历一次。"""
    result = []
    for label, lo, hi in REF_BUCKETS:
        if hi is None:
            cnt = sum(1 for p in prices if p >= lo)
        else:
            cnt = sum(1 for p in prices if lo <= p < hi)
        result.append({"range": label, "count": cnt})
    return result


def _ref_filled(value) -> bool:
    """旧实现里「字段已填充」的 Python 判定（空串 / 空壳 JSON / None 都算缺失）。"""
    if value is None:
        return False
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) > 0
    return str(value).strip() not in ("", "[]", "{}", "None", "null")


def _ref_completeness(rows, fields):
    """旧算法：逐行 × 逐字段累加。返回 (完整率, {字段: 缺失条数})。"""
    missing = {f: 0 for f in fields}
    cells = len(rows) * len(fields)
    if not cells:
        return 0.0, missing
    filled = 0
    for row in rows:
        for field in fields:
            if _ref_filled(getattr(row, field, None)):
                filled += 1
            else:
                missing[field] += 1
    return round(filled / cells, 4), missing


def _ref_price_ratios(communities):
    priced = [c for c in communities if c.avg_price is not None]
    verified = [c for c in priced if (c.source or "") == "user_verified"]
    crawled = [c for c in priced
               if (getattr(c, "price_origin", "") or "") == "crawled"
               or (c.source or "") == "crawled"]
    n, v, cr = len(priced), len(verified), len(crawled)
    est = max(0, n - v - cr)
    return {
        "priced_count": n, "verified_count": v, "crawled_count": cr,
        "real_price_count": v + cr, "estimated_count": est,
        "verified_price_ratio": round(v / n, 4) if n else 0.0,
        "crawled_price_ratio": round(cr / n, 4) if n else 0.0,
        "real_price_ratio": round((v + cr) / n, 4) if n else 0.0,
        "estimated_price_ratio": round(est / n, 4) if n else 0.0,
    }


# ============ 价格分桶 ============
def test_price_distribution_matches_in_memory_algorithm():
    """含边界值的一组价格：SQL 分桶必须与内存版逐桶一致。"""
    db = _db()
    prices = [0, 19999.99, 20000, 29999.99, 30000, 49999.5, 50000,
              79999.99, 80000, 120000]
    db.add_all([_community(f"C{i}", price=p) for i, p in enumerate(prices)])
    db.commit()

    got = poi_service.price_distribution(db, "深圳")
    assert got == _ref_price_distribution(prices)
    # 结构契约：字段名 / 顺序 / 数值类型都不能变，前端环形图按 range 取标签
    assert [b["range"] for b in got] == [b[0] for b in REF_BUCKETS]
    assert all(isinstance(b["count"], int) for b in got)


def test_price_distribution_returns_zero_buckets_on_empty_and_single():
    """空库返回 5 个 0 桶；只有一档时其余档位仍是 0（不能被丢掉）。"""
    empty = poi_service.price_distribution(_db())
    assert empty == [{"range": label, "count": 0} for label, _, _ in REF_BUCKETS]

    db = _db()
    db.add_all([_community("C1", price=90000), _community("C2", price=85000)])
    db.commit()
    got = poi_service.price_distribution(db)
    assert got == [{"range": label, "count": cnt} for label, cnt in
                   [("<2万", 0), ("2-3万", 0), ("3-5万", 0), ("5-8万", 0), (">8万", 2)]]


def test_price_distribution_skips_null_inactive_seed_and_negative():
    """NULL / 停用 / 种子（非种子模式）/ 负数均价都不进任何桶，与旧实现一致。"""
    from app.core.config import settings
    from app.models.poi import Community

    db = _db()
    db.add_all([
        _community("C_NULL", price=None),
        _community("C_OK", price=45000),
        _community("C_SEED", price=45000, source="seed"),
        _community("C_NEG", price=-1),
    ])
    off = _community("C_OFF", price=45000)
    off.is_active = False
    db.add(off)
    db.commit()

    previous = settings.SEED_CRAWL_MODE
    settings.SEED_CRAWL_MODE = False
    try:
        got = poi_service.price_distribution(db, "深圳市")
    finally:
        settings.SEED_CRAWL_MODE = previous

    prices = [c.avg_price for c in db.query(Community).filter(
        Community.is_active.is_(True), Community.source != "seed",
        Community.avg_price.isnot(None)).all()]
    assert got == _ref_price_distribution(prices)
    # 负数不进任何桶（旧实现同样只按 lo <= p < hi 匹配），所以总计只有 1
    assert sum(b["count"] for b in got) == 1
    assert got[2]["count"] == 1


def test_price_distribution_city_filter_uses_city_alias():
    """城市名兼容「深圳 / 深圳市」，聚合查询的过滤条件不能丢。"""
    db = _db()
    db.add(_community("C1", price=45000))
    db.commit()
    assert poi_service.price_distribution(db, "深圳") == poi_service.price_distribution(db, "深圳市")
    assert sum(b["count"] for b in poi_service.price_distribution(db, "广州")) == 0


# ============ 字段完整率 ============
def test_completeness_matches_in_memory_algorithm(monkeypatch):
    """完整率下沉成 count/sum(case) 后，与逐行 Python 判定完全一致。

    刻意覆盖：空串、全空白、字面量 '[]'、None、数值 0（0 算已填充，
    与旧实现里 str(0) 不为空一致）。
    """
    from app.models.poi import Bank, Community

    db = _db()
    db.add_all([
        _bank("B1", address="", phone="[]", business_hours="   ", bank_type="招商银行"),
        _bank("B2", address="深南大道", phone=None, business_hours="9-17", bank_type=""),
        _bank("B3", address="科技园", phone="0755-2", business_hours="9-17", bank_type="工商银行"),
        _community("C1", price=None, address="", built_year=None, property_fee=None),
        _community("C2", price=45000, address="   ", built_year=0, property_fee=0.0),
        _community("C3", price=60000, address="地址", built_year=2001, property_fee=3.2),
    ])
    db.commit()

    summary = q.freshness_snapshot(db, "深圳", NOW)["summary"]

    banks = db.query(Bank).all()
    coms = db.query(Community).all()
    b_score, b_missing = _ref_completeness(banks, q.BANK_FIELDS)
    c_score, c_missing = _ref_completeness(coms, q.COMMUNITY_FIELDS)
    b_cells, c_cells = len(banks) * len(q.BANK_FIELDS), len(coms) * len(q.COMMUNITY_FIELDS)
    expected_score = round(
        (b_score * b_cells + c_score * c_cells) / (b_cells + c_cells), 4)

    assert summary["completeness"] == expected_score
    assert summary["missing_fields"] == {
        **{f"banks.{k}": v for k, v in b_missing.items()},
        **{f"communities.{k}": v for k, v in c_missing.items()},
    }
    assert summary["bank_count"] == 3 and summary["community_count"] == 3


def test_completeness_empty_dataset_is_zero_not_nan():
    summary = q.freshness_snapshot(_db(), "深圳", NOW)["summary"]
    assert summary["completeness"] == 0.0
    assert set(summary["missing_fields"].values()) == {0}
    assert all(isinstance(v, int) for v in summary["missing_fields"].values())


def test_district_rows_still_break_down_missing_fields():
    """按区县的明细行结构不变：missing_fields 用「表.字段」前缀区分两类 POI。"""
    db = _db()
    db.add_all([_bank("B1", district="南山区", phone=""),
                _community("C1", district="福田区", price=50000)])
    db.commit()
    rows = {r["district"]: r for r in
            q.freshness_snapshot(db, "深圳", NOW)["districts"]}
    nanshan, futian = rows["南山区"], rows["福田区"]
    assert set(nanshan["missing_fields"]) == {
        "banks.address", "banks.phone", "banks.business_hours", "banks.bank_type",
        "communities.address", "communities.built_year", "communities.avg_price",
        "communities.property_fee",
    }
    assert nanshan["missing_fields"]["banks.phone"] == 1
    assert nanshan["bank_count"] == 1 and nanshan["community_count"] == 0
    assert futian["missing_fields"]["banks.phone"] == 0
    # 价格占比的 9 个键一个都不能少（前端读 verified_price_ratio / estimated_*）
    assert set(futian["price"]) == set(_ref_price_ratios([]))


# ============ 价格来源占比与 7 天更新率 ============
def test_price_ratios_match_in_memory_algorithm():
    from app.models.poi import Community

    db = _db()
    db.add_all([
        _community("C1", price=50000, source="user_verified"),
        _community("C2", price=60000, source="crawled"),
        _community("C3", price=70000, source="amap", price_origin="crawled"),
        _community("C4", price=80000, source="amap"),
        _community("C5", price=None, source="user_verified"),  # 无均价不计入分母
    ])
    db.commit()

    expected = _ref_price_ratios(db.query(Community).all())
    loop = q.closed_loop_metrics(db, NOW)["data"]
    assert loop["community_count"] == 5
    assert {k: loop[k] for k in expected} == expected
    fresh = q.freshness_snapshot(db, "深圳", NOW)["summary"]
    assert fresh["verified_price_ratio"] == expected["verified_price_ratio"]
    assert fresh["estimated_price_ratio"] == expected["estimated_price_ratio"]


def test_updated_within_7d_ratio_from_aggregate():
    from app.models.poi import Bank, Community

    db = _db()
    db.add_all([
        _bank("B1", updated=NOW - timedelta(days=1)),
        _bank("B2", updated=NOW - timedelta(days=30)),
        _community("C1", price=1, updated=NOW - timedelta(days=2)),
        _community("C2", price=1, updated=NOW - timedelta(days=40)),
    ])
    db.commit()
    rows = db.query(Bank).all() + db.query(Community).all()
    since = NOW - timedelta(days=q.STALE_DAYS)
    expected = round(sum(1 for r in rows if r.updated_at and r.updated_at >= since)
                     / len(rows), 4)
    assert q.freshness_snapshot(db, "深圳", NOW)["summary"]["updated_within_7d_ratio"] == expected


# ============ 闭环计数（UNION/标量子查询合并后） ============
def test_closed_loop_counts_survive_query_merge():
    """三个计数合并成一条语句后，数值与逐条 count 完全一致。"""
    from app.models.poi import DataVersion, QueryLog

    db = _db()
    db.add_all([
        DataVersion(source="amap", category="bank", status="done", record_count=2),
        DataVersion(source="amap", category="community", status="done", record_count=1),
        QueryLog(district="南山区", city="深圳市", query_type="list"),
        QueryLog(district="南山区", city="", query_type="map"),
        QueryLog(district="福田区", city="深圳市", query_type="list"),
        QueryLog(district="", city="", query_type="map"),
    ])
    db.commit()

    loop = q.closed_loop_metrics(db, NOW)["feedback_loop"]
    assert loop["query_log_count"] == 4
    # 去重后的非空区县数：南山区 / 福田区
    assert loop["hot_district_count"] == 2
    assert q.closed_loop_metrics(db, NOW)["provenance"]["data_version_count"] == 2


def test_closed_loop_empty_db_keeps_structure():
    loop = q.closed_loop_metrics(_db(), NOW)
    assert loop["data"]["community_count"] == 0
    assert loop["data"]["estimated_price_ratio"] == 0.0
    assert loop["feedback_loop"]["query_log_count"] == 0
    assert loop["feedback_loop"]["hot_district_count"] == 0
    assert loop["provenance"]["data_version_count"] == 0


def test_stats_payload_keys_are_unchanged():
    """前端契约：统计响应的键集合一个都不能少（少一个界面就空白）。"""
    db = _db()
    db.add(_community("C1", price=50000))
    db.commit()
    snap = q.freshness_snapshot(db, "深圳", NOW)
    assert set(snap) == {"summary", "districts", "trend", "definitions"}
    assert set(snap["summary"]) >= {
        "generated_at", "city", "bank_count", "community_count", "record_count",
        "district_count", "expected_district_count", "coverage_ratio",
        "uncovered_districts", "completeness", "missing_fields",
        "estimated_price_ratio", "verified_price_ratio", "freshness_score",
        "updated_within_7d_ratio", "stale_district_count", "last_success_at",
        "stale_threshold_days", "next_crawl_priority",
    }
    loop = q.closed_loop_metrics(db, NOW)
    assert set(loop) == {"generated_at", "scope", "scope_detail", "corrections", "data",
                         "feedback_loop", "provenance", "definitions"}
    # S5：scope_detail 是新增的逐字段口径表（只加键、不删键）；corrections
    # 无 city 列故恒为全库，data_versions 有 city 列故不传 city 时为全库。
    assert set(loop["scope_detail"]) == {"corrections", "data_versions",
                                         "community_price", "feedback_loop"}
    assert "全库" in loop["scope_detail"]["corrections"]
    assert loop["scope_detail"]["data_versions"].startswith("全库")
    assert set(loop["corrections"]) == {
        "total", "pending", "approved", "rejected", "review_acceptance_rate",
        "adoption_rate", "avg_review_minutes", "median_review_minutes", "timed_count",
    }
    assert set(loop["feedback_loop"]) == {
        "query_log_count", "hot_district_count", "scheduled_district_crawl_count",
        "scheduled_by_district", "last_scheduled_district", "last_scheduled_at",
    }


@pytest.mark.parametrize("city", [None, "深圳", "深圳市", "广州"])
def test_price_distribution_never_raises_for_any_city(city):
    """城市名各种写法都要走通 SQL 分桶（空结果仍是 5 个桶）。"""
    db = _db()
    db.add(_community("C1", price=50000))
    db.commit()
    got = poi_service.price_distribution(db, city)
    assert len(got) == 5
