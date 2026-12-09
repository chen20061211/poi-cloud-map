"""百度地图开放平台 Web 服务 API（Place API v2）合规数据源插件。

优势：
- **官方合规接口**：使用百度地图开放平台官方 ``place/v2/search`` 接口与合法 AK，
  遵守服务端配额与 QPS 限制（单线程串行 + 页间限速 + 脱敏日志）；
- **BD-09 → GCJ-02 自动纠偏**：百度接口默认返回 BD-09 坐标，入库前经
  ``geo.bd09_to_gcj02`` 转为高德底图使用的 GCJ-02，与高德 / OSM 多源同框无偏移；
- **复用统一入库链路**：产出与高德 ``place/text`` 同构的 POI 字典，自动走
  ``crawler.py`` 的清洗、跨源同名去重、人工字段锁定保护、版本留痕与协作式取消。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

import httpx

from app.core.config import settings
from app.core.geo import bd09_to_gcj02
from app.core.redaction import redact_text
from app.data.cities import get_city, normalize_city_name
from app.services.sources.base import CrawlConfig, PageResult, ProgressCallback

logger = logging.getLogger("poi-baidu-crawler")

BAIDU_PLACE_URL = "https://api.map.baidu.com/place/v2/search"
BAIDU_PAGE_SIZE = 20  # 百度 Place API v2 单页上限 20
BAIDU_MAX_PAGES = 20  # 官方分页上限约 400 条
REQUEST_INTERVAL = 0.4


def item_to_poi(item: dict[str, Any], category: str, city: str) -> dict[str, Any] | None:
    """将单条百度 Place v2 结果转为与高德 place/text 同构的 POI 字典（含 BD-09 → GCJ-02）。"""
    name = str(item.get("name") or "").strip()
    uid = str(item.get("uid") or "").strip()
    if not name or not uid:
        return None

    loc = item.get("location") or {}
    try:
        bd_lng = float(loc.get("lng"))
        bd_lat = float(loc.get("lat"))
    except (TypeError, ValueError):
        return None
    if not (-180.0 <= bd_lng <= 180.0 and -90.0 <= bd_lat <= 90.0):
        return None

    gcj_lng, gcj_lat = bd09_to_gcj02(bd_lng, bd_lat)
    city_key = normalize_city_name(city)
    meta = get_city(city_key)

    province = str(item.get("province") or (meta["province"] if meta else "")).strip()
    cityname = str(item.get("city") or (f"{city_key}市" if not city_key.endswith("市") else city_key)).strip()
    district = str(item.get("area") or "").strip()
    address = str(item.get("address") or "").strip()
    tel = str(item.get("telephone") or "").strip()
    detail_info = item.get("detail_info") if isinstance(item.get("detail_info"), dict) else {}
    tag = str(detail_info.get("tag") or "").strip()
    hours = str(detail_info.get("shop_hours") or "").strip()

    poi_type = tag or ("金融保险服务;银行" if category == "bank" else "商务住宅;住宅区;住宅小区")
    return {
        "id": f"baidu:{uid}",
        "name": name,
        "location": f"{gcj_lng:.6f},{gcj_lat:.6f}",
        "pname": province,
        "cityname": cityname,
        "adname": district,
        "address": address,
        "tel": tel,
        "type": poi_type,
        "business_hours": hours,
        "source": "baidu",
    }


def _fetch_baidu_page(
    client: httpx.Client,
    *,
    ak: str,
    query: str,
    region: str,
    page_num: int,
    page_size: int = BAIDU_PAGE_SIZE,
) -> tuple[list[dict[str, Any]], int, str]:
    """拉取百度 Place v2 单页结果，返回 ``(results, total, error_msg)``。"""
    params = {
        "query": query,
        "region": region,
        "city_limit": "true",
        "output": "json",
        "scope": "2",
        "page_size": page_size,
        "page_num": page_num,
        "ak": ak,
    }
    try:
        resp = client.get(BAIDU_PLACE_URL, params=params)
        if resp.status_code != 200:
            return [], 0, f"百度地图接口返回 HTTP {resp.status_code}"
        data = resp.json()
    except Exception as e:  # noqa: BLE001
        return [], 0, redact_text(f"百度地图接口请求失败：{e}")

    status = data.get("status")
    if status != 0:
        msg = str(data.get("message") or f"status={status}")
        return [], 0, redact_text(f"百度地图接口返回错误（status={status}）：{msg}")

    results = data.get("results")
    if not isinstance(results, list):
        return [], 0, "百度地图接口返回格式异常（缺少 results 列表）"
    total = int(data.get("total") or len(results))
    return results, total, ""


async def crawl_baidu_pages(
    cfg: CrawlConfig,
    on_page: Callable[[PageResult], None],
    progress: ProgressCallback | None = None,
) -> tuple[int, str]:
    """按城市 / 区县 / 关键词分页拉取百度地图 POI，转换坐标后交由 ``on_page`` 入库。"""
    ak = (getattr(settings, "BAIDU_MAP_AK", "") or "").strip()
    if not ak:
        return 0, "未配置百度地图 AK（请在 .env 中设置 BAIDU_MAP_AK）"

    city = normalize_city_name(cfg.city or settings.AMAP_CITY)
    dist_filter = (cfg.district or "").strip()
    region = f"{city}市" if not city.endswith("市") else city
    default_kw = "银行" if cfg.category == "bank" else "住宅小区"
    base_kw = (cfg.keyword or "").strip() or default_kw
    query = f"{dist_filter}{base_kw}" if (dist_filter and dist_filter not in base_kw) else base_kw
    max_pages = max(1, min(int(cfg.max_pages or 10), BAIDU_MAX_PAGES))
    interval_sec = max(REQUEST_INTERVAL, float(cfg.interval_ms or 400) / 1000.0)

    if progress:
        progress({
            "progress": 8,
            "step": f"正在从百度地图（{dist_filter or region}）检索「{query}」…",
            "log": f"百度地图开放平台采集：region={region} district={dist_filter or '全市'} query={query} max_pages={max_pages}（自动 BD-09 → GCJ-02 纠偏）",
        })

    total_collected = 0
    seen_ids: set[str] = set()
    last_err = ""
    ua = getattr(settings, "WEB_CRAWL_USER_AGENT", "POIYuntuCrawler/1.0 (+educational-project)")

    with httpx.Client(timeout=15.0, follow_redirects=False, headers={"User-Agent": ua}) as client:
        for page_idx in range(max_pages):
            if page_idx > 0:
                await asyncio.sleep(interval_sec)

            results, remote_total, err = _fetch_baidu_page(
                client, ak=ak, query=query, region=region, page_num=page_idx,
            )
            if err:
                last_err = err
                if progress:
                    progress({"step": f"百度地图第 {page_idx + 1} 页失败", "log": err})
                break

            pois: list[dict[str, Any]] = []
            for raw in results:
                poi = item_to_poi(raw, cfg.category, city)
                if not poi or poi["id"] in seen_ids:
                    continue
                if dist_filter and dist_filter not in (poi.get("adname") or "") and dist_filter not in (poi.get("address") or ""):
                    continue
                seen_ids.add(poi["id"])
                pois.append(poi)

            page = PageResult(
                pois=pois,
                label=f"百度地图 {region} 第 {page_idx + 1} 页",
                url=BAIDU_PLACE_URL,
                page_no=page_idx + 1,
            )
            on_page(page)
            total_collected += len(pois)

            if progress:
                est_pages = max(1, min(max_pages, (remote_total + BAIDU_PAGE_SIZE - 1) // BAIDU_PAGE_SIZE))
                pct = min(95, 10 + int(((page_idx + 1) / est_pages) * 85))
                progress({
                    "progress": pct,
                    "step": f"已入库百度地图第 {page_idx + 1}/{est_pages} 页（本页 {len(pois)} 条）",
                    "log": f"百度第 {page_idx + 1} 页：返回 {len(results)} 条 → 有效 {len(pois)} 条（已转 GCJ-02）",
                })

            if len(results) < BAIDU_PAGE_SIZE or (page_idx + 1) * BAIDU_PAGE_SIZE >= remote_total:
                break

    return total_collected, last_err
