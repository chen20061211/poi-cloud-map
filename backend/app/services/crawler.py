"""多源 POI 采集引擎（赛题四核心）：官方 API + 合规网页爬虫 + 离线种子。

老师宣讲明确「可以使用爬虫」，并要求「爬虫内容可配置、可手动/自动触发、
抓取过程有界面展示、必须符合法规且禁止暴力抓取」。本模块因此提供四类数据源，
共用同一套「清洗 → 去重 → upsert → 版本留痕 → 地图缓存失效」链路：

- ``amap``  高德开放平台官方 Web 服务 API place/text（原有链路，零回归）
- ``web``   合规网页爬虫：域名白名单 / robots.txt / Crawl-delay / 限速 /
            页数与字节上限 / SSRF 防护，见 services/sources/web_crawler.py
- ``seed``  离线演示种子（与高德响应同构的 fixture，显式标 seed）
- ``manual`` 人工录入与用户纠错（走审核队列，登记为第三类数据来源）

合规边界：
- 官方 API 遵守服务商 QPS 与日配额，串行执行、页间留间隔、配额耗尽自动冷却；
- 网页爬虫只抓公开静态 HTML，不绕过登录 / 验证码 / 反爬，不暴力抓取；
- 两类来源都按 poi_id 增量去重，人工核实过的字段不被覆盖。

坐标说明：
- 高德 API 返回 GCJ-02（国测局）坐标，前端地图也使用高德 JS API（同为 GCJ-02），
  坐标体系一致，可直接标注，无需转换。
- 网页来源的演示镜像同样按 GCJ-02 标注，保证多源入库后坐标口径统一。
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
from app.models.poi import CrawlTask, DataVersion, SystemState
from app.services.crawl_cancel import (
    _CancelEvent,
    _cancel_events,
    _cancel_registry_lock,
    is_cancelled,
    register_cancel,
    request_cancel,
    unregister_cancel,
)
from app.services.crawl_merge import (
    _INTERNAL_FIELDS,
    _PRICE_FIELDS,
    _UNSET_PROTECTION,
    PROTECTION_UNAVAILABLE,
    PROTECTION_UNAVAILABLE_REASON,
    _approved_bank_fields,
    _find_cross_source,
    _protected_fields,
    merge_item,
    upsert_poi,
    write_crawl_item,
)
from app.services.crawl_normalizer import (
    BANK_KEYWORDS,
    COMMUNITY_KEYWORDS,
    COMMUNITY_POI_TYPE,
    DISTRICTS,
    SHENZHEN_ADCODE,
    SHENZHEN_ALIASES,
    _clean_text,
    _clean_value_text,
    _clip,
    _distance_m,
    _normalize_name,
    _parse_business_hours,
    _parse_district,
    _raw_text,
    _safe_error,
    _search_scope,
    _to_float,
    normalize_bank,
    normalize_community,
)
from app.services.sources import baidu_map, osm_overpass, tianditu, web_crawler
from app.services.sources.base import CrawlConfig
from app.services.sources.registry import get_source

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


# ============ 抓取过程实时可见（赛题「界面展示抓取进度和内容」）============
# 后台线程把当前步骤、百分比、最近抓到的 POI 名称、合规检查日志写回
# crawl_tasks；前端轮询 /crawl/tasks/{id} 即可看到「爬到哪一页、抓到了什么」。
# 用独立 Session 写，避免与抓取主事务（每页 commit 入库）互相干扰。
_progress_local = threading.local()
PROGRESS_LOG_MAX = 40
PROGRESS_ITEM_MAX = 40


def _current_task_id():
    """当前后台抓取线程对应的任务 id（未经 run_crawl 编排时为 None）。"""
    return getattr(_progress_local, "task_id", None)


def _new_item_stats() -> dict:
    return {"inserted": 0, "updated": 0, "skipped": 0, "invalid": 0}


def _item_stats() -> dict:
    """当前任务的 CrawlItem 动作累计（线程内共享，供收尾写回 crawl_tasks）。"""
    stats = getattr(_progress_local, "item_stats", None)
    if stats is None:
        stats = _new_item_stats()
        _progress_local.item_stats = stats
    return stats


class CrawlProgress:
    """一次抓取任务的实时进度记录器。"""

    def __init__(self, task_id: int, config: CrawlConfig, source_label: str | None = None):
        self.task_id = task_id
        self.total = 0
        self.new = 0
        self.logs: list[str] = []
        self.items: list[str] = []
        info = get_source(config.source)
        # 房价采集等独立链路可显式给出中文标签，不必往 POI 数据源注册表里
        # 塞一个不能用于 POI 抓取的伪源（那样会污染运营页的数据源下拉）。
        label = source_label or (info.label if info else config.source)
        self._write(
            progress=0,
            current_step="任务已创建，准备合规预检",
            config_json=json.dumps(config.as_dict(), ensure_ascii=False),
            log_json="[]",
            items_json="[]",
            source_label=label,
        )
        self.update(log=(
            f"数据源：{label}；类别：{config.category}；城市：{config.city}；"
            f"页数上限：{config.max_pages}；页间间隔配置 {config.interval_ms}ms"
            f"（实际取 robots Crawl-delay 与服务端合规下限的较大者，不能更快）"
        ))

    def _write(self, **fields) -> None:
        db = None
        try:
            db = SessionLocal()
            task = db.query(CrawlTask).filter(CrawlTask.id == self.task_id).first()
            if task is None:
                return
            for key, value in fields.items():
                if hasattr(task, key):
                    setattr(task, key, value)
            db.commit()
        except Exception as e:  # noqa: BLE001
            try:
                if db is not None:
                    db.rollback()
            except Exception:  # noqa: BLE001
                pass
            # 进度写失败绝不影响抓取主流程
            logger.debug("抓取进度写入失败（忽略）: %s", _safe_error(e))
        finally:
            try:
                if db is not None:
                    db.close()
            except Exception:  # noqa: BLE001
                pass

    def update(self, *, progress=None, step=None, items=None, log=None,
               total=None, new=None) -> None:
        """合并一次进度更新；items 去重后保留最近若干条，供界面预览。"""
        if total is not None:
            self.total = int(total)
        if new is not None:
            self.new = int(new)
        if log:
            stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%H:%M:%S")
            self.logs.append(f"[{stamp}] {log}")
            self.logs = self.logs[-PROGRESS_LOG_MAX:]
        if items:
            for name in items:
                if name and name not in self.items:
                    self.items.append(name)
            self.items = self.items[-PROGRESS_ITEM_MAX:]
        fields = {
            "total_count": self.total,
            "new_count": self.new,
            "log_json": json.dumps(self.logs, ensure_ascii=False),
            "items_json": json.dumps(self.items, ensure_ascii=False),
        }
        if progress is not None:
            fields["progress"] = max(0, min(100, int(progress)))
        if step is not None:
            fields["current_step"] = str(step)[:500]
        self._write(**fields)

    def finish(self, status: str, error: str = "") -> None:
        # cancelled 与 done 一样是「任务已收尾」：进度置 100、步骤写明已停止，
        # 不写成「任务失败」，避免界面把用户主动停止误报成异常。
        if status == "done":
            step = "抓取完成"
        elif status == "cancelled":
            step = "已停止采集"
        else:
            step = "任务失败"
        self.update(
            progress=100 if status in ("done", "cancelled") else None,
            step=step,
            log=f"任务结束（{status}）" + (f"：{error[:160]}" if error else ""),
        )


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


# ============ 检索范围拆分（全城 → 区县）============
# 高德单次检索最多返回约 250 条（``count`` 显示 600，但翻到第 10 页即空），
# 全城检索会被福田 / 南山等中心城区占满，光明、盐田、坪山等区几乎取不到数据。
# 拆成区县后每个区各自跑满，覆盖度明显提升，代价是检索次数约 9 倍。
# 只有深圳有 adcode 表（见 ``_search_scope``），其他城市拆区县只是重复请求。


def _bank_scopes(city: str, district: str | None, deep: bool) -> list[str | None]:
    """银行任务的检索范围：默认全城一轮；``deep`` 且深圳时按区县逐一。"""
    if district:
        return [district]
    if deep and city in SHENZHEN_ALIASES:
        return DISTRICTS
    return [None]


def _community_scopes(city: str, district: str | None) -> list[str | None]:
    """小区任务的检索范围：深圳始终按区县拆分（既有口径），其他城市城市级一轮。"""
    if district:
        return [district]
    if city in SHENZHEN_ALIASES:
        return DISTRICTS
    return [None]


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
    if _seed_mode():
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
    """本次抓取的数据来源标记（线程内生效）。

    ``run_crawl(source=...)`` 在后台线程里设置 override，因此同一次任务的
    任务表 / 版本表 / 每条 POI 的 source 字段口径完全一致；种子模式显式标
    seed、网页爬虫显式标 web，绝不伪装成官方 API 抓取。
    """
    override = getattr(_progress_local, "source_override", None)
    if override in ("amap", "web", "seed", "manual", "baidu", "osm", "tianditu"):
        return override
    return "seed" if settings.SEED_CRAWL_MODE else "amap"


def _seed_mode() -> bool:
    """是否走离线种子：显式选 seed 时为真，显式选 amap 时不吃全局开关。"""
    override = getattr(_progress_local, "source_override", None)
    if override == "seed":
        return True
    if override in ("amap", "web", "baidu", "osm", "tianditu"):
        return False
    return bool(settings.SEED_CRAWL_MODE)


def _normalize_bank(poi: dict) -> dict:
    """清洗单个银行 POI 为入库结构（委托 crawl_normalizer 并注入当前线程来源）。"""
    return normalize_bank(poi, _current_source())


def _normalize_community(poi: dict) -> dict:
    """清洗单个小区 POI 为入库结构（委托 crawl_normalizer 并注入当前线程来源）。"""
    return normalize_community(poi, _current_source())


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
    # 人工锁定字段（审核通过纠错 + 管理端直接编辑）只查一次，整轮复用。
    # 查询失败时是 fail-closed 哨兵：每条数据仍走一遍 _merge_item 记 skipped 明细，
    # 同时在 errors 里留一条可见原因，避免「0 条新增 = 成功」的静默假象。
    protected_fields = _resolve_protected_fields(db, category)
    if protected_fields is PROTECTION_UNAVAILABLE:
        errors.append(PROTECTION_UNAVAILABLE_REASON)
    # 高德分页结果存在重复 POI；若同一事务里 add 两次相同 poi_id，
    # commit 时批量 INSERT 会撞唯一约束。用内存集合在本次任务内去重。
    seen_ids: set[str] = set()
    task_id = _current_task_id()
    async with httpx.AsyncClient(timeout=15.0) as client:
        while True:
            # 协作式取消：每页请求之前检查，命中即停止翻页（已入库数据由上层保留）
            if task_id is not None and is_cancelled(task_id):
                break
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
            page_names: list[str] = []
            page_new = 0
            # CrawlItem 明细的页/配置占位：高德链路此前不写逐条明细（与 web/osm/
            # baidu/tianditu 四路不一致），缺 poi_id / 重复 poi_id 的行直接
            # continue，运营页查不到“这条为什么没入库”。这里补齐 invalid /
            # skipped 明细（P2-4），与其它四路同口径。
            from types import SimpleNamespace
            page_shim = SimpleNamespace(page_no=page, url="")
            cfg_shim = SimpleNamespace(category=category)
            try:
                for poi in pois:
                    item = (_normalize_bank(poi) if category == "bank"
                            else _normalize_community(poi))
                    pid = item["poi_id"]
                    if not pid:
                        result = {"action": "invalid", "changes": [],
                                  "reason": "缺少 poi_id，清洗后无法识别该条目"}
                        _item_stats()["invalid"] += 1
                        _write_crawl_item(db, task_id, page_shim, cfg_shim,
                                          poi, item, result)
                        continue
                    if pid in seen_ids:
                        result = {"action": "skipped", "changes": [],
                                  "reason": "同批次内 poi_id 重复，已跳过"}
                        _item_stats()["skipped"] += 1
                        _write_crawl_item(db, task_id, page_shim, cfg_shim,
                                          poi, item, result)
                        continue
                    seen_ids.add(pid)
                    page_names.append(item["name"])
                    # 逐条 SAVEPOINT：单条写入撞唯一约束时只回滚该条，
                    # 同页其它已处理行不受影响（旧实现是整页 db.rollback()，
                    # 一条脏数据丢一整页 25 条；见 P2-4）。
                    try:
                        with db.begin_nested():
                            if category == "bank":
                                inserted = _upsert_bank(
                                    db, item, protected_fields=protected_fields)
                            else:
                                inserted = _upsert_community(
                                    db, item, protected_fields=protected_fields)
                            db.flush()
                    except IntegrityError as e:  # noqa: BLE001
                        logger.warning("第 %s 页 %s 写入冲突，已跳过该条: %s",
                                       page, pid, _safe_error(e))
                        errors.append(f"第 {page} 页 {pid} 写入冲突，已跳过该条")
                        result = {"action": "skipped", "changes": [],
                                  "reason": "写入冲突（唯一约束），已跳过该条"}
                        _item_stats()["skipped"] += 1
                        _write_crawl_item(db, task_id, page_shim, cfg_shim,
                                          poi, item, result)
                        continue
                    if inserted:
                        new += 1
                        page_new += 1
                # 每页提交：数据实时可见（演示友好），且避免单事务过大
                db.commit()
                # 实时上报「抓到了什么」：官方 API 源同样能在界面看到逐页内容
                hook = getattr(_progress_local, "hook", None)
                if hook:
                    hook.update(
                        items=page_names,
                        log=f"{label or '全城'} 第 {page} 页：解析 {len(pois)} 条，新增 {page_new} 条",
                    )
            except IntegrityError as e:  # noqa: BLE001
                # 极端并发下的兜底：回滚让 Session 恢复可用，跳过该页继续抓
                db.rollback()
                logger.warning("第 %s 页写入冲突，已跳过: %s", page, e)
                errors.append(f"第 {page} 页写入冲突，已跳过")

            page += 1
            # 高德文本搜索最多 100 页（2500 条），防止无限翻页
            if page > 100:
                break
            # 每次 sleep / 下一页请求之前再检查一次取消，命中就不再发请求
            if task_id is not None and is_cancelled(task_id):
                break
            await asyncio.sleep(REQUEST_INTERVAL)

    # 去重保序，避免 14 个关键词报同一个 Key 错误时刷屏
    return total, new, " | ".join(dict.fromkeys(errors))


# ============ 多源字段融合 / 人工编辑保护 / 抓取内容明细（委托 crawl_merge）============
def _resolve_protected_fields(db, category: str):
    """取人工保护字段并转成 fail-closed 哨兵（经本模块 _protected_fields 查找以兼容单测 monkeypatch）。"""
    protected = _protected_fields(db, category)
    return PROTECTION_UNAVAILABLE if protected is None else protected


def _write_crawl_item(db, task_id, page, cfg, poi, item, result) -> None:
    """薄包装：注入线程局部 task_id 与当前来源后委托 crawl_merge.write_crawl_item。"""
    tid = task_id if task_id is not None else _current_task_id()
    write_crawl_item(db, tid, page, cfg, poi, item, result, source=_current_source())


def _merge_item(db, item: dict, category: str, protected_fields=None) -> dict:
    """薄包装：注入线程局部动作统计后委托 crawl_merge.merge_item。"""
    return merge_item(db, item, category, protected_fields, item_stats=_item_stats())


def _upsert_bank(db: Session, item: dict, protected_fields=_UNSET_PROTECTION) -> bool:
    """增量更新银行：按 poi_id / 跨源同名去重，返回是否新增。"""
    return upsert_poi(db, item, "bank", protected_fields, item_stats=_item_stats())


def _upsert_community(db: Session, item: dict, protected_fields=_UNSET_PROTECTION) -> bool:
    """增量更新小区：与银行对称的字段级融合，返回是否新增。"""
    return upsert_poi(db, item, "community", protected_fields, item_stats=_item_stats())


async def _crawl_web(db: Session, cfg: CrawlConfig,
                     prog: CrawlProgress) -> tuple[int, int, str]:
    """合规网页爬虫链路：抓页 → 解析 → 复用统一清洗 / 去重 / upsert → 进度回写。

    与官方 API 源共用 ``_normalize_*`` / ``_upsert_*`` / 人工核实字段保护 /
    ``DataVersion`` 留痕，保证「数据来源不同、入库口径完全一致」。
    """
    total = 0
    new = 0
    seen_ids: set[str] = set()
    # 失败时拿到的不是空集而是 fail-closed 哨兵：逐条仍写 skipped 明细并写明原因。
    protected_fields = _resolve_protected_fields(db, cfg.category)
    task_id = _current_task_id()

    def on_page(page, meta):
        nonlocal total, new
        # 协作式取消：进入每一页（即下一次请求 / sleep 之前）先查停止信号。
        # 命中就清空本页并去掉 next_url，让 crawl_web_pages 正常收尾停止翻页，
        # 不抛异常、不写「抓取失败」日志；此前已 commit 的页数据全部保留。
        if task_id is not None and is_cancelled(task_id):
            page.pois = []
            page.next_url = None
            return 0, []
        names: list[str] = []
        added = 0
        for poi in page.pois:
            item = (_normalize_bank(poi) if cfg.category == "bank"
                    else _normalize_community(poi))
            pid = item["poi_id"]
            if not pid:
                # 清洗后无 poi_id：脏数据，写一条 invalid 明细
                result = {"action": "invalid", "changes": [],
                          "reason": "缺少 poi_id，清洗后无法识别该条目"}
                _item_stats()["invalid"] += 1
                _write_crawl_item(db, task_id, page, cfg, poi, item, result)
                continue
            if pid in seen_ids:
                # 同批次内 poi_id 重复：写一条 skipped 明细
                result = {"action": "skipped", "changes": [],
                          "reason": "同批次内 poi_id 重复，已跳过"}
                _item_stats()["skipped"] += 1
                _write_crawl_item(db, task_id, page, cfg, poi, item, result)
                continue
            seen_ids.add(pid)
            names.append(item["name"])
            result = _merge_item(db, item, cfg.category, protected_fields)
            if result["action"] == "inserted":
                new += 1
                added += 1
            # 逐条落一行 CrawlItem：原始值 → 清洗值 → 动作 / 字段变更 / 原因
            _write_crawl_item(db, task_id, page, cfg, poi, item, result)
        total += len(page.pois)
        try:
            db.commit()
        except IntegrityError as e:  # noqa: BLE001
            db.rollback()
            logger.warning("网页抓取本页写入冲突，已跳过: %s", e)
        # 本页已处理完：若期间收到停止请求，去掉 next_url 阻止翻页 / sleep
        if task_id is not None and is_cancelled(task_id):
            page.next_url = None
        return added, names

    def progress(payload):
        prog.update(
            progress=payload.get("progress"),
            step=payload.get("step"),
            items=payload.get("items"),
            log=payload.get("log"),
            total=total, new=new,
        )

    _, err = await web_crawler.crawl_web_pages(cfg, on_page, progress)
    if protected_fields is PROTECTION_UNAVAILABLE:
        # 本轮一条都没写进去，必须让运营在任务 error 里看见原因，而不是以为
        # 「今天的公开页没有数据」。
        err = (err + " | " if err else "") + PROTECTION_UNAVAILABLE_REASON
    return total, new, err


async def _crawl_osm(db: Session, cfg: CrawlConfig,
                     prog: CrawlProgress) -> tuple[int, int, str]:
    """OpenStreetMap Overpass 零额度开源采集：拉取 → WGS84→GCJ02 纠偏 → 统一清洗入库。"""
    total = 0
    new = 0
    seen_ids: set[str] = set()
    protected_fields = _resolve_protected_fields(db, cfg.category)
    task_id = _current_task_id()

    def on_page(page):
        nonlocal total, new
        if task_id is not None and is_cancelled(task_id):
            page.pois = []
            return
        for poi in page.pois:
            item = (_normalize_bank(poi) if cfg.category == "bank"
                    else _normalize_community(poi))
            pid = item["poi_id"]
            if not pid:
                result = {"action": "invalid", "changes": [],
                          "reason": "缺少 poi_id，清洗后无法识别该条目"}
                _item_stats()["invalid"] += 1
                _write_crawl_item(db, task_id, page, cfg, poi, item, result)
                continue
            if pid in seen_ids:
                result = {"action": "skipped", "changes": [],
                          "reason": "同批次内 poi_id 重复，已跳过"}
                _item_stats()["skipped"] += 1
                _write_crawl_item(db, task_id, page, cfg, poi, item, result)
                continue
            seen_ids.add(pid)
            result = _merge_item(db, item, cfg.category, protected_fields)
            if result["action"] == "inserted":
                new += 1
            _write_crawl_item(db, task_id, page, cfg, poi, item, result)
        total += len(page.pois)
        try:
            db.commit()
        except IntegrityError as e:  # noqa: BLE001
            db.rollback()
            logger.warning("OSM 抓取本页写入冲突，已跳过: %s", e)

    def progress(payload):
        prog.update(
            progress=payload.get("progress"),
            step=payload.get("step"),
            items=payload.get("items"),
            log=payload.get("log"),
            total=total, new=new,
        )

    _, err = await osm_overpass.crawl_osm_pages(cfg, on_page, progress)
    if protected_fields is PROTECTION_UNAVAILABLE:
        err = (err + " | " if err else "") + PROTECTION_UNAVAILABLE_REASON
    return total, new, err


async def _crawl_baidu(db: Session, cfg: CrawlConfig,
                       prog: CrawlProgress) -> tuple[int, int, str]:
    """百度地图开放平台 Place v2 采集：拉取 → BD-09→GCJ-02 纠偏 → 统一清洗入库。"""
    total = 0
    new = 0
    seen_ids: set[str] = set()
    protected_fields = _resolve_protected_fields(db, cfg.category)
    task_id = _current_task_id()

    def on_page(page):
        nonlocal total, new
        if task_id is not None and is_cancelled(task_id):
            page.pois = []
            return
        for poi in page.pois:
            item = (_normalize_bank(poi) if cfg.category == "bank"
                    else _normalize_community(poi))
            pid = item["poi_id"]
            if not pid:
                result = {"action": "invalid", "changes": [],
                          "reason": "缺少 poi_id，清洗后无法识别该条目"}
                _item_stats()["invalid"] += 1
                _write_crawl_item(db, task_id, page, cfg, poi, item, result)
                continue
            if pid in seen_ids:
                result = {"action": "skipped", "changes": [],
                          "reason": "同批次内 poi_id 重复，已跳过"}
                _item_stats()["skipped"] += 1
                _write_crawl_item(db, task_id, page, cfg, poi, item, result)
                continue
            seen_ids.add(pid)
            result = _merge_item(db, item, cfg.category, protected_fields)
            if result["action"] == "inserted":
                new += 1
            _write_crawl_item(db, task_id, page, cfg, poi, item, result)
        total += len(page.pois)
        try:
            db.commit()
        except IntegrityError as e:  # noqa: BLE001
            db.rollback()
            logger.warning("百度地图抓取本页写入冲突，已跳过: %s", e)

    def progress(payload):
        prog.update(
            progress=payload.get("progress"),
            step=payload.get("step"),
            items=payload.get("items"),
            log=payload.get("log"),
            total=total, new=new,
        )

    _, err = await baidu_map.crawl_baidu_pages(cfg, on_page, progress)
    if protected_fields is PROTECTION_UNAVAILABLE:
        err = (err + " | " if err else "") + PROTECTION_UNAVAILABLE_REASON
    return total, new, err


async def _crawl_tianditu(db: Session, cfg: CrawlConfig,
                          prog: CrawlProgress) -> tuple[int, int, str]:
    """国家天地图 V2.0 采集：服务端调用 → CGCS2000→GCJ-02 纠偏 → 统一清洗入库。"""
    total = 0
    new = 0
    seen_ids: set[str] = set()
    protected_fields = _resolve_protected_fields(db, cfg.category)
    task_id = _current_task_id()

    def on_page(page):
        nonlocal total, new
        if task_id is not None and is_cancelled(task_id):
            page.pois = []
            return
        for poi in page.pois:
            item = (_normalize_bank(poi) if cfg.category == "bank"
                    else _normalize_community(poi))
            pid = item["poi_id"]
            if not pid:
                result = {"action": "invalid", "changes": [],
                          "reason": "缺少 poi_id，清洗后无法识别该条目"}
                _item_stats()["invalid"] += 1
                _write_crawl_item(db, task_id, page, cfg, poi, item, result)
                continue
            if pid in seen_ids:
                result = {"action": "skipped", "changes": [],
                          "reason": "同批次内 poi_id 重复，已跳过"}
                _item_stats()["skipped"] += 1
                _write_crawl_item(db, task_id, page, cfg, poi, item, result)
                continue
            seen_ids.add(pid)
            result = _merge_item(db, item, cfg.category, protected_fields)
            if result["action"] == "inserted":
                new += 1
            _write_crawl_item(db, task_id, page, cfg, poi, item, result)
        total += len(page.pois)
        try:
            db.commit()
        except IntegrityError as e:  # noqa: BLE001
            db.rollback()
            logger.warning("天地图抓取本页写入冲突，已跳过: %s", e)

    def progress(payload):
        prog.update(
            progress=payload.get("progress"),
            step=payload.get("step"),
            items=payload.get("items"),
            log=payload.get("log"),
            total=total, new=new,
        )

    _, err = await tianditu.crawl_tianditu_pages(cfg, on_page, progress)
    if protected_fields is PROTECTION_UNAVAILABLE:
        err = (err + " | " if err else "") + PROTECTION_UNAVAILABLE_REASON
    return total, new, err


def run_crawl(category: str, city: str | None = None, district: str | None = None,
              keyword: str | None = None, trigger_type: str = "manual",
              source: str = "amap", max_pages: int = 20,
              interval_ms: int = 1000, targets: list[str] | None = None,
              deep: bool = False) -> int:
    """同步入口：创建一个抓取任务并执行（供 API / 定时器调用）。

    ``source`` 选择数据源（amap / web / seed），``max_pages`` 与 ``interval_ms``
    是网页爬虫的可配置旋钮，``targets`` 可显式指定公开列表页。所有配置都会
    写进 crawl_tasks.config_json，界面上可逐项核对「本次到底爬了什么」。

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
        cfg = CrawlConfig(
            source=source, category=category, city=city,
            district=district or "", keyword=keyword or "",
            max_pages=max_pages, interval_ms=interval_ms,
            targets=list(targets or []), trigger_type=trigger_type, deep=deep,
        )
        # 配额冷却只约束官方 API：web（公开页面解析）与 seed（离线种子）根本不发
        # 高德请求，若一刀切挡掉，配额耗尽日连离线演示与网页合规采集都跑不了。
        remaining = _quota_block_remaining() if cfg.source == "amap" else 0.0
        if remaining:
            # 快速失败：明确告诉调用方「不是系统坏了，是外部配额用完了」，
            # 不再创建后台线程、不再消耗任何高德请求。此路径不启动线程，
            # 槽位交给下面的 finally 释放。
            db = SessionLocal()
            try:
                task = CrawlTask(
                    category=category, city=city, district=district or "",
                    keyword=keyword or "", trigger_type=trigger_type, status="failed",
                    source=cfg.source,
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
                source=cfg.source,
                source_label=(get_source(cfg.source).label
                              if get_source(cfg.source) else cfg.source),
                progress=0,
                current_step="任务已创建，等待抓取槽位",
                config_json=json.dumps(cfg.as_dict(), ensure_ascii=False),
                log_json="[]",
                items_json="[]",
            )
            db.add(task)
            db.commit()
            task_id = task.id
        finally:
            db.close()

        # 在独立线程里跑 asyncio 事件循环，避免阻塞 FastAPI
        def _execute():
            _db = SessionLocal()
            prog = None
            try:
                # 数据源 override 必须设在后台线程里：_current_source() 走
                # threading.local，这样任务表 / 版本表 / 每条 POI 的 source 才一致。
                _progress_local.source_override = cfg.source
                _progress_local.hook = None
                # 取消信号对应的 task_id 与逐条动作计数放在线程局部，供
                # _crawl_keyword / _crawl_web 的每页循环与 on_page 回调读取。
                _progress_local.task_id = task_id
                _progress_local.item_stats = _new_item_stats()
                prog = CrawlProgress(task_id, cfg)
                _progress_local.hook = prog

                total = 0
                new = 0
                errors: list[str] = []
                labels: list[str] = []
                quota_hit = False
                plan: list[tuple] = []

                if cfg.source == "web":
                    # 合规网页爬虫：逐页抓取，进度 / 抓取内容 / 合规检查日志实时回写
                    prog.update(step="正在合规预检（域名白名单 / robots.txt）",
                                log="开始网页采集：单线程串行，遵守 Crawl-delay，禁止暴力抓取")
                    total, new, web_err = asyncio.run(_crawl_web(_db, cfg, prog))
                    if web_err:
                        errors.append(web_err)
                    labels = [f"web:{cfg.category}:{t}" for t in
                              (cfg.targets or ["离线演示镜像"])]
                elif cfg.source == "osm":
                    # OpenStreetMap Overpass 零额度开源采集：支持全国任意城市，不消耗高德配额
                    prog.update(step=f"正在从 OpenStreetMap 采集 {city}（零高德配额）",
                                log=f"开始 OSM 开源采集：city={city} category={cfg.category}")
                    total, new, osm_err = asyncio.run(_crawl_osm(_db, cfg, prog))
                    if osm_err:
                        errors.append(osm_err)
                    labels = [f"osm:{city}:{cfg.category}"]
                elif cfg.source == "baidu":
                    # 百度地图开放平台 Place v2 采集：自动 BD-09 → GCJ-02 纠偏
                    prog.update(step=f"正在从百度地图开放平台采集 {city}…",
                                log=f"开始百度地图采集：city={city} category={cfg.category}")
                    total, new, baidu_err = asyncio.run(_crawl_baidu(_db, cfg, prog))
                    if baidu_err:
                        errors.append(baidu_err)
                    labels = [f"baidu:{city}:{cfg.category}"]
                elif cfg.source == "tianditu":
                    # 国家天地图官方 V2.0 采集：服务端调用 + CGCS2000 → GCJ-02 纠偏
                    prog.update(step=f"正在从国家天地图采集 {city}…",
                                log=f"开始国家天地图采集：city={city} category={cfg.category}")
                    total, new, tdt_err = asyncio.run(_crawl_tianditu(_db, cfg, prog))
                    if tdt_err:
                        errors.append(tdt_err)
                    labels = [f"tianditu:{city}:{cfg.category}"]
                else:
                    # 官方 API / 离线种子：原有抓取计划，保持零回归
                    # - 指定 keyword（反馈触发）→ 单次定向抓取
                    # - 指定 district（热点调度）→ 该区县全量抓取
                    # - 小区未指定区县 → 逐区县分别抓取，避免全城检索被中心城区挤占
                    if keyword:
                        plan = [(district, keyword, None)]
                    elif category == "bank":
                        # 深度全覆盖：深圳按区县逐一检索（单次检索约 250 条上限，
                        # 全城检索会被中心城区挤占，低密度区补不进来）
                        scopes = _bank_scopes(city, district, cfg.deep)
                        plan = [(d, kw, None) for d in scopes for kw in BANK_KEYWORDS]
                    else:
                        # 小区一直按区县拆分（type=120302 逐区县），
                        # 但只对深圳成立：其他城市没有 adcode 表，拆了也只是
                        # 重复跑 N 次城市级检索，白烧 N 倍配额。
                        scopes = _community_scopes(city, district)
                        plan = [(d, "", COMMUNITY_POI_TYPE) for d in scopes]

                    for done, (d, kw, poi_types) in enumerate(plan, start=1):
                        # 关键词之间也检查取消：命中即停止后续关键词，不再发请求
                        if is_cancelled(task_id):
                            break
                        label = f"{d or city}:{kw or poi_types}"
                        labels.append(label)
                        t, n, err = asyncio.run(
                            _crawl_keyword(_db, kw, city, category, district=d, poi_types=poi_types)
                        )
                        total += t
                        new += n
                        if err:
                            errors.append(f"{d or city}/{kw or poi_types}: {err}")
                        _db.commit()
                        prog.update(
                            progress=int(done * 100 / max(len(plan), 1)),
                            step=f"({done}/{len(plan)}) {d or city} · {kw or poi_types or '全城'}",
                            total=total, new=new,
                            log=f"完成 {label}：解析 {t} 条，新增 {n} 条",
                        )
                        if _is_quota_error(err):
                            # 日配额耗尽后继续跑剩下十几个关键词毫无意义，直接收尾
                            _mark_quota_exhausted()
                            quota_hit = True
                            break

                # 协作式取消：抓取循环感知到停止信号后已停止翻页，这里统一收尾。
                # 已按页 commit 的数据一律保留、不回滚；写一条脱敏日志、置
                # cancelled 状态、调用 finish 并失效地图缓存，随后跳过正常的
                # done / failed 回写与 DataVersion 记录（保留已入库数据即可）。
                if is_cancelled(task_id):
                    try:
                        _db.commit()
                    except Exception:  # noqa: BLE001
                        # 已入库数据按页提交过，这里只吞收尾冲突，绝不 rollback
                        pass
                    stats = _item_stats()
                    cancelled_task = _db.query(CrawlTask).filter(
                        CrawlTask.id == task_id).first()
                    if cancelled_task:
                        cancelled_task.status = "cancelled"
                        cancelled_task.cancelled_at = datetime.now(
                            timezone.utc).replace(tzinfo=None)
                        cancelled_task.progress = 100
                        cancelled_task.current_step = "已停止采集"
                        cancelled_task.total_count = total
                        cancelled_task.new_count = new
                        cancelled_task.updated_count = stats["updated"]
                        cancelled_task.skipped_count = stats["skipped"]
                        _db.commit()
                    if prog:
                        stop_log = (f"用户请求停止采集：已停止翻页；"
                                    f"已入库 {int(new)} 条保留，不回滚")
                        prog.update(total=total, new=new, log=redact_text(stop_log))
                        prog.finish("cancelled")
                    from app.services import map_cache
                    map_cache.invalidate_map_cache()
                    return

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
                            "seed_mode": _seed_mode(),
                            "source": cfg.source,
                            "crawl_config": cfg.as_dict(),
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
                    # 字段级融合命中数 / 人工锁定·停用·合规跳过数：从逐条明细累计
                    stats = _item_stats()
                    task.updated_count = stats["updated"]
                    task.skipped_count = stats["skipped"]
                    task.error = error_text
                    task.version_id = version.id
                    task.progress = 100
                    task.current_step = "任务失败" if failed else "抓取完成"
                    task.finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
                    _db.commit()
                if prog:
                    prog.finish("failed" if failed else "done", error_text)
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
                    source=_current_source(), category=category, city=city,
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
                if prog:
                    prog.finish("failed", safe)
                from app.services import map_cache
                map_cache.invalidate_map_cache()
            finally:
                # 清理线程局部进度钩子，避免同线程复用时污染下一次任务
                _progress_local.hook = None
                _progress_local.source_override = None
                _progress_local.task_id = None
                _progress_local.item_stats = None
                _db.close()

        def _run():
            # 全局串行：手动/定时/反馈触发的任务排队，避免并发叠加超过高德 QPS 限额
            try:
                with _crawl_lock:
                    _execute()
            finally:
                # 任务结束先注销停止信号，再归还槽位；两者都幂等、不抛异常，
                # 无论 done / failed / cancelled / 异常都不会泄漏注册表或槽位。
                unregister_cancel(task_id)
                _crawl_slots.release()

        # start() 前先标记槽位已转交，避免后台线程极快结束并释放后，
        # 主线程仍误判成「未转交」而重复 release；启动失败时再改回 False。
        # 线程启动前登记停止信号：取消接口拿到 task_id 后即可 set 事件。
        register_cancel(task_id)
        slot_transferred = True
        try:
            threading.Thread(target=_run, daemon=True).start()
        except Exception:
            slot_transferred = False
            unregister_cancel(task_id)
            raise
        return task_id
    finally:
        if not slot_transferred:
            _crawl_slots.release()


