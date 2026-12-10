
"""性能 / 可靠性 / 文档轮回归（P-F1–P-F9 与 P2 性能·文档 8 项）。

本文件用独立的内存 SQLite fixture（与 test_backend_audit_fixes.py 同款，
不跨文件复用 pytest fixture——fixture 只在定义所在文件内可见）。
"""
import os
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.database import Base  # noqa: E402
from app.models.poi import Bank, Community  # noqa: E402

import app.models.poi  # noqa: E402,F401


def _factory():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)


@pytest.fixture()
def db_factory():
    return _factory()


# ==================== P-F2：拼音搜索列裁剪（两段式取行） ====================
def test_search_pinyin_two_phase_returns_full_rows(db_factory):
    """ASCII 搜索先只取打分 7 列、入选后按 id 批量补整行：返回仍是完整序列化字段。"""
    from app.services import search_service

    db = db_factory()
    try:
        db.add(Bank(poi_id="B-PF2-1", name="招商银行", address="科技园",
                    city="深圳市", district="南山区", lng=113.95, lat=22.54,
                    pinyin_initials="zsyh", pinyin_full="zhaoshangyinhang",
                    phone="0755-1", is_active=True))
        db.add(Bank(poi_id="B-PF2-2", name="中国银行", address="深南大道",
                    city="深圳市", district="福田区", lng=114.05, lat=22.54,
                    pinyin_initials="zgyh", pinyin_full="zhongguoyinhang",
                    phone="0755-2", is_active=True))
        db.commit()
        res = search_service.search_pois(db, "zs", log_query=False)
        assert res["total"] == 1
        item = res["items"][0]
        assert item["name"] == "招商银行"
        # 整行补取后，地址 / 电话等非打分字段必须在，不能只剩 id+name。
        assert item["address"] == "科技园"
        assert item["phone"] == "0755-1"
        assert item["score"] >= 0.8
    finally:
        db.close()


# ==================== P2：列表总数只在首屏/筛选变化时 COUNT(*) ====================
def test_list_with_total_false_skips_count(db_factory):
    """with_total=False 时 total=-1（调用方沿用上次总数），items 正常分页；默认仍给总数。"""
    from app.services import poi_service

    db = db_factory()
    try:
        for i in range(3):
            db.add(Bank(poi_id=f"B-PF2-{i}", name=f"测试银行{i}",
                        city="深圳市", district="南山区",
                        lng=113.9 + i * 0.01, lat=22.54, is_active=True))
        db.add(Community(poi_id="C-PF2-1", name="测试小区",
                         city="深圳市", district="南山区",
                         lng=113.95, lat=22.54, avg_price=60000.0, is_active=True))
        db.commit()
        page2 = poi_service.list_banks(
            db, city="深圳", page=2, page_size=2, log_query=False, with_total=False)
        assert page2["total"] == -1
        assert len(page2["items"]) == 1
        full = poi_service.list_banks(
            db, city="深圳", page=2, page_size=2, log_query=False)
        assert full["total"] == 3
        comms = poi_service.list_communities(
            db, city="深圳", page=1, page_size=20, log_query=False, with_total=False)
        assert comms["total"] == -1
        assert len(comms["items"]) == 1
    finally:
        db.close()


# ==================== P-F4：闭环纠错聚合下推 SQL ====================
def test_closed_loop_corrections_sql_aggregation(db_factory):
    """纠错计数与审核时长不再 .all() 全量取行：状态分组 + 两列时间戳，结果与旧口径一致。"""
    from datetime import datetime, timedelta

    from app.models.poi import Correction
    from app.services.quality_service import closed_loop_metrics

    db = db_factory()
    try:
        base = datetime(2026, 12, 1, 0, 0, 0)
        # approved 2 条（10 / 30 分钟）、rejected 1 条（20 分钟）、pending 1 条（无时长）
        for i, minutes in enumerate((10, 30)):
            db.add(Correction(
                target_type="bank", target_id=1, field="phone",
                old_value="1", new_value="2", status="approved",
                created_at=base + timedelta(days=i),
                reviewed_at=base + timedelta(days=i, minutes=minutes)))
        db.add(Correction(
            target_type="bank", target_id=1, field="phone",
            old_value="1", new_value="2", status="rejected",
            created_at=base + timedelta(days=2),
            reviewed_at=base + timedelta(days=2, minutes=20)))
        db.add(Correction(
            target_type="bank", target_id=1, field="phone",
            old_value="1", new_value="2", status="pending",
            created_at=base + timedelta(days=3), reviewed_at=None))
        db.commit()
        m = closed_loop_metrics(db)
        c = m["corrections"]
        assert c["total"] == 4
        assert c["approved"] == 2 and c["rejected"] == 1 and c["pending"] == 1
        assert c["avg_review_minutes"] == 20.0
        assert c["median_review_minutes"] == 20.0
        assert c["timed_count"] == 3
    finally:
        db.close()


