"""四套 POI 序列化函数（列表详情 / 地图轻量）的字段契约回归。

这四个函数原来分别是手写的 dict 字面量，字段清单靠人眼同步；现在改成
「声明式字段表 + 转换表 + 统一投影」。风险在于「改结构时悄悄少一个字段」——
前端已经按现契约渲染，少一个字段就是空白行 / 地图弹窗缺块。

因此这里做两件事：
1. 把字段集合写成**字面量常量**逐项断言（包括键顺序，顺序会体现在 JSON 文本里）；
2. 把旧的手写实现原样抄进测试当参考实现，与新实现**逐字段比对 key 与 value**，
   确保这次重构在数据上完全等价，而不只是「键没少」。
"""
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services import poi_service  # noqa: E402

DT_CREATED = datetime(2026, 1, 2, 3, 4, 5)
DT_UPDATED = datetime(2026, 1, 3, 6, 7, 8)

# ============ 契约字面量（顺序即 JSON 序列化顺序） ============
EXPECTED_BANK_KEYS = (
    "id", "poi_id", "name", "address", "province", "city",
    "district", "lng", "lat", "bank_type", "service_type",
    "business_hours", "phone", "tags", "source", "version_id", "is_active",
    "revision", "created_at", "updated_at",
)
EXPECTED_COMMUNITY_KEYS = (
    "id", "poi_id", "name", "address", "province", "city",
    "district", "lng", "lat", "built_year", "avg_price",
    "price_low", "price_high", "confidence",
    "property_fee", "facilities", "source",
    "price_origin", "price_as_of", "price_ref_url", "price_sample_count",
    "version_id", "is_active", "revision", "created_at", "updated_at",
)
EXPECTED_MAP_BANK_KEYS = (
    "id", "name", "lng", "lat",
    "bank_type", "address", "district", "phone",
    "service_type", "business_hours",
)
EXPECTED_MAP_COMMUNITY_KEYS = (
    "id", "name", "lng", "lat",
    "avg_price", "built_year",
    "price_low", "price_high", "confidence",
    "property_fee", "facility_types", "district", "address", "source",
    "price_origin", "price_as_of", "price_ref_url", "price_sample_count",
)


# ============ 参考实现（重构前的手写版本，逐字保留） ============
def _ref_iso(dt):
    if not dt:
        return None
    if dt.tzinfo is None:
        return dt.isoformat() + "Z"
    return dt.astimezone(timezone.utc).isoformat()


def _ref_bank_to_dict(b):
    return {
        "id": b.id, "poi_id": b.poi_id, "name": b.name,
        "address": b.address, "province": b.province, "city": b.city,
        "district": b.district, "lng": b.lng, "lat": b.lat,
        "bank_type": b.bank_type, "service_type": b.service_type,
        "business_hours": b.business_hours, "phone": b.phone,
        "tags": b.tags or [], "source": b.source,
        "version_id": b.version_id, "is_active": b.is_active,
        "revision": getattr(b, "revision", 1) or 1,
        "created_at": _ref_iso(b.created_at),
        "updated_at": _ref_iso(b.updated_at),
    }


def _ref_community_to_dict(c):
    return {
        "id": c.id, "poi_id": c.poi_id, "name": c.name,
        "address": c.address, "province": c.province, "city": c.city,
        "district": c.district, "lng": c.lng, "lat": c.lat,
        "built_year": c.built_year, "avg_price": c.avg_price,
        "price_low": c.price_low, "price_high": c.price_high,
        "confidence": c.confidence,
        "property_fee": c.property_fee, "facilities": c.facilities or [],
        "source": c.source,
        "price_origin": getattr(c, "price_origin", "") or "",
        "price_as_of": getattr(c, "price_as_of", "") or "",
        "price_ref_url": getattr(c, "price_ref_url", "") or "",
        "price_sample_count": getattr(c, "price_sample_count", 0) or 0,
        "version_id": c.version_id,
        "is_active": c.is_active,
        "revision": getattr(c, "revision", 1) or 1,
        "created_at": _ref_iso(c.created_at),
        "updated_at": _ref_iso(c.updated_at),
    }


