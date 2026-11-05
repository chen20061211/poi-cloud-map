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
import threading
import time
from datetime import datetime

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.poi import Bank, Community, CrawlTask, DataVersion

logger = logging.getLogger("poi-crawler")

AMAP_SEARCH_URL = "https://restapi.amap.com/v3/place/text"
AMAP_PAGE_SIZE = 25  # 高德单页上限
# 个人开发者 Key 约 3 QPS 上限；0.4s 页间隔 ≈ 2.5 QPS，留安全余量
REQUEST_INTERVAL = 0.4
# 全局串行锁：手动 / 定时 / 反馈触发的抓取任务排队执行，
# 避免多个任务并发叠加请求把总 QPS 推过限额（实测会触发 infocode=10021）
_crawl_lock = threading.Lock()

# 银行关键词（先按「银行」大类抓，再细分常见银行类型做补充）
BANK_KEYWORDS = ["银行", "ATM", "中国工商银行", "中国建设银行", "中国农业银行",
                 "中国银行", "招商银行", "交通银行", "中信银行", "平安银行",
                 "浦发银行", "民生银行", "兴业银行", "中国邮政储蓄银行"]
COMMUNITY_KEYWORDS = ["小区", "住宅小区"]


def _clean_text(value):
    """清洗文本：去空白、统一空值为空串。

    高德接口对缺失字段常返回 [] 而非 null/空串，这里统一归一化为空串，
    避免数据库里出现字面量 "[]"（赛题「数据清洗」要求之一）。
    """
    if value is None or isinstance(value, (list, tuple, dict, set)):
        return ""
    text = str(value).strip()
    return "" if text in ("[]", "{}", "None") else text


def _to_float(value, default=None):
    """安全转 float，失败返回 default（用于均价/物业费等缺失值处理）。"""
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def _parse_district(poi: dict) -> str:
    """提取区县：高德 place/text 直接返回 adname（如「罗湖区」）。

    旧实现从 adcode_info.district 取值，但该字段在文本搜索接口中并不返回，
    导致 district 恒为空，进而使「按区域筛选」和「银行密度统计」失效。
    """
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
    # opentime2 含「周一至周五 / 对私对公」等完整描述，优先；否则退回简版 open_time
    return _clean_text(ext.get("opentime2", "")) or _clean_text(ext.get("open_time", ""))


async def _search_poi(client: httpx.AsyncClient, keyword: str, city: str, page: int) -> dict:
    """调用高德文本搜索接口，返回一页结果。"""
    params = {
        "key": settings.AMAP_KEY,
        "keywords": keyword,
        "city": city,
        "offset": AMAP_PAGE_SIZE,
        "page": page,
        # base 模式不返回 biz_ext，营业时间恒为空；all 模式才带 opentime2
        "extensions": "all",
    }
    resp = await client.get(AMAP_SEARCH_URL, params=params)
    resp.raise_for_status()
    return resp.json()


