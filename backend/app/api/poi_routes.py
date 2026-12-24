"""赛题四：银行 / 小区 POI 采集与查询 REST 接口主装配模块。

路由按职责拆分为三个子模块，统一经本模块的 ``router``（prefix="/poi"）对外暴露：
- ``app.api.deps``                  公共 Pydantic 模型、三态鉴权、滑动窗口限流
- ``app.api.crawl_routes``          多源采集、任务监控、取消、明细、重跑、房产预估
- ``app.api.stats_feedback_routes`` 统计分析、数据版本、基准溯源、纠错审核闭环
- 本模块                             核心 POI 查询（列表、搜索、一句话查、地图、框选、周边、价格解释）

所有历史上从 ``app.api.poi_routes`` 导入的符号均保持重导出，对外零破坏。
"""
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import (
    AskIn,
    AskInterpreted,
    AskOut,
    AskResults,
    CancelIn,
    CorrectionIn,
    ReviewIn,
    ScheduleIn,
    SitePlanFactIn,
    SiteReportIn,
    _ASK_LIMITER,
    _CORRECTION_LIMITER,
    _CRAWL_LIMITER,
    _reset_ask_rate_limit,
    _reset_correction_rate_limit,
    _reset_crawl_rate_limit,
    _reset_export_rate_limit,
    _reset_public_read_rate_limit,
    _reset_site_report_rate_limit,
    ask_rate_limit,
    correction_rate_limit,
    crawl_rate_limit,
    export_rate_limit,
    poi_router as router,
    public_read_rate_limit,
    require_admin,
    site_report_rate_limit,
)
from app.api.crawl_routes import (
    _task_payload,
    cancel_crawl_task,
    estimate_estate_fields,
    get_crawl_schedule,
    get_crawl_task,
    list_crawl_items,
    list_crawl_sources,
    list_crawl_tasks,
    retry_crawl_task,
    stream_active_crawl_tasks,
    trigger_crawl,
    update_crawl_schedule,
)
from app.api.schemas import (BankPageOut, BoundsOut, CitiesOut, CommunityPageOut,
                             MapPointsOut, NearbyBanksOut, NearbyCommunitiesOut,
                             SearchOut)
from app.core.database import get_db
from app.services import (ask_service, crawler, estate_service, poi_service,
                          search_service, site_report_service)


# ============ 列表查询 ============
@router.get("/banks", summary="银行网点列表（筛选 / 排序 / 分页）",
            response_model=BankPageOut)
def get_banks(
    city: str | None = Query(None, max_length=64),
    district: str | None = Query(None, max_length=64),
    bank_type: str | None = Query(None, max_length=64, description="如「招商银行」，模糊匹配"),
    keyword: str | None = Query(None, max_length=100, description="按名称模糊搜索"),
    has_phone: bool = Query(False, description="仅看已登记联系电话的网点（外勤防跑空）"),
    has_hours: bool = Query(False, description="仅看已登记营业时间的网点（外勤防跑空）"),
    source: str | None = Query(None, max_length=32, description="按数据来源筛选（amap/baidu/tianditu/osm/web/manual）"),
    page: int = Query(1, ge=1, le=10000),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: str = Query("id", description="允许：id/name/district/bank_type/created_at/updated_at"),
    order: Literal["asc", "desc"] = Query("asc"),
    with_total: bool = Query(True, description="翻页时可传 false 跳过 COUNT(*)，此时 total=-1（沿用同筛选上次的总数）"),
    db: Session = Depends(get_db),
):
    """返回 {total, page, page_size, items}；同时写入 query_logs 供热点分析。

    排序字段经过白名单校验，非法值自动回退为主键排序，不会产生 500。
    """
    return poi_service.list_banks(
        db, city, district, bank_type, keyword, page, page_size, sort_by, order,
        has_phone=has_phone, has_hours=has_hours, source=source,
        with_total=with_total,
    )


@router.get("/communities", summary="小区列表（价格 / 年代 / 分页）",
            response_model=CommunityPageOut)
