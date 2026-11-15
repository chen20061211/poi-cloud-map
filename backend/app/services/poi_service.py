"""POI 多维度查询服务（赛题四）。

提供：
- 列表查询（筛选 / 排序 / 分页）
- 地图查询（按城市/区县返回全部坐标点）
- 组合关联查询（小区周边银行 / 银行服务范围内小区）
- 统计图表数据（银行密度、小区价格分布）
"""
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
MAP_HARD_LIMIT = 5000          # /poi/map 每类最多点数（正常全量约 3900，留余量）
BOUNDS_PER_LAYER_LIMIT = 500  # 框选查询每类最多点数
NEARBY_RESULT_LIMIT = 200     # 周边查询最多返回点数

# 查询日志是「观察性」写入，不应让每个 GET 都同步 commit 一次数据库事务。
# 单个常驻 daemon 线程 + 有界队列：不阻塞业务请求、不阻塞进程退出、
# 队列满时直接丢弃日志（热点统计可以丢，接口延迟不能涨）。
_LOG_QUEUE: "queue.Queue[dict | None]" = queue.Queue(maxsize=1000)
_log_worker_started = False
_log_worker_lock = threading.Lock()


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
        logger.debug("查询日志队列已满，丢弃一条（不影响业务响应）")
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


def _bank_to_dict(b: Bank) -> dict:
    """显式序列化银行 POI。

    必须先把 ORM 对象转成普通 dict 再记录查询日志：_log_query 内的
    db.commit() 会按 expire_on_commit=True 使 Session 中所有实例过期，
    若直接返回 ORM 对象，FastAPI 序列化时字段已被清空，接口会返回 [{},{}]
    （前端列表页表现为空白行）。显式序列化同时可控制字段、避免暴露内部状态。
    """
    return {
        "id": b.id, "poi_id": b.poi_id, "name": b.name,
        "address": b.address, "province": b.province, "city": b.city,
        "district": b.district, "lng": b.lng, "lat": b.lat,
        "bank_type": b.bank_type, "service_type": b.service_type,
        "business_hours": b.business_hours, "phone": b.phone,
        "tags": b.tags or [], "source": b.source,
        "version_id": b.version_id, "is_active": b.is_active,
        # 乐观锁版本号：编辑抽屉提交时回传 expected_revision，防两人并发改互相覆盖。
        # getattr 兜底兼容旧库补列前的对象与单测轻量桩对象。
        "revision": getattr(b, "revision", 1) or 1,
        "created_at": iso_utc(b.created_at),
        "updated_at": iso_utc(b.updated_at),
    }


def _community_to_dict(c: Community) -> dict:
    """显式序列化小区 POI（原因同 _bank_to_dict）。"""
    return {
        "id": c.id, "poi_id": c.poi_id, "name": c.name,
        "address": c.address, "province": c.province, "city": c.city,
        "district": c.district, "lng": c.lng, "lat": c.lat,
        "built_year": c.built_year, "avg_price": c.avg_price,
        # 估价区间与可信度：estimated 行有值，user_verified 真值行为 NULL
        "price_low": c.price_low, "price_high": c.price_high,
        "confidence": c.confidence,
        "property_fee": c.property_fee, "facilities": c.facilities or [],
        "source": c.source,
        # 房价来源追溯：实采价带数据期 / 来源页 / 样本数，估算与人工核实行为空。
        # getattr 兜底是为了兼容旧库补列前的对象与单测里的轻量桩对象。
        "price_origin": getattr(c, "price_origin", "") or "",
        "price_as_of": getattr(c, "price_as_of", "") or "",
        "price_ref_url": getattr(c, "price_ref_url", "") or "",
        "price_sample_count": getattr(c, "price_sample_count", 0) or 0,
        "version_id": c.version_id,
        "is_active": c.is_active,
        "revision": getattr(c, "revision", 1) or 1,
        "created_at": iso_utc(c.created_at),
        "updated_at": iso_utc(c.updated_at),
    }


def _map_bank(b: Bank) -> dict:
    """地图/框选用轻量银行结构（含弹窗需要的服务类型与营业时间）。"""
    return {
        "id": b.id, "name": b.name, "lng": b.lng, "lat": b.lat,
        "bank_type": b.bank_type, "address": b.address,
        "district": b.district, "phone": b.phone,
        "service_type": b.service_type, "business_hours": b.business_hours,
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


def _map_community(c: Community) -> dict:
    """地图/框选用轻量小区结构（含弹窗需要的均价、估价区间、年代、物业费、配套类别）。"""
    return {
        "id": c.id, "name": c.name, "lng": c.lng, "lat": c.lat,
        "avg_price": c.avg_price, "built_year": c.built_year,
        # 估价区间与可信度：弹窗渲染价格区间条；estimated 行有值，真值行为 NULL
        "price_low": c.price_low, "price_high": c.price_high,
        "confidence": c.confidence,
        "property_fee": c.property_fee, "facility_types": _facility_types(c),
        "district": c.district, "address": c.address, "source": c.source,
        "price_origin": getattr(c, "price_origin", "") or "",
        "price_as_of": getattr(c, "price_as_of", "") or "",
        "price_ref_url": getattr(c, "price_ref_url", "") or "",
        "price_sample_count": getattr(c, "price_sample_count", 0) or 0,
    }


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
               order: str = "asc", *, log_query: bool = True) -> dict:
    """银行列表查询。

    ``log_query=False`` 供「一句话查」复用：它自己写一条 query_type='ask' 的日志，
    避免同一次请求在 query_logs 里留两条重复记录、把热点统计算成两倍。
    """
    q = _visible(db.query(Bank).filter(Bank.is_active.is_(True)), Bank)
    if city:
        q = q.filter(Bank.city.in_(_city_names(city)))
    if district:
        q = q.filter(Bank.district == district)
    if bank_type:
        q = q.filter(_like_contains(Bank.bank_type, bank_type))
    if keyword:
        # 名称或地址都参与匹配：用户往往只知道「XX路XX号」，不一定记得网点名
        q = q.filter(or_(_like_contains(Bank.name, keyword),
                         _like_contains(Bank.address, keyword)))

    total = q.count()
    sort_col = _sort_column(Bank, sort_by, BANK_SORTABLE, Bank.id)
    q = q.order_by(sort_col.desc() if order == "desc" else sort_col.asc())
    # 先转 dict：随后的 _log_query 会 commit 并使 ORM 实例过期
    items = [_bank_to_dict(b) for b in
             q.offset((page - 1) * page_size).limit(page_size).all()]

    if log_query:
        _log_query(db, "list", keyword or "", city or "", district or "",
                   {"bank_type": bank_type}, total)
    return {"total": total, "page": page, "page_size": page_size, "items": items}


