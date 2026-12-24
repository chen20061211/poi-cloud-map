"""POI 多维度查询服务（赛题四）。

提供：
- 列表查询（筛选 / 排序 / 分页）
- 地图查询（按城市/区县返回全部坐标点）
- 组合关联查询（小区周边银行 / 银行服务范围内小区）
- 统计图表数据（银行密度、小区价格分布）
"""
import hashlib
import logging
import math
import queue
import threading
from datetime import timezone

from sqlalchemy import case, func, or_, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.redaction import redact_value
from app.models.poi import Bank, Community, DataVersion, QueryLog

logger = logging.getLogger(__name__)

# 只读接口的硬上限：即使调用方不传 limit，也不会把几十万行一次性序列化返回。
MAP_HARD_LIMIT = 5000          # /poi/map 每类最多点数（正常全量 4599 点 = 银行 2423 + 小区 2176，2026-12-07 实测，留余量）
BOUNDS_PER_LAYER_LIMIT = 500  # 框选查询每类最多点数
NEARBY_RESULT_LIMIT = 200     # 周边查询最多返回点数

# 查询日志是「观察性」写入，不应让每个 GET 都同步 commit 一次数据库事务。
# 单个常驻 daemon 线程 + 有界队列：不阻塞业务请求、不阻塞进程退出、
# 队列满时直接丢弃日志（热点统计可以丢，接口延迟不能涨）。
_LOG_QUEUE: "queue.Queue[dict | None]" = queue.Queue(maxsize=1000)
_log_worker_started = False
_log_worker_lock = threading.Lock()
# 队列满丢弃的累计条数（P2）：此前满了只记一条 debug，热点统计丢数完全不可见。
# 每次丢弃都累加；第 1 条与之后每满 100 条记一条 warning，便于从日志发现
# 「查询日志长期丢失」而不至于每条丢弃都刷屏。
_LOG_DROPPED_COUNT = 0


def _log_worker() -> None:
    while True:
        payload = _LOG_QUEUE.get()
        try:
            if payload is None:
                return
            _write_query_log_async(payload)
        finally:
            _LOG_QUEUE.task_done()


def _ensure_log_worker() -> None:
    global _log_worker_started
    if _log_worker_started:
        return
    with _log_worker_lock:
        if not _log_worker_started:
            threading.Thread(target=_log_worker, name="query-log", daemon=True).start()
            _log_worker_started = True

# PostGIS 空间索引是否就绪：由 main._ensure_postgis() 启动时设置。
# True 时附近查询走 ST_DWithin + GiST 索引（毫秒级、球面距离精确）；
# False（扩展不可用的精简镜像）时自动回退到 Python Haversine，接口永远可用。
POSTGIS_READY = False

# 排序字段白名单：避免 getattr() 取到 metadata / __table__ 等非列属性导致 500，
# 同时把可按业务字段排序的能力明确写进接口契约。
BANK_SORTABLE = {"id", "name", "district", "bank_type", "created_at", "updated_at"}
COMMUNITY_SORTABLE = {
    "id", "name", "district", "built_year", "avg_price",
    "property_fee", "created_at", "updated_at",
}


def _city_names(city: str) -> tuple[str, ...]:
    """城市名兼容写法：高德入库为「深圳市」，前端常传「深圳」。

    两种写法都纳入匹配，避免地图/统计因少一个字返回空集。
    """
    c = (city or "").strip()
    if not c:
        return ()
    return (c, c[:-1]) if c.endswith("市") else (c, c + "市")


def _sort_column(model, sort_by: str, allowed: set[str], default):
    """只在白名单内解析排序列，非法值静默回退到主键排序。"""
    if sort_by not in allowed:
        return default
    col = getattr(model, sort_by, None)
    return col if col is not None else default


def _haversine(lng1: float, lat1: float, lng2: float, lat2: float) -> float:
    """计算两点球面距离（米）。"""
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    a = min(1.0, max(0.0, a))
    return 2 * r * math.asin(math.sqrt(a))


def _clip(value, n: int) -> str:
    """按列宽裁剪字符串：district / city 是 varchar(64)，超长输入会触发 500。"""
    return str(value or "")[:n]