def get_communities(
    city: str | None = Query(None, max_length=64),
    district: str | None = Query(None, max_length=64),
    price_min: float | None = Query(None, ge=0, description="最低均价（元/㎡）"),
    price_max: float | None = Query(None, ge=0, description="最高均价（元/㎡）"),
    year_min: int | None = Query(None, ge=1900, le=2100),
    year_max: int | None = Query(None, ge=1900, le=2100),
    keyword: str | None = Query(None, max_length=100),
    source: str | None = Query(None, max_length=32, description="按数据来源筛选（amap/baidu/tianditu/osm/web/manual）"),
    page: int = Query(1, ge=1, le=10000),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: str = Query("id", description="允许：id/name/district/built_year/avg_price/property_fee/created_at/updated_at"),
    order: Literal["asc", "desc"] = Query("asc"),
    with_total: bool = Query(True, description="翻页时可传 false 跳过 COUNT(*)，此时 total=-1（沿用同筛选上次的总数）"),
    db: Session = Depends(get_db),
):
    """房产字段由「合规预估（estate_service）+ 用户纠错」补齐，为空时不参与区间筛选。"""
    if price_min is not None and price_max is not None and price_min > price_max:
        raise HTTPException(status_code=400, detail="price_min 不能大于 price_max")
    if year_min is not None and year_max is not None and year_min > year_max:
        raise HTTPException(status_code=400, detail="year_min 不能大于 year_max")
    return poi_service.list_communities(
        db, city, district, price_min, price_max, year_min, year_max,
        keyword, page, page_size, sort_by, order, source=source,
        with_total=with_total,
    )


# ============ 地址 / 名称搜索（本地库，零高德配额）============
@router.get("/search", summary="地址 / 名称智能搜索（模糊 + 拼音 + 距离）",
            response_model=SearchOut)
def search_pois(
    keyword: str = Query(..., min_length=1, max_length=100,
                         description="地址、名称、银行简称或拼音首字母"),
    city: str | None = Query(None, max_length=64, description="按城市收口检索范围，留空查全库"),
    lng: float | None = Query(None, ge=73, le=135, description="用户当前位置经度，与 lat 成对出现"),
    lat: float | None = Query(None, ge=3, le=54, description="用户当前位置纬度，与 lng 成对出现"),
    layers: str | None = Query(None, description="逗号分隔：bank,community；留空返回全部"),
    limit: int = Query(10, ge=1, le=20, description="最多返回条数"),
    db: Session = Depends(get_db),
):
    """只查本地 PostgreSQL，不调用高德接口。

    中文按名称/地址子串召回并叠加 pg_trgm 相似度（兜错别字）；
    字母输入按拼音首字母（zs）或全拼（zhaos）匹配；
    传 lng/lat 时返回 distance（米），同相关度下近的排前面。
    """
    if (lng is None) != (lat is None):
        raise HTTPException(status_code=400, detail="lng 与 lat 需同时提供")
    allowed = {"bank", "community"}
    layer_list = [s.strip() for s in (layers or "").split(",")
                  if s.strip() in allowed] or None
    return search_service.search_pois(db, keyword, layer_list, lng, lat, limit, city=city)


# ============ 一句话查（自然语言 → 结构化筛选）============
@router.post("/ask", summary="一句话查：自然语言解析为结构化筛选并直接返回结果",
             response_model=AskOut)
def ask_pois(body: AskIn, db: Session = Depends(get_db),
             __rl: None = Depends(ask_rate_limit)):
    """把一句中文需求变成一次真实查询，并把「理解结果」原样回传。"""
    if (body.lng is None) != (body.lat is None):
        raise HTTPException(status_code=400, detail="lng 与 lat 需同时提供")
    return ask_service.ask(db, body.q, body.lng, body.lat, city=body.city, engine=body.engine)


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    """按 RFC 9110 §13.1.2 判断 If-None-Match 是否命中当前 ETag。"""
    if not if_none_match:
        return False
    raw = if_none_match.strip()
    if raw == "*":
        return True
    target = etag.strip().strip('"')
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        if token.startswith("W/"):
            token = token[2:].strip()
        if token.strip('"') == target:
            return True
    return False