def _normalize_bank(poi: dict) -> dict:
    """清洗单个银行 POI 为入库结构。"""
    loc = _clean_text(poi.get("location", "")).split(",") if poi.get("location") else []
    type_text = _clean_text(poi.get("type", ""))
    tags = [t for t in type_text.split(";") if t]
    return {
        "poi_id": _clean_text(poi.get("id")),
        "name": _clean_text(poi.get("name")),
        "address": _clean_text(poi.get("address")),
        "province": _clean_text(poi.get("pname")),
        "city": _clean_text(poi.get("cityname")),
        "district": _parse_district(poi),
        "lng": _to_float(loc[0], 0.0) if len(loc) >= 2 else 0.0,
        "lat": _to_float(loc[1], 0.0) if len(loc) >= 2 else 0.0,
        # 取 type 最后一段（如「招商银行」）而非第一段「金融保险服务」，
        # 这样前端「银行类型」输入具体银行名才能真正筛中
        "bank_type": tags[-1] if tags else "",
        "service_type": type_text,
        "business_hours": _parse_business_hours(poi),
        "phone": _clean_text(poi.get("tel", "")),
        "tags": tags,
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
        "district": _parse_district(poi),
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
) -> tuple[int, int, str]:
    """按关键词抓取一整套 POI，返回 (total, new, error)。

    error 为空表示正常结束；非空记录高德返回的错误（如 INVALID_USER_KEY），
    供上层写入 crawl_tasks.error，避免「0 条数据却显示成功」的静默失败。
    """
    total = 0
    new = 0
    errors: list[str] = []
    page = 1
    MAX_RETRIES = 3
    # 高德分页结果存在重复 POI；若同一事务里 add 两次相同 poi_id，
    # commit 时批量 INSERT 会撞唯一约束。用内存集合在本次任务内去重。
    seen_ids: set[str] = set()
    async with httpx.AsyncClient(timeout=15.0) as client:
        while True:
            # 带指数退避的请求：网络抖动可重试；高德 10021(QPS超限) 退避后重试，
            # 其余业务错误（如 INVALID_USER_KEY）直接结束该关键词并记录原因。
            data = None
            for attempt in range(MAX_RETRIES + 1):
                try:
                    candidate = await _search_poi(client, keyword, city, page)
                except Exception as e:  # noqa: BLE001
                    if attempt < MAX_RETRIES:
                        await asyncio.sleep(1.0 * (2 ** attempt))
                        continue
                    errors.append(f"请求失败: {e}")
                    logger.warning("抓取关键词 %s 第 %s 页失败: %s", keyword, page, e)
                    break

                if candidate.get("status") == "1":
                    data = candidate
                    break

                info = candidate.get("info")
                infocode = str(candidate.get("infocode", ""))
                if infocode == "10021" and attempt < MAX_RETRIES:
                    wait = 1.0 * (2 ** attempt)
                    logger.info("触发高德 QPS 限流，%.0fs 后重试（%s/%s）", wait, attempt + 1, MAX_RETRIES)
                    await asyncio.sleep(wait)
                    continue

                errors.append(f"高德返回异常: {info} (infocode={infocode})")
                logger.warning("高德返回异常(status=%s, info=%s)", candidate.get("status"), info)
                break

            if data is None:
                break

            pois = data.get("pois") or []
            if not pois:
                break

            total += len(pois)
            try:
                for poi in pois:
                    item = (_normalize_bank(poi) if category == "bank"
                            else _normalize_community(poi))
                    pid = item["poi_id"]
                    if not pid or pid in seen_ids:
                        continue
                    seen_ids.add(pid)
                    if category == "bank":
                        if _upsert_bank(db, item):
                            new += 1
                    else:
                        if _upsert_community(db, item):
                            new += 1
                # 每页提交：数据实时可见（演示友好），且避免单事务过大
                db.commit()
            except IntegrityError as e:  # noqa: BLE001
                # 极端并发下的兜底：回滚让 Session 恢复可用，跳过该页继续抓
                db.rollback()
                logger.warning("第 %s 页写入冲突，已跳过: %s", page, e)
                errors.append(f"第 {page} 页写入冲突，已跳过")

            page += 1
            # 高德文本搜索最多 100 页（2500 条），防止无限翻页
            if page > 100:
                break
            await asyncio.sleep(REQUEST_INTERVAL)

    # 去重保序，避免 14 个关键词报同一个 Key 错误时刷屏
    return total, new, " | ".join(dict.fromkeys(errors))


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
    def _execute():
        _db = SessionLocal()
        try:
            keywords = [keyword] if keyword else (
                BANK_KEYWORDS if category == "bank" else COMMUNITY_KEYWORDS
            )
            total = 0
            new = 0
            errors = []
            for kw in keywords:
                t, n, err = asyncio.run(_crawl_keyword(_db, kw, city, category))
                total += t
                new += n
                if err:
                    errors.append(f"{kw}: {err}")
                _db.commit()

            # 一条都没抓到且有错误 => 判定失败，把原因写进任务表，便于运营排查
            failed = total == 0 and bool(errors)
            error_text = " | ".join(errors[:3])[:2000]

            # 记录数据版本
            version = DataVersion(
                source="amap", category=category, city=city,
                keyword=",".join(keywords), record_count=new,
                status="failed" if failed else "done",
                detail={"total": total, "errors": errors[:3]},
            )
            _db.add(version)
            _db.commit()

            # 回写任务状态
            task = _db.query(CrawlTask).filter(CrawlTask.id == task_id).first()
            if task:
                task.status = "failed" if failed else "done"
                task.total_count = total
                task.new_count = new
                task.error = error_text
                task.version_id = version.id
                task.finished_at = datetime.utcnow()
                _db.commit()
        except Exception as e:  # noqa: BLE001
            logger.exception("抓取任务 %s 失败", task_id)
            # 必须先 rollback：否则 Session 处于 PendingRollbackError，
            # 连回写任务状态都会失败，任务将永远卡在 running。
            _db.rollback()
            task = _db.query(CrawlTask).filter(CrawlTask.id == task_id).first()
            if task:
                task.status = "failed"
                task.error = str(e)[:2000]
                task.finished_at = datetime.utcnow()
                _db.commit()
        finally:
            _db.close()

    def _run():
        # 全局串行：手动/定时/反馈触发的任务排队，避免并发叠加超过高德 QPS 限额
        with _crawl_lock:
            _execute()

    threading.Thread(target=_run, daemon=True).start()
    return task_id