def _escape_like(value: str) -> str:
    """转义 ILIKE 通配符：用户输入的 % / _ 必须按字面匹配，不能被当成通配。

    反斜杠本身也要先转义，否则转义符会被 SQL 当成普通字符吃掉。
    """
    return str(value or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _like_contains(column, value: str):
    """构造带 escape 的模糊匹配条件。"""
    return column.ilike(f"%{_escape_like(value)}%", escape="\\")


def _visible(q, model):
    """公共查询默认隐藏离线种子数据（source=seed）。

    种子模式（SEED_CRAWL_MODE=true）用于在配额耗尽时确定性演示
    「反馈 → 审核 → 重抓 → 入库」，此时种子点位允许出现在地图 / 列表 / 统计里；
    一旦关掉种子模式，它们必须立刻从公共查询消失，避免演示数据混进真实数据。
    NULL 视为历史真实数据（早期入库的行没有写 source）。
    """
    if settings.SEED_CRAWL_MODE:
        return q
    return q.filter(or_(model.source.is_(None), model.source != "seed"))


def _write_query_log(db: Session, payload: dict) -> None:
    try:
        db.add(QueryLog(**payload))
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()


def _write_query_log_async(payload: dict) -> None:
    s = SessionLocal()
    try:
        _write_query_log(s, payload)
    except Exception as exc:  # noqa: BLE001
        logger.debug("异步查询日志写入失败：%s", exc)
    finally:
        s.close()


def _log_query(db: Session, query_type: str, keyword: str, city: str,
               district: str, filters: dict, result_count: int):
    """记录用户查询行为（用于优化抓取策略）。

    PostgreSQL 下提交到后台线程池用独立 Session 写入，GET 请求不再等待一次
    INSERT+COMMIT；任何写入失败都只是影响热点统计，绝不影响业务响应。
    """
    global _LOG_DROPPED_COUNT
    payload = {
        "query_type": _clip(query_type, 32),
        "keyword": _clip(keyword, 2000),
        "city": _clip(city, 64),
        "district": _clip(district, 64),
        "filters": filters or {},
        "result_count": int(result_count or 0),
    }
    # 以「本次请求 Session 的实际方言」判断：本地单测用 SQLite/MagicMock，
    # 保持同步写入便于断言；线上 PostgreSQL 才走后台队列，且不再依据全局
    # engine 猜测，避免测试进程里误连不存在的数据库。
    try:
        dialect = getattr(getattr(db.get_bind(), "dialect", None), "name", "")
        if dialect != "postgresql":
            _write_query_log(db, payload)
            return
        _ensure_log_worker()
        _LOG_QUEUE.put_nowait(payload)
    except queue.Full:
        # P2：队列满的丢弃必须可见：只记 debug 等于静默丢热点统计。
        # 累计计数 + 第 1 条 / 每满 100 条记 warning（不逐条刷屏）。
        _LOG_DROPPED_COUNT += 1
        if _LOG_DROPPED_COUNT == 1 or _LOG_DROPPED_COUNT % 100 == 0:
            logger.warning(
                "查询日志队列已满，丢弃一条（累计丢弃 %d 条，不影响业务响应；"
                "持续出现说明日志写入跟不上查询量，需排查 _write_query_log_async)",
                _LOG_DROPPED_COUNT,
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug("查询日志调度失败：%s", exc)


def iso_utc(dt) -> str | None:
    """统一输出带 UTC 时区标记的 ISO 时间。

    数据库里存的是 datetime.utcnow() 产生的 naive UTC 时间，直接 isoformat()
    不带时区信息，浏览器会按本地时区解析，导致管理端显示比实际早 8 小时。
    这里补上 Z 后缀明确标记为 UTC，由前端按本地时区渲染。
    """
    if not dt:
        return None
    if dt.tzinfo is None:
        return dt.isoformat() + "Z"
    return dt.astimezone(timezone.utc).isoformat()


# ============ 声明式序列化表 ============
# 四套结构（列表详情 / 地图轻量）此前是四个手写 dict 字面量，字段清单靠人工
# 同步：加一个字段要改四处，漏一处就是「列表有、地图没有」的静默不一致。
# 这里把「输出哪些字段、按什么顺序、哪些要转换」拆成两张表，四个函数共用同一
# 套投影逻辑，api/schemas.py 里手抄的第三份也能直接对着这张表核对。
#
# 顺序会体现在 JSON 文本里（前端快照 / 文档对照），所以与旧实现逐字保持一致；
# 值的类型也完全不变：JSONB 兜底成 []、时间统一 iso_utc、可空字段原样透传。
BANK_FIELDS = (
    "id", "poi_id", "name", "address", "province", "city",
    "district", "lng", "lat", "bank_type", "service_type",
    "business_hours", "phone", "tags", "source", "version_id", "is_active",
    # 乐观锁版本号：编辑抽屉提交时回传 expected_revision，防两人并发改互相覆盖
    "revision", "created_at", "updated_at",
)
BANK_CONVERTERS = {
    "tags": lambda v: v or [],
    # 兜底 1：兼容旧库补列前的对象与单测里的轻量桩对象（缺列时取到 None）
    "revision": lambda v: v or 1,
    "created_at": iso_utc,
    "updated_at": iso_utc,
}

COMMUNITY_FIELDS = (
    "id", "poi_id", "name", "address", "province", "city",
    "district", "lng", "lat", "built_year", "avg_price",
    # 估价区间与可信度：estimated 行有值，user_verified 真值行为 NULL
    "price_low", "price_high", "confidence",
    "property_fee", "facilities", "source",
    # 房价来源追溯：实采价带数据期 / 来源页 / 样本数，估算与人工核实行为空
    "price_origin", "price_as_of", "price_ref_url", "price_sample_count",
    "version_id", "is_active", "revision", "created_at", "updated_at",
)
COMMUNITY_CONVERTERS = {
    "facilities": lambda v: v or [],
    "price_origin": lambda v: v or "",
    "price_as_of": lambda v: v or "",
    "price_ref_url": lambda v: v or "",
    "price_sample_count": lambda v: v or 0,
    "revision": lambda v: v or 1,
    "created_at": iso_utc,
    "updated_at": iso_utc,
}

# 地图/框选用轻量结构（含弹窗需要的服务类型与营业时间）
MAP_BANK_FIELDS = (
    "id", "name", "lng", "lat",
    "bank_type", "address", "district", "phone",
    "service_type", "business_hours",
)
MAP_BANK_CONVERTERS = {}

# 地图轻量小区（含弹窗需要的均价、估价区间、年代、物业费、配套类别）
MAP_COMMUNITY_FIELDS = (
    "id", "name", "lng", "lat",
    "avg_price", "built_year",
    "price_low", "price_high", "confidence",
    "property_fee", "facility_types", "district", "address", "source",
    "price_origin", "price_as_of", "price_ref_url", "price_sample_count",
)
MAP_COMMUNITY_CONVERTERS = {
    "price_origin": lambda v: v or "",
    "price_as_of": lambda v: v or "",
    "price_ref_url": lambda v: v or "",
    "price_sample_count": lambda v: v or 0,
}


def _facility_types(c: Community) -> list[str]:
    """从 facilities 中提炼去重后的配套类别（医院/商场/地铁…），供弹窗摘要展示。

    完整 facilities 带名称与距离，逐条塞进地图响应会让点位接口体积翻几倍；
    这里只返回类别名，列表页/详情可再取完整数据。
    """
    types = set()
    for f in c.facilities or []:
        if isinstance(f, dict):
            t = f.get("type") or f.get("category")
            if t:
                types.add(str(t))
    return sorted(types)


# 由对象本身算出来的派生字段（不是 getattr 能拿到的列），仍按声明顺序插入，
# 避免像 facility_types 这样的字段因为「有特殊处理」被挪到字典末尾。
MAP_COMMUNITY_DERIVED = {
    "facility_types": _facility_types,
}


def _project(obj, fields: tuple[str, ...], converters: dict,
             derived: dict | None = None) -> dict:
    """按字段表把 ORM 对象投影成普通 dict。

    缺失属性统一取 None（不用 getattr 的 default 参数逐字段兜底），
    转换函数负责把 None 还原成该字段的历史默认值（[] / "" / 0 / 1）。
    """
    out = {}
    for key in fields:
        if derived and key in derived:
            value = derived[key](obj)
        else:
            value = getattr(obj, key, None)
        conv = converters.get(key)
        out[key] = conv(value) if conv else value
    return out


def _bank_to_dict(b: Bank) -> dict:
    """显式序列化银行 POI。

    必须先把 ORM 对象转成普通 dict 再记录查询日志：_log_query 内的
    db.commit() 会按 expire_on_commit=True 使 Session 中所有实例过期，
    若直接返回 ORM 对象，FastAPI 序列化时字段已被清空，接口会返回 [{},{}]
    （前端列表页表现为空白行）。显式序列化同时可控制字段、避免暴露内部状态。
    """
    return _project(b, BANK_FIELDS, BANK_CONVERTERS)


def _community_to_dict(c: Community) -> dict:
    """显式序列化小区 POI（原因同 _bank_to_dict）。"""
    return _project(c, COMMUNITY_FIELDS, COMMUNITY_CONVERTERS)


def _map_bank(b: Bank) -> dict:
    """地图/框选用轻量银行结构（字段表见 MAP_BANK_FIELDS）。"""
    return _project(b, MAP_BANK_FIELDS, MAP_BANK_CONVERTERS)


def _map_community(c: Community) -> dict:
    """地图/框选用轻量小区结构（字段表见 MAP_COMMUNITY_FIELDS）。"""
    return _project(c, MAP_COMMUNITY_FIELDS, MAP_COMMUNITY_CONVERTERS,
                    MAP_COMMUNITY_DERIVED)


def _enrich_nearby(db: Session, model, serializer, items: list[dict]) -> list[dict]:
    """周边列表补齐「点名称看详情」所需的字段。

    空间查询只 SELECT 距离与展示摘要（PostGIS 分支刻意不把 JSONB 配套整包拉出来），
    这里按 id 一次 IN 查询取回 ORM 对象，合并地图弹窗同款轻量结构：
    小区拿到估价区间 / 可信度 / 物业费 / 配套类别 / 区县，银行拿到营业时间 / 区县。
    合并顺序为「详情在前、距离结果在后」，保证 distance 与空间查询的原值不被覆盖。
    """
    ids = [x["id"] for x in items]
    if not ids:
        return items
    rows = db.query(model).filter(model.id.in_(ids)).all()
    detail = {r.id: serializer(r) for r in rows}
    return [{**detail.get(x["id"], {}), **x} for x in items]


def list_banks(db: Session, city: str | None = None, district: str | None = None,
               bank_type: str | None = None, keyword: str | None = None,
               page: int = 1, page_size: int = 20, sort_by: str = "id",
               order: str = "asc", *, log_query: bool = True,
               has_phone: bool = False, has_hours: bool = False,
               source: str | None = None, with_total: bool = True) -> dict:
    """银行列表查询。

    ``log_query=False`` 供「一句话查」复用：它自己写一条 query_type='ask' 的日志，
    避免同一次请求在 query_logs 里留两条重复记录、把热点统计算成两倍。

    ``with_total=False``（P2）：翻页时总数不变，跳过 ``COUNT(*)``，返回
    ``total=-1`` 表示「沿用调用方上次拿到的总数」；默认 True 保持旧行为。
    首屏未满一页时即使 ``with_total=True`` 也不发 COUNT（见下）。
    """
    q = _visible(db.query(Bank).filter(Bank.is_active.is_(True)), Bank)
    if city:
        q = q.filter(Bank.city.in_(_city_names(city)))
    if district:
        q = q.filter(Bank.district == district)
    if bank_type:
        q = q.filter(_like_contains(Bank.bank_type, bank_type))
    if source and source.strip():
        q = q.filter(Bank.source == source.strip())
    if has_phone:
        q = q.filter(Bank.phone.isnot(None), Bank.phone != "")
    if has_hours:
        q = q.filter(Bank.business_hours.isnot(None), Bank.business_hours != "")
    if keyword:
        # 名称或地址都参与匹配：用户往往只知道「XX路XX号」，不一定记得网点名
        q = q.filter(or_(_like_contains(Bank.name, keyword),
                         _like_contains(Bank.address, keyword)))

    sort_col = _sort_column(Bank, sort_by, BANK_SORTABLE, Bank.id)
    primary_order = sort_col.desc().nullslast() if order == "desc" else sort_col.asc().nullslast()
    if sort_col is not Bank.id:
        q = q.order_by(primary_order, Bank.id.asc())
    else:
        q = q.order_by(primary_order)
    # 先转 dict：随后的 _log_query 会 commit 并使 ORM 实例过期
    rows = q.offset((page - 1) * page_size).limit(page_size).all()
    # 首屏未满一页时可直接得出总数，省去一次全表/索引 COUNT(*)
    if not with_total:
        total = -1
    else:
        total = len(rows) if (page == 1 and len(rows) < page_size) else q.count()
    items = [_bank_to_dict(b) for b in rows]

    if log_query:
        _log_query(db, "list", keyword or "", city or "", district or "",
                   {"bank_type": bank_type}, total if total >= 0 else len(rows))
    return {"total": total, "page": page, "page_size": page_size, "items": items}


def list_communities(db: Session, city: str | None = None, district: str | None = None,
                     price_min: float | None = None, price_max: float | None = None,
                     year_min: int | None = None, year_max: int | None = None,
                     keyword: str | None = None, page: int = 1, page_size: int = 20,
                     sort_by: str = "id", order: str = "asc",
                     *, log_query: bool = True,
                     source: str | None = None, with_total: bool = True) -> dict:
    """小区列表查询，支持价格范围、建成年代与数据来源筛选（``log_query`` 语义同 list_banks）。

    ``with_total`` 语义同 :func:`list_banks`：``False`` 时跳过 ``COUNT(*)``、
    返回 ``total=-1``（调用方沿用同筛选上次的总数）。
    """
    q = _visible(db.query(Community).filter(Community.is_active.is_(True)), Community)
    if city:
        q = q.filter(Community.city.in_(_city_names(city)))
    if district:
        q = q.filter(Community.district == district)
    if source and source.strip():
        q = q.filter(Community.source == source.strip())
    if price_min is not None:
        q = q.filter(Community.avg_price >= price_min)
    if price_max is not None:
        q = q.filter(Community.avg_price <= price_max)
    if year_min is not None:
        q = q.filter(Community.built_year >= year_min)
    if year_max is not None:
        q = q.filter(Community.built_year <= year_max)
    if keyword:
        # 名称或地址都参与匹配（同 list_banks）
        q = q.filter(or_(_like_contains(Community.name, keyword),
                         _like_contains(Community.address, keyword)))

    sort_col = _sort_column(Community, sort_by, COMMUNITY_SORTABLE, Community.id)
    primary_order = sort_col.desc().nullslast() if order == "desc" else sort_col.asc().nullslast()
    if sort_col is not Community.id:
        q = q.order_by(primary_order, Community.id.asc())
    else:
        q = q.order_by(primary_order)
    # 先转 dict：随后的 _log_query 会 commit 并使 ORM 实例过期
    rows = q.offset((page - 1) * page_size).limit(page_size).all()
    # 首屏未满一页时可直接得出总数，省去一次全表/索引 COUNT(*)
    if not with_total:
        total = -1
    else:
        total = len(rows) if (page == 1 and len(rows) < page_size) else q.count()
    items = [_community_to_dict(c) for c in rows]

    if log_query:
        _log_query(db, "list", keyword or "", city or "", district or "",
                   {"price_min": price_min, "price_max": price_max},
                   total if total >= 0 else len(rows))
    return {"total": total, "page": page, "page_size": page_size, "items": items}


def map_payload_fingerprint(city: str | None = None, district: str | None = None,
                            layers: list[str] | tuple[str, ...] | None = None,
                            limit: int | None = None,
                            per_district: int | None = None,
                            version_id: int = 0, *,
                            min_lng: float | None = None,
                            min_lat: float | None = None,
                            max_lng: float | None = None,
                            max_lat: float | None = None) -> str:
    """地图响应的**载荷指纹**：只由「数据版本 + 查询维度 + 硬限制」算出。

    为什么用版本号而不是 payload 摘要：
    - 全量地图响应约 1.3MB / 4599 点，``sha256(json.dumps(payload))`` 每次
      请求都要把整棵 dict 重新序列化一遍，官方量级 2~6ms、GC 压力更大；
      而 ETag 只需要「内容变了就变」，不需要知道内容长什么样。
    - 所有会改变点位集合的写路径（抓取入库、审核回写、房产预估、人工编辑、
      房价采集）都会往 ``data_versions`` 写一条新记录，且写完后主动
      ``map_cache.invalidate_map_cache()``。因此「最新版本 id」是这些写入的
      单调计数器：版本变了，数据必然可能变了。
    - 查询参数（city / district / layers / 视野 / limit / per_district）与
      硬限制 ``MAP_HARD_LIMIT``、种子模式开关都会改变结果集，必须进指纹，
      否则不同图层的响应会共用同一个 ETag（历史上就出过「点了小区图层
      一个点都不显示」的缓存串用事故）。

    取舍：版本号只保证「有写入就会变」，不保证「没写入就一定没变」——
    但本项目所有主表变更都经上述服务并写 data_versions，没有绕过版本号的
    直写路径；这是用极小的计算量换来「陈旧窗口 = 0」的合理折中。

    返回 32 位十六进制短串（128 bit），碰撞概率可忽略且足够短。
    """
    parts = [
        f"v{int(version_id or 0)}",
        f"seed{int(bool(settings.SEED_CRAWL_MODE))}",
        city or "", district or "",
        ",".join(sorted(layers or ("bank", "community"))),
        str(MAP_HARD_LIMIT),
        *(("-" if v is None else f"{v:.6f}" if isinstance(v, float) else str(v))
          for v in (min_lng, min_lat, max_lng, max_lat, limit, per_district)),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


def map_points_fingerprint(db: Session, city: str | None = None,
                           district: str | None = None,
                           layers: list[str] | None = None,
                           min_lng: float | None = None,
                           min_lat: float | None = None,
                           max_lng: float | None = None,
                           max_lat: float | None = None,
                           limit: int | None = None,
                           per_district: int | None = None) -> str:
    """只取地图指纹、不取全量载荷：一次 ``max(id)`` 标量查询，不查点位。

    供 ETag / If-None-Match 比对用：调用方可以先拿指纹判 304，命中就不必
    再去构造（或反序列化）1MB 级的 payload。
    """
    return map_payload_fingerprint(
        city, district, layers, limit, per_district, _latest_version_id(db),
        min_lng=min_lng, min_lat=min_lat, max_lng=max_lng, max_lat=max_lat,
    )


def map_points_with_fingerprint(db: Session, city: str | None = None,
                                district: str | None = None,
                                layers: list[str] | None = None,
                                min_lng: float | None = None,
                                min_lat: float | None = None,
                                max_lng: float | None = None,
                                max_lat: float | None = None,
                                limit: int | None = None,
                                per_district: int | None = None
                                ) -> tuple[str, dict]:
    """返回 ``(fingerprint, payload)``：一次调用同时拿到载荷与它对应的指纹。

    全量模式命中进程内缓存时，指纹随缓存键一起存取（见下方 cache_key 末位），
    因此命中路径不查库、不序列化，直接返回内存里的 dict。
    """
    layers = layers or ["bank", "community"]
    has_bounds = all(v is not None for v in (min_lng, min_lat, max_lng, max_lat))
    result = {"banks": [], "communities": []}

    # 仅对「全量、无裁剪」的最常见调用做缓存（视野裁剪/抽稀结果随参数变化，不适合缓存）
    is_full = not has_bounds and not limit and not per_district and not district
    # 缓存键必须包含查询维度：早期只用版本号，导致先请求 layers=bank 的结果
    # （communities 为空）被随后 layers=community 命中，表现为「点了小区图层
    # 却一个点都不出现」。city 同样参与区分，避免跨城市结果串用。
    # 末位是新加的载荷指纹：缓存条目因此自带「这份 payload 对应哪个 ETag」，
    # 命中后调用方无需再算摘要就能直接比对 If-None-Match。
    version = _latest_version_id(db)
    fingerprint = map_payload_fingerprint(
        city, district, layers, limit, per_district, version,
        min_lng=min_lng, min_lat=min_lat, max_lng=max_lng, max_lat=max_lat,
    )
    cache_key = None
    if is_full:
        from app.services import map_cache
        cache_key = (version, city or "", tuple(sorted(layers)),
                     bool(settings.SEED_CRAWL_MODE), fingerprint)
        cached = map_cache.get_map_cache(cache_key)
        if cached is not None:
            return fingerprint, cached

    if "bank" in layers:
        q = _visible(db.query(Bank).filter(Bank.is_active.is_(True)), Bank)
        if city:
            q = q.filter(Bank.city.in_(_city_names(city)))
        if district:
            q = q.filter(Bank.district == district)
        if has_bounds:
            q = q.filter(
                Bank.lng >= min_lng, Bank.lng <= max_lng,
                Bank.lat >= min_lat, Bank.lat <= max_lat,
            )
        q = q.order_by(_bank_rank().desc(), Bank.id.asc())
        rows = _map_rows(db, q, Bank, _bank_rank(), limit=limit, per_district=per_district)
        if per_district:
            rows = _top_per_district(rows, per_district, key=lambda b: b.district)
        if limit:
            rows = rows[:limit]
        rows = rows[:MAP_HARD_LIMIT]
        result["banks"] = [_map_bank(b) for b in rows]

    if "community" in layers:
        q = _visible(db.query(Community).filter(Community.is_active.is_(True)), Community)
        if city:
            q = q.filter(Community.city.in_(_city_names(city)))
        if district:
            q = q.filter(Community.district == district)
        if has_bounds:
            q = q.filter(
                Community.lng >= min_lng, Community.lng <= max_lng,
                Community.lat >= min_lat, Community.lat <= max_lat,
            )
        q = q.order_by(_community_rank().desc(), Community.id.asc())
        rows = _map_rows(db, q, Community, _community_rank(), limit=limit, per_district=per_district)
        if per_district:
            rows = _top_per_district(rows, per_district, key=lambda c: c.district)
        if limit:
            rows = rows[:limit]
        rows = rows[:MAP_HARD_LIMIT]
        result["communities"] = [_map_community(c) for c in rows]

    if is_full and cache_key is not None:
        from app.services import map_cache
        map_cache.set_map_cache(cache_key, result)

    return fingerprint, result


def map_points(db: Session, city: str | None = None, district: str | None = None,
               layers: list[str] | None = None,
               min_lng: float | None = None, min_lat: float | None = None,
               max_lng: float | None = None, max_lat: float | None = None,
               limit: int | None = None,
               per_district: int | None = None) -> dict:
    """地图查询：返回银行/小区的坐标点，供前端标注。

    支持「视野裁剪 + 重要度抽稀」，用于低缩放级别下避免一次性渲染成千上万个
    Marker 导致卡顿：
    - 传 min_lng/min_lat/max_lng/max_lat 时只返回落在该矩形视野内的点；
    - 传 per_district 时，按「区县(district)」分组，每组只取重要度最高的前 N 个，
      参考高德地图「市级视图每区只露几个代表点」的设计；
    - 传 limit 时作为每类返回条数的硬上限兜底。
    重要度：小区按均价降序（价格高=大/高端小区优先），银行按网点层级
    （总行>分行>支行>ATM）优先。未传任何裁剪参数时保持原有全量返回行为。

    缓存策略：全量模式（无视野裁剪/抽稀）命中进程内缓存，键为 data_versions
    最新 id —— 抓取/审核/预估都会写该表，变更即失效；命中后跳过查询与序列化，
    4599 点的全量响应由「首次查库 + 序列化」降为「内存直接返回」。

    签名与返回结构保持不变（调用方仍拿 ``{"banks": [...], "communities": [...]}``）；
    需要同时拿 ETag 指纹时改用 :func:`map_points_with_fingerprint`。
    """
    _fingerprint, payload = map_points_with_fingerprint(
        db, city, district, layers, min_lng, min_lat, max_lng, max_lat,
        limit, per_district,
    )
    return payload


def _latest_version_id(db: Session) -> int:
    """取 data_versions 最新 id 作缓存指纹：无版本记录时为 0。"""
    latest = db.query(func.max(DataVersion.id)).scalar()
    return int(latest) if latest is not None else 0


def get_latest_version_id(db: Session) -> int:
    """公共接口：获取最新数据版本号（用于 ETag 生成）。"""
    return _latest_version_id(db)


def _map_rows(db: Session, q, model, rank_expr, *, limit, per_district):
    """地图分支取行：把 ``limit`` / ``per_district`` 下推到 SQL（P1-7）。

    - 只有 ``limit``（或无裁剪）：``ORDER BY 重要度 LIMIT n``，不再
      ``.all()`` 全表拉回内存再切片；
    - ``per_district``：窗口函数 ``ROW_NUMBER() OVER (PARTITION BY district
      ORDER BY 重要度)`` 在库内每区县取前 N，再按重要度排序返回；调用方
      的内存 ``_top_per_district`` 切片仍保留作兜底，语义不变。
      窗口函数在 PostgreSQL 与现代 SQLite 上都支持；执行失败时回滚
      后回退旧的全量拉取 + 内存切片路径（接口不 500）。
    """
    if per_district:
        try:
            rn = func.row_number().over(
                partition_by=model.district,
                order_by=(rank_expr.desc(), model.id.asc()),
            ).label("rn")
            subq = q.with_entities(model, rn, rank_expr.label("rnk")).subquery()
            return (db.query(model).select_entity_from(subq)
                    .filter(subq.c.rn <= int(per_district))
                    .order_by(subq.c.rnk.desc(), subq.c.id.asc())
                    .limit(MAP_HARD_LIMIT).all())
        except Exception as exc:  # noqa: BLE001
            logger.warning("地图 per_district 窗口查询失败，回退内存切片: %s", exc)
            db.rollback()
    sql_limit = MAP_HARD_LIMIT
    if limit:
        sql_limit = min(int(limit), MAP_HARD_LIMIT)
    return q.limit(sql_limit).all()


def _top_per_district(rows: list, n: int, key) -> list:
    """已按重要度排序的行里，按区县分组各取前 n 个，合并后保持原顺序稳定。

    rows 必须先按重要度降序排好，这里只是「每组取前 n」，不会改变组内优先级。
    """
    if not rows or n <= 0:
        return rows
    seen: dict[str, int] = {}
    out: list = []
    for r in rows:
        k = key(r) or ""
        if seen.get(k, 0) < n:
            seen[k] = seen.get(k, 0) + 1
            out.append(r)
    return out


def _bank_rank():
    """银行网点重要度：总行>分行>支行>其它，用 CASE 转数值便于排序。

    层级越高越「大」，在低缩放级别（视野大）时优先展示代表性强的大网点。
    """
    return case(
        (Bank.name.ilike("%总行%"), 4),
        (Bank.name.ilike("%分行%"), 3),
        (Bank.name.ilike("%支行%"), 2),
        (Bank.name.ilike("%营业厅%"), 2),
        else_=1,
    )


def _community_rank():
    """小区重要度：均价越高越优先（大/高端小区），无均价的排最后。"""
    return func.coalesce(Community.avg_price, 0)


def points_in_bounds(db: Session, min_lng: float, min_lat: float,
                     max_lng: float, max_lat: float,
                     layers: list[str] | None = None) -> dict:
    """框选查询：返回落在指定经纬度矩形范围内的银行 / 小区。

    供地图「鼠标框选」使用：用户在地图上拉一个矩形，系统返回矩形内全部 POI，
    前端据此高亮点位并列表展示。坐标与高德 GCJ-02 一致，直接比较经纬度即可。
    """
    layers = layers or ["bank", "community"]
    # 用户可能框住整个深圳：不设上限会一次性序列化 4599 个点并写巨大响应体。
    # 每类最多取 cap+1 条用于判断是否截断，实际只返回 cap 条（按距离主表 id 稳定排序）。
    cap = BOUNDS_PER_LAYER_LIMIT
    result = {"banks": [], "communities": [], "count": 0, "truncated": False}
    if "bank" in layers:
        q = _visible(db.query(Bank).filter(
            Bank.is_active.is_(True),
            Bank.lng >= min_lng, Bank.lng <= max_lng,
            Bank.lat >= min_lat, Bank.lat <= max_lat,
        ), Bank).order_by(Bank.id).limit(cap + 1).all()
        result["banks"] = [_map_bank(b) for b in q[:cap]]
        if len(q) > cap:
            result["truncated"] = True
    if "community" in layers:
        q = _visible(db.query(Community).filter(
            Community.is_active.is_(True),
            Community.lng >= min_lng, Community.lng <= max_lng,
            Community.lat >= min_lat, Community.lat <= max_lat,
        ), Community).order_by(Community.id).limit(cap + 1).all()
        result["communities"] = [_map_community(c) for c in q[:cap]]
        if len(q) > cap:
            result["truncated"] = True
    result["count"] = len(result["banks"]) + len(result["communities"])
    _log_query(db, "box", "", "", "",
               {"min_lng": min_lng, "min_lat": min_lat,
                "max_lng": max_lng, "max_lat": max_lat,
                "truncated": result["truncated"]}, result["count"])
    return result


def _site_assess_postgis(db: Session, lng: float, lat: float, radius: int, cap: int):
    """PostGIS 分支：ST_DWithin + geography GiST 索引筛选，数据库内 ST_Distance 排序。

    与 banks_near_community 保持同一架构：SQL 只取 id + 距离，随后用 _enrich_nearby
    按 id 批量补齐弹窗字段，避免把 JSONB 配套整包拉出来。返回 None 表示本环境不支持。
    """
    if not POSTGIS_READY:
        return None
    seed_cond = "" if settings.SEED_CRAWL_MODE else "(source IS NULL OR source <> 'seed') AND "
    point = "ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography"
    params = {"lng": lng, "lat": lat, "radius": radius, "cap": cap + 1}

    try:
        bank_rows = db.execute(text(
            "SELECT id, ST_Distance(location, " + point + ") AS dist "
            "FROM banks WHERE is_active IS TRUE AND " + seed_cond +
            "ST_DWithin(location, " + point + ", :radius) "
            "ORDER BY dist LIMIT :cap"
        ), params).fetchall()
        comm_rows = db.execute(text(
            "SELECT id, ST_Distance(location, " + point + ") AS dist "
            "FROM communities WHERE is_active IS TRUE AND " + seed_cond +
            "ST_DWithin(location, " + point + ", :radius) "
            "ORDER BY dist LIMIT :cap"
        ), params).fetchall()
    except Exception as exc:  # PostGIS 运行期异常：降级到 Haversine，不让测算接口 500
        logger.warning("site-assess PostGIS 查询失败，降级 Haversine: %s", exc)
        return None

    banks_scored = [{"id": r.id, "distance": round(r.dist, 1)} for r in bank_rows]
    comms_scored = [{"id": r.id, "distance": round(r.dist, 1)} for r in comm_rows]
    truncated = len(banks_scored) > cap or len(comms_scored) > cap
    banks_out = _enrich_nearby(db, Bank, _map_bank, banks_scored[:cap])
    comms_out = _enrich_nearby(db, Community, _map_community, comms_scored[:cap])
    return banks_out, comms_out, truncated


def assess_site_point(db: Session, lng: float, lat: float, radius: int = 1000) -> dict:
    """B 端任意选点测算：以地图上任意意向坐标为中心，检索半径内活跃银行与小区。

    PostGIS 就绪时走 ST_DWithin + geography GiST 索引（球面距离精确、十万级毫秒响应）；
    否则回退外接矩形预过滤 + Python Haversine 全表扫描（SQLite 单测 / 精简镜像功能等价）。
    返回与框选同构的字段结构并附带 distance（米），供前端直接复用选址快评与简报导出。
    """
    cap = BOUNDS_PER_LAYER_LIMIT

    pg = _site_assess_postgis(db, lng, lat, radius, cap)
    if pg is not None:
        banks_out, comms_out, truncated = pg
    else:
        lat_delta = radius / 111000.0
        cos_lat = max(math.cos(math.radians(lat)), 0.05)
        lng_delta = radius / (111000.0 * cos_lat)
        min_lng, max_lng = lng - lng_delta, lng + lng_delta
        min_lat, max_lat = lat - lat_delta, lat + lat_delta

        bank_rows = _visible(
            db.query(Bank).filter(
                Bank.is_active.is_(True),
                Bank.lng >= min_lng, Bank.lng <= max_lng,
                Bank.lat >= min_lat, Bank.lat <= max_lat,
            ),
            Bank,
        ).all()
        banks_scored = []
        for b in bank_rows:
            dist = _haversine(lng, lat, b.lng, b.lat)
            if dist <= radius:
                item = _map_bank(b)
                item["distance"] = round(dist, 1)
                banks_scored.append(item)
        banks_scored.sort(key=lambda x: x["distance"])

        comm_rows = _visible(
            db.query(Community).filter(
                Community.is_active.is_(True),
                Community.lng >= min_lng, Community.lng <= max_lng,
                Community.lat >= min_lat, Community.lat <= max_lat,
            ),
            Community,
        ).all()
        comms_scored = []
        for c in comm_rows:
            dist = _haversine(lng, lat, c.lng, c.lat)
            if dist <= radius:
                item = _map_community(c)
                item["distance"] = round(dist, 1)
                comms_scored.append(item)
        comms_scored.sort(key=lambda x: x["distance"])

        truncated = len(banks_scored) > cap or len(comms_scored) > cap
        banks_out = banks_scored[:cap]
        comms_out = comms_scored[:cap]

    total = len(banks_out) + len(comms_out)
    _log_query(
        db, "site_assess", "", "", "",
        {"lng": round(lng, 6), "lat": round(lat, 6), "radius": radius, "truncated": truncated},
        total,
    )
    return {
        "center": {"lng": lng, "lat": lat, "radius_m": radius},
        "banks": banks_out,
        "communities": comms_out,
        "count": total,
        "truncated": truncated,
    }


def banks_near_community(db: Session, community_id: int, radius_m: int = 1000) -> dict:
    """组合关联查询：某小区周边指定半径内的银行网点。

    PostGIS 就绪时用 ST_DWithin + geography GiST 索引做空间查询（球面距离精确、
    几十万点毫秒级）；否则回退到 Python Haversine 全表扫描（功能等价，仅慢）。
    """
    community = db.query(Community).filter(Community.id == community_id).first()
    if not community:
        return {"community": None, "banks": [], "count": 0}

    if POSTGIS_READY:
        seed_cond = "" if settings.SEED_CRAWL_MODE else "(source IS NULL OR source <> 'seed') AND "
        rows = db.execute(text(
            "SELECT id, name, lng, lat, bank_type, address, phone, service_type, "
            "       ST_Distance(location, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography) AS dist "
            "FROM banks "
            "WHERE is_active IS TRUE AND " + seed_cond +
            "      ST_DWithin(location, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography, :radius) "
            "ORDER BY dist LIMIT :cap"
        ), {"lng": community.lng, "lat": community.lat, "radius": radius_m,
            "cap": NEARBY_RESULT_LIMIT + 1}).fetchall()
        near = [{
            "id": r.id, "name": r.name, "lng": r.lng, "lat": r.lat,
            "bank_type": r.bank_type, "address": r.address,
            "phone": r.phone, "service_type": r.service_type,
            "distance": round(r.dist),
        } for r in rows]
    else:
        # P1-7：Haversine 回退分支先做外接矩形预过滤（与 assess_site_point
        # 同款），不再全表 .all() 再逐条算球面距离；矩形外必定超出半径，
        # 过滤后结果与全表扫描一致。
        lat_delta = radius_m / 111000.0
        cos_lat = max(math.cos(math.radians(community.lat)), 0.05)
        lng_delta = radius_m / (111000.0 * cos_lat)
        banks = _visible(db.query(Bank).filter(
            Bank.is_active.is_(True),
            Bank.lng >= community.lng - lng_delta,
            Bank.lng <= community.lng + lng_delta,
            Bank.lat >= community.lat - lat_delta,
            Bank.lat <= community.lat + lat_delta,
        ), Bank).all()
        near = []
        for b in banks:
            d = _haversine(community.lng, community.lat, b.lng, b.lat)
            if d <= radius_m:
                near.append({**{
                    "id": b.id, "name": b.name, "lng": b.lng, "lat": b.lat,
                    "bank_type": b.bank_type, "address": b.address,
                    "phone": b.phone, "service_type": b.service_type,
                }, "distance": round(d)})
        near.sort(key=lambda x: x["distance"])

    truncated = len(near) > NEARBY_RESULT_LIMIT
    near = _enrich_nearby(db, Bank, _map_bank, near[:NEARBY_RESULT_LIMIT])
    _log_query(db, "nearby", community.name, community.city, community.district,
               {"radius": radius_m, "truncated": truncated}, len(near))
    return {
        "community": {"id": community.id, "name": community.name,
                      "lng": community.lng, "lat": community.lat},
        "banks": near,
        "count": len(near),
        "truncated": truncated,
    }


def communities_near_bank(db: Session, bank_id: int, radius_m: int = 2000) -> dict:
    """组合关联查询：某银行服务范围内的小区（实现同 banks_near_community）。"""
    bank = db.query(Bank).filter(Bank.id == bank_id).first()
    if not bank:
        return {"bank": None, "communities": [], "count": 0}

    if POSTGIS_READY:
        seed_cond = "" if settings.SEED_CRAWL_MODE else "(source IS NULL OR source <> 'seed') AND "
        rows = db.execute(text(
            "SELECT id, name, lng, lat, avg_price, built_year, address, "
            "       ST_Distance(location, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography) AS dist "
            "FROM communities "
            "WHERE is_active IS TRUE AND " + seed_cond +
            "      ST_DWithin(location, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography, :radius) "
            "ORDER BY dist LIMIT :cap"
        ), {"lng": bank.lng, "lat": bank.lat, "radius": radius_m,
            "cap": NEARBY_RESULT_LIMIT + 1}).fetchall()
        near = [{
            "id": r.id, "name": r.name, "lng": r.lng, "lat": r.lat,
            "avg_price": r.avg_price, "built_year": r.built_year,
            "address": r.address, "distance": round(r.dist),
        } for r in rows]
    else:
        # P1-7：同 banks_near_community，先做外接矩形预过滤再算 Haversine。
        lat_delta = radius_m / 111000.0
        cos_lat = max(math.cos(math.radians(bank.lat)), 0.05)
        lng_delta = radius_m / (111000.0 * cos_lat)
        communities = _visible(db.query(Community).filter(
            Community.is_active.is_(True),
            Community.lng >= bank.lng - lng_delta,
            Community.lng <= bank.lng + lng_delta,
            Community.lat >= bank.lat - lat_delta,
            Community.lat <= bank.lat + lat_delta,
        ), Community).all()
        near = []
        for c in communities:
            d = _haversine(bank.lng, bank.lat, c.lng, c.lat)
            if d <= radius_m:
                near.append({**{
                    "id": c.id, "name": c.name, "lng": c.lng, "lat": c.lat,
                    "avg_price": c.avg_price, "built_year": c.built_year,
                    "address": c.address,
                }, "distance": round(d)})
        near.sort(key=lambda x: x["distance"])
    truncated = len(near) > NEARBY_RESULT_LIMIT
    near = _enrich_nearby(db, Community, _map_community, near[:NEARBY_RESULT_LIMIT])
    return {
        "bank": {"id": bank.id, "name": bank.name, "lng": bank.lng, "lat": bank.lat},
        "communities": near,
        "count": len(near),
        "truncated": truncated,
    }


def bank_density_stats(db: Session, city: str | None = None) -> list[dict]:
    """统计：各区县银行网点密度（数量）。"""
    q = _visible(db.query(Bank.district, func.count(Bank.id)).filter(Bank.is_active.is_(True)), Bank)
    if city:
        q = q.filter(Bank.city.in_(_city_names(city)))
    rows = q.group_by(Bank.district).all()
    return [{"district": d or "未知", "count": c} for d, c in rows]


def district_supply_demand_stats(db: Session, city: str | None = None) -> dict:
    """B 端选址统计：各区县银行网点与住宅小区供需比、竞对品牌数及参考均价。

    所有指标均直接由活跃库表聚合，不编造数据；信号标签按与全市均值的相对比值可复算。
    """
    bq = _visible(
        db.query(
            Bank.district,
            func.count(Bank.id),
            func.count(func.distinct(case((Bank.bank_type != "", Bank.bank_type), else_=None))),
        ).filter(Bank.is_active.is_(True)),
        Bank,
    )
    cq = _visible(
        db.query(
            Community.district,
            func.count(Community.id),
            func.count(case((Community.avg_price > 0, 1), else_=None)),
            func.avg(case((Community.avg_price > 0, Community.avg_price), else_=None)),
        ).filter(Community.is_active.is_(True)),
        Community,
    )
    if city:
        names = _city_names(city)
        bq = bq.filter(Bank.city.in_(names))
        cq = cq.filter(Community.city.in_(names))

    buckets: dict[str, dict] = {}
    for district, bank_cnt, brand_cnt in bq.group_by(Bank.district).all():
        key = district or "未知"
        buckets[key] = {
            "district": key,
            "bank_count": int(bank_cnt or 0),
            "bank_brand_count": int(brand_cnt or 0),
            "community_count": 0,
            "priced_community_count": 0,
            "avg_price": None,
        }
    for district, comm_cnt, priced_cnt, avg_p in cq.group_by(Community.district).all():
        key = district or "未知"
        row = buckets.setdefault(
            key,
            {
                "district": key,
                "bank_count": 0,
                "bank_brand_count": 0,
                "community_count": 0,
                "priced_community_count": 0,
                "avg_price": None,
            },
        )
        row["community_count"] = int(comm_cnt or 0)
        row["priced_community_count"] = int(priced_cnt or 0)
        row["avg_price"] = round(float(avg_p)) if avg_p is not None else None

    total_banks = sum(r["bank_count"] for r in buckets.values())
    total_comms = sum(r["community_count"] for r in buckets.values())
    city_ratio = round(total_comms / total_banks, 2) if total_banks > 0 else None

    # 加权计算全市参考均价（按有价小区数加权，避免小样本区县拉偏）
    weighted_sum = sum(
        r["avg_price"] * r["priced_community_count"]
        for r in buckets.values()
        if r["avg_price"] is not None and r["priced_community_count"] > 0
    )
    total_priced = sum(r["priced_community_count"] for r in buckets.values())
    city_avg_price = round(weighted_sum / total_priced) if total_priced > 0 else None

    items: list[dict] = []
    for row in buckets.values():
        bc = row["bank_count"]
        cc = row["community_count"]
        ratio = round(cc / bc, 2) if bc > 0 else None
        if cc == 0:
            signal, signal_label = "no_community", "待补社区数据"
        elif bc == 0:
            signal, signal_label = "blank", "网点空白区"
        elif city_ratio and ratio is not None and ratio >= city_ratio * 1.25:
            signal, signal_label = "underserved", "潜在布点机会"
        elif city_ratio and ratio is not None and ratio <= city_ratio * 0.75:
            signal, signal_label = "saturated", "竞争密集区"
        else:
            signal, signal_label = "balanced", "供需均衡"
        items.append(
            {
                **row,
                "community_per_bank": ratio,
                "signal": signal,
                "signal_label": signal_label,
            }
        )

    # 排序：网点空白区置顶 → 供需比从高到低（最缺网点的片区在前）→ 待补社区数据垫底
    order_rank = {"blank": 0, "underserved": 1, "balanced": 2, "saturated": 3, "no_community": 4}
    items.sort(
        key=lambda r: (
            order_rank.get(r["signal"], 9),
            -(r["community_per_bank"] if r["community_per_bank"] is not None else -1),
            -r["community_count"],
            r["district"],
        )
    )
    return {
        "city": city or "",
        "summary": {
            "total_banks": total_banks,
            "total_communities": total_comms,
            "city_community_per_bank": city_ratio,
            "city_avg_price": city_avg_price,
        },
        "items": items,
    }


# 均价分桶：档位是公开报道里常用的分段，不随数据漂移；空桶也要返回 0，
# 否则前端环形图的五段颜色会随数据缺失而错位。
PRICE_BUCKETS = (
    ("<2万", 0, 20000), ("2-3万", 20000, 30000), ("3-5万", 30000, 50000),
    ("5-8万", 50000, 80000), (">8万", 80000, None),
)


def blank_micro_areas(db: Session, city: str | None = None, top_n: int = 5) -> dict:
    """全市空间网格空白微片区挖掘（B 端选址推荐）。

    从活跃库表取真实坐标与均价，调用 grid_mining 的 O(N) 哈希网格算法；
    与公共查询一致地排除离线种子数据（SEED_CRAWL_MODE 下按演示口径保留）。
    """
    from app.core.grid_mining import mine_blank_micro_areas

    # P-F4 列裁剪：网格算法只需要坐标 / 均价 / 名 / 区县，整行 ORM
    # （含 tags/facilities 等 JSONB 大字段）不再全量实例化；无坐标的行
    # 在 SQL 侧直接排除（算法本身也会跳过非数值坐标，口径不变）。
    comm_q = _visible(db.query(Community).filter(Community.is_active.is_(True)), Community)
    bank_q = _visible(db.query(Bank).filter(Bank.is_active.is_(True)), Bank)
    if city:
        names = _city_names(city)
        comm_q = comm_q.filter(Community.city.in_(names))
        bank_q = bank_q.filter(Bank.city.in_(names))

    communities = [
        {"lng": lng, "lat": lat, "avg_price": avg_price,
         "name": name, "district": district}
        for lng, lat, avg_price, name, district in (
            comm_q.with_entities(
                Community.lng, Community.lat, Community.avg_price,
                Community.name, Community.district,
            )
            .filter(Community.lng.isnot(None), Community.lat.isnot(None))
            .all()
        )
    ]
    banks = [
        {"lng": lng, "lat": lat, "name": name, "district": district}
        for lng, lat, name, district in (
            bank_q.with_entities(
                Bank.lng, Bank.lat, Bank.name, Bank.district,
            )
            .filter(Bank.lng.isnot(None), Bank.lat.isnot(None))
            .all()
        )
    ]
    # 全市均价基准直接复用统计口径（按有价小区加权），缺价时算法自动跳过均价加分。
    summary = district_supply_demand_stats(db, city)
    city_avg_price = (summary.get("summary") or {}).get("city_avg_price")
    result = mine_blank_micro_areas(
        communities, banks, top_n=max(1, min(20, top_n)), city_avg_price=city_avg_price,
    )
    _log_query(db, "blank_micro_areas", "", city or "", "",
               {"top_n": top_n, "communities": len(communities), "banks": len(banks)},
               len(result["items"]))
    return {"city": city or "", **result}


def price_distribution(db: Session, city: str | None = None) -> list[dict]:
    """统计：小区价格分布（按区间分组）。

    区间计数下沉成一条 ``CASE ... GROUP BY`` 聚合：原实现把全部 avg_price
    拉回内存后对 5 个桶各遍历一遍（O(5×行数)），现在只回传 ≤5 行计数。

    口径与内存版逐字一致：只统计 is_active 且 avg_price 非空的记录，
    区间为 ``lo <= price < hi``（最后一桶 ``>= 80000``）。负数均价在旧实现里
    不属于任何桶，这里用 ``avg_price >= 0`` 显式排除，保证总数不变。
    """
    price = Community.avg_price
    bucket = case(
        # 顺序即优先级：命中第一个为真的 WHEN 即停，等价于「落在唯一区间」
        *[(price < hi, label) for label, _lo, hi in PRICE_BUCKETS if hi is not None],
        else_=PRICE_BUCKETS[-1][0],
    )
    q = db.query(bucket.label("bucket"), func.count().label("cnt")).filter(
        Community.is_active.is_(True),
        price.isnot(None),
        price >= PRICE_BUCKETS[0][1],
    )
    q = _visible(q, Community)
    if city:
        q = q.filter(Community.city.in_(_city_names(city)))

    counts = {label: 0 for label, _lo, _hi in PRICE_BUCKETS}
    for label, cnt in q.group_by(bucket).all():
        if label in counts:
            counts[label] = int(cnt or 0)
    return [{"range": label, "count": counts[label]} for label, _lo, _hi in PRICE_BUCKETS]


def _percentile(sorted_vals: list[float], p: float) -> float:
    """线性插值分位数（sorted_vals 非空，p 在 [0, 1]）。"""
    n = len(sorted_vals)
    if n == 1:
        return float(sorted_vals[0])
    pos = (n - 1) * p
    lo = int(math.floor(pos))
    hi = min(n - 1, int(math.ceil(pos)))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = pos - lo
    return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac)


def price_quantiles(db: Session, city: str | None = None) -> dict | None:
    """小区有效均价分位统计（mean / p50 / p90 / min / max）。

    严格口径：仅纳入 is_active 且 avg_price > 0 的小区，缺失值不计入 0。
    """
    q = db.query(Community.avg_price).filter(
        Community.is_active.is_(True),
        Community.avg_price.isnot(None),
        Community.avg_price > 0,
    )
    q = _visible(q, Community)
    if city:
        q = q.filter(Community.city.in_(_city_names(city)))

    vals = sorted(float(row[0]) for row in q.all() if row[0] is not None and float(row[0]) > 0)
    if not vals:
        return None
    n = len(vals)
    return {
        "count": n,
        "mean": round(sum(vals) / n),
        "p50": round(_percentile(vals, 0.5)),
        "p90": round(_percentile(vals, 0.9)),
        "min": round(vals[0]),
        "max": round(vals[-1]),
        "note": "仅统计有效均价小区，缺失值不计入 0",
    }


def service_coverage_stats(db: Session, city: str | None = None) -> dict:
    """社区金融服务半径覆盖率（500m / 1km / 2km 内至少有 1 家银行网点）。

    使用 0.01 度空间网格（约 1.1km）+ 周边 5×5 邻域网格配合球面距离 ``_haversine``，
    在 PostgreSQL 与 SQLite 单测环境下行为完全一致且时间复杂度接近 O(N)。
    """
    city_names = _city_names(city) if city else ()

    cq = db.query(Community.id, Community.district, Community.lng, Community.lat).filter(
        Community.is_active.is_(True),
        Community.lng.isnot(None),
        Community.lat.isnot(None),
    )
    cq = _visible(cq, Community)
    if city_names:
        cq = cq.filter(Community.city.in_(city_names))
    communities = [
        (row[0], (row[1] or "").strip() or "未知", float(row[2]), float(row[3]))
        for row in cq.all()
        if row[2] is not None and row[3] is not None
    ]

    bq = db.query(Bank.lng, Bank.lat).filter(
        Bank.is_active.is_(True),
        Bank.lng.isnot(None),
        Bank.lat.isnot(None),
    )
    bq = _visible(bq, Bank)
    if city_names:
        bq = bq.filter(Bank.city.in_(city_names))
    banks = [
        (float(row[0]), float(row[1]))
        for row in bq.all()
        if row[0] is not None and row[1] is not None
    ]

    cell_deg = 0.01
    bank_grid: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for blng, blat in banks:
        gx = int(math.floor(blng / cell_deg))
        gy = int(math.floor(blat / cell_deg))
        bank_grid.setdefault((gx, gy), []).append((blng, blat))

    total = len(communities)
    covered_counts = {500: 0, 1000: 0, 2000: 0}
    nearest_within_2km: list[float] = []
    district_totals: dict[str, int] = {}
    district_blind_1km: dict[str, int] = {}

    for _cid, dist_name, clng, clat in communities:
        district_totals[dist_name] = district_totals.get(dist_name, 0) + 1
        gx = int(math.floor(clng / cell_deg))
        gy = int(math.floor(clat / cell_deg))
        best = float("inf")
        for dx in range(-2, 3):
            for dy in range(-2, 3):
                pts = bank_grid.get((gx + dx, gy + dy))
                if not pts:
                    continue
                for blng, blat in pts:
                    d = _haversine(clng, clat, blng, blat)
                    if d < best:
                        best = d
        if best <= 500:
            covered_counts[500] += 1
        if best <= 1000:
            covered_counts[1000] += 1
        else:
            district_blind_1km[dist_name] = district_blind_1km.get(dist_name, 0) + 1
        if best <= 2000:
            covered_counts[2000] += 1
            nearest_within_2km.append(best)

    radius_labels = {
        500: "500m 步行圈",
        1000: "1km 核心圈",
        2000: "2km 拓展圈",
    }
    radii = [
        {
            "radius_m": r,
            "label": radius_labels[r],
            "covered": covered_counts[r],
            "total": total,
            "ratio": round(covered_counts[r] / total, 4) if total else 0.0,
            "blind": total - covered_counts[r],
        }
        for r in (500, 1000, 2000)
    ]

    nearest_within_2km.sort()
    median_nearest_m = (
        round(_percentile(nearest_within_2km, 0.5))
        if nearest_within_2km else None
    )

    blind_districts = sorted(
        (
            {
                "district": d,
                "blind": n,
                "total": district_totals.get(d, n),
                "blind_ratio": round(n / district_totals[d], 4) if district_totals.get(d) else 0.0,
            }
            for d, n in district_blind_1km.items()
            if n > 0
        ),
        key=lambda x: (-x["blind"], -x["blind_ratio"], x["district"]),
    )[:5]

    return {
        "city": city or "全部",
        "total_communities": total,
        "total_banks": len(banks),
        "radii": radii,
        "median_nearest_m": median_nearest_m,
        "blind_1km_districts": blind_districts,
        "note": "仅统计含有效坐标的在库小区与银行网点，中位最近距离基于 2km 内可达小区计算",
    }


def list_data_versions(db: Session, limit: int = 20) -> list[dict]:
    """数据版本记录：展示每次抓取 / 用户纠错对主表的变更留痕。

    这是「业务闭环可追溯」的前端证据：抓取来源、影响条数、时间一目了然。
    """
    rows = (
        db.query(DataVersion)
        .order_by(DataVersion.id.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": v.id,
            "source": v.source or "",
            "category": v.category or "",
            "keyword": v.keyword or "",
            "record_count": v.record_count or 0,
            "status": v.status or "",
            # 版本留痕里可能残留 historical 泄露的 Key，递归脱敏后再返回
            "detail": redact_value(v.detail or {}),
            "created_at": iso_utc(v.created_at),
        }
        for v in rows
    ]



def community_finance_score(db: Session, community_id: int, radius: int = 1000) -> dict | None:
    """小区周边金融便利度综合评分（0~100，可解释分项）。

    复用 ``banks_near_community`` 的空间查询结果，统计指定半径内的银行网点密度、
    覆盖银行品牌多样性与最近网点步行可达性，输出可核对的三项构成与等级标签。
    """
    nearby = banks_near_community(db, community_id, radius)
    if nearby["community"] is None:
        return None
    banks = nearby["banks"]
    bank_count = len(banks)
    brands = sorted({(b.get("bank_type") or "").strip() for b in banks if (b.get("bank_type") or "").strip()})
    brand_count = len(brands)
    nearest = banks[0] if banks else None
    nearest_dist = float(nearest["distance"]) if nearest and nearest.get("distance") is not None else None

    # 满分 100：网点密度 40（每家 5 分，8 家封顶）+ 品牌多样性 35（每品牌 7 分，5 品牌封顶）
    # + 步行可达性 25（≤200m 25 / ≤500m 20 / ≤1000m 12 / >1000m 6 / 无网点 0）
    density_score = min(40, bank_count * 5)
    diversity_score = min(35, brand_count * 7)
    if nearest_dist is None:
        proximity_score = 0
    elif nearest_dist <= 200:
        proximity_score = 25
    elif nearest_dist <= 500:
        proximity_score = 20
    elif nearest_dist <= 1000:
        proximity_score = 12
    else:
        proximity_score = 6

    score = density_score + diversity_score + proximity_score
    if score >= 80:
        grade = "极佳"
    elif score >= 60:
        grade = "良好"
    elif score >= 35:
        grade = "一般"
    else:
        grade = "偏少"

    return {
        "community": nearby["community"],
        "radius_m": radius,
        "score": score,
        "grade": grade,
        "bank_count": bank_count,
        "brand_count": brand_count,
        "brands": brands[:20],
        "nearest_bank": nearest.get("name") if nearest else None,
        "nearest_distance_m": round(nearest_dist, 1) if nearest_dist is not None else None,
        "breakdown": {
            "density_score": density_score,
            "density_max": 40,
            "diversity_score": diversity_score,
            "diversity_max": 35,
            "proximity_score": proximity_score,
            "proximity_max": 25,
        },
    }
