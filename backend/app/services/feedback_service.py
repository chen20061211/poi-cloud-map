"""用户反馈与业务闭环服务（赛题四核心）。

闭环链路：
  用户提交纠错/补充 → 审核队列 → 审核通过 → 更新数据库 → 同步地图/列表
  用户反馈「新增银行」→ 触发区域重新抓取
  用户查询热点 → 驱动抓取策略调整（记录在 query_logs，供定时器按热度优先抓取）
"""
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.poi import Bank, Community, Correction, DataVersion
from app.services import crawler


def submit_correction(db: Session, target_type: str, target_id: int | None,
                      poi_name: str, field: str, old_value: str,
                      new_value: str, note: str = "") -> dict:
    """提交纠错/补充，进入审核队列（默认 pending）。"""
    correction = Correction(
        target_type=target_type,
        target_id=target_id,
        poi_name=poi_name,
        field=field,
        old_value=old_value,
        new_value=new_value,
        note=note,
        status="pending",
    )
    db.add(correction)
    db.commit()
    return {"id": correction.id, "status": correction.status}


def list_corrections(db: Session, status: str | None = None) -> list[Correction]:
    """列出纠错队列（管理端审核用）。"""
    q = db.query(Correction)
    if status:
        q = q.filter(Correction.status == status)
    return q.order_by(Correction.created_at.desc()).all()


def review_correction(db: Session, correction_id: int, approve: bool,
                      reviewer: str = "admin") -> dict:
    """审核纠错：通过则更新数据库，拒绝则标记。

    通过后：
    - 若为已有记录纠错（target_id 存在）→ 更新对应字段
    - 若为「新增银行/小区」且通过了 → 触发该区域重新抓取（自动补全）
    """
    c = db.query(Correction).filter(Correction.id == correction_id).first()
    if not c:
        return {"error": "correction not found"}
    if c.status != "pending":
        return {"error": "already reviewed", "status": c.status}

    if not approve:
        c.status = "rejected"
        c.reviewer = reviewer
        c.reviewed_at = datetime.utcnow()
        db.commit()
        return {"id": c.id, "status": "rejected"}

    # 审核通过，应用修改
    applied = _apply_correction(db, c)

    c.status = "approved"
    c.reviewer = reviewer
    c.reviewed_at = datetime.utcnow()
    db.commit()

    # 记录版本
    version = DataVersion(
        source="user_correction", category=c.target_type,
        keyword=c.poi_name, record_count=1, status="done",
        detail={"correction_id": c.id, "field": c.field, "applied": applied},
    )
    db.add(version)
    db.commit()

    # 「新增银行」类反馈：审核通过后触发区域重新抓取，体现闭环
    if c.target_type in ("new_bank", "new_community") and c.new_value:
        try:
            crawler.run_crawl(
                "bank" if c.target_type == "new_bank" else "community",
                city=None, keyword=c.new_value, trigger_type="feedback",
            )
        except Exception:  # noqa: BLE001
            pass

    return {"id": c.id, "status": "approved", "applied": applied}


def _apply_correction(db: Session, c: Correction) -> bool:
    """将纠错应用到对应表。返回是否成功应用。"""
    field = c.field
    value = c.new_value

    if c.target_type == "bank" and c.target_id:
        obj = db.query(Bank).filter(Bank.id == c.target_id).first()
    elif c.target_type == "community" and c.target_id:
        obj = db.query(Community).filter(Community.id == c.target_id).first()
    else:
        return False

    if not obj:
        return False

    # 价格/年代/经纬度等数值字段做类型转换
    if field in ("avg_price", "property_fee"):
        try:
            value = float(value)
        except (ValueError, TypeError):
            return False
    elif field in ("built_year",):
        try:
            value = int(value)
        except (ValueError, TypeError):
            return False
    elif field in ("lng", "lat"):
        try:
            value = float(value)
        except (ValueError, TypeError):
            return False

    if hasattr(obj, field):
        setattr(obj, field, value)
        obj.updated_at = datetime.utcnow()
        return True
    return False


def hot_query_regions(db: Session, limit: int = 10) -> list[dict]:
    """统计查询热点区域（用于优化抓取策略：热门区域优先更新）。"""
    from sqlalchemy import func
    from app.models.poi import QueryLog
    rows = (
        db.query(QueryLog.district, func.count(QueryLog.id))
        .filter(QueryLog.district != "")
        .group_by(QueryLog.district)
        .order_by(func.count(QueryLog.id).desc())
        .limit(limit)
        .all()
    )
    return [{"district": d, "count": c} for d, c in rows]