# ============ 界面可切换的「自动抓取」开关 ============
# 原先只能改 .env 的 SCHEDULE_CRAWL_ENABLED 并重启容器；老师要求「可手动
# 或自动触发，且有界面」，因此把开关落到 system_state，运营页 PUT 后 60 秒内
# 调度器即生效，重启也不丢失。库里没有记录时回退 .env 默认值。
SCHEDULE_STATE_KEY = "schedule_crawl_enabled"


def get_schedule_enabled() -> bool:
    """读取自动抓取开关；任何异常都回退环境变量，绝不阻断调度器。

    部署级硬闸门：``SCHEDULE_CRAWL_ENABLED=false``（如 HA 备副本、额度紧张时
    的全局关停）优先级高于界面开关。界面开关存在全局库里，若没有这道闸门，
    双副本会同时跑定时抓取，白白翻倍消耗配额并制造重复任务。
    """
    if not settings.SCHEDULE_CRAWL_ENABLED:
        return False
    db = None
    try:
        db = SessionLocal()
        row = db.get(SystemState, SCHEDULE_STATE_KEY)
        if row is None or not (row.value or "").strip():
            return bool(settings.SCHEDULE_CRAWL_ENABLED)
        return row.value.strip().lower() in ("1", "true", "yes", "on")
    except Exception as e:  # noqa: BLE001
        logger.warning("读取自动抓取开关失败，按环境变量处理: %s", _safe_error(e))
        return bool(settings.SCHEDULE_CRAWL_ENABLED)
    finally:
        try:
            if db is not None:
                db.close()
        except Exception:  # noqa: BLE001
            pass


