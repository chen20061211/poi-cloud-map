"""国家天地图官方地名搜索 V2.0 API（仅服务端调用）合规数据源插件。

优势：
- **国家权威测绘数据源**：对接自然资源部国家地理信息公共服务平台（天地图）
  官方 ``/v2/search`` 地名搜索接口，合法合规、个人服务端免费；
- **CGCS2000 → GCJ-02 自动纠偏**：天地图返回 CGCS2000（与 WGS-84 兼容）坐标，
  入库前经 ``geo.wgs84_to_gcj02`` 转为高德底图使用的 GCJ-02，多源叠加无漂移；
- **严格服务端隔离**：``TIANDITU_TK`` 仅后端使用，日志与异常自动脱敏，不暴露给前端。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any, Callable

import httpx

from app.core.config import settings
from app.core.geo import wgs84_to_gcj02
from app.core.redaction import redact_text
from app.data.cities import get_city, normalize_city_name
from app.services.sources.base import CrawlConfig, PageResult, ProgressCallback

logger = logging.getLogger("poi-tianditu-crawler")

TIANDITU_ENDPOINTS = (
    "https://api.tianditu.gov.cn/v2/search",
    "http://api.tianditu.gov.cn/v2/search",
)
TIANDITU_PAGE_SIZE = 20
TIANDITU_MAX_PAGES = 15
REQUEST_INTERVAL = 0.4

# 常用城市 9 位国标行政区划代码（156 + 6 位 GB/T 2260 代码），用于精准限定行政区查询
_CITY_ADMIN_CODES = {
    "深圳": "156440300",
    "广州": "156440100",
    "北京": "156110000",
    "上海": "156310000",
    "杭州": "156330100",
    "成都": "156510100",
    "武汉": "156420100",
    "南京": "156320100",
    "苏州": "156320500",
    "重庆": "156500000",
    "西安": "156610100",
    "东莞": "156441900",
    "佛山": "156440600",
}


def _parse_lonlat(raw: Any) -> tuple[float, float] | None:
    """解析天地图 lonlat 字段（支持 'lng,lat' 或 'lng lat'）。"""
    if not raw:
        return None
    text = str(raw).strip().replace(" ", ",")
    parts = [p for p in text.split(",") if p]
    if len(parts) < 2:
        return None
    try:
        lng = float(parts[0])
        lat = float(parts[1])
    except ValueError:
        return None
    if not (-180.0 <= lng <= 180.0 and -90.0 <= lat <= 90.0):
        return None
    return lng, lat


def item_to_poi(item: dict[str, Any], category: str, city: str) -> dict[str, Any] | None:
    """将单条天地图 V2.0 POI 转为与高德 place/text 同构的字典（含 CGCS2000 → GCJ-02 纠偏）。"""
    name = str(item.get("name") or "").strip()
    if not name:
        return None
    coords = _parse_lonlat(item.get("lonlat"))
    if coords is None:
        return None

    gcj_lng, gcj_lat = wgs84_to_gcj02(coords[0], coords[1])
    city_key = normalize_city_name(city)
    meta = get_city(city_key)

    hot_id = str(item.get("hotPointID") or "").strip()
    if not hot_id:
        hot_id = hashlib.sha1(f"{name}|{coords[0]:.5f},{coords[1]:.5f}".encode("utf-8")).hexdigest()[:16]

    address = str(item.get("address") or "").strip()
    tel = str(item.get("phone") or "").strip()
    province = str(item.get("province") or (meta["province"] if meta else "")).strip()
    cityname = str(item.get("city") or (f"{city_key}市" if not city_key.endswith("市") else city_key)).strip()
    district = str(item.get("county") or "").strip()
    if not district and meta:
        blob = f"{name} {address}"
        for d in meta["districts"]:
            if d in blob:
                district = d
                break

    poi_type = str(item.get("typeName") or "").strip() or (
        "金融保险服务;银行" if category == "bank" else "商务住宅;住宅区;住宅小区"
    )
    return {
        "id": f"tianditu:{hot_id}",
        "name": name,
        "location": f"{gcj_lng:.6f},{gcj_lat:.6f}",
        "pname": province,
        "cityname": cityname,
        "adname": district,
        "address": address,
        "tel": tel,
        "type": poi_type,
        "business_hours": "",
        "source": "tianditu",
    }


def _fetch_tianditu_page(
    client: httpx.Client,
    *,
    tk: str,
    keyword: str,
    city: str,
    start: int,
    count: int = TIANDITU_PAGE_SIZE,
) -> tuple[list[dict[str, Any]], int, str]:
    """拉取天地图 V2.0 单页搜索结果（HTTPS 优先，连接失败时回退 HTTP），返回 ``(pois, total, error_msg)``。"""
    city_key = normalize_city_name(city)
    admin_code = _CITY_ADMIN_CODES.get(city_key)
    post_obj: dict[str, Any] = {
        "keyWord": keyword,
        "queryType": "12" if admin_code else "7",
        "start": str(start),
        "count": str(count),
    }
    if admin_code:
        post_obj["specify"] = admin_code

    params = {
        "postStr": json.dumps(post_obj, ensure_ascii=False, separators=(",", ":")),
        "type": "query",
        "tk": tk,
    }
    last_err = ""
    for url in TIANDITU_ENDPOINTS:
        try:
            resp = client.get(url, params=params)
            if resp.status_code != 200:
                last_err = f"天地图接口返回 HTTP {resp.status_code}"
                continue
            data = resp.json()
            status = data.get("status")
            if isinstance(status, dict) and str(status.get("infocode")) not in ("1000", "0", ""):
                msg = status.get("cndesc") or status.get("infocode")
                return [], 0, redact_text(f"天地图接口返回错误：{msg}")
            pois = data.get("pois")
            if not isinstance(pois, list):
                return [], 0, ""
            try:
                total = int(data.get("count") or len(pois))
            except (TypeError, ValueError):
                total = len(pois)
            return pois, total, ""
        except Exception as e:  # noqa: BLE001
            last_err = redact_text(f"天地图接口请求失败：{e}")
            logger.debug("天地图请求 %s 失败，尝试回退: %s", url, last_err)

    return [], 0, last_err or "天地图接口不可用"


async def crawl_tianditu_pages(
    cfg: CrawlConfig,
    on_page: Callable[[PageResult], None],
    progress: ProgressCallback | None = None,
) -> tuple[int, str]:
    """按城市 / 区县 / 关键词分页拉取国家天地图 POI，纠偏后交由 ``on_page`` 统一入库。"""
    tk = (getattr(settings, "TIANDITU_TK", "") or "").strip()
    if not tk:
        return 0, "未配置国家天地图服务端 TK（请在 .env 中设置 TIANDITU_TK）"

    city = normalize_city_name(cfg.city or settings.AMAP_CITY)
    dist_filter = (cfg.district or "").strip()
    default_kw = "银行" if cfg.category == "bank" else "小区"
    base_kw = (cfg.keyword or "").strip() or default_kw
    query_kw = f"{dist_filter}{base_kw}" if (dist_filter and dist_filter not in base_kw) else base_kw
    max_pages = max(1, min(int(cfg.max_pages or 10), TIANDITU_MAX_PAGES))
    interval_sec = max(REQUEST_INTERVAL, float(cfg.interval_ms or 400) / 1000.0)

    if progress:
        progress({
            "progress": 8,
            "step": f"正在从国家天地图（{city}）检索「{query_kw}」…",
            "log": f"国家天地图官方 V2.0 采集（仅服务端调用）：city={city} keyword={query_kw} max_pages={max_pages}（自动 CGCS2000 → GCJ-02 纠偏）",
        })

    total_collected = 0
    seen_ids: set[str] = set()
    last_err = ""
    ua = getattr(settings, "WEB_CRAWL_USER_AGENT", "POIYuntuCrawler/1.0 (+educational-project)")

    with httpx.Client(timeout=15.0, follow_redirects=False, headers={"User-Agent": ua}) as client:
        for page_idx in range(max_pages):
            if page_idx > 0:
                await asyncio.sleep(interval_sec)

            start = page_idx * TIANDITU_PAGE_SIZE
            raw_list, remote_total, err = _fetch_tianditu_page(
                client, tk=tk, keyword=query_kw, city=city, start=start,
            )
            if err:
                last_err = err
                if progress:
                    progress({"step": f"天地图第 {page_idx + 1} 页失败", "log": err})
                break

            pois: list[dict[str, Any]] = []
            for raw in raw_list:
                poi = item_to_poi(raw, cfg.category, city)
                if not poi or poi["id"] in seen_ids:
                    continue
                if dist_filter and dist_filter not in (poi.get("adname") or "") and dist_filter not in (poi.get("address") or ""):
                    continue
                seen_ids.add(poi["id"])
                pois.append(poi)

            page = PageResult(
                pois=pois,
                label=f"国家天地图 {city} 第 {page_idx + 1} 页",
                url=TIANDITU_ENDPOINTS[0],
                page_no=page_idx + 1,
            )
            on_page(page)
            total_collected += len(pois)

            if progress:
                est_pages = max(1, min(max_pages, (remote_total + TIANDITU_PAGE_SIZE - 1) // TIANDITU_PAGE_SIZE))
                pct = min(95, 10 + int(((page_idx + 1) / est_pages) * 85))
                progress({
                    "progress": pct,
                    "step": f"已入库国家天地图第 {page_idx + 1}/{est_pages} 页（本页 {len(pois)} 条）",
                    "log": f"天地图第 {page_idx + 1} 页：返回 {len(raw_list)} 条 → 有效 {len(pois)} 条（已转 GCJ-02）",
                })

            if len(raw_list) < TIANDITU_PAGE_SIZE or (start + TIANDITU_PAGE_SIZE) >= remote_total:
                break

    return total_collected, last_err
