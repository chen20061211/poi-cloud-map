"""统计分析、数据版本、基准溯源与用户纠错审核闭环路由。"""
from typing import Literal

from fastapi import Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import (BatchReviewIn, CorrectionIn, ReviewIn,
                          admin_actor, correction_rate_limit,
                          poi_router as router, public_read_rate_limit,
                          require_admin)
from app.api.schemas import DistrictCountOut, PriceDistributionOut
from app.core.config import settings
from app.core.database import get_db
from app.core.redaction import redact_text
from app.data import price_baseline
from app.services import feedback_service, poi_service, quality_service, stats_cache


def _stats_cached(db: Session, name: str, city: str | None, compute):
    """按 (engine_id, latest_version_id, seed_mode, endpoint, city) 命中统计短缓存。"""
    try:
        bind_id = id(db.get_bind())
        ver = poi_service._latest_version_id(db)
        key = (bind_id, ver, bool(settings.SEED_CRAWL_MODE), name, city or "")
    except Exception:  # noqa: BLE001
        return compute()
    hit = stats_cache.get_stats_cache(key)
    if hit is not None:
        return hit
    result = compute()
    stats_cache.set_stats_cache(key, result)
    return result


# ============ 统计图表 ============
@router.get("/stats/bank-density", summary="各区县银行网点密度", response_model=DistrictCountOut)
def bank_density(city: str | None = Query(None, max_length=64),
                 __rl: None = Depends(public_read_rate_limit),
                 db: Session = Depends(get_db)):
    """各区县银行网点数量（``{district, count}``），供统计页柱状图使用。

    只统计 ``is_active`` 的点位；区县为空的归入「未知」一组，不会被静默丢掉。
    """
    return _stats_cached(
        db, "bank_density", city,
        lambda: {"items": poi_service.bank_density_stats(db, city)},
    )


@router.get("/stats/district-supply-demand", summary="各区县银行与社区供需比分析")
def district_supply_demand(city: str | None = Query(None, max_length=64),
                           __rl: None = Depends(public_read_rate_limit),
                           db: Session = Depends(get_db)):
    """按区县聚合银行数、竞对品牌数、小区数、参考均价与社区/网点供需比，辅助识别空白片区。"""
    return _stats_cached(
        db, "district_supply_demand", city,
        lambda: poi_service.district_supply_demand_stats(db, city),
    )


@router.get("/stats/blank-micro-areas", summary="全市空间网格空白微片区挖掘（B端选址推荐）")
def blank_micro_areas(city: str | None = Query(None, max_length=64),
                      top_n: int = Query(5, ge=1, le=20),
                      __rl: None = Depends(public_read_rate_limit),
                      db: Session = Depends(get_db)):
    """O(N) 空间哈希网格 + 3×3 邻域统计，推荐社区密集/均价较高/银行极少的 Top N 真实空白点。

    每个结果含网格中心坐标与可复算指标，前端点击即可飞到该位置并自动画圈测算。
    均价缺失的种子网格标注 price_confidence='none'，不虚构价格。
    """
    return _stats_cached(
        db, "blank_micro_areas", f"{city or ''}|{top_n}",
        lambda: poi_service.blank_micro_areas(db, city, top_n),
    )


@router.get("/stats/price-distribution", summary="小区均价分布", response_model=PriceDistributionOut)
def price_distribution(city: str | None = Query(None, max_length=64),
                       __rl: None = Depends(public_read_rate_limit),
                       db: Session = Depends(get_db)):
    """小区均价按固定档位分桶统计（<2万 / 2-3万 / 3-5万 / 5-8万 / >8万），附带均价与 P50/P90 分位。

    均价为 NULL 的小区不计入任何桶与分位统计，各来源占比见 ``GET /stats/price-coverage``。
    """
    return _stats_cached(
        db, "price_distribution", city,
        lambda: {
            "items": poi_service.price_distribution(db, city),
            "quantiles": poi_service.price_quantiles(db, city),
        },
    )


@router.get("/stats/service-coverage", summary="社区金融服务半径覆盖率（500m / 1km / 2km）")
def service_coverage(city: str | None = Query(None, max_length=64),
                     __rl: None = Depends(public_read_rate_limit),
                     db: Session = Depends(get_db)):
    """统计当前城市小区在 500m / 1km / 2km 内至少有 1 家银行网点覆盖的比例与 1km 盲区区县分布。"""
    return _stats_cached(
        db, "service_coverage", city,
        lambda: poi_service.service_coverage_stats(db, city),
    )