def _ref_map_bank(b):
    return {
        "id": b.id, "name": b.name, "lng": b.lng, "lat": b.lat,
        "bank_type": b.bank_type, "address": b.address,
        "district": b.district, "phone": b.phone,
        "service_type": b.service_type, "business_hours": b.business_hours,
    }


def _ref_facility_types(c):
    types = set()
    for f in c.facilities or []:
        if isinstance(f, dict):
            t = f.get("type") or f.get("category")
            if t:
                types.add(str(t))
    return sorted(types)


def _ref_map_community(c):
    return {
        "id": c.id, "name": c.name, "lng": c.lng, "lat": c.lat,
        "avg_price": c.avg_price, "built_year": c.built_year,
        "price_low": c.price_low, "price_high": c.price_high,
        "confidence": c.confidence,
        "property_fee": c.property_fee, "facility_types": _ref_facility_types(c),
        "district": c.district, "address": c.address, "source": c.source,
        "price_origin": getattr(c, "price_origin", "") or "",
        "price_as_of": getattr(c, "price_as_of", "") or "",
        "price_ref_url": getattr(c, "price_ref_url", "") or "",
        "price_sample_count": getattr(c, "price_sample_count", 0) or 0,
    }


# ============ 构造用例 ============
def _bank(**over):
    from app.models.poi import Bank
    base = dict(
        id=1, poi_id="B0001", name="招商银行深圳分行", address="深南大道 1 号",
        province="广东省", city="深圳市", district="南山区",
        lng=113.93, lat=22.53, bank_type="招商银行", service_type="营业厅",
        business_hours="9:00-17:00", phone="0755-1234", tags=["银行", "ATM"],
        source="amap", version_id=7, is_active=True, revision=3,
        created_at=DT_CREATED, updated_at=DT_UPDATED,
    )
    base.update(over)
    return Bank(**base)


def _community(**over):
    from app.models.poi import Community
    base = dict(
        id=2, poi_id="C0001", name="阳光花园", address="南山大道 2 号",
        province="广东省", city="深圳市", district="南山区",
        lng=113.94, lat=22.52, built_year=2005, avg_price=65000.0,
        price_low=61000.0, price_high=69000.0, confidence=0.72,
        property_fee=3.5,
        facilities=[{"type": "地铁", "name": "后海站", "distance": 320},
                    {"category": "商场", "name": "海岸城"}],
        source="crawled", price_origin="crawled", price_as_of="2026-10",
        price_ref_url="https://example.com/quote", price_sample_count=37,
        version_id=7, is_active=True, revision=2,
        created_at=DT_CREATED, updated_at=DT_UPDATED,
    )
    base.update(over)
    return Community(**base)


# ============ 字段集合与顺序 ============
@pytest.mark.parametrize("func,expected", [
    (poi_service._bank_to_dict, EXPECTED_BANK_KEYS),
    (poi_service._community_to_dict, EXPECTED_COMMUNITY_KEYS),
    (poi_service._map_bank, EXPECTED_MAP_BANK_KEYS),
    (poi_service._map_community, EXPECTED_MAP_COMMUNITY_KEYS),
])
def test_key_sets_and_order_are_frozen(func, expected):
    obj = _bank() if "bank" in func.__name__ else _community()
    assert tuple(func(obj).keys()) == expected


def test_field_tables_match_contract_constants():
    """声明式字段表本身就是契约：改它等于改接口，必须同步这份清单。"""
    assert poi_service.BANK_FIELDS == EXPECTED_BANK_KEYS
    assert poi_service.COMMUNITY_FIELDS == EXPECTED_COMMUNITY_KEYS
    assert poi_service.MAP_BANK_FIELDS == EXPECTED_MAP_BANK_KEYS
    assert poi_service.MAP_COMMUNITY_FIELDS == EXPECTED_MAP_COMMUNITY_KEYS


