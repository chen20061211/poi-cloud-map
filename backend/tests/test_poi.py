"""POI 系统单元测试：覆盖数据清洗、归一化、距离计算、价格分布等核心逻辑。

运行方式（需先安装后端依赖，见 requirements.txt）：
    cd backend
    python -m pytest tests/ -v
"""
import asyncio
import os
import sys
from unittest.mock import MagicMock

# 确保能导入 app 模块
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app.services.crawler as crawler_mod
from app.services.crawler import (
    _clean_text, _to_float, _normalize_bank, _normalize_community,
    _parse_district, _parse_business_hours,
)
from app.services.poi_service import _haversine


# ============ 数据清洗 ============
class TestDataClean:
    def test_clean_text_strips_whitespace(self):
        assert _clean_text("  中国银行  ") == "中国银行"
        assert _clean_text(None) == ""
        assert _clean_text("") == ""

    def test_to_float_normal(self):
        assert _to_float("123.45") == 123.45
        assert _to_float(100) == 100.0

    def test_to_float_invalid_returns_default(self):
        assert _to_float("abc", default=None) is None
        assert _to_float(None, default=0.0) == 0.0
        assert _to_float("", default=-1) == -1

    def test_clean_text_normalizes_amap_empty_list(self):
        """高德对缺失字段返回 []，清洗后应为空串而非字面量 '[]'。"""
        assert _clean_text([]) == ""
        assert _clean_text({}) == ""
        assert _clean_text("[]") == ""
        assert _clean_text("  招商银行  ") == "招商银行"


# ============ 归一化 ============
class TestNormalize:
    def test_normalize_bank(self):
        poi = {
            "id": "B0001",
            "name": "招商银行(科技园支行)",
            "address": "深圳市南山区",
            "pname": "广东省",
            "cityname": "深圳市",
            "adname": "南山区",
            "location": "113.94,22.53",
            "type": "金融保险服务;银行;招商银行",
            "tel": "0755-12345678",
            "biz_ext": {"opentime2": "周一至周五 09:00-17:00", "open_time": "09:00-17:00"},
        }
        item = _normalize_bank(poi)
        assert item["poi_id"] == "B0001"
        assert item["lng"] == 113.94
        assert item["lat"] == 22.53
        # 银行类型取具体银行名，前端按「招商银行」筛选才能命中
        assert item["bank_type"] == "招商银行"
        assert item["district"] == "南山区"
        assert item["business_hours"] == "周一至周五 09:00-17:00"
        assert item["phone"] == "0755-12345678"
        assert "银行" in item["tags"]

    def test_parse_district_uses_adname(self):
        """place/text 不返回 adcode_info，区县应从 adname 取。"""
        assert _parse_district({"adname": "罗湖区"}) == "罗湖区"
        assert _parse_district({"adcode_info": {"district": "福田区"}}) == "福田区"
        assert _parse_district({}) == ""

    def test_parse_business_hours(self):
        """opentime2 优先于简版 open_time，缺失值返回空串。"""
        assert _parse_business_hours({"biz_ext": {"opentime2": "对私 09:00-17:00", "open_time": "09:00-17:00"}}) == "对私 09:00-17:00"
        assert _parse_business_hours({"biz_ext": {"open_time": "09:00-17:00"}}) == "09:00-17:00"
        assert _parse_business_hours({"biz_ext": []}) == ""
        assert _parse_business_hours({}) == ""

    def test_normalize_bank_missing_location(self):
        poi = {"id": "B2", "name": "某银行", "location": ""}
        item = _normalize_bank(poi)
        assert item["lng"] == 0.0
        assert item["lat"] == 0.0

    def test_normalize_community_estate_fields_none(self):
        """小区房产字段（均价/年代/物业费）高德不返回，应初始化为 None。"""
        poi = {"id": "C1", "name": "阳光花园", "location": "113.9,22.5"}
        item = _normalize_community(poi)
        assert item["built_year"] is None
        assert item["avg_price"] is None
        assert item["property_fee"] is None


# ============ 距离计算（Haversine） ============
class TestHaversine:
    def test_zero_distance(self):
        assert _haversine(113.94, 22.53, 113.94, 22.53) == 0.0

    def test_known_distance(self):
        """经度差 0.01 度在赤道附近约 1.1km，深圳纬度下约 1km。"""
        d = _haversine(114.057868, 22.543099, 114.067868, 22.543099)
        assert 900 < d < 1200

    def test_distance_symmetry(self):
        """距离应对称：A->B == B->A。"""
        d1 = _haversine(113.94, 22.53, 114.05, 22.55)
        d2 = _haversine(114.05, 22.55, 113.94, 22.53)
        assert abs(d1 - d2) < 1e-6
        assert d1 > 0