@router.get("/price-baseline", summary="房价数据的公开来源与校准口径（可追溯）")
def get_price_baseline():
    """返回当前生效的房价基准登记：双期公开锚点、8 条来源清单、口径边界。

    公开只读，不需要管理令牌、不查数据库：数据来自 ``app/data/price_baseline.py``。
    """
    return price_baseline.price_source_view()


@router.get("/data-versions", summary="数据版本记录（变更留痕）",
            dependencies=[Depends(require_admin)])
def data_versions(
    limit: int = Query(20, ge=1, le=100, description="返回条数"),
    db: Session = Depends(get_db),
):
    """每次抓取 / 用户纠错对主表的影响条数与时间，供管理端追溯。"""
    return {"items": poi_service.list_data_versions(db, limit)}


@router.get("/stats/hot-regions", summary="查询热点区域（驱动抓取策略）", response_model=DistrictCountOut)
def hot_regions(city: str | None = Query(None, max_length=64),
                __rl: None = Depends(public_read_rate_limit),
                db: Session = Depends(get_db)):
    """查询次数最多的区县排名，驱动定时调度器挑选下一轮定向重抓区县。

    `city` 必须由前端带上：区县名只在城市内可比，不带城市会把它市区县
    混进当前城市的排名（广州页面列出福田区就是这么来的）。
    """
    return {"items": feedback_service.hot_query_regions(db, city=city)}


@router.get("/stats/freshness", summary="数据质量与新鲜度（按区县四维指标 + 14 天趋势）")
def data_freshness(city: str | None = Query(None, max_length=64),
                   __rl: None = Depends(public_read_rate_limit),
                   db: Session = Depends(get_db)):
    """公开只读的数据质量度量：新鲜度 / 覆盖率 / 字段完整率 / 估算占比。"""
    return _stats_cached(
        db, "freshness", city,
        lambda: quality_service.freshness_snapshot(db, city),
    )


@router.get("/stats/closed-loop", summary="业务闭环量化指标（采纳率 / 审核时长 / 真实值占比）")
def closed_loop_stats(city: str | None = Query(None, max_length=64),
                      __rl: None = Depends(public_read_rate_limit),
                      db: Session = Depends(get_db)):
    """纠错采纳率、平均审核时长、真实值占比与查询驱动抓取证据（支持按城市收口）。"""
    return _stats_cached(
        db, "closed_loop", city,
        lambda: quality_service.closed_loop_metrics(db, city=city),
    )


@router.get("/stats/anomalies", summary="数据质量异常自动巡检（坐标 / 缺字段 / 异常价 / 疑似重复）")
def data_anomalies(
    city: str | None = Query(None, max_length=64),
    limit: int = Query(50, ge=1, le=200, description="最多返回的异常明细条数"),
    __rl: None = Depends(public_read_rate_limit),
    db: Session = Depends(get_db),
):
    """扫描活跃点位的坐标越界、关键字段缺失、异常均价与疑似同区县跨源重复记录。"""
    return _stats_cached(
        db, f"anomalies:{limit}", city,
        lambda: quality_service.detect_anomalies(db, city=city, limit=limit),
    )


# ============ 用户反馈 / 纠错（业务闭环）============
@router.post("/corrections", summary="提交纠错并生成 AI 审核建议")
def submit_correction(body: CorrectionIn, db: Session = Depends(get_db),
                      _rl: None = Depends(correction_rate_limit)):
    """写入审核队列（pending）。返回 AI 建议文本与来源（llm / rules）。

    AI 服务不可用时自动降级为规则引擎，接口保持公开但挂有滑动窗口限流。
    """
    try:
        return feedback_service.submit_correction(
            db,
            target_type=body.target_type,
            target_id=body.target_id,
            poi_name=body.poi_name,
            field=body.field,
            old_value=body.old_value,
            new_value=body.new_value,
            note=body.note,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/corrections/recent-approved",
            summary="公开查询近期已审核生效的众包纠错公示（无需管理令牌）")
