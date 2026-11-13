"""决赛批次 1：数据质量 / 新鲜度 / 闭环量化服务回归测试。

全部用内存 SQLite 真实建表，不 mock 掉 ORM，确保指标计算在
PostgreSQL 与 SQLite 两种方言下口径一致（生产用前者，CI/本地用后者）。
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services import quality_service as q  # noqa: E402

NOW = datetime(2026, 11, 13, 10, 0, 0)


def _db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.core.database import Base
    import app.models.poi  # noqa: F401  注册模型

    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)()


def _bank(name, district, *, phone="0755-111", source="amap", updated=None):
    from app.models.poi import Bank
    return Bank(poi_id=name, name=name, city="深圳市", district=district,
                lng=114.0, lat=22.5, source=source, is_active=True,
                address="地址", bank_type="招商银行", business_hours="9-17", phone=phone,
                created_at=NOW - timedelta(days=30), updated_at=updated or NOW - timedelta(days=30))


def _community(name, district, *, price=60000, source="amap", updated=None):
    from app.models.poi import Community
    return Community(poi_id=name, name=name, city="深圳市", district=district,
                     lng=114.0, lat=22.5, source=source, is_active=True,
                     address="地址", built_year=2008, avg_price=price, property_fee=2.5,
                     created_at=NOW - timedelta(days=30), updated_at=updated or NOW - timedelta(days=30))


def _task(district, *, days_ago=1, status="done", source="amap", trigger="manual", category="bank"):
    from app.models.poi import CrawlTask
    return CrawlTask(category=category, city="深圳市", district=district, status=status,
                     source=source, trigger_type=trigger,
                     created_at=NOW - timedelta(days=days_ago),
                     finished_at=NOW - timedelta(days=days_ago) if status == "done" else None)


def _version(source, *, days_ago=0, status="done", count=1, category="bank"):
    from app.models.poi import DataVersion
    return DataVersion(source=source, category=category, city="深圳市", status=status,
                       record_count=count, created_at=NOW - timedelta(days=days_ago))


def _correction(status, *, created_hours_ago=3, reviewed_hours_ago=2):
    from app.models.poi import Correction
    return Correction(target_type="bank", field="phone", status=status,
                      created_at=NOW - timedelta(hours=created_hours_ago),
                      reviewed_at=NOW - timedelta(hours=reviewed_hours_ago)
                      if status in ("approved", "rejected") else None)


def _query(district, days_ago=2):
    from app.models.poi import QueryLog
    return QueryLog(district=district, city="深圳市", query_type="list",
                    created_at=NOW - timedelta(days=days_ago))


@pytest.fixture
def rich_db():
    """南山区新鲜 + 热门，福田区过期 + 少量查询，另有一批空白区县。"""
    db = _db()
    db.add_all([
        _bank("B1", "南山区", updated=NOW - timedelta(days=1)),
        _bank("B2", "福田区", phone="", updated=NOW - timedelta(days=30)),
        _community("C1", "南山区", updated=NOW - timedelta(days=1)),
        _community("C2", "南山区", price=70000, source="user_verified",
                   updated=NOW - timedelta(days=2)),
        _community("C3", "福田区", updated=NOW - timedelta(days=30)),
        _task("南山区", days_ago=1, trigger="scheduled"),
        _task("福田区", days_ago=12),
        _version("amap", days_ago=1, count=3),
        _version("user_correction", days_ago=0, count=1, category="bank"),
        _correction("approved"),
        _correction("approved", created_hours_ago=5, reviewed_hours_ago=4),
        _correction("rejected", created_hours_ago=1, reviewed_hours_ago=0),
        _correction("pending"),
    ])
    db.add_all([_query("南山区") for _ in range(5)])
    db.add_all([_query("福田区", 3) for _ in range(2)])
    db.commit()
    return db


# ============ 空库 / 口径边界 ============
def test_empty_db_returns_zero_metrics_not_nan():
    f = q.freshness_snapshot(_db(), "深圳", NOW)
    s = f["summary"]
    assert s["record_count"] == 0
    assert s["freshness_score"] == 0.0
    assert s["completeness"] == 0.0
    assert s["estimated_price_ratio"] == 0.0
    assert s["coverage_ratio"] == 0.0
    assert len(f["trend"]) == q.TREND_DAYS
    assert all(t["success_crawls"] == 0 for t in f["trend"])
    c = q.closed_loop_metrics(_db(), NOW)
    assert c["corrections"]["review_acceptance_rate"] == 0.0
    assert c["corrections"]["avg_review_minutes"] is None


def test_four_dimension_metrics_match_hand_calculation(rich_db):
    s = q.freshness_snapshot(rich_db, "深圳", NOW)["summary"]
    # 5 行 POI × 4 关键字段 = 20 格，仅 B2 的 phone 缺失 → 19/20
    assert s["completeness"] == 0.95
    assert s["missing_fields"]["banks.phone"] == 1
    # 3 个有均价的小区中 1 个 user_verified
    assert s["estimated_price_ratio"] == 0.6667
    assert s["verified_price_ratio"] == 0.3333
    # 9 个期望区县里只有 2 个有 POI
    assert s["coverage_ratio"] == pytest.approx(2 / 9, abs=1e-4)
    assert s["record_count"] == 5


def test_seed_rows_and_seed_crawl_never_count_as_real(rich_db, monkeypatch):
    from app.models.poi import Community, CrawlTask
    from app.core.config import settings
    monkeypatch.setattr(settings, "SEED_CRAWL_MODE", False)
    rich_db.add(_bank("BSEED", "南山区", source="seed"))
    rich_db.add(_community("CSEED", "南山区", source="seed"))
    rich_db.add(_task("", days_ago=0, source="seed", category="community"))
    rich_db.commit()

    f = q.freshness_snapshot(rich_db, "深圳", NOW)
    assert f["summary"]["record_count"] == 5  # 两行种子不计
    # 一小时前的全城 seed 任务不得把「最后成功抓取」刷新掉
    assert f["summary"]["last_success_at"] is not None
    nanshan = next(d for d in f["districts"] if d["district"] == "南山区")
    assert nanshan["last_success_at"] == "2026-11-12T10:00:00Z"
    assert rich_db.query(CrawlTask).filter(CrawlTask.source == "seed").count() == 1
    assert rich_db.query(Community).filter(Community.source == "seed").count() == 1


# ============ 新鲜度与优先级 ============
def test_freshness_score_is_record_weighted_recent_crawl(rich_db):
    s = q.freshness_snapshot(rich_db, "深圳", NOW)["summary"]
    # 南山区 3 条记录 1 天前抓过；福田区 2 条 12 天前 → 3/5
    assert s["freshness_score"] == 0.6
    assert s["updated_within_7d_ratio"] == 0.6
    assert s["stale_district_count"] == 8  # 9 区里只有南山区不 stale


def test_stale_outweighs_hot_in_crawl_priority(rich_db):
    rows = q.crawl_priority_regions(rich_db, limit=3, city="深圳", now=NOW)
    top = [r["district"] for r in rows]
    # 福田 12 天未更新 + 2 次查询 > 南山 1 天前 + 5 次查询
    assert top[0] == "福田区"
    assert "南山区" in top
    futian = rows[0]
    assert futian["stale_days"] == 12.0
    assert "stale" in futian["reason"] and "hot" in futian["reason"]


def test_blank_districts_do_not_crowd_out_real_regions(rich_db):
    rows = q.crawl_priority_regions(rich_db, limit=3, city="深圳", now=NOW)
    # 7 个完全空白的区县降权，前两名必须是有真实数据的区
    assert [r["district"] for r in rows[:2]] == ["福田区", "南山区"]
    blank = [r for r in q.freshness_snapshot(rich_db, "深圳", NOW)["districts"]
             if r["district"] == "光明区"][0]
    assert blank["priority"] < rows[0]["priority"]
    assert "尚未覆盖" in blank["reason"]


def test_citywide_success_covers_every_district(rich_db):
    rich_db.add(_task("", days_ago=0, category="community", trigger="scheduled"))
    rich_db.commit()
    f = q.freshness_snapshot(rich_db, "深圳", NOW)
    assert f["summary"]["stale_district_count"] == 0
    assert f["summary"]["freshness_score"] == 1.0
    # 全部新鲜且没有查询热度的空区不再消耗配额，调度器回退全城增量
    # （本例南山 / 福田有查询记录，仍会进入定向列表）
    assert all(d["stale"] is False for d in f["districts"])


# ============ 趋势与闭环 ============
def test_trend_buckets_only_real_events(rich_db):
    trend = q.freshness_snapshot(rich_db, "深圳", NOW)["trend"]
    assert len(trend) == 14
    assert trend[-2]["success_crawls"] == 1
    assert trend[-2]["new_records"] == 3
    assert trend[-1]["approved_corrections"] == 1
    assert trend[-1]["success_crawls"] == 0
    assert sum(t["new_records"] for t in trend) == 3  # 不插值、不重复计数


def test_failed_versions_do_not_count_as_success(rich_db):
    rich_db.add(_version("amap", days_ago=0, status="failed", count=0))
    rich_db.commit()
    trend = q.freshness_snapshot(rich_db, "深圳", NOW)["trend"]
    assert trend[-1]["success_crawls"] == 0


def test_closed_loop_rates_and_review_minutes(rich_db):
    c = q.closed_loop_metrics(rich_db, NOW)["corrections"]
    assert c["total"] == 4 and c["pending"] == 1
    assert c["approved"] == 2 and c["rejected"] == 1
    assert c["review_acceptance_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert c["adoption_rate"] == 0.5
    assert c["avg_review_minutes"] == 60.0
    assert c["timed_count"] == 3


def test_scheduled_district_crawl_is_counted_as_loop_evidence(rich_db):
    loop = q.closed_loop_metrics(rich_db, NOW)["feedback_loop"]
    assert loop["scheduled_district_crawl_count"] == 1
    assert loop["scheduled_by_district"] == [{"district": "南山区", "count": 1}]
    assert loop["last_scheduled_district"] == "南山区"
    assert loop["query_log_count"] == 7
    assert loop["hot_district_count"] == 2
    assert q.closed_loop_metrics(rich_db, NOW)["provenance"]["data_version_count"] == 2


def test_query_logs_without_city_still_count_as_hot(rich_db):
    """地图 / 框选查询写入时 city 为空，不能因此把主要流量算成 0。"""
    from app.models.poi import QueryLog
    rich_db.add(QueryLog(district="南山区", city="", query_type="map",
                         created_at=NOW - timedelta(days=1)))
    rich_db.commit()
    rows = q.freshness_snapshot(rich_db, "深圳", NOW)["districts"]
    nanshan = next(d for d in rows if d["district"] == "南山区")
    assert nanshan["query_count_7d"] == 6


# ============ 接口与调度器接线（静态契约） ============
def test_new_stats_routes_registered():
    from app.api.poi_routes import router
    paths = {r.path for r in router.routes}
    assert "/poi/stats/freshness" in paths
    assert "/poi/stats/closed-loop" in paths


def test_scheduler_uses_stale_first_priority():
    root = os.path.join(os.path.dirname(__file__), "..")
    with open(os.path.join(root, "app", "main.py"), encoding="utf-8") as f:
        src = f.read()
    assert "crawl_priority_regions" in src
    assert "hot_query_regions" in src  # 降级路径仍在
    assert "stale 区县优先" in src
