"""高德地图 POI 抓取引擎（赛题四核心）。

数据源：高德地图开放平台「搜索 POI」接口（合法、有免费额度）。
- 银行网点：keywords=银行 / 各银行名，可按区县 adcode 限定范围
- 小区：按区县 adcode + 高德分类编码 120302（住宅小区）抓取，
  逐区县分别执行，避免全城检索只覆盖中心城区

合规与限流：
- 使用官方 Web 服务 API（非爬虫），遵守调用频次（默认 QPS 限制）
- 单次抓取分页拉取，页间加间隔，避免高频请求
- 增量更新：按 poi_id 去重，仅更新变化字段

坐标说明：
- 高德 API 返回 GCJ-02（国测局）坐标，前端地图也使用高德 JS API（同为 GCJ-02），
  坐标体系一致，可直接标注，无需转换。
"""
import asyncio
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.redaction import redact_text
from app.models.poi import Bank, Community, Correction, CrawlTask, DataVersion, SystemState

logger = logging.getLogger("poi-crawler")

AMAP_SEARCH_URL = "https://restapi.amap.com/v3/place/text"
AMAP_PAGE_SIZE = 25  # 高德单页上限
# 个人开发者 Key 约 3 QPS 上限；0.4s 页间隔 ≈ 2.5 QPS，留安全余量
REQUEST_INTERVAL = 0.4
# 全局串行锁：手动 / 定时 / 反馈触发的抓取任务排队执行，
# 避免多个任务并发叠加请求把总 QPS 推过限额（实测会触发 infocode=10021）
_crawl_lock = threading.Lock()


class CrawlBusy(RuntimeError):
    """抓取槽位已满（1 执行 + 1 等待），调用方应稍后重试。"""


# 有界并发槽：最多 1 个任务在跑（_crawl_lock 串行）+ 1 个在等待，
# 第 3 个及以后直接快速失败，避免无限堆积后台线程打爆高德 QPS。
_crawl_slots = threading.BoundedSemaphore(2)


def _safe_error(exc: Exception) -> str:
    """把异常转成可持久化/可记录的安全文本，绝不泄露高德 URL 或 Key。

    - httpx.HTTPStatusError：只保留「高德 HTTP <status>」，丢弃含 URL 的
      原始消息（HTTPStatusError 的字符串里带完整请求 URL，含 key=）；
    - 其它异常：只保留异常类型名 + 脱敏后的短文本。
    """
    if isinstance(exc, httpx.HTTPStatusError):
        try:
            status = exc.response.status_code
        except Exception:  # noqa: BLE001
            status = "unknown"
        return f"高德 HTTP {status}"
    detail = redact_text(str(exc))
    return (type(exc).__name__ + ": " + detail)[:300]

# 高德「日调用配额耗尽」(infocode=10044 / USER_DAILY_QUERY_OVER_LIMIT) 后，
# 当天再怎么重试都必然失败。命中即停止本轮计划，并让后续任务快速失败，
# 避免定时任务每 6 小时堆一批无效请求与 failed 任务记录。
QUOTA_ERROR_MARKERS = ("10044", "USER_DAILY_QUERY_OVER_LIMIT", "DAILY_QUERY_OVER_LIMIT")
_quota_block_until = 0.0
# 配额冷却持久化键：system_state 表里存「冷却截止时间戳」，
# 重启后由 restore_quota_block() 读回，冷却不再因重启失效。
QUOTA_BLOCK_KEY = "quota_block_until"


def _is_quota_error(text: str | None) -> bool:
    """错误信息是否表示高德当日配额耗尽（纯函数，便于单测）。"""
    return bool(text) and any(m in str(text) for m in QUOTA_ERROR_MARKERS)