def get_recent_approved_corrections(
    limit: int = Query(8, ge=1, le=20, description="返回条数"),
    __rl: None = Depends(public_read_rate_limit),
    db: Session = Depends(get_db),
):
    """免登录只读脱敏公示：仅返回审核通过并已回写主表的近期纠错记录，便于核验众包闭环。"""
    from sqlalchemy import func
    from app.models.poi import Correction

    approved_filter = func.lower(Correction.status) == "approved"
    total_approved = int(db.query(func.count(Correction.id)).filter(approved_filter).scalar() or 0)
    rows = (
        db.query(Correction)
        .filter(approved_filter)
        .order_by(Correction.reviewed_at.desc().nullslast(), Correction.id.desc())
        .limit(limit)
        .all()
    )
    return {
        "total_approved": total_approved,
        "items": [
            {
                "id": c.id,
                "target_type": c.target_type,
                "poi_name": redact_text(c.poi_name or ""),
                "field": c.field or "",
                "old_value": redact_text(c.old_value or ""),
                "new_value": redact_text(c.new_value or ""),
                "reviewed_at": poi_service.iso_utc(c.reviewed_at),
                "created_at": poi_service.iso_utc(c.created_at),
            }
            for c in rows
        ],
    }


@router.get("/corrections/{correction_id}/status",
            summary="公开查询单条反馈/纠错回执状态（无需管理令牌）")
def get_correction_status(correction_id: int, db: Session = Depends(get_db)):
    """面向普通提交者的回执状态查询：只返回编号、目标名称、字段与审核状态，不暴露敏感信息。"""
    from app.models.poi import Correction

    row = db.get(Correction, correction_id)
    if row is None:
        raise HTTPException(status_code=404, detail="未找到该反馈编号")
    return {
        "id": row.id,
        "target_type": row.target_type,
        "poi_name": row.poi_name or "",
        "field": row.field or "",
        "status": row.status or "pending",
        "created_at": poi_service.iso_utc(row.created_at),
        "reviewed_at": poi_service.iso_utc(row.reviewed_at),
    }


@router.get("/corrections", summary="纠错审核队列",
            dependencies=[Depends(require_admin)])
def list_corrections(
    status: Literal["pending", "approved", "rejected"] | None = Query(None),
    db: Session = Depends(get_db),
):
    """管理端按状态查看队列，含字段、新旧值、AI 审核建议与审核人。"""
    items = feedback_service.list_corrections(db, status)
    return {
        "items": [
            {
                "id": c.id, "target_type": c.target_type, "target_id": c.target_id,
                "poi_name": c.poi_name, "field": c.field,
                "old_value": redact_text(c.old_value), "new_value": redact_text(c.new_value),
                "note": redact_text(c.note), "ai_suggestion": redact_text(c.ai_suggestion or ""),
                "status": c.status, "reviewer": c.reviewer,
                "created_at": poi_service.iso_utc(c.created_at),
            }
            for c in items
        ]
    }


@router.post("/corrections/batch-review",
             summary="批量审核纠错（逐条容错并回写主表）",
             dependencies=[Depends(require_admin)])
def batch_review_corrections(body: BatchReviewIn, db: Session = Depends(get_db)):
    """批量通过或拒绝最多 50 条纠错记录；单条已审核或不存在时记入失败明细，不阻断其余条目。

    审核人取服务端派生的 ``admin_actor()``，忽略请求体里的 reviewer（P2 合同项）。
    """
    return feedback_service.batch_review_corrections(
        db, body.ids, approve=body.approve, reviewer=admin_actor()
    )


@router.post("/corrections/{correction_id}/review",
             summary="审核纠错并通过后回写主表",
             dependencies=[Depends(require_admin)])
def review_correction(correction_id: int, body: ReviewIn,
                      db: Session = Depends(get_db)):
    """通过后按字段白名单更新 banks / communities，并写入 data_versions。

    审核人取服务端派生的 ``admin_actor()``，忽略请求体里的 reviewer（P2 合同项）。
    """
    result = feedback_service.review_correction(
        db, correction_id, approve=body.approve, reviewer=admin_actor()
    )
    if "error" in result:
        if result["error"] == "correction not found":
            raise HTTPException(status_code=404, detail="纠错记录不存在")
        if result["error"] == "apply failed":
            raise HTTPException(status_code=422, detail=result.get("detail", "纠错回写失败"))
        raise HTTPException(status_code=409, detail="该纠错已审核，不能重复处理")
    return result