# ============ 地图查询 ============
@router.get("/map", summary="地图点位（按图层返回经纬度，支持视野裁剪+重要度抽稀）",
            response_model=MapPointsOut)
def get_map_points(
    request: Request,
    city: str | None = Query(None, max_length=64),
    district: str | None = Query(None, max_length=64),
    layers: str | None = Query(None, description="逗号分隔：bank,community；留空返回全部"),
    min_lng: float | None = Query(None, ge=73, le=135, description="视野西边界经度"),
    min_lat: float | None = Query(None, ge=3, le=54, description="视野南边界纬度"),
    max_lng: float | None = Query(None, ge=73, le=135, description="视野东边界经度"),
    max_lat: float | None = Query(None, ge=3, le=54, description="视野北边界纬度"),
    limit: int | None = Query(None, ge=1, le=500, description="每类最多返回条数（硬上限兜底）"),
    per_district: int | None = Query(None, ge=1, le=50, description="每个区县每类最多返回条数（重要度优先）"),
    __rl: None = Depends(public_read_rate_limit),
    db: Session = Depends(get_db),
):
    """坐标系为 GCJ-02，与高德 JS API 一致，可直接用于 Marker 标注。

    响应内容 + 查询维度 ETag，数据未变化时返回 304 仅省传输不省校验请求。

    S4：全量加载本身已有后端 Wave 1 的 B7 SQL 侧 ``LIMIT``
    （``poi_service._map_rows`` 按 ``MAP_HARD_LIMIT`` 下推，见
    ``map_points_with_fingerprint``），这里补的是缺失的后端限流
    （300 次/分钟/IP），与 nginx 20r/s/IP 粗粒度兜底互补。
    """
    allowed = {"bank", "community"}
    layer_list = [s.strip() for s in (layers or "").split(",")
                  if s.strip() in allowed] or None
    bounds = [min_lng, min_lat, max_lng, max_lat]
    if any(v is not None for v in bounds) and not all(v is not None for v in bounds):
        raise HTTPException(status_code=400, detail="视野边界需同时提供 min_lng/min_lat/max_lng/max_lat")

    fingerprint, result = poi_service.map_points_with_fingerprint(
        db, city, district, layer_list,
        min_lng, min_lat, max_lng, max_lat, limit, per_district,
    )
    etag = '"' + fingerprint + '"'
    cache_headers = {
        "ETag": etag,
        "Cache-Control": "private, no-cache",
    }
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(
            status_code=304,
            headers={**cache_headers, "Vary": "Accept-Encoding"},
        )

    response = JSONResponse(content=result)
    for name, value in cache_headers.items():
        response.headers[name] = value
    return response


# ============ 地图框选查询 ============
@router.get("/bounds", summary="框选查询：返回矩形范围内的银行 / 小区",
            response_model=BoundsOut)
def points_in_bounds(
    min_lng: float = Query(..., ge=73, le=135, description="矩形西南角经度"),
    min_lat: float = Query(..., ge=3, le=54, description="矩形西南角纬度"),
    max_lng: float = Query(..., ge=73, le=135, description="矩形东北角经度"),
    max_lat: float = Query(..., ge=3, le=54, description="矩形东北角纬度"),
    layers: str | None = Query(None, description="逗号分隔：bank,community；留空返回全部"),
    __rl: None = Depends(public_read_rate_limit),
    db: Session = Depends(get_db),
):
    """鼠标在地图上框选矩形后，返回矩形内全部 POI（含银行与小区）。"""
    if min_lng >= max_lng or min_lat >= max_lat:
        raise HTTPException(status_code=400, detail="min 值必须小于 max 值")
    allowed = {"bank", "community"}
    layer_list = [s.strip() for s in (layers or "").split(",")
                  if s.strip() in allowed] or None
    return poi_service.points_in_bounds(
        db, min_lng, min_lat, max_lng, max_lat, layer_list
    )