def _persist_quota_block(until_ts: float) -> None:
    """把冷却截止时间写入 system_state（upsert），失败只记日志不影响抓取主流程。"""
    db = None
    try:
        db = SessionLocal()
        row = db.get(SystemState, QUOTA_BLOCK_KEY)
        if row is None:
            db.add(SystemState(key=QUOTA_BLOCK_KEY, value=str(until_ts)))
        else:
            row.value = str(until_ts)
        db.commit()
    except Exception as e:  # noqa: BLE001
        try:
            if db is not None:
                db.rollback()
        except Exception:  # noqa: BLE001
            pass
        logger.warning("配额冷却持久化失败（不影响本进程冷却）: %s", _safe_error(e))
    finally:
        try:
            if db is not None:
                db.close()
        except Exception:  # noqa: BLE001
            pass


def restore_quota_block() -> bool:
    """启动时读回持久化的冷却截止时间；仍在冷却期则恢复全局状态。

    返回是否恢复了有效冷却。任何异常都吞掉并返回 False，绝不阻断启动。
    """
    global _quota_block_until
    try:
        db = SessionLocal()
        try:
            row = db.get(SystemState, QUOTA_BLOCK_KEY)
            if row is None or not row.value:
                return False
            until_ts = float(row.value)
        finally:
            db.close()
        if until_ts > time.time():
            _quota_block_until = until_ts
            logger.warning(
                "已恢复跨重启的配额冷却：抓取暂停至 %s",
                datetime.fromtimestamp(until_ts, timezone(timedelta(hours=8))).isoformat(),
            )
            return True
        return False
    except Exception as e:  # noqa: BLE001
        logger.warning("恢复配额冷却失败（忽略，按未冷却处理）: %s", _safe_error(e))
        return False


def _mark_quota_exhausted() -> None:
    """暂停抓取到北京时间次日 00:05（配额重置后留 5 分钟余量）。

    同时持久化到 system_state：容器重启后 restore_quota_block() 会读回，
    避免定时器在冷却期内再次撞已耗尽的配额。
    """
    global _quota_block_until
    now = datetime.now(timezone(timedelta(hours=8)))
    reset_at = (now + timedelta(days=1)).replace(
        hour=0, minute=5, second=0, microsecond=0)
    _quota_block_until = reset_at.timestamp()
    _persist_quota_block(_quota_block_until)
    logger.warning("高德日配额耗尽，抓取暂停至 %s（已持久化，重启不失效）", reset_at.isoformat())


def _quota_block_remaining() -> float:
    """配额冷却剩余秒数；0 表示可正常抓取。"""
    return max(0.0, _quota_block_until - time.time())

# 银行关键词（先按「银行」大类抓，再细分常见银行类型做补充）
BANK_KEYWORDS = ["银行", "ATM", "中国工商银行", "中国建设银行", "中国农业银行",
                 "中国银行", "招商银行", "交通银行", "中信银行", "平安银行",
                 "浦发银行", "民生银行", "兴业银行", "中国邮政储蓄银行"]
COMMUNITY_KEYWORDS = ["小区", "住宅小区"]

# 深圳市各区县 adcode。高德 place/text 的 city 参数支持传 adcode，
# 传入后检索范围即限定在该区县——这是「按热点区县动态抓取」真正生效的关键。
# 不含大鹏新区：它没有独立 adcode（440343 实测 count=0，且带 keywords 时会
# 忽略地域限制返回全国结果），高德把大鹏的 POI 归到龙岗区 440307，
# 因此大鹏的小区会随龙岗区一起抓到。
SHENZHEN_ADCODE = {
    "罗湖区": "440303", "福田区": "440304", "南山区": "440305",
    "宝安区": "440306", "龙岗区": "440307", "盐田区": "440308",
    "龙华区": "440309", "坪山区": "440310", "光明区": "440311",
}
# 深圳城市别名，用于判断区县 adcode 映射是否适用
SHENZHEN_ALIASES = ("深圳", "深圳市", "440300")
DISTRICTS = list(SHENZHEN_ADCODE.keys())

