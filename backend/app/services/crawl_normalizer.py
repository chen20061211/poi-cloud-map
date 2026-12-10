"""POI 原始数据清洗、坐标解析、字段归一化与安全脱敏工具。

纯函数集合，不依赖数据库或全局线程状态，便于单元测试与多源采集复用。
"""
import math

import httpx

from app.core.redaction import redact_text
from app.core.text import normalize_poi_name_loose

# 银行关键词（先按「银行」大类抓，再细分常见银行类型做补充）
BANK_KEYWORDS = [
    "银行", "ATM", "中国工商银行", "中国建设银行", "中国农业银行",
    "中国银行", "招商银行", "交通银行", "中信银行", "平安银行",
    "浦发银行", "民生银行", "兴业银行", "中国邮政储蓄银行",
]
COMMUNITY_KEYWORDS = ["小区", "住宅小区"]

# 深圳市各区县 adcode（不含大鹏新区，高德将大鹏 POI 归在龙岗区 440307）
SHENZHEN_ADCODE = {
    "罗湖区": "440303", "福田区": "440304", "南山区": "440305",
    "宝安区": "440306", "龙岗区": "440307", "盐田区": "440308",
    "龙华区": "440309", "坪山区": "440310", "光明区": "440311",
}
SHENZHEN_ALIASES = ("深圳", "深圳市", "440300")
DISTRICTS = list(SHENZHEN_ADCODE.keys())

# 高德 POI 分类编码：120302 = 住宅小区
COMMUNITY_POI_TYPE = "120302"


def _safe_error(exc: Exception) -> str:
    """把异常转成可持久化/可记录的安全文本，绝不泄露高德 URL 或 Key。"""
    if isinstance(exc, httpx.HTTPStatusError):
        try:
            status = exc.response.status_code
        except Exception:  # noqa: BLE001
            status = "unknown"
        return f"高德 HTTP {status}"
    detail = redact_text(str(exc))
    return (type(exc).__name__ + ": " + detail)[:300]


def _clean_text(value):
    """清洗文本：去空白、统一空值及高德返回的 [] / {} / None 为空串。"""
    if value is None or isinstance(value, (list, tuple, dict, set)):
        return ""
    text = str(value).strip()
    return "" if text in ("[]", "{}", "None") else text


def _to_float(value, default=None):
    """安全转 float，失败返回 default。"""
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def _parse_district(poi: dict) -> str:
    """提取区县：优先 adname，兼容 adcode_info.district。"""
    district = _clean_text(poi.get("adname", ""))
    if district:
        return district
    info = poi.get("adcode_info")
    return _clean_text(info.get("district", "")) if isinstance(info, dict) else ""


def _parse_business_hours(poi: dict) -> str:
    """从 biz_ext 提取营业时间（需 extensions=all 才会返回）。"""
    ext = poi.get("biz_ext")
    if not isinstance(ext, dict):
        return ""
    return _clean_text(ext.get("opentime2", "")) or _clean_text(ext.get("open_time", ""))


def _search_scope(city: str, district: str | None) -> tuple[str, bool]:
    """把（城市, 区县）解析为高德 city 参数，返回 (检索范围, 是否区县级)。

    只有深圳有区县 adcode 表：非深圳城市带 district 时**直接抛错**，绝不
    静默退化成全城检索（否则任务表写着“定向天河区”，实际烧的是整个广州
    的配额，且入库范围与任务记录不符；见 P1-1）。调用方（``_crawl_keyword``）
    在后台线程里收尾为 failed 任务，``POST /crawl`` 路由层则先行校验返回 400。
    深圳市内未知区县（如大鹏新区，高德并入龙岗区）仍回退城市级检索，
    保持既有口径。
    """
    if district and city not in SHENZHEN_ALIASES:
        raise ValueError(
            f"区县级检索仅支持深圳（有区县 adcode 表）：{city}{district} "
            "无法限定到区县，请去掉 district 做全城检索，或先在城市注册表登记该城市的 adcode"
        )
    if district and city in SHENZHEN_ALIASES and district in SHENZHEN_ADCODE:
        return SHENZHEN_ADCODE[district], True
    return city, False


def validate_search_scope(city: str, district: str | None) -> None:
    """供路由层先行校验：非深圳城市带区县时抛 ValueError（转 400）。"""
    _search_scope(city or "", district)


def _normalize_name(name) -> str:
    """名称归一化（宽松档）：委托 ``app.core.text.normalize_poi_name_loose``。"""
    return normalize_poi_name_loose(name)