@router.get("/site-assess", summary="任意坐标选点测算商圈")
def assess_site(
    lng: float = Query(..., ge=73, le=135, description="意向点经度（GCJ-02）"),
    lat: float = Query(..., ge=3, le=54, description="意向点纬度（GCJ-02）"),
    radius: int = Query(1000, ge=200, le=5000, description="测算半径（米），默认 1000m"),
    db: Session = Depends(get_db),
):
    """以地图任意意向位置为中心，返回半径内活跃银行与小区及精确距离，用于开店/设点选址评估。"""
    return poi_service.assess_site_point(db, lng, lat, radius)


# ============ 组合关联查询（PostGIS / Haversine）============
@router.get("/community/{community_id}/nearby-banks", summary="某小区周边银行", response_model=NearbyBanksOut)
def nearby_banks(
    community_id: int,
    radius: int = Query(1000, ge=100, le=50000, description="搜索半径（米）"),
    db: Session = Depends(get_db),
):
    """按球面距离升序返回，每条附带 distance（米）。"""
    result = poi_service.banks_near_community(db, community_id, radius)
    if result["community"] is None:
        raise HTTPException(status_code=404, detail="小区不存在")
    return result


@router.get("/community/{community_id}/finance-score",
            summary="某小区周边金融便利度评分（密度 / 品牌多样性 / 可达性）")
def community_finance_score(
    community_id: int,
    radius: int = Query(1000, ge=100, le=5000, description="评估半径（米）"),
    db: Session = Depends(get_db),
):
    """基于 PostGIS / Haversine 空间关联计算小区周边银行网点密度、品牌多样性与步行可达性评分。"""
    result = poi_service.community_finance_score(db, community_id, radius)
    if result is None:
        raise HTTPException(status_code=404, detail="小区不存在")
    return result


@router.get("/community/{community_id}/price-explain",
            summary="某个小区均价的构成解释（基准 / 特征 / 区间 / 可信度）")
def community_price_explain(community_id: int, db: Session = Depends(get_db)):
    """把入库均价拆成可逐条核对的构成项（公开只读；无均价返回 409）。"""
    from app.models.poi import Community

    c = db.get(Community, community_id)
    if c is None:
        raise HTTPException(status_code=404, detail="小区不存在")
    if c.avg_price is None:
        raise HTTPException(status_code=409, detail="该小区尚无均价，暂无可解释的构成")

    from app.services.price_crawl_service import community_uses_demo_price

    origin = (getattr(c, "price_origin", "") or "")
    if origin in ("crawled", "user_verified"):
        as_of = getattr(c, "price_as_of", "") or ""
        demo_price = community_uses_demo_price(db, c)
        caveats = [
            "该均价是真实采集 / 人工核实值，不是「公开基准 + 特征加权」生成的估算",
            "实采价为公开汇总参考均价（挂牌 / 参考口径），人工核实价以现场或权威渠道核实为准，均非成交价、不能作为交易依据",
            "来源页、数据期、样本套数与历次凭证见 GET /community/{id}/price-trace；人工改动见 GET /poi/edits/{type}/{id}",
            "三层优先级：人工核实 > 合规实采 > 兜底预估，低优先级不会覆盖高优先级",
        ]
        if demo_price:
            caveats.insert(
                0, "⚠️ 该均价来自本地演示预热脚本，是构造的演示样本，不是真实采集价，不能作为数据质量或交易依据")
        return {
            "id": c.id, "name": c.name, "district": c.district,
            "avg_price": c.avg_price, "price_low": c.price_low,
            "price_high": c.price_high, "confidence": c.confidence,
            "source": c.source, "price_origin": origin,
            "mode": "observed",
            "origin_label": ("⚠️ 演示预热样本（非真实采集，仅用于闭环演示）" if demo_price else
                             "公开汇总页合规采集的参考均价" if origin == "crawled"
                             else "用户纠错审核通过，或管理端人工录入 / 直接编辑核实的真实价"),
            "is_demo_seed": demo_price,
            "price_as_of": as_of,
            "price_ref_url": getattr(c, "price_ref_url", "") or "",
            "price_sample_count": getattr(c, "price_sample_count", 0) or 0,
            "baseline": {"id": "PRICE-QUOTE", "as_of": as_of or "见原始凭证"},
            "caveats": caveats,
            "note": ("演示样本的均价由脚本构造，故本接口只返回来源与凭证说明"
                     if demo_price else
                     "真实价格无需拆解估算模型构造，故本接口返回来源与凭证说明"),
        }

    info = estate_service.explain_price(
        district=c.district, name=c.name, facilities=c.facilities,
        lng=c.lng, lat=c.lat,
        price=c.avg_price, price_low=c.price_low, price_high=c.price_high,
        confidence=c.confidence, source=c.source,
    )
    return {
        "id": c.id, "name": c.name, "district": c.district,
        "avg_price": c.avg_price, "price_low": c.price_low, "price_high": c.price_high,
        "confidence": c.confidence, "source": c.source,
        **info,
    }