# 高德 POI 分类编码：120302 = 住宅小区。
# 关键词「小区」只匹配名称里带「小区」二字的 POI，会漏掉「XX花园 / XX新村 / XX苑」
# 等大量真实住宅，导致福田 238 个 vs 坪山 3 个的覆盖失衡；
# 改用分类编码抓取，可覆盖该区县全部住宅小区。
COMMUNITY_POI_TYPE = "120302"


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


def _search_scope(city: str, district: str | None) -> tuple[str, bool]:
    """把（城市, 区县）解析为高德 city 参数，返回 (检索范围, 是否区县级)。

    深圳十区映射到 adcode 后，检索范围才真正收窄到指定区县；
    其它城市或未知区县退化为城市级检索，保证不因映射缺失而抓不到数据。
    """
    if district and city in SHENZHEN_ALIASES and district in SHENZHEN_ADCODE:
        return SHENZHEN_ADCODE[district], True
    return city, False


# ============ 离线种子模式（SEED_CRAWL_MODE）============
# 种子文件形状与高德 place/text 响应同构（status/count/pois），仅内容为
# 本队构造的演示数据。只在 HTTP 边界分支，归一化 / 去重 / upsert /
# 任务表 / 版本表全部真跑。用途：配额耗尽日也能确定性演示
# 「新增反馈 → 审核 → 区域重抓 → 入库可见」这一跳（见 verify_all.sh）。
SEED_FILE = Path(__file__).resolve().parents[2] / "db" / "seed" / "amap_seed.json"


def _load_seed_pool(poi_types: str | None) -> list[dict]:
    """读种子文件并按类别取池：poi_types=120302 → community，否则 bank。

    文件缺失或格式错误时返回空池（抓到 0 条、任务记失败原因），绝不抛出
    让后台线程崩溃，也不静默伪装成「成功但 0 条」。
    """
    try:
        data = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except Exception as e:  # noqa: BLE001
        logger.warning("种子文件读取失败: %s", _safe_error(e))
        return []
    key = "community" if poi_types == COMMUNITY_POI_TYPE else "bank"
    pool = data.get(key)
    return pool if isinstance(pool, list) else []


def _seed_search(keyword: str, poi_types: str | None, page: int) -> dict:
    """种子模式版「高德一页结果」（纯函数，便于单测）。

    - keyword 命中（名称或地址包含）→ 只返回命中的条目（定向重抓语义）；
    - keyword 无命中 → 返回全部种子条目：保证「反馈触发的重抓」在种子
      模式下必定入库新点位，闭环演示可确定性复现；
    - 分页与高德一致（AMAP_PAGE_SIZE / 最多 100 页）。
    """
    pool = _load_seed_pool(poi_types)
    if keyword:
        matched = [
            p for p in pool
            if keyword in _clean_text(p.get("name", "")) or keyword in _clean_text(p.get("address", ""))
        ]
        pool = matched or pool
    start = (page - 1) * AMAP_PAGE_SIZE
    return {"status": "1", "count": str(len(pool)), "pois": pool[start:start + AMAP_PAGE_SIZE]}


async def _search_poi(client: httpx.AsyncClient, keyword: str, city: str, page: int,
                      poi_types: str | None = None) -> dict:
    """调用高德文本搜索接口，返回一页结果。

    `city` 可传城市名或 adcode；`poi_types` 用于按高德分类编码检索
    （keywords 与 types 至少填一个，这里按需省略空 keyword）。
    SEED_CRAWL_MODE=true 时改读本地种子文件（离线演示数据源，fixture），
    不发起任何真实高德请求，也不消耗配额。
    """
    if settings.SEED_CRAWL_MODE:
        return _seed_search(keyword, poi_types, page)
    params = {
        "key": settings.AMAP_KEY,
        "city": city,
        "offset": AMAP_PAGE_SIZE,
        "page": page,
        # base 模式不返回 biz_ext，营业时间恒为空；all 模式才带 opentime2
        "extensions": "all",
        "citylimit": "true",
    }
    if keyword:
        params["keywords"] = keyword
    if poi_types:
        params["types"] = poi_types
    resp = await client.get(AMAP_SEARCH_URL, params=params)
    resp.raise_for_status()
    return resp.json()


