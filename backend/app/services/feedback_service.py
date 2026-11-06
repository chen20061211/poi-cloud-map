"""用户反馈与业务闭环服务（赛题四核心）。

闭环链路：
  用户提交纠错/补充 → AI/规则引擎给出审核建议 → 审核队列
  → 审核通过 → 更新数据库 → 同步地图/列表 → 数据版本留痕
  用户反馈「新增银行」→ 触发区域重新抓取
  用户查询热点 → 驱动抓取策略调整（记录在 query_logs，供定时器按热度优先抓取）

安全约束：纠错字段必须命中 ai_service.EDITABLE_FIELDS 白名单，
禁止用户通过纠错接口改写主键、poi_id、版本号或 SQLAlchemy 内部属性。
"""
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.poi import Bank, Community, Correction, DataVersion
from app.services import ai_service, crawler

# 允许「新增 POI」类反馈（不由 _apply_correction 回写，而是触发重新抓取）
FEEDBACK_ONLY_TYPES = ("new_bank", "new_community")


def submit_correction(db: Session, target_type: str, target_id: int | None,
                      poi_name: str, field: str, old_value: str,
                      new_value: str, note: str = "") -> dict:
    """提交纠错/补充，进入审核队列（默认 pending）。

    同时生成 AI 辅助审核建议：配置了大模型密钥时调用 LLM，
    否则/失败时自动降级为本地规则引擎，**不影响提交主流程**。
    非法 target_type 或越权字段抛 ValueError，由路由层转成 HTTP 400。
    """
    if target_type not in (*ai_service.EDITABLE_FIELDS.keys(), *FEEDBACK_ONLY_TYPES):
        raise ValueError(f"不支持的纠错类型：{target_type}")
    if target_type in ai_service.EDITABLE_FIELDS:
        if field not in ai_service.EDITABLE_FIELDS[target_type]:
            raise ValueError(f"字段 {field} 不在可纠错白名单内")
        if not target_id:
            raise ValueError("对已有 POI 纠错必须提供 target_id")

    assessment = ai_service.assess_correction(
        target_type, field, old_value, new_value, note
    )
    correction = Correction(
        target_type=target_type,
        target_id=target_id,
        poi_name=poi_name,
        field=field,
        old_value=old_value,
        new_value=new_value,
        note=note,
        ai_suggestion=ai_service.format_suggestion(assessment),
        status="pending",
    )
    db.add(correction)
    db.commit()
    return {
        "id": correction.id,
        "status": correction.status,
        "ai_suggestion": correction.ai_suggestion,
        "ai_source": assessment["source"],
    }


def list_corrections(db: Session, status: str | None = None) -> list[Correction]:
    """列出纠错队列（管理端审核用）。"""
    q = db.query(Correction)
    if status:
        q = q.filter(Correction.status == status)
    return q.order_by(Correction.created_at.desc()).limit(100).all()


def review_correction(db: Session, correction_id: int, approve: bool,
                      reviewer: str = "admin") -> dict:
    """审核纠错：通过则更新数据库，拒绝则标记。

    通过后：
    - 若为已有记录纠错（target_id 存在）→ 按白名单更新对应字段
    - 若为「新增银行/小区」且通过了 → 触发该区域重新抓取（自动补全）
    - 无论哪种，均写入 data_versions，保证变更可追溯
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

    # 审核通过，应用修改（字段白名单 + 类型/范围校验在 _apply_correction 内）
    applied = _apply_correction(db, c)

    c.status = "approved"
    c.reviewer = reviewer
    c.reviewed_at = datetime.utcnow()
    db.commit()

    # 记录版本，形成「反馈 → 变更 → 可追溯」的闭环留痕
    version = DataVersion(
        source="user_correction", category=c.target_type,
        keyword=c.poi_name, record_count=1, status="done",
        detail={
            "correction_id": c.id, "field": c.field, "applied": applied,
            "ai_suggestion": c.ai_suggestion or "",
        },
    )
    db.add(version)
    db.commit()

    # 审核通过已回写主表：失效地图缓存，让纠错结果立即反映到地图
    from app.services import map_cache
    map_cache.invalidate_map_cache()

    # 「新增银行」类反馈：审核通过后触发区域重新抓取，体现闭环
    if c.target_type in FEEDBACK_ONLY_TYPES and c.new_value:
        try:
            crawler.run_crawl(
                "bank" if c.target_type == "new_bank" else "community",
                city=None, keyword=c.new_value, trigger_type="feedback",
            )
        except Exception:  # noqa: BLE001
            # 重新抓取失败不影响审核结果，任务表里会留下 failed 记录
            pass

    return {"id": c.id, "status": "approved", "applied": applied}


def _apply_correction(db: Session, c: Correction) -> bool:
    """将纠错应用到对应表。返回是否成功应用。

    两层防线：① 字段必须在 EDITABLE_FIELDS 白名单内；
    ② 数值字段必须能转换且落在 NUMERIC_RANGES 合理区间内。
    """
    field = c.field
    value = c.new_value

    allowed = ai_service.EDITABLE_FIELDS.get(c.target_type, set())
    if field not in allowed:
        return False

    if c.target_type == "bank" and c.target_id:
        obj = db.query(Bank).filter(Bank.id == c.target_id).first()
    elif c.target_type == "community" and c.target_id:
        obj = db.query(Community).filter(Community.id == c.target_id).first()
    else:
        return False
    if not obj or not hasattr(obj, field):
        return False

    # 布尔字段：前端可能传字符串，统一归一化，避免 "false" 被当成 True
    if field == "is_active":
        value = str(value).strip().lower() in ("1", "true", "yes", "是", "on")
    elif field in ("avg_price", "property_fee", "lng", "lat"):
        try:
            value = float(value)
        except (ValueError, TypeError):
            return False
        lo, hi = ai_service.NUMERIC_RANGES[field]
        if not (lo <= value <= hi):
            return False
    elif field == "built_year":
        try:
            value = int(value)
        except (ValueError, TypeError):
            return False
        lo, hi = ai_service.NUMERIC_RANGES["built_year"]
        if not (lo <= value <= hi):
            return False

    setattr(obj, field, value)
    # 房产字段（高德不返回、由合规预估生成）经用户纠错审核通过后即为真实标注：
    # 打上 user_verified，供 estate_service 的空间插值作为唯一真实基准，
    # 形成「反馈 → 审核 → 真实数据 → 更可靠的估算」闭环。
    if c.target_type == "community" and field in ("avg_price", "built_year", "property_fee"):
        obj.source = "user_verified"
    obj.updated_at = datetime.utcnow()
    return True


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
