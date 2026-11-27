"""OpenStreetMap Overpass API 零额度开源地理数据源插件。

优势：
- **零高德配额、零 API Key**：基于 OpenStreetMap（ODbL 开源许可），免费覆盖全国所有城市；
- **坐标自动纠偏**：OSM 返回 WGS-84，入库前经 ``geo.wgs84_to_gcj02`` 转为高德底图使用的 GCJ-02，
  消除 300~500 米漂移；
- **复用统一入库链路**：产出与高德 ``place/text`` 同构的 POI 字典，自动走
  ``crawler.py`` 的清洗、跨源去重、版本留痕、任务进度与协作式取消。
"""
from __future__ import annotations

import logging
from typing import Any, Callable

import httpx

from app.core.config import settings
from app.core.geo import wgs84_to_gcj02
from app.data.cities import get_city, normalize_city_name
from app.services.sources.base import CrawlConfig, PageResult, ProgressCallback

logger = logging.getLogger(__name__)

# 多个公共 Overpass 镜像：主节点超时或 429 时自动回退备用节点。
# 注意：overpass-api.de 在国内网络常返回 406、kumi 常超时，实测 mail.ru 节点最稳定，
# 故把它排在首位；其后两个保留供 mail.ru 不可用时兜底。
OVERPASS_ENDPOINTS = (
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)

PAGE_SIZE = 50
# 单次 Overpass 查询每条语句的硬上限：全城 residential 可能有数万条，
# 无上限会拖垮公共镜像与后续清洗。预采集按城市 bbox 取前 N 条即可覆盖主城区。
QUERY_ELEMENT_LIMIT = 600


def build_overpass_query(category: str, city: str, *, timeout_sec: int = 25,
                         element_limit: int | None = None) -> str:
    """构造 Overpass QL 查询语句：已登记城市走 bbox（极速稳定），未知城市走行政区名。

    ``element_limit`` 给最终输出加 ``limit`` 截断，防止全城 residential 数万条打爆公共镜像；
    默认取 ``QUERY_ELEMENT_LIMIT``。
    """
    city_key = normalize_city_name(city)
    meta = get_city(city_key)

    if meta and meta.get("bbox"):
        s, w, n, e = meta["bbox"]
        area_prefix = ""
        region = f"({s},{w},{n},{e})"
    else:
        safe_city = city_key.replace('"', "").replace("\\", "")
        area_prefix = f'area["name"~"^{safe_city}市?$"]["boundary"="administrative"]->.searchArea;\n'
        region = "(area.searchArea)"

    if category == "bank":
        body = (
            f'  node["amenity"="bank"]{region};\n'
            f'  way["amenity"="bank"]{region};\n'
        )
    else:
        body = (
            f'  node["landuse"="residential"]["name"]{region};\n'
            f'  way["landuse"="residential"]["name"]{region};\n'
            f'  node["place"="neighbourhood"]["name"]{region};\n'
            f'  way["building"="residential"]["name"]{region};\n'
        )

    limit = max(1, int(element_limit or QUERY_ELEMENT_LIMIT))
    return (
        f"[out:json][timeout:{int(timeout_sec)}];\n{area_prefix}(\n{body});\n"
        f"out center tags {limit};"
    )


def _extract_coords(elem: dict[str, Any]) -> tuple[float, float] | None:
    """兼容 OSM node（lat/lon）与 way（center.lat/center.lon）。"""
    lat = elem.get("lat")
    lon = elem.get("lon")
    if lat is None or lon is None:
        center = elem.get("center") or {}
        lat = center.get("lat")
        lon = center.get("lon")
    try:
        lat_f = float(lat)
        lon_f = float(lon)
    except (TypeError, ValueError):
        return None
    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0):
        return None
    return lon_f, lat_f


def _format_address(tags: dict[str, Any]) -> str:
    parts = [
        tags.get("addr:full") or "",
        tags.get("addr:street") or "",
        tags.get("addr:housenumber") or "",
    ]
    addr = "".join(str(p).strip() for p in parts if p)
    return addr or str(tags.get("addr:subdistrict") or tags.get("addr:district") or "").strip()


def element_to_poi(elem: dict[str, Any], category: str, city: str) -> dict[str, Any] | None:
    """把单条 OSM element 转成与高德 place/text 同构的字典（含 WGS-84 → GCJ-02 纠偏）。"""
    tags = elem.get("tags") or {}
    name = (tags.get("name:zh") or tags.get("name") or tags.get("brand") or "").strip()
    if not name:
        return None

    coords = _extract_coords(elem)
    if coords is None:
        return None
    gcj_lng, gcj_lat = wgs84_to_gcj02(coords[0], coords[1])

    city_key = normalize_city_name(city)
    meta = get_city(city_key)
    district = (
        tags.get("addr:district")
        or tags.get("addr:county")
        or tags.get("addr:subdistrict")
        or ""
    )
    district = str(district).strip()
    # 尝试从地址文本中补提已登记区县名
    if not district and meta:
        addr_blob = f"{name} {_format_address(tags)}"
        for d in meta["districts"]:
            if d in addr_blob:
                district = d
                break

    elem_type = str(elem.get("type") or "node")
    elem_id = elem.get("id")
    poi_id = f"osm:{elem_type}:{elem_id}"
    brand = str(tags.get("brand") or tags.get("operator") or "").strip()
    tel = str(tags.get("phone") or tags.get("contact:phone") or "").strip()
    hours = str(tags.get("opening_hours") or "").strip()
    address = _format_address(tags)

    return {
        "id": poi_id,
        "name": name,
        "location": f"{gcj_lng:.6f},{gcj_lat:.6f}",
        "pname": meta["province"] if meta else "",
        "cityname": f"{city_key}市" if not city_key.endswith("市") else city_key,
        "adname": district,
        "address": address,
        "tel": tel,
        "type": f"金融保险服务;银行;{brand}" if category == "bank" and brand else (
            "金融保险服务;银行" if category == "bank" else "商务住宅;住宅区;住宅小区"
        ),
        "business_hours": hours,
        "source": "osm",
    }