def _current_source() -> str:
    """本次抓取的数据来源标记：种子模式下显式标 seed，绝不伪装成 amap。"""
    return "seed" if settings.SEED_CRAWL_MODE else "amap"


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
        "source": _current_source(),
    }


def _normalize_community(poi: dict) -> dict:
    """清洗单个小区 POI 为入库结构。房产字段(建成年代/均价/物业费)高德无，
    留 None 由「合规预估（estate_service）+ 用户纠错」补齐。"""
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
        "source": _current_source(),
    }


def _approved_bank_fields(db) -> dict:
    """返回「人工已核实」的银行字段：{bank.id: {field, ...}}。

    只取 target_type='bank' AND status='approved' 的纠错记录。抓取重跑时
    据此保护人工核实过的字段，不被高德返回值覆盖。查询异常或传入的是
    MagicMock 等不可迭代对象时安全返回空 dict（退化为不保护）。
    """
    result: dict = {}
    try:
        rows = (
            db.query(Correction.target_id, Correction.field)
            .filter(Correction.target_type == "bank",
                    Correction.status == "approved",
                    Correction.target_id.isnot(None))
            .all()
        )
        for target_id, field in rows:
            if target_id is None or field is None:
                continue
            result.setdefault(int(target_id), set()).add(str(field))
    except Exception:  # noqa: BLE001
        return {}
    return result


async def _crawl_keyword(
    db: Session, keyword: str, city: str, category: str,
    district: str | None = None, poi_types: str | None = None,
) -> tuple[int, int, str]:
    """按关键词 / 分类抓取一整套 POI，返回 (total, new, error)。

    `district` 会被解析成区县 adcode 作为高德 city 参数，使检索范围真正
    限定在指定区县；`poi_types` 用于按分类编码抓取（小区用 120302）。

    error 为空表示正常结束；非空记录高德返回的错误（如 INVALID_USER_KEY），
    供上层写入 crawl_tasks.error，避免「0 条数据却显示成功」的静默失败。
    """
    scope, _ = _search_scope(city, district)
    label = keyword or poi_types or ""
    total = 0
    new = 0
    errors: list[str] = []
    page = 1
    MAX_RETRIES = 3
    # 人工已核实的银行字段只查一次，整轮抓取复用，避免逐 POI 查库。
    protected_fields = _approved_bank_fields(db)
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
                    candidate = await _search_poi(client, keyword, scope, page, poi_types)
                except Exception as e:  # noqa: BLE001
                    if attempt < MAX_RETRIES:
                        await asyncio.sleep(1.0 * (2 ** attempt))
                        continue
                    # 原始异常（含高德 URL / key=）绝不落库或进日志
                    safe = _safe_error(e)
                    errors.append(f"请求失败: {safe}")
                    logger.warning("抓取 %s 第 %s 页失败: %s", label, page, safe)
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
                        if _upsert_bank(db, item, protected_fields=protected_fields):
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