def set_schedule_enabled(enabled: bool) -> bool:
    """持久化自动抓取开关，返回设置后的值。"""
    db = SessionLocal()
    try:
        row = db.get(SystemState, SCHEDULE_STATE_KEY)
        if row is None:
            db.add(SystemState(key=SCHEDULE_STATE_KEY,
                               value="true" if enabled else "false"))
        else:
            row.value = "true" if enabled else "false"
        db.commit()
        logger.info("自动抓取开关已设为 %s（界面操作，跨重启生效）", enabled)
        return enabled
    finally:
        db.close()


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


__all__ = [
    "AMAP_PAGE_SIZE", "AMAP_SEARCH_URL", "BANK_KEYWORDS", "COMMUNITY_KEYWORDS",
    "COMMUNITY_POI_TYPE", "DISTRICTS", "PROGRESS_ITEM_MAX", "PROGRESS_LOG_MAX",
    "PROTECTION_UNAVAILABLE", "PROTECTION_UNAVAILABLE_REASON", "QUOTA_BLOCK_KEY",
    "QUOTA_ERROR_MARKERS", "REQUEST_INTERVAL", "SCHEDULE_STATE_KEY", "SEED_FILE",
    "SHENZHEN_ADCODE", "SHENZHEN_ALIASES",
    "CrawlBusy", "CrawlProgress",
    "_CancelEvent", "_INTERNAL_FIELDS", "_PRICE_FIELDS", "_UNSET_PROTECTION",
    "_approved_bank_fields", "_cancel_events", "_cancel_registry_lock",
    "_clean_text", "_clean_value_text", "_clip", "_crawl_lock", "_crawl_slots",
    "_current_source", "_current_task_id", "_distance_m", "_find_cross_source",
    "_is_quota_error", "_item_stats", "_load_seed_pool", "_mark_quota_exhausted",
    "_merge_item", "_new_item_stats", "_normalize_bank", "_normalize_community",
    "_normalize_name", "_parse_business_hours", "_parse_district",
    "_persist_quota_block", "_progress_local", "_protected_fields",
    "_quota_block_remaining", "_raw_text", "_resolve_protected_fields",
    "_safe_error", "_search_scope", "_seed_mode", "_seed_search", "_to_float",
    "_upsert_bank", "_upsert_community", "_write_crawl_item",
    "get_schedule_enabled", "is_cancelled", "recover_interrupted_crawl_tasks",
    "register_cancel", "request_cancel", "restore_quota_block", "run_crawl",
    "set_schedule_enabled", "unregister_cancel",
]
