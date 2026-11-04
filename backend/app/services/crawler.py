"""高德地图 POI 抓取引擎（赛题四核心）。

数据源：高德地图开放平台「搜索 POI」接口（合法、有免费额度）。
- 银行网点：keywords=银行 / 各银行名，types 过滤
- 小区：keywords=小区 / 住宅小区

合规与限流：
- 使用官方 Web 服务 API（非爬虫），遵守调用频次（默认 QPS 限制）
- 单次抓取分页拉取，页间加间隔，避免高频请求
- 增量更新：按 poi_id 去重，仅更新变化字段

坐标说明：
- 高德 API 返回 GCJ-02（国测局）坐标，前端地图也使用高德 JS API（同为 GCJ-02），
  坐标体系一致，可直接标注，无需转换。
"""
import asyncio
import logging
import time
from datetime import datetime

import httpx
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.poi import Bank, Community, CrawlTask, DataVersion

logger = logging.getLogger("poi-crawler")

AMAP_SEARCH_URL = "https://restapi.amap.com/v3/place/text"
AMAP_PAGE_SIZE = 25  # 高德单页上限
REQUEST_INTERVAL = 0.15  # 页间隔（秒），控制请求频率

# 银行关键词（先按「银行」大类抓，再细分常见银行类型做补充）
BANK_KEYWORDS = ["银行", "ATM", "中国工商银行", "中国建设银行", "中国农业银行",
                 "中国银行", "招商银行", "交通银行", "中信银行", "平安银行",
                 "浦发银行", "民生银行", "兴业银行", "中国邮政储蓄银行"]
COMMUNITY_KEYWORDS = ["小区", "住宅小区"]


def _clean_text(value):
    """清洗文本：去空白、统一空值为空串。"""
    if value is None:
        return ""
    return str(value).strip()


def _to_float(value, default=None):
    """安全转 float，失败返回 default（用于均价/物业费等缺失值处理）。"""
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def _parse_district(adcode_info: dict) -> str:
    """从高德返回的地址信息里尽量提取区县。"""
    return _clean_text(adcode_info.get("district", "")) if isinstance(adcode_info, dict) else ""


async def _search_poi(client: httpx.AsyncClient, keyword: str, city: str, page: int) -> dict:
    """调用高德文本搜索接口，返回一页结果。"""
    params = {
        "key": settings.AMAP_KEY,
        "keywords": keyword,
        "city": city,
        "offset": AMAP_PAGE_SIZE,
        "page": page,
        "extensions": "base",
    }
    resp = await client.get(AMAP_SEARCH_URL, params=params)
    resp.raise_for_status()
    return resp.json()


def _normalize_bank(poi: dict) -> dict:
    """清洗单个银行 POI 为入库结构。"""
    loc = _clean_text(poi.get("location", "")).split(",") if poi.get("location") else []
    return {
        "poi_id": _clean_text(poi.get("id")),
        "name": _clean_text(poi.get("name")),
        "address": _clean_text(poi.get("address")),
        "province": _clean_text(poi.get("pname")),
        "city": _clean_text(poi.get("cityname")),
        "district": _parse_district(poi.get("adcode_info")),
        "lng": _to_float(loc[0], 0.0) if len(loc) >= 2 else 0.0,
        "lat": _to_float(loc[1], 0.0) if len(loc) >= 2 else 0.0,
        "bank_type": _clean_text(poi.get("type", "")).split(";")[0] if poi.get("type") else "",
        "service_type": _clean_text(poi.get("type")),
        "business_hours": "",  # 高德文本搜索不返回营业时间，留空靠用户补充
        "phone": _clean_text(poi.get("tel", "")),
        "tags": [t for t in _clean_text(poi.get("type", "")).split(";") if t],
        "source": "amap",
    }


def _normalize_community(poi: dict) -> dict:
    """清洗单个小区 POI 为入库结构。房产字段(建成年代/均价/物业费)高德无，
    留 None 由「模拟补充 + 用户纠错」补齐。"""
    loc = _clean_text(poi.get("location", "")).split(",") if poi.get("location") else []
    return {
        "poi_id": _clean_text(poi.get("id")),
        "name": _clean_text(poi.get("name")),
        "address": _clean_text(poi.get("address")),
        "province": _clean_text(poi.get("pname")),
        "city": _clean_text(poi.get("cityname")),
        "district": _parse_district(poi.get("adcode_info")),
        "lng": _to_float(loc[0], 0.0) if len(loc) >= 2 else 0.0,
        "lat": _to_float(loc[1], 0.0) if len(loc) >= 2 else 0.0,
        "built_year": None,
        "avg_price": None,
        "property_fee": None,
        "facilities": [],
        "source": "amap",
    }


