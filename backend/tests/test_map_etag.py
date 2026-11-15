"""地图 ETag 指纹（版本 + 查询维度）的行为回归。

背景：``/poi/map`` 原来是「查库 → 序列化 1MB payload → sha256(json.dumps())
→ 比对 If-None-Match」，即使缓存命中也要把整棵 dict 再 dumps 一遍。改成
「数据版本 + 查询维度 + 硬限制」的指纹后，校验只剩一次 ``max(id)`` 标量查询，
全量命中缓存时连这次查询都能复用缓存键里的结果。

这里守两条底线：
1. **稳定**：同样的参数重复调用必须得到同一个指纹（否则每次都是 200 全量）；
2. **敏感**：数据版本变化、任一影响结果的查询参数变化都必须让指纹变化
   （否则会返回 304 让前端继续用旧点位，表现为「抓取完了地图不更新」）。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services import map_cache, poi_service  # noqa: E402


def _db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.core.database import Base
    import app.models.poi  # noqa: F401  注册模型

    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)()


def _seed(db):
    from app.models.poi import Bank, Community
    db.add_all([
        Bank(poi_id="B1", name="招商银行深圳分行", city="深圳市", district="南山区",
             lng=113.93, lat=22.53, address="深南大道", bank_type="招商银行",
             phone="0755-1", business_hours="9-17", is_active=True),
        Bank(poi_id="B2", name="工商银行科技园支行", city="深圳市", district="福田区",
             lng=114.05, lat=22.54, address="科技园", bank_type="工商银行",
             phone="0755-2", business_hours="9-17", is_active=True),
        Community(poi_id="C1", name="阳光花园", city="深圳市", district="南山区",
                  lng=113.94, lat=22.52, address="南山大道", avg_price=65000,
                  built_year=2005, is_active=True),
    ])
    db.commit()


@pytest.fixture(autouse=True)
def _clean_cache():
    map_cache.invalidate_map_cache()
    yield
    map_cache.invalidate_map_cache()


def test_fingerprint_is_stable_for_same_query():
    """同参数重复调用指纹必须一致，否则 ETag 永不命中、白白重传 1MB。"""
    db = _db()
    _seed(db)
    first = poi_service.map_points_fingerprint(db, "深圳市")
    second = poi_service.map_points_fingerprint(db, "深圳市")
    assert first == second
    # 32 位十六进制短串：足够短又足够难碰撞
    assert len(first) == 32 and all(c in "0123456789abcdef" for c in first)


def test_fingerprint_changes_when_new_data_version_arrives():
    """抓取 / 审核 / 预估都会写一条 data_versions，指纹必须随之变化。"""
    from app.models.poi import DataVersion

    db = _db()
    _seed(db)
    before = poi_service.map_points_fingerprint(db, "深圳市")

    db.add(DataVersion(source="amap", category="bank", city="深圳市",
                       status="done", record_count=1))
    db.commit()
    after = poi_service.map_points_fingerprint(db, "深圳市")
    assert after != before

    db.add(DataVersion(source="user_correction", category="community",
                       city="深圳市", status="done", record_count=1))
    db.commit()
    assert poi_service.map_points_fingerprint(db, "深圳市") not in (before, after)


def test_fingerprint_differs_by_query_dimension():
    """任一影响结果的维度变化都必须换指纹：城市 / 区县 / 图层 / 限制 / 视野。"""
    db = _db()
    _seed(db)
    base = poi_service.map_points_fingerprint(db, "深圳市")

    assert poi_service.map_points_fingerprint(db, "广州") != base
    assert poi_service.map_points_fingerprint(db, "深圳市", "南山区") != base
    assert poi_service.map_points_fingerprint(db, "深圳市", layers=["bank"]) != base
    assert poi_service.map_points_fingerprint(db, "深圳市", limit=10) != base
    assert poi_service.map_points_fingerprint(db, "深圳市", limit=10) != \
        poi_service.map_points_fingerprint(db, "深圳市", limit=20)
    assert poi_service.map_points_fingerprint(db, "深圳市", per_district=5) != base
    assert poi_service.map_points_fingerprint(
        db, "深圳市", min_lng=113.9, min_lat=22.4,
        max_lng=114.1, max_lat=22.6) != base
    # 图层的书写顺序不影响结果，指纹也不应受影响（内部按排序后拼接）
    assert poi_service.map_points_fingerprint(
        db, "深圳市", layers=["community", "bank"]) == \
        poi_service.map_points_fingerprint(db, "深圳市", layers=["bank", "community"])


def test_fingerprint_tracks_seed_mode_toggle(monkeypatch):
    """种子模式开关会改变可见点位集合，必须进指纹。"""
    from app.core.config import settings

    db = _db()
    _seed(db)
    monkeypatch.setattr(settings, "SEED_CRAWL_MODE", False)
    off = poi_service.map_points_fingerprint(db, "深圳市")
    monkeypatch.setattr(settings, "SEED_CRAWL_MODE", True)
    assert poi_service.map_points_fingerprint(db, "深圳市") != off


def test_map_points_with_fingerprint_returns_pair_and_keeps_contract():
    """新函数返回 (指纹, payload)，payload 与 map_points 的返回完全一致。"""
    db = _db()
    _seed(db)
    fingerprint, payload = poi_service.map_points_with_fingerprint(db, "深圳市")
    assert set(payload) == {"banks", "communities"}
    assert len(payload["banks"]) == 2 and len(payload["communities"]) == 1
    assert fingerprint == poi_service.map_points_fingerprint(db, "深圳市")
    # 旧签名 / 旧返回结构必须保持不变（api 层仍按原样调用）
    assert poi_service.map_points(db, "深圳市")["banks"] == payload["banks"]


def test_cache_entry_carries_fingerprint():
    """全量模式写入的缓存键末位就是载荷指纹：命中时无需再算摘要。"""
    from app.core.config import settings

    db = _db()
    _seed(db)
    fingerprint, payload = poi_service.map_points_with_fingerprint(
        db, "深圳市", layers=["bank"])

    version = poi_service.get_latest_version_id(db)
    key = (version, "深圳市", ("bank",), bool(settings.SEED_CRAWL_MODE), fingerprint)
    assert map_cache.get_map_cache(key) == payload


def test_cache_hit_still_returns_same_fingerprint():
    """第二次调用命中缓存，指纹不变（不能出现「第一次 200、第二次 304 失效」）。"""
    db = _db()
    _seed(db)
    fp1, payload1 = poi_service.map_points_with_fingerprint(db, "深圳市")
    fp2, payload2 = poi_service.map_points_with_fingerprint(db, "深圳市")
    assert fp1 == fp2
    assert payload2 == payload1


def test_fingerprint_does_not_depend_on_payload_shape(monkeypatch):
    """指纹是「版本 + 参数」的纯函数，不读 payload：同一输入结果稳定。"""
    one = poi_service.map_payload_fingerprint("深圳市", None, ["bank"], None, None, 7)
    two = poi_service.map_payload_fingerprint("深圳市", None, ["bank"], None, None, 7)
    assert one == two
    # 版本号本身参与指纹
    assert poi_service.map_payload_fingerprint(
        "深圳市", None, ["bank"], None, None, 8) != one
    # 硬限制常量也会改变结果集，必须参与指纹
    monkeypatch.setattr(poi_service, "MAP_HARD_LIMIT", poi_service.MAP_HARD_LIMIT + 1)
    assert poi_service.map_payload_fingerprint(
        "深圳市", None, ["bank"], None, None, 7) != one