def _fetch_overpass(query: str, timeout: float = 30.0) -> tuple[list[dict[str, Any]], str, str]:
    """向公共 Overpass 镜像发 POST 请求，失败自动切换备用镜像。

    返回 ``(elements, endpoint_url, error_msg)``。
    """
    ua = getattr(settings, "WEB_CRAWL_USER_AGENT", "POIYuntuCrawler/1.0 (+educational-project)")
    headers = {
        "User-Agent": ua,
        "Accept": "application/json",
    }
    last_err = ""
    # 每个镜像先试 GET（国内最常用、mail.ru 实测可用），失败再试 POST form。
    # 两个 method 都不行才切下一个镜像，最大化在受限网络下的成功率。
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        for url in OVERPASS_ENDPOINTS:
            for method in ("get", "post"):
                try:
                    if method == "get":
                        resp = client.get(url, params={"data": query}, headers=headers)
                    else:
                        resp = client.post(url, data={"data": query}, headers=headers)
                    if resp.status_code == 200:
                        payload = resp.json()
                        elements = payload.get("elements")
                        if isinstance(elements, list):
                            return elements, url, ""
                        last_err = f"{url} 返回格式异常（缺少 elements 列表）"
                    else:
                        last_err = f"{url} {method.upper()} 返回 HTTP {resp.status_code}"
                except Exception as e:  # noqa: BLE001
                    last_err = f"{url} {method.upper()} 请求失败：{e}"
                    logger.debug("OSM Overpass %s %s 失败: %s", url, method.upper(), e)
            logger.warning("OSM Overpass 节点 %s GET/POST 均失败，尝试备用节点: %s", url, last_err)
    return [], OVERPASS_ENDPOINTS[0], last_err or "OSM Overpass 全部镜像不可用"


async def crawl_osm_pages(
    cfg: CrawlConfig,
    on_page: Callable[[PageResult], None],
    progress: ProgressCallback | None = None,
) -> tuple[int, str]:
    """拉取指定城市的 OSM 银行/小区 POI，分页交由 ``on_page`` 走统一清洗入库。"""
    city = normalize_city_name(cfg.city or settings.AMAP_CITY)
    query = build_overpass_query(cfg.category, city)
    if progress:
        progress({
            "progress": 10,
            "step": f"正在从 OpenStreetMap（{city}）拉取开源 POI…",
            "log": f"OSM Overpass 零额度采集：city={city} category={cfg.category}（自动 WGS-84 → GCJ-02 纠偏）",
        })

    elements, endpoint, err = _fetch_overpass(query)
    if err:
        if progress:
            progress({"step": "OSM 请求失败", "log": err})
        return 0, err

    kw = (cfg.keyword or "").strip().lower()
    dist_filter = (cfg.district or "").strip()
    pois: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for elem in elements:
        poi = element_to_poi(elem, cfg.category, city)
        if not poi or poi["id"] in seen_ids:
            continue
        if dist_filter and dist_filter not in (poi.get("adname") or "") and dist_filter not in (poi.get("address") or ""):
            continue
        if kw and kw not in poi["name"].lower() and kw not in (poi.get("address") or "").lower():
            continue
        seen_ids.add(poi["id"])
        pois.append(poi)

    max_items = max(1, int(cfg.max_pages or 20)) * PAGE_SIZE
    pois = pois[:max_items]
    total_pages = max(1, (len(pois) + PAGE_SIZE - 1) // PAGE_SIZE)

    if progress:
        progress({
            "progress": 30,
            "step": f"OSM 返回 {len(pois)} 条有效记录，开始分页清洗入库…",
            "log": f"来源 {endpoint}：原始 {len(elements)} 条 → 有效 {len(pois)} 条（已转 GCJ-02）",
        })

    for idx in range(total_pages):
        chunk = pois[idx * PAGE_SIZE: (idx + 1) * PAGE_SIZE]
        page = PageResult(
            pois=chunk,
            label=f"OSM {city} 第 {idx + 1}/{total_pages} 页",
            url=endpoint,
            page_no=idx + 1,
        )
        on_page(page)
        if progress:
            pct = 30 + int(((idx + 1) / total_pages) * 65)
            progress({
                "progress": min(95, pct),
                "step": f"已入库 OSM 第 {idx + 1}/{total_pages} 页",
            })

    return len(pois), ""