def _upsert_bank(db: Session, item: dict, protected_fields=None) -> bool:
    """增量更新银行：按 poi_id 去重，已存在则更新变化字段。返回是否新增。

    protected_fields 形如 {bank.id: {field, ...}}（见 _approved_bank_fields）：
    对应记录上人工已核实通过的字段跳过更新，避免重抓把人工纠错覆盖掉；
    其它字段仍照常增量更新。默认 None 表示不保护，保持旧调用兼容。
    """
    if not item["poi_id"]:
        return False
    existing = db.query(Bank).filter(Bank.poi_id == item["poi_id"]).first()
    if existing:
        protected = set()
        if protected_fields:
            try:
                protected = protected_fields.get(getattr(existing, "id", None), set()) or set()
            except Exception:  # noqa: BLE001
                protected = set()
        changed = False
        for k, v in item.items():
            if k in ("poi_id", "source") or k == "lng" or k == "lat":
                continue
            if k in protected:
                continue
            if getattr(existing, k, None) != v and v not in ("", None):
                setattr(existing, k, v)
                changed = True
        if changed:
            existing.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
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
    有界并发：开头尝试非阻塞获取抓取槽位（1 执行 + 1 等待），拿不到立即抛
    CrawlBusy；槽位由后台线程 _run() 的 finally 释放，配额冷却 / 线程启动失败 /
    建任务失败等「未把槽位转交给后台线程」的路径统一由本函数 finally 释放。
    """
    if not _crawl_slots.acquire(blocking=False):
        raise CrawlBusy("已有抓取任务在执行或排队（上限 1 执行 + 1 等待），请稍后重试")

    # 槽位是否已被后台线程接管：True 时由 _run().finally 释放，本函数不再释放，
    # 避免重复 release 触发 BoundedSemaphore 的 ValueError。
    slot_transferred = False
    try:
        city = city or settings.AMAP_CITY
        remaining = _quota_block_remaining()
        if remaining:
            # 快速失败：明确告诉调用方「不是系统坏了，是外部配额用完了」，
            # 不再创建后台线程、不再消耗任何高德请求。此路径不启动线程，
            # 槽位交给下面的 finally 释放。
            db = SessionLocal()
            try:
                task = CrawlTask(
                    category=category, city=city, district=district or "",
                    keyword=keyword or "", trigger_type=trigger_type, status="failed",
                    source=_current_source(),
                    error=(f"高德日配额已耗尽（10044），已跳过本轮抓取；"
                           f"约 {remaining / 3600:.1f} 小时后自动恢复，或更换 Key 后重启服务"),
                    finished_at=datetime.now(timezone.utc).replace(tzinfo=None),
                )
                db.add(task)
                db.commit()
                return task.id
            finally:
                db.close()
        db = SessionLocal()
        try:
            task = CrawlTask(
                category=category,
                city=city,
                district=district or "",
                keyword=keyword or "",
                trigger_type=trigger_type,
                status="running",
                source=_current_source(),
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
                # 抓取计划：[(区县, 关键词, POI 分类编码)]
                # - 指定 keyword（反馈触发）→ 单次定向抓取
                # - 指定 district（热点调度）→ 该区县全量抓取
                # - 小区未指定区县 → 逐区县分别抓取，避免全城检索被中心城区挤占
                if keyword:
                    plan = [(district, keyword, None)]
                elif category == "bank":
                    scopes = [district] if district else [None]
                    plan = [(d, kw, None) for d in scopes for kw in BANK_KEYWORDS]
                else:
                    scopes = [district] if district else DISTRICTS
                    plan = [(d, "", COMMUNITY_POI_TYPE) for d in scopes]

                total = 0
                new = 0
                errors = []
                labels = []
                quota_hit = False
                for d, kw, poi_types in plan:
                    labels.append(f"{d or city}:{kw or poi_types}")
                    t, n, err = asyncio.run(
                        _crawl_keyword(_db, kw, city, category, district=d, poi_types=poi_types)
                    )
                    total += t
                    new += n
                    if err:
                        errors.append(f"{d or city}/{kw or poi_types}: {err}")
                    _db.commit()
                    if _is_quota_error(err):
                        # 日配额耗尽后继续跑剩下十几个关键词毫无意义，直接收尾
                        _mark_quota_exhausted()
                        quota_hit = True
                        break

                # 一条都没抓到且有错误 => 判定失败，把原因写进任务表，便于运营排查
                failed = total == 0 and bool(errors)
                error_text = " | ".join(errors[:3])[:2000]

                # 记录数据版本
                version = DataVersion(
                    source=_current_source(), category=category, city=city,
                    keyword=",".join(labels), record_count=new,
                    status="failed" if failed else "done",
                    detail={"total": total, "errors": errors[:3],
                            "quota_exhausted": quota_hit,
                            "seed_mode": settings.SEED_CRAWL_MODE,
                            "districts": [d for d, _, _ in plan if d]},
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
                    task.finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
                    _db.commit()
                # 抓取完成（无论成败）后失效地图缓存：新增/更新的点位要立即反映到地图
                from app.services import map_cache
                map_cache.invalidate_map_cache()
            except Exception as e:  # noqa: BLE001
                # 用脱敏后的安全文本：原始异常（含高德 URL / key=）绝不进日志/库
                safe = _safe_error(e)
                logger.error("抓取任务 %s 失败: %s", task_id, safe)
                # 必须先 rollback：否则 Session 处于 PendingRollbackError，
                # 连回写任务状态都会失败，任务将永远卡在 running。
                _db.rollback()
                # 异常前循环里已按页 commit 过数据：必须写一条 failed 版本并失效
                # 地图缓存，否则 ETag 不变，已落库的点位最长陈旧到下一次成功抓取。
                version = DataVersion(
                    source="amap", category=category, city=city,
                    keyword="抓取异常（部分数据可能已入库）",
                    record_count=0, status="failed",
                    detail={"error": safe[:1000]},
                )
                _db.add(version)
                _db.commit()
                task = _db.query(CrawlTask).filter(CrawlTask.id == task_id).first()
                if task:
                    task.status = "failed"
                    task.error = safe[:2000]
                    task.version_id = version.id
                    task.finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
                    _db.commit()
                from app.services import map_cache
                map_cache.invalidate_map_cache()
            finally:
                _db.close()

        def _run():
            # 全局串行：手动/定时/反馈触发的任务排队，避免并发叠加超过高德 QPS 限额
            try:
                with _crawl_lock:
                    _execute()
            finally:
                # 无论成功 / 异常都归还槽位，避免后台线程异常导致永久占用
                _crawl_slots.release()

        # start() 前先标记槽位已转交，避免后台线程极快结束并释放后，
        # 主线程仍误判成「未转交」而重复 release；启动失败时再改回 False。
        slot_transferred = True
        try:
            threading.Thread(target=_run, daemon=True).start()
        except Exception:
            slot_transferred = False
            raise
        return task_id
    finally:
        if not slot_transferred:
            _crawl_slots.release()


def recover_interrupted_crawl_tasks() -> int:
    """服务启动时自愈：把上次进程遗留的 pending/running 抓取任务标 failed。

    附明确 error；同时写一条 status=failed 的 DataVersion 留痕并失效地图缓存，
    表示「部分数据可能已入库」（异常中断前可能已按页 commit 过一部分点位）。
    返回被恢复的任务数；任何异常都吞掉并返回 0，绝不阻断服务启动。
    """
    db = None
    try:
        db = SessionLocal()
        stale = list(
            db.query(CrawlTask)
            .filter(CrawlTask.status.in_(("pending", "running")))
            .all()
        )
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for t in stale:
            t.status = "failed"
            t.error = "服务重启：未完成的抓取任务已中断（部分数据可能已入库），请重新触发抓取"
            t.finished_at = now

        # 仅在确有中断任务时写恢复版本；正常重启不制造版本噪音，
        # 也不必失效仍与磁盘数据一致的进程内地图缓存。
        if stale:
            version = DataVersion(
                source="amap", category="", city="",
                keyword="服务启动恢复：清理中断的抓取任务",
                record_count=0, status="failed",
                detail={"recovered_tasks": len(stale),
                        "reason": "服务重启导致任务中断，部分数据可能已入库"},
            )
            db.add(version)
            db.commit()
            from app.services import map_cache
            map_cache.invalidate_map_cache()
        else:
            db.rollback()
        return len(stale)
    except Exception as e:  # noqa: BLE001
        try:
            if db is not None:
                db.rollback()
        except Exception:  # noqa: BLE001
            pass
        logger.warning("恢复中断抓取任务失败: %s", _safe_error(e))
        return 0
    finally:
        try:
            if db is not None:
                db.close()
        except Exception:  # noqa: BLE001
            pass