async def _crawl_keyword(
    db: Session, keyword: str, city: str, category: str
) -> tuple[int, int]:
    """按关键词抓取一整套 POI，返回 (total, new)。"""
    total = 0
    new = 0
    page = 1
    async with httpx.AsyncClient(timeout=15.0) as client:
        while True:
            try:
                data = await _search_poi(client, keyword, city, page)
            except Exception as e:  # noqa: BLE001
                logger.warning("抓取关键词 %s 第 %s 页失败: %s", keyword, page, e)
                break

            if data.get("status") != "1":
                logger.warning("高德返回异常(status=%s, info=%s)", data.get("status"), data.get("info"))
                break

            pois = data.get("pois") or []
            if not pois:
                break

            total += len(pois)
            for poi in pois:
                if category == "bank":
                    item = _normalize_bank(poi)
                    if _upsert_bank(db, item):
                        new += 1
                else:
                    item = _normalize_community(poi)
                    if _upsert_community(db, item):
                        new += 1

            page += 1
            # 高德文本搜索最多 100 页（2500 条），防止无限翻页
            if page > 100:
                break
            await asyncio.sleep(REQUEST_INTERVAL)

    return total, new


def _upsert_bank(db: Session, item: dict) -> bool:
    """增量更新银行：按 poi_id 去重，已存在则更新变化字段。返回是否新增。"""
    if not item["poi_id"]:
        return False
    existing = db.query(Bank).filter(Bank.poi_id == item["poi_id"]).first()
    if existing:
        changed = False
        for k, v in item.items():
            if k in ("poi_id", "source") or k == "lng" or k == "lat":
                continue
            if getattr(existing, k, None) != v and v not in ("", None):
                setattr(existing, k, v)
                changed = True
        if changed:
            existing.updated_at = datetime.utcnow()
        return False
    db.add(Bank(**item))
    return True


def _upsert_community(db: Session, item: dict) -> bool:
    """增量更新小区：按 poi_id 去重。返回是否新增。"""
    if not item["poi_id"]:
        return False
    existing = db.query(Community).filter(Community.poi_id == item["poi_id"]).first()
    if existing:
        return False
    db.add(Community(**item))
    return True


def run_crawl(category: str, city: str | None = None, district: str | None = None,
              keyword: str | None = None, trigger_type: str = "manual") -> int:
    """同步入口：创建一个抓取任务并执行（供 API / 定时器调用）。

    返回 crawl_tasks.id。实际抓取在后台事件循环里跑（FastAPI 用 asyncio.to_thread）。
    """
    city = city or settings.AMAP_CITY
    db = SessionLocal()
    try:
        task = CrawlTask(
            category=category,
            city=city,
            district=district or "",
            keyword=keyword or "",
            trigger_type=trigger_type,
            status="running",
        )
        db.add(task)
        db.commit()
        task_id = task.id
    finally:
        db.close()

    # 在独立线程里跑 asyncio 事件循环，避免阻塞 FastAPI
    def _run():
        _db = SessionLocal()
        try:
            keywords = [keyword] if keyword else (
                BANK_KEYWORDS if category == "bank" else COMMUNITY_KEYWORDS
            )
            total = 0
            new = 0
            for kw in keywords:
                t, n = asyncio.run(_crawl_keyword(_db, kw, city, category))
                total += t
                new += n
                _db.commit()

            # 记录数据版本
            version = DataVersion(
                source="amap", category=category, city=city,
                keyword=",".join(keywords), record_count=new,
                status="done", detail={"total": total},
            )
            _db.add(version)
            _db.commit()

            # 回写任务状态
            task = _db.query(CrawlTask).filter(CrawlTask.id == task_id).first()
            if task:
                task.status = "done"
                task.total_count = total
                task.new_count = new
                task.version_id = version.id
                task.finished_at = datetime.utcnow()
                _db.commit()
        except Exception as e:  # noqa: BLE001
            logger.exception("抓取任务 %s 失败", task_id)
            task = _db.query(CrawlTask).filter(CrawlTask.id == task_id).first()
            if task:
                task.status = "failed"
                task.error = str(e)
                task.finished_at = datetime.utcnow()
                _db.commit()
        finally:
            _db.close()

    import threading
    threading.Thread(target=_run, daemon=True).start()
    return task_id