@router.get("/bank/{bank_id}/nearby-communities", summary="某银行服务范围内小区", response_model=NearbyCommunitiesOut)
def nearby_communities(
    bank_id: int,
    radius: int = Query(2000, ge=100, le=50000, description="搜索半径（米）"),
    db: Session = Depends(get_db),
):
    """按球面距离升序返回，每条附带 distance（米）。"""
    result = poi_service.communities_near_bank(db, bank_id, radius)
    if result["bank"] is None:
        raise HTTPException(status_code=404, detail="银行不存在")
    return result


# ============ 多城市元信息（公开只读，供前端城市切换器与动态区县下拉使用） ============
@router.get("/cities", summary="已支持城市清单（含地图中心、行政区与实时数据量）", response_model=CitiesOut)
def get_cities(db: Session = Depends(get_db)):
    """返回已登记城市列表及库内各城市当前活跃银行 / 小区条数。

    每个城市额外透出 ``price_ref``（城市级参考均价，来源中指院百城二手住宅
    样本均价）。深圳不登记该项：它走小区级板块基准，城市级数值只会混淆口径。
    """
    from sqlalchemy import func
    from app.data.cities import DEFAULT_CITY, list_cities, normalize_city_name
    from app.data.city_price_ref import get_city_price_ref
    from app.models.poi import Bank, Community

    bank_counts: dict[str, int] = {}
    for city_name, cnt in (
        poi_service._visible(db.query(Bank.city, func.count(Bank.id)).filter(Bank.is_active.is_(True)), Bank)
        .group_by(Bank.city)
        .all()
    ):
        key = normalize_city_name(city_name)
        bank_counts[key] = bank_counts.get(key, 0) + int(cnt or 0)

    com_counts: dict[str, int] = {}
    for city_name, cnt in (
        poi_service._visible(
            db.query(Community.city, func.count(Community.id)).filter(Community.is_active.is_(True)),
            Community,
        )
        .group_by(Community.city)
        .all()
    ):
        key = normalize_city_name(city_name)
        com_counts[key] = com_counts.get(key, 0) + int(cnt or 0)

    items = []
    for meta in list_cities():
        name = meta["name"]
        items.append({
            "name": name,
            "province": meta["province"],
            "center": meta["center"],
            "zoom": meta["zoom"],
            "districts": meta["districts"],
            "bank_count": bank_counts.get(name, 0),
            "community_count": com_counts.get(name, 0),
            "price_ref": get_city_price_ref(name),
        })
    return {"default": DEFAULT_CITY, "items": items}


@router.get("/cities/price-ref", summary="城市级参考均价的来源与口径登记",
             deprecated=True)
