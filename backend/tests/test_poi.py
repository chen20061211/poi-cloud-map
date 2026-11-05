"""POI 系统单元测试：覆盖数据清洗、归一化、距离计算、价格分布等核心逻辑。

运行方式（需先安装后端依赖，见 requirements.txt）：
    cd backend
    python -m pytest tests/ -v
"""
import os
import sys

# 确保能导入 app 模块
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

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