# ============ 抓取去重（回归：分页重复 POI 撞唯一约束） ============
def test_crawl_keyword_dedupes_repeated_poi(monkeypatch):
    """高德分页会返回重复 poi_id，同一批内必须去重，否则 commit 时
    批量 INSERT 触发 UniqueViolation，任务还会卡在 running。"""
    poi = {
        "id": "B001", "name": "招商银行(科技园支行)", "location": "113.94,22.53",
        "type": "金融保险服务;银行;招商银行", "adname": "南山区", "tel": "0755-12345678",
    }
    pages = [
        {"status": "1", "pois": [poi, dict(poi), dict(poi), {**poi, "id": "B002"}]},
        {"status": "1", "pois": []},
    ]

    async def fake_search(client, keyword, city, page):
        return pages[page - 1] if page <= len(pages) else {"status": "1", "pois": []}

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(crawler_mod, "_search_poi", fake_search)
    monkeypatch.setattr(crawler_mod.asyncio, "sleep", no_sleep)

    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None

    total, new, err = asyncio.run(
        crawler_mod._crawl_keyword(db, "银行", "深圳", "bank")
    )
    assert total == 4          # 原始抓到 4 条（含 2 条重复）
    assert new == 2            # 只新增 2 个唯一 poi_id
    assert db.add.call_count == 2
    assert err == ""


# ============ 字段长度（回归：StringDataRightTruncation 导致抓取任务 failed） ============
def test_free_text_columns_are_unbounded():
    """高德 opentime2(营业时间)/type(服务类型)/address 长度不可控，
    早期 varchar(128) 会让整批 INSERT 报错、任务被判 failed。
    自由文本列必须用无长度上限的 Text。"""
    from sqlalchemy import Text
    from app.models.poi import Bank, Community, DataVersion, CrawlTask

    columns = (
        Bank.__table__.c.name, Bank.__table__.c.address,
        Bank.__table__.c.bank_type, Bank.__table__.c.service_type,
        Bank.__table__.c.business_hours, Bank.__table__.c.phone,
        Community.__table__.c.name, Community.__table__.c.address,
        DataVersion.__table__.c.keyword, CrawlTask.__table__.c.keyword,
    )
    for col in columns:
        assert isinstance(col.type, Text), f"{col.table.name}.{col.name} 应有无限长度"


# ============ 列表序列化（回归：commit 使 ORM 对象过期，接口返回 [{},{}]） ============
def test_poi_to_dict_returns_plain_fields():
    """显式序列化应输出完整字段，且不暴露 SQLAlchemy 内部状态。"""
    from app.models.poi import Bank, Community
    from app.services.poi_service import _bank_to_dict, _community_to_dict

    b = _bank_to_dict(Bank(id=1, poi_id="B1", name="招商银行", lng=113.9,
                           lat=22.5, phone="0755-123", tags=["银行"]))
    assert b["name"] == "招商银行" and b["phone"] == "0755-123"
    assert b["tags"] == ["银行"]
    assert not any(k.startswith("_sa_") for k in b)

    c = _community_to_dict(Community(id=2, poi_id="C1", name="阳光花园",
                                     lng=113.9, lat=22.5, avg_price=50000.0))
    assert c["name"] == "阳光花园" and c["avg_price"] == 50000.0


def test_list_banks_returns_dicts_not_expired_orm():
    """_log_query 会 commit 并使 ORM 实例过期；若 items 仍是对象，
    FastAPI 序列化后就是空 {}（前端列表页空白）。验证返回的是已序列化 dict。"""
    from app.services import poi_service
    from app.models.poi import Bank

    db = MagicMock()
    q = db.query.return_value
    q.filter.return_value = q
    q.count.return_value = 1
    q.order_by.return_value = q
    q.offset.return_value = q
    q.limit.return_value = q
    q.all.return_value = [Bank(id=1, poi_id="B1", name="招商银行",
                               lng=113.9, lat=22.5, tags=[])]

    result = poi_service.list_banks(db, page_size=2)
    assert result["total"] == 1
    assert isinstance(result["items"][0], dict)
    assert result["items"][0]["name"] == "招商银行"
    assert db.commit.called  # 确实走过了会 expire 的 commit 路径


def test_session_keeps_objects_after_commit():
    """底层防线：commit 后 ORM 实例不应过期（否则列表接口返回空 {}）。"""
    from app.core.database import SessionLocal
    assert SessionLocal.kw.get("expire_on_commit") is False