def _distance_m(lng1, lat1, lng2, lat2) -> float:
    """两点球面距离（米），用于跨源同名去重的 100m 阈值。"""
    try:
        radius = 6371000.0
        p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
        dp = p2 - p1
        dl = math.radians(float(lng2) - float(lng1))
        h = (math.sin(dp / 2) ** 2
             + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
        return 2 * radius * math.asin(min(1.0, math.sqrt(h)))
    except (TypeError, ValueError):
        return float("inf")


def _clip(value, limit: int = 500) -> str:
    """所有写入 CrawlItem 的文本统一截断，防止撑库 / 泄露超长内容。"""
    text = "" if value is None else str(value)
    return text[:limit]


def _raw_text(poi: dict) -> str:
    """原始值：页面上读到的关键字段拼成可读文本。"""
    parts = []
    for key in ("name", "address", "type", "tel", "adname", "price",
                "avg_price", "built_year", "property_fee"):
        value = poi.get(key)
        if value not in (None, "", [], {}):
            parts.append(f"{key}={value}")
    return _clip("; ".join(parts))


def _clean_value_text(item: dict) -> str:
    """清洗后实际入库 / 融合值：归一化后的字段拼成可读文本。"""
    parts = []
    for key in ("name", "address", "district", "province", "city", "phone",
                "bank_type", "service_type", "business_hours", "lng", "lat",
                "avg_price", "built_year", "property_fee"):
        value = item.get(key)
        if value not in (None, "", [], {}):
            parts.append(f"{key}={value}")
    return _clip("; ".join(parts))


def _pinyin_cols(name: str) -> tuple[str, str]:
    """生成拼音首字母与全拼索引列（截断到列宽上限，pypinyin 缺失时安全返回空串）。"""
    if not name:
        return "", ""
    try:
        from app.services.search_service import pinyin_forms
        initials, full = pinyin_forms(name)
        return initials[:128], full[:256]
    except Exception:  # noqa: BLE001
        return "", ""


#: 入库 ``source`` 允许的取值（与 sources/registry.SOURCE_KEYS 同步）。
#: 插件自带的 ``source``（baidu/osm/tianditu）优先于调用方传入的 ``source``
#: 参数：``run_crawl(source=baidu)`` 经 ``_current_source()`` 注入的已是正确
#: 值，但归一化层再认一次插件标记，可兜住“调用方传了 amap、插件实际是百度”
#: 这类口径漂移；未知标记则回退调用方的值，绝不把脏字符串写进主表。
KNOWN_SOURCES = ("amap", "web", "seed", "manual", "baidu", "osm", "tianditu")


def _resolve_source(poi: dict, source: str) -> str:
    """插件自带 source 优先（baidu/osm/tianditu），否则用调用方传入值。"""
    plugin_source = (poi.get("source") or "").strip() if isinstance(poi, dict) else ""
    if plugin_source in KNOWN_SOURCES:
        return plugin_source
    return source


def normalize_bank(poi: dict, source: str) -> dict:
    """清洗单个银行 POI 为入库结构。"""
    loc = _clean_text(poi.get("location", "")).split(",") if poi.get("location") else []
    type_text = _clean_text(poi.get("type", ""))
    tags = [t for t in type_text.split(";") if t]
    name = _clean_text(poi.get("name"))
    py_init, py_full = _pinyin_cols(name)
    return {
        "poi_id": _clean_text(poi.get("id")),
        "name": name,
        "address": _clean_text(poi.get("address")),
        "province": _clean_text(poi.get("pname")),
        "city": _clean_text(poi.get("cityname")),
        "district": _parse_district(poi),
        "lng": _to_float(loc[0], 0.0) if len(loc) >= 2 else 0.0,
        "lat": _to_float(loc[1], 0.0) if len(loc) >= 2 else 0.0,
        "bank_type": tags[-1] if tags else "",
        "service_type": type_text,
        "business_hours": _parse_business_hours(poi),
        "phone": _clean_text(poi.get("tel", "")),
        "tags": tags,
        "pinyin_initials": py_init,
        "pinyin_full": py_full,
        "source": _resolve_source(poi, source),
    }


def normalize_community(poi: dict, source: str) -> dict:
    """清洗单个小区 POI 为入库结构。"""
    loc = _clean_text(poi.get("location", "")).split(",") if poi.get("location") else []
    name = _clean_text(poi.get("name"))
    py_init, py_full = _pinyin_cols(name)
    return {
        "poi_id": _clean_text(poi.get("id")),
        "name": name,
        "address": _clean_text(poi.get("address")),
        "province": _clean_text(poi.get("pname")),
        "city": _clean_text(poi.get("cityname")),
        "district": _parse_district(poi),
        "lng": _to_float(loc[0], 0.0) if len(loc) >= 2 else 0.0,
        "lat": _to_float(loc[1], 0.0) if len(loc) >= 2 else 0.0,
        "built_year": None,
        "avg_price": None,
        "property_fee": None,
        "facilities": [],
        "pinyin_initials": py_init,
        "pinyin_full": py_full,
        "source": _resolve_source(poi, source),
    }