def list_communities(db: Session, city: str | None = None, district: str | None = None,
                     price_min: float | None = None, price_max: float | None = None,
                     year_min: int | None = None, year_max: int | None = None,
                     keyword: str | None = None, page: int = 1, page_size: int = 20,
                     sort_by: str = "id", order: str = "asc",
                     *, log_query: bool = True) -> dict:
    """小区列表查询，支持价格范围、建成年代筛选（``log_query`` 语义同 list_banks）。"""
    q = _visible(db.query(Community).filter(Community.is_active.is_(True)), Community)
    if city:
        q = q.filter(Community.city.in_(_city_names(city)))
    if district:
        q = q.filter(Community.district == district)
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

    total = q.count()
    sort_col = _sort_column(Community, sort_by, COMMUNITY_SORTABLE, Community.id)
    q = q.order_by(sort_col.desc() if order == "desc" else sort_col.asc())
    # 先转 dict：随后的 _log_query 会 commit 并使 ORM 实例过期
    items = [_community_to_dict(c) for c in
             q.offset((page - 1) * page_size).limit(page_size).all()]

    if log_query:
        _log_query(db, "list", keyword or "", city or "", district or "",
                   {"price_min": price_min, "price_max": price_max}, total)
    return {"total": total, "page": page, "page_size": page_size, "items": items}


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

    缓存策略：全量模式（无视野裁剪/抽稀）命中进程内缓存，指纹为 data_versions
    最新 id —— 抓取/审核/预估都会写该表，变更即失效；命中后跳过查询与序列化，
    3900+ 点的全量响应由「首次查库 + 序列化」降为「内存直接返回」。
    """
    layers = layers or ["bank", "community"]
    has_bounds = all(v is not None for v in (min_lng, min_lat, max_lng, max_lat))
    result = {"banks": [], "communities": []}

    # 仅对「全量、无裁剪」的最常见调用做缓存（视野裁剪/抽稀结果随参数变化，不适合缓存）
    is_full = not has_bounds and not limit and not per_district and not district
    # 缓存键必须包含查询维度：早期只用版本号，导致先请求 layers=bank 的结果
    # （communities 为空）被随后 layers=community 命中，表现为「点了小区图层
    # 却一个点都不出现」。city 同样参与区分，避免跨城市结果串用。
    cache_key = None
    if is_full:
        from app.services import map_cache
        cache_key = (_latest_version_id(db), city or "", tuple(sorted(layers)),
                     bool(settings.SEED_CRAWL_MODE))
        cached = map_cache.get_map_cache(cache_key)
        if cached is not None:
            return cached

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
        rows = q.all()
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
        rows = q.all()
        if per_district:
            rows = _top_per_district(rows, per_district, key=lambda c: c.district)
        if limit:
            rows = rows[:limit]
        rows = rows[:MAP_HARD_LIMIT]
        result["communities"] = [_map_community(c) for c in rows]

    if is_full and cache_key is not None:
        from app.services import map_cache
        map_cache.set_map_cache(cache_key, result)

    return result


def _latest_version_id(db: Session) -> int:
    """取 data_versions 最新 id 作缓存指纹：无版本记录时为 0。"""
    latest = db.query(func.max(DataVersion.id)).scalar()
    return int(latest) if latest is not None else 0


def get_latest_version_id(db: Session) -> int:
    """公共接口：获取最新数据版本号（用于 ETag 生成）。"""
    return _latest_version_id(db)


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
    # 用户可能框住整个深圳：不设上限会一次性序列化 3900+ 个点并写巨大响应体。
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
        banks = _visible(db.query(Bank).filter(Bank.is_active.is_(True)), Bank).all()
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
        communities = _visible(db.query(Community).filter(Community.is_active.is_(True)), Community).all()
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


def price_distribution(db: Session, city: str | None = None) -> list[dict]:
    """统计：小区价格分布（按区间分组）。"""
    q = _visible(db.query(Community.avg_price).filter(
        Community.is_active.is_(True), Community.avg_price.isnot(None)
    ), Community)
    if city:
        q = q.filter(Community.city.in_(_city_names(city)))
    prices = [p for (p,) in q.all() if p is not None]

    buckets = [
        ("<2万", 0, 20000), ("2-3万", 20000, 30000), ("3-5万", 30000, 50000),
        ("5-8万", 50000, 80000), (">8万", 80000, None),
    ]
    result = []
    for label, lo, hi in buckets:
        if hi is None:
            cnt = sum(1 for p in prices if p >= lo)
        else:
            cnt = sum(1 for p in prices if lo <= p < hi)
        result.append({"range": label, "count": cnt})
    return result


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