# ============ 逐字段等价（新实现 == 旧手写实现） ============
@pytest.mark.parametrize("obj,new,ref", [
    (_bank(), poi_service._bank_to_dict, _ref_bank_to_dict),
    (_bank(tags=None, revision=None, source=None), poi_service._bank_to_dict,
     _ref_bank_to_dict),
    (_community(), poi_service._community_to_dict, _ref_community_to_dict),
    (_community(facilities=None, price_origin=None, price_as_of=None,
                price_ref_url=None, price_sample_count=None, revision=None),
     poi_service._community_to_dict, _ref_community_to_dict),
    (_bank(), poi_service._map_bank, _ref_map_bank),
    (_community(), poi_service._map_community, _ref_map_community),
    (_community(facilities=[], price_origin=None, price_sample_count=None),
     poi_service._map_community, _ref_map_community),
])
def test_serializer_matches_legacy_implementation(obj, new, ref):
    got, expected = new(obj), ref(obj)
    assert list(got.keys()) == list(expected.keys())
    for key in expected:
        assert got[key] == expected[key], f"{key} 与旧实现不一致"
        assert type(got[key]) is type(expected[key]), f"{key} 的类型变了"


# ============ 值类型与可空字段 ============
def test_bank_value_types():
    d = poi_service._bank_to_dict(_bank())
    assert isinstance(d["id"], int) and isinstance(d["name"], str)
    assert isinstance(d["lng"], float) and isinstance(d["lat"], float)
    assert isinstance(d["tags"], list) and d["tags"] == ["银行", "ATM"]
    assert d["is_active"] is True
    # 时间统一带 Z 后缀的 ISO 字符串（浏览器按 UTC 解析，不会早 8 小时）
    assert isinstance(d["created_at"], str) and d["created_at"].endswith("Z")
    assert d["created_at"] == "2026-01-02T03:04:05Z"
    assert isinstance(d["revision"], int)


def test_community_nullable_fields_keep_type():
    """估价区间 / 可信度 / 物业费是可空的：有值时是 float，缺失时是 None。"""
    filled = poi_service._community_to_dict(_community())
    assert isinstance(filled["avg_price"], float)
    assert isinstance(filled["price_low"], float)
    assert isinstance(filled["price_high"], float)
    assert isinstance(filled["confidence"], float)
    assert isinstance(filled["facilities"], list)
    assert isinstance(filled["price_sample_count"], int)

    empty = poi_service._community_to_dict(_community(
        avg_price=None, price_low=None, price_high=None, confidence=None,
        property_fee=None, facilities=None, built_year=None))
    for key in ("avg_price", "price_low", "price_high", "confidence",
                "property_fee", "built_year"):
        assert empty[key] is None, f"{key} 缺失时必须是 None，不能变成 0 或空串"
    assert empty["facilities"] == []


def test_map_community_facility_types_is_sorted_unique_list():
    d = poi_service._map_community(_community())
    assert d["facility_types"] == ["商场", "地铁"]  # sorted() 按 Unicode 码位排序
    assert isinstance(d["facility_types"], list)


def test_missing_attributes_fall_back_to_legacy_defaults():
    """旧库补列前的对象 / 单测轻量桩对象：缺列时仍要输出完整的键。"""
    stub = SimpleNamespace(name="招商银行", lng=113.9, lat=22.5)
    bank = poi_service._bank_to_dict(stub)
    assert set(bank) == set(EXPECTED_BANK_KEYS)
    assert bank["tags"] == [] and bank["revision"] == 1
    assert bank["created_at"] is None and bank["updated_at"] is None

    com = poi_service._community_to_dict(
        SimpleNamespace(name="阳光花园", lng=113.9, lat=22.5, facilities=None))
    assert set(com) == set(EXPECTED_COMMUNITY_KEYS)
    assert com["facilities"] == [] and com["revision"] == 1
    assert com["price_origin"] == "" and com["price_sample_count"] == 0
    assert com["price_as_of"] == "" and com["price_ref_url"] == ""


def test_serializers_do_not_leak_sqlalchemy_state():
    for d in (poi_service._bank_to_dict(_bank()),
              poi_service._community_to_dict(_community())):
        assert not any(k.startswith("_sa_") for k in d)