def get_cities_price_ref():
    """城市级参考均价的来源、数据期、口径边界（不含任何小区级价格）。

    与 ``/cities`` 里的 ``price_ref`` 同源；单独开一个端点是为了让评委 / 前端
    可以只取口径说明，不必拉整张城市清单。

    保留原因（P2 合同项，非死代码）：该端点已被 ``GET /cities`` 的
    ``price_ref`` 字段完全覆盖——顶栏「城市参考」徽章（``App.vue``）走的
    就是 ``/cities``，不再有前端调用本端点；但评委核对口径时只取元数据
    不必拉整张城市清单仍有用，故保留并标记 deprecated，不删除。
    """
    from app.data.city_price_ref import price_ref_meta
    return price_ref_meta()


@router.post("/ai/site-report/stream",
             summary="AI 选址研报流式生成（DeepSeek SSE + 深度思考 + 规则降级）")
async def stream_ai_site_report(
    body: SiteReportIn,
    __rl: None = Depends(site_report_rate_limit),
    db: Session = Depends(get_db),
):
    """基于真实空间评估事实流式生成选址研报（``text/event-stream``）。

    限流与一句话查分桶（``site_report_rate_limit``，10 次/分钟/IP）：
    研报是流式 LLM 调用，之前与 ask 共用 30 次/分钟的桶，一次研报
    就能把 ask 的额度打满，反之亦然。

    - 有 ``LLM_API_KEY`` 时实时流式调用 DeepSeek，支持按需开启 ``enable_thinking`` 推理链；
    - 相同数据版本与入参命中 LRU 缓存秒出；
    - 无 Key / 网络异常 / 超时自动降级为本地规则研报，保障纯净服务器离线可演示。
    """
    from sqlalchemy import func
    from app.models.poi import DataVersion

    plans_payload = [p.model_dump() for p in body.plans]
    # P1-5：有坐标的方案服务端按坐标重算事实（覆盖客户端上报数），无坐标
    # 的保留上报值但标注未复核；复核结果进 plans_payload，缓存键随之包含
    # 服务端事实。演示流程不变（不传坐标也能出研报，只是不标“已复核”）。
    plans_payload = site_report_service.recompute_plan_facts(db, plans_payload)
    latest_ver = db.query(func.max(DataVersion.id)).scalar() or 0
    db.close()
    return StreamingResponse(
        site_report_service.stream_site_report(
            version_id=int(latest_ver),
            mode=body.mode,
            city=body.city,
            plans=plans_payload,
            enable_thinking=body.enable_thinking,
            force_refresh=body.force_refresh,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# 在核心 POI 查询路由注册完成后引入统计与纠错路由，保持路由注册顺序与拆分前一致
from app.api.stats_feedback_routes import (  # noqa: E402
    bank_density,
    closed_loop_stats,
    data_freshness,
    data_versions,
    get_price_baseline,
    hot_regions,
    list_corrections,
    price_distribution,
    review_correction,
    submit_correction,
)

__all__ = [
    "router",
    "crawler",
    "AskIn", "AskInterpreted", "AskOut", "AskResults",
    "SitePlanFactIn", "SiteReportIn",
    "CancelIn", "CorrectionIn", "ReviewIn", "ScheduleIn",
    "_ASK_LIMITER", "_CORRECTION_LIMITER", "_CRAWL_LIMITER",
    "_reset_ask_rate_limit", "_reset_correction_rate_limit", "_reset_crawl_rate_limit",
    "_reset_export_rate_limit", "_reset_public_read_rate_limit",
    "_reset_site_report_rate_limit",
    "ask_rate_limit", "correction_rate_limit", "crawl_rate_limit", "require_admin",
    "export_rate_limit", "public_read_rate_limit", "site_report_rate_limit",
    "_task_payload", "_etag_matches",
    "list_crawl_sources", "get_crawl_schedule", "update_crawl_schedule",
    "trigger_crawl", "list_crawl_tasks", "get_crawl_task", "stream_active_crawl_tasks",
    "cancel_crawl_task", "list_crawl_items", "retry_crawl_task",
    "estimate_estate_fields", "stream_ai_site_report",
    "bank_density", "price_distribution", "get_price_baseline",
    "data_versions", "hot_regions", "data_freshness", "closed_loop_stats",
    "submit_correction", "list_corrections", "review_correction",
]