# ==================== P-F4：估算/空白微片区列裁剪 ====================
def test_run_estimation_column_pruned_targets(db_factory, monkeypatch):
    """with_entities 列裁剪后，估算仍能补齐缺价小区（KeyedTuple 属性访问与 ORM 行等价）。"""
    from app.services import estate_service, map_cache

    monkeypatch.setattr(map_cache, "invalidate_map_cache", lambda: None)
    db = db_factory()
    try:
        db.add(Community(poi_id="C-PF4-1", name="测试小区",
                         city="深圳", district="南山区",
                         lng=113.95, lat=22.54, avg_price=None, is_active=True))
        db.commit()
        report = estate_service.run_estimation(db)
        assert report["filled"] == 1
        row = db.query(Community).filter(Community.poi_id == "C-PF4-1").one()
        assert row.avg_price is not None and row.avg_price > 0
        assert row.price_origin == "estimated"
    finally:
        db.close()


def test_blank_micro_areas_column_pruned(db_factory):
    """列裁剪 + SQL 排除无坐标行后，空白微片区挖掘结果不变（至少能跑通并返回结构）。"""
    from app.services import poi_service

    db = db_factory()
    try:
        for i in range(3):
            db.add(Community(poi_id=f"C-PF4-{i}", name=f"小区{i}",
                             city="深圳市", district="南山区",
                             lng=113.94 + i * 0.002, lat=22.54,
                             avg_price=60000.0, is_active=True))
        db.add(Bank(poi_id="B-PF4-1", name="测试银行",
                    city="深圳市", district="南山区",
                    lng=113.95, lat=22.54, is_active=True))
        db.commit()
        res = poi_service.blank_micro_areas(db, "深圳", top_n=5)
        assert res["city"] == "深圳"
        assert "items" in res and isinstance(res["items"], list)
    finally:
        db.close()


def test_map_limit_sql_path(db_factory):
    """P-F1 复核：limit 下推 SQL，map_points 每类不超过 limit 条（不再全表拉回再切）。"""
    from app.services import poi_service

    db = db_factory()
    try:
        for i in range(5):
            db.add(Bank(poi_id=f"B-PF1-{i}", name=f"银行{i}",
                        city="深圳市", district="南山区",
                        lng=113.9 + i * 0.01, lat=22.54, is_active=True))
            db.add(Community(poi_id=f"C-PF1-{i}", name=f"小区{i}",
                             city="深圳市", district="南山区",
                             lng=113.9 + i * 0.01, lat=22.54, is_active=True))
        db.commit()
        out = poi_service.map_points(db, city="深圳", limit=2)
        assert len(out["banks"]) == 2
        assert len(out["communities"]) == 2
    finally:
        db.close()


# ==================== P2：查询日志队列满丢弃可见 ====================
def test_log_queue_full_warns_and_counts(monkeypatch, caplog):
    """队列满时丢弃不再只记 debug：累计计数 + warning（第 1 条即告警）。"""
    import logging
    import queue
    from unittest.mock import MagicMock

    import app.services.poi_service as ps

    monkeypatch.setattr(ps, "_LOG_QUEUE", queue.Queue(maxsize=1))
    monkeypatch.setattr(ps, "_LOG_DROPPED_COUNT", 0)
    monkeypatch.setattr(ps, "_ensure_log_worker", lambda: None)
    ps._LOG_QUEUE.put_nowait({"query_type": "list"})
    db = MagicMock()
    db.get_bind.return_value.dialect.name = "postgresql"
    with caplog.at_level(logging.WARNING, logger="app.services.poi_service"):
        ps._log_query(db, "list", "", "深圳", "", {}, 1)
    assert ps._LOG_DROPPED_COUNT == 1
    assert "累计丢弃 1 条" in caplog.text


# ==================== P2：价格锚点新鲜度 ====================
def test_anchor_staleness_threshold():
    """锚点账龄从所在月月末起算：2026-10 锚点到 12-10 为 40 天（未过期），到 2027-01-01 为 62 天（过期）。"""
    from datetime import date

    from app.data import price_baseline as pb

    fresh = pb.anchor_staleness(date(2026, 12, 10))
    assert fresh["as_of"] == "2026-10"
    assert fresh["age_days"] == 40
    assert fresh["stale"] is False
    assert fresh["stale_after_days"] == 45
    assert fresh["next_refresh_due"] == "2026-12-15"
    assert fresh["warning"] == ""

    stale = pb.anchor_staleness(date(2027, 1, 1))
    assert stale["age_days"] == 62
    assert stale["stale"] is True
    assert "已过期 62 天" in stale["warning"]


def test_price_source_view_carries_staleness():
    """价格来源视图带 staleness 块（前端徽章据此出过期警告），字段可 JSON 序列化。"""
    import json

    from app.data import price_baseline as pb

    v = pb.price_source_view()
    st = v["staleness"]
    assert st["as_of"] == "2026-10"
    assert st["stale_after_days"] == 45
    assert st["refresh_schedule"]
    json.dumps(v)  # 视图必须可 JSON 序列化


# ==================== P-F9：默认口令不得指向非本机 ====================
def test_build_engine_rejects_default_password_on_remote_host():
    """DATABASE_URL 默认口令 postgres 只允许 localhost：指到远端主机直接抛错。"""
    import pytest as _pytest

    from app.core.database import build_engine

    with _pytest.raises(ValueError, match="默认口令只允许 localhost"):
        build_engine("postgresql://postgres:postgres@remotehost:5432/messagehub")
    # 本机占位与显式强口令不受影响（create_engine 本身不连库，只建对象）
    assert build_engine("postgresql://postgres:postgres@localhost:5432/messagehub") is not None
    assert build_engine("postgresql://postgres:s3cret-random@db:5432/messagehub") is not None
    assert build_engine("sqlite:///:memory:") is not None
