"""全国多城市元信息注册表（地图中心、行政区清单、Overpass 包围盒、省份）。

所有「按城市动态适配」的地方（前端城市切换器、区县下拉、质量覆盖率、
OSM Overpass 零额度采集、人工录入默认省份）统一从本模块读取，消除硬编码「深圳」。
新增城市只需在 ``CITIES`` 中追加一条配置，无需改动数据库表结构。
"""
from __future__ import annotations

from typing import Any

# bbox 为 WGS-84 的 [south, west, north, east]，供 OSM Overpass 空间查询使用
CITIES: dict[str, dict[str, Any]] = {
    "深圳": {
        "name": "深圳",
        "aliases": ["深圳", "深圳市"],
        "province": "广东省",
        "center": [114.057868, 22.543099],
        "zoom": 12,
        "bbox": [22.44, 113.75, 22.86, 114.63],
        "districts": [
            "南山区", "福田区", "罗湖区", "宝安区", "龙岗区",
            "龙华区", "盐田区", "坪山区", "光明区",
        ],
    },
    "广州": {
        "name": "广州",
        "aliases": ["广州", "广州市"],
        "province": "广东省",
        "center": [113.264385, 23.129112],
        "zoom": 12,
        "bbox": [22.90, 113.10, 23.45, 113.65],
        "districts": [
            "天河区", "越秀区", "海珠区", "荔湾区", "白云区",
            "黄埔区", "番禺区", "花都区", "南沙区", "从化区", "增城区",
        ],
    },
    "北京": {
        "name": "北京",
        "aliases": ["北京", "北京市"],
        "province": "北京市",
        "center": [116.407396, 39.904200],
        "zoom": 11,
        "bbox": [39.72, 116.12, 40.15, 116.72],
        "districts": [
            "朝阳区", "海淀区", "东城区", "西城区", "丰台区",
            "石景山区", "通州区", "昌平区", "大兴区", "顺义区", "房山区",
        ],
    },
    "上海": {
        "name": "上海",
        "aliases": ["上海", "上海市"],
        "province": "上海市",
        "center": [121.473701, 31.230416],
        "zoom": 12,
        "bbox": [31.02, 121.22, 31.42, 121.75],
        "districts": [
            "浦东新区", "黄浦区", "静安区", "徐汇区", "长宁区",
            "普陀区", "虹口区", "杨浦区", "闵行区", "宝山区", "嘉定区", "松江区",
        ],
    },
    "杭州": {
        "name": "杭州",
        "aliases": ["杭州", "杭州市"],
        "province": "浙江省",
        "center": [120.155070, 30.274084],
        "zoom": 12,
        "bbox": [30.10, 119.95, 30.45, 120.42],
        "districts": [
            "西湖区", "上城区", "拱墅区", "滨江区", "萧山区",
            "余杭区", "临平区", "钱塘区", "富阳区", "临安区",
        ],
    },
    "成都": {
        "name": "成都",
        "aliases": ["成都", "成都市"],
        "province": "四川省",
        "center": [104.066541, 30.572269],
        "zoom": 12,
        "bbox": [30.42, 103.85, 30.82, 104.30],
        "districts": [
            "锦江区", "青羊区", "金牛区", "武侯区", "成华区",
            "高新区", "天府新区", "双流区", "龙泉驿区", "温江区", "郫都区", "新都区",
        ],
    },
    "武汉": {
        "name": "武汉",
        "aliases": ["武汉", "武汉市"],
        "province": "湖北省",
        "center": [114.305393, 30.593099],
        "zoom": 12,
        "bbox": [30.40, 114.08, 30.78, 114.55],
        "districts": [
            "武昌区", "洪山区", "江岸区", "江汉区", "硚口区",
            "汉阳区", "青山区", "东西湖区", "江夏区", "蔡甸区",
        ],
    },
    "南京": {
        "name": "南京",
        "aliases": ["南京", "南京市"],
        "province": "江苏省",
        "center": [118.796877, 32.060255],
        "zoom": 12,
        "bbox": [31.88, 118.60, 32.22, 119.05],
        "districts": [
            "玄武区", "秦淮区", "建邺区", "鼓楼区", "栖霞区",
            "雨花台区", "江宁区", "浦口区", "六合区",
        ],
    },
    "苏州": {
        "name": "苏州",
        "aliases": ["苏州", "苏州市"],
        "province": "江苏省",
        "center": [120.585315, 31.298974],
        "zoom": 12,
        "bbox": [31.14, 120.40, 31.48, 120.85],
        "districts": [
            "姑苏区", "工业园区", "高新区", "吴中区", "相城区", "吴江区", "昆山市",
        ],
    },
    "重庆": {
        "name": "重庆",
        "aliases": ["重庆", "重庆市"],
        "province": "重庆市",
        "center": [106.551556, 29.563009],
        "zoom": 12,
        "bbox": [29.38, 106.32, 29.78, 106.78],
        "districts": [
            "渝中区", "江北区", "南岸区", "九龙坡区", "沙坪坝区",
            "渝北区", "巴南区", "大渡口区", "北碚区",
        ],
    },
}

DEFAULT_CITY = "深圳"


def normalize_city_name(city: str | None) -> str:
    """规范化城市名（如「深圳市」→「深圳」）；未登记城市保留去「市」后的原名。"""
    raw = (city or "").strip()
    if not raw:
        return DEFAULT_CITY
    base = raw[:-1] if raw.endswith("市") and len(raw) > 1 else raw
    if base in CITIES:
        return base
    for key, meta in CITIES.items():
        if raw in meta["aliases"]:
            return key
    return base


def get_city(city: str | None) -> dict[str, Any] | None:
    """按城市名或别名查询注册信息，未登记返回 None。"""
    key = normalize_city_name(city)
    meta = CITIES.get(key)
    return dict(meta) if meta else None


def list_cities() -> list[dict[str, Any]]:
    """返回全部已登记城市的浅拷贝列表（深圳固定首位）。"""
    return [dict(meta) for meta in CITIES.values()]


def city_districts(city: str | None) -> tuple[str, ...]:
    """返回指定城市的期望区县清单；未登记城市返回空元组。"""
    meta = get_city(city)
    return tuple(meta["districts"]) if meta else ()


def city_province(city: str | None) -> str:
    """返回指定城市所属省份；未登记城市返回空串。"""
    meta = get_city(city)
    return str(meta["province"]) if meta else ""


def all_known_districts() -> tuple[str, ...]:
    """汇总全部已登记城市的区县名，供自然语言解析等跨城场景使用。"""
    seen: list[str] = []
    for meta in CITIES.values():
        for d in meta["districts"]:
            if d not in seen:
                seen.append(d)
    return tuple(seen)
