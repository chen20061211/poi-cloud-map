"""赛题四：银行/小区 POI 查询与反馈 API 路由。"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.services import poi_service, feedback_service
from app.services import crawler

router = APIRouter(prefix="/poi", tags=["poi"])


# ============ 抓取 ============
@router.post("/crawl")
def trigger_crawl(
    category: str = Query("bank", description="bank / community"),
    city: str | None = Query(None),
    district: str | None = Query(None),
    keyword: str | None = Query(None),
    db: Session = Depends(get_db),
):
    """手动触发抓取（也可定时调用）。"""
    task_id = crawler.run_crawl(category, city, district, keyword, trigger_type="manual")
    return {"task_id": task_id, "status": "started"}


@router.get("/crawl/tasks")
def list_crawl_tasks(db: Session = Depends(get_db)):
    from app.models.poi import CrawlTask
    tasks = db.query(CrawlTask).order_by(CrawlTask.id.desc()).limit(20).all()
    return {
        "items": [
            {
                "id": t.id, "category": t.category, "city": t.city,
                "trigger_type": t.trigger_type, "status": t.status,
                "total_count": t.total_count, "new_count": t.new_count,
                "error": t.error, "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in tasks
        ]
    }


# ============ 列表查询 ============
@router.get("/banks")
def get_banks(
    city: str | None = Query(None),
    district: str | None = Query(None),
    bank_type: str | None = Query(None),
    keyword: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: str = Query("id"),
    order: str = Query("asc"),
    db: Session = Depends(get_db),
):
    return poi_service.list_banks(
        db, city, district, bank_type, keyword, page, page_size, sort_by, order
    )


@router.get("/communities")
def get_communities(
    city: str | None = Query(None),
    district: str | None = Query(None),
    price_min: float | None = Query(None),
    price_max: float | None = Query(None),
    year_min: int | None = Query(None),
    year_max: int | None = Query(None),
    keyword: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: str = Query("id"),
    order: str = Query("asc"),
    db: Session = Depends(get_db),
):
    return poi_service.list_communities(
        db, city, district, price_min, price_max, year_min, year_max,
        keyword, page, page_size, sort_by, order
    )


# ============ 地图查询 ============
@router.get("/map")
def get_map_points(
    city: str | None = Query(None),
    district: str | None = Query(None),
    layers: str | None = Query(None, description="bank,community"),
    db: Session = Depends(get_db),
):
    layer_list = [s for s in (layers or "").split(",") if s] or None
    return poi_service.map_points(db, city, district, layer_list)


# ============ 组合关联查询 ============
@router.get("/community/{community_id}/nearby-banks")
def nearby_banks(community_id: int, radius: int = Query(1000), db: Session = Depends(get_db)):
    return poi_service.banks_near_community(db, community_id, radius)


@router.get("/bank/{bank_id}/nearby-communities")
def nearby_communities(bank_id: int, radius: int = Query(2000), db: Session = Depends(get_db)):
    return poi_service.communities_near_bank(db, bank_id, radius)


# ============ 统计图表 ============
@router.get("/stats/bank-density")
def bank_density(city: str | None = Query(None), db: Session = Depends(get_db)):
    return {"items": poi_service.bank_density_stats(db, city)}


@router.get("/stats/price-distribution")
def price_distribution(city: str | None = Query(None), db: Session = Depends(get_db)):
    return {"items": poi_service.price_distribution(db, city)}


@router.get("/stats/hot-regions")
def hot_regions(db: Session = Depends(get_db)):
    return {"items": feedback_service.hot_query_regions(db)}


# ============ 用户反馈 / 纠错 ============
@router.post("/corrections")
def submit_correction(body: dict, db: Session = Depends(get_db)):
    return feedback_service.submit_correction(
        db,
        target_type=body.get("target_type", "bank"),
        target_id=body.get("target_id"),
        poi_name=body.get("poi_name", ""),
        field=body.get("field", ""),
        old_value=body.get("old_value", ""),
        new_value=body.get("new_value", ""),
        note=body.get("note", ""),
    )


@router.get("/corrections")
def list_corrections(status: str | None = Query(None), db: Session = Depends(get_db)):
    items = feedback_service.list_corrections(db, status)
    return {
        "items": [
            {
                "id": c.id, "target_type": c.target_type, "target_id": c.target_id,
                "poi_name": c.poi_name, "field": c.field, "old_value": c.old_value,
                "new_value": c.new_value, "note": c.note, "status": c.status,
                "reviewer": c.reviewer,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            for c in items
        ]
    }


@router.post("/corrections/{correction_id}/review")
def review_correction(correction_id: int, body: dict, db: Session = Depends(get_db)):
    return feedback_service.review_correction(
        db, correction_id,
        approve=bool(body.get("approve", False)),
        reviewer=body.get("reviewer", "admin"),
    )
