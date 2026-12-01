"""用户反馈与业务闭环服务（赛题四核心）。

闭环链路：
  用户提交纠错/补充 → AI/规则引擎给出审核建议 → 审核队列
  → 审核通过 → 更新数据库 → 同步地图/列表 → 数据版本留痕
  用户反馈「新增银行」→ 触发区域重新抓取
  用户查询热点 → 驱动抓取策略调整（记录在 query_logs，供定时器按热度优先抓取）

安全约束：纠错字段必须命中 ai_service.EDITABLE_FIELDS 白名单，
禁止用户通过纠错接口改写主键、poi_id、版本号或 SQLAlchemy 内部属性。
"""
import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.redaction import redact_text
from app.models.poi import Bank, Community, Correction, DataVersion
from app.services import ai_service, crawler

logger = logging.getLogger(__name__)

# 允许「新增 POI」类反馈（不由 _apply_correction 回写，而是触发重新抓取）
FEEDBACK_ONLY_TYPES = ("new_bank", "new_community")


def submit_correction(db: Session, target_type: str, target_id: int | None,
                      poi_name: str, field: str, old_value: str,
                      new_value: str, note: str = "") -> dict:
    """提交纠错/补充，进入审核队列（默认 pending）。

    同时生成 AI 辅助审核建议：配置了大模型密钥时调用 LLM，
    否则/失败时自动降级为本地规则引擎，**不影响提交主流程**。
    非法 target_type / 越权字段 / 目标记录不存在均抛 ValueError，由路由层转成 400。

    必须校验目标存在：否则任意 target_id（如 999999999）都能入队，
    审核时 _apply_correction 查不到行会返回 applied=False，记录永久停在
    pending，管理员反复点「通过」也无解，队列被垃圾数据污染。
    """
    if target_type not in (*ai_service.EDITABLE_FIELDS.keys(), *FEEDBACK_ONLY_TYPES):
        raise ValueError(f"不支持的纠错类型：{target_type}")
    if target_type in ai_service.EDITABLE_FIELDS:
        if field not in ai_service.EDITABLE_FIELDS[target_type]:
            raise ValueError(f"字段 {field} 不在可纠错白名单内")
        if not target_id:
            raise ValueError("对已有 POI 纠错必须提供 target_id")
        model = Bank if target_type == "bank" else Community
        if db.get(model, target_id) is None:
            raise ValueError(
                f"目标记录不存在（{target_type} id={target_id}），"
                "可能已被清理，请刷新页面后重新选择"
            )

    # 幂等去重：防止用户双击或重复提交完全相同的 pending 纠错，避免队列污染与重复调 LLM
    dup_q = db.query(Correction).filter(
        Correction.status == "pending",
        Correction.target_type == target_type,
        Correction.field == field,
        Correction.new_value == new_value,
    )
    if target_type in FEEDBACK_ONLY_TYPES:
        dup_q = dup_q.filter(Correction.poi_name == poi_name)
    else:
        dup_q = dup_q.filter(Correction.target_id == target_id)
    existing = dup_q.order_by(Correction.id.desc()).first()
    if existing is not None:
        return {
            "id": existing.id,
            "status": existing.status,
            "ai_suggestion": existing.ai_suggestion or "",
            "ai_source": "cached",
            "deduplicated": True,
        }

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
    # 新纠错入队不写 DataVersion，须主动失效统计短缓存，让 closed-loop 立刻反映新 pending 数
    from app.services import stats_cache
    stats_cache.invalidate_stats_cache()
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
    # 行锁：并发双击「通过」时只有一个事务能把 pending 改成 approved。
    # SQLite（本地单测）不支持 FOR UPDATE，SQLAlchemy 会自动忽略该子句。
    query = db.query(Correction).filter(Correction.id == correction_id)
    try:
        c = query.with_for_update().first()
    except Exception:  # noqa: BLE001
        db.rollback()
        c = query.first()
    if not c:
        return {"error": "correction not found"}
    if c.status != "pending":
        return {"error": "already reviewed", "status": c.status}

    if not approve:
        c.status = "rejected"
        c.reviewer = reviewer
        c.reviewed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.commit()
        # 驳回不写 DataVersion，须主动失效统计短缓存，让采纳率与审核时长立刻更新
        from app.services import stats_cache
        stats_cache.invalidate_stats_cache()
        return {"id": c.id, "status": "rejected"}

    # 「新增 POI」类反馈不回写主表（改为触发重新抓取），applied=False 属预期结果
    is_feedback_only = c.target_type in FEEDBACK_ONLY_TYPES
    try:
        applied = _apply_correction(db, c)
    except Exception as e:  # noqa: BLE001
        _record_failed_review(db, c, f"回写异常：{e}")
        return {"error": "apply failed", "status": "pending",
                "detail": f"回写主表时发生异常，记录仍为 pending，可修正后重新审核：{e}"}

    if not applied and not is_feedback_only:
        # 关键：回写失败不能标 approved，更不能写「变更 1 条」的假留痕。
        # 保持 pending 让管理员修正数据后重新审核，同时留一条 failed 版本便于追溯。
        _record_failed_review(db, c, "字段或目标记录未通过白名单 / 数值范围校验")
        return {"error": "apply failed", "status": "pending",
                "detail": "纠错内容未能回写主表（字段不在白名单、目标不存在或数值越界），记录仍为 pending，可修正后重新审核"}

    c.status = "approved"
    c.reviewer = reviewer
    c.reviewed_at = datetime.now(timezone.utc).replace(tzinfo=None)

    # 「主表回写 + correction 状态 approved + DataVersion 留痕」合并为同一事务：
    # 一次 commit 要么全部生效、要么全部回滚，杜绝「标了 approved 却没留痕」。
    # record_count 取真实回写结果：新增 POI 类反馈为 0（实际变更由后续抓取产生）。
    version = DataVersion(
        source="user_correction", category=c.target_type,
        keyword=c.poi_name, record_count=1 if applied else 0, status="done",
        detail={
            "correction_id": c.id, "field": c.field, "applied": applied,
            "feedback_only": is_feedback_only,
            "ai_suggestion": c.ai_suggestion or "",
        },
    )
    db.add(version)
    try:
        db.commit()
    except Exception as e:  # noqa: BLE001
        # 提交失败：主表回写与状态变更都未生效。明确恢复 pending、写一条
        # failed 版本留痕；绝不失效缓存、绝不触发反馈抓取（数据并没有变更）。
        db.rollback()
        c.status = "pending"
        reason = redact_text(str(e))
        _record_failed_review(db, c, f"审核事务提交失败：{reason}")
        return {"error": "apply failed", "status": "pending",
                "detail": f"审核结果提交失败，记录仍为 pending，可修正后重新审核：{reason}"}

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
        except crawler.CrawlBusy as e:  # noqa: BLE001
            # 抓取槽位已满只记录并忽略，不能影响审核结果
            logger.info("反馈触发抓取跳过（抓取槽位已满）: %s", e)
        except Exception:  # noqa: BLE001
            # 重新抓取失败不影响审核结果，任务表里会留下 failed 记录
            pass

    return {"id": c.id, "status": "approved", "applied": applied}


def _record_failed_review(db: Session, c: Correction, reason: str) -> None:
    """审核回写失败时留一条 failed 版本，且回滚未提交的半成品改动。

    失败留痕让「为什么这条纠错一直没生效」在管理端可查；record_count=0
    明确表示主表没有发生变更，避免把失败审核伪装成一次成功更新。
    """
    cid, target_type, poi_name, field = c.id, c.target_type, c.poi_name, c.field
    db.rollback()
    try:
        version = DataVersion(
            source="user_correction", category=target_type,
            keyword=poi_name, record_count=0, status="failed",
            detail={"correction_id": cid, "field": field,
                    "applied": False, "reason": reason[:500]},
        )
        db.add(version)
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()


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
    # 只有「均价」被用户核实后才可标记为真实标注（source=user_verified），
    # 因为 estate_service 的 IDW 插值唯一读取的就是 avg_price。
    # 仅核实建成年代 / 物业费时不得改 source：否则该行由本服务估算出来的
    # 均价会被误当成真实价格喂给插值，形成「用估算推估算」的合规硬伤。
    # 其它字段的核实留痕本来就完整保存在 corrections 审核队列里。
    if c.target_type == "community" and field == "avg_price":
        obj.source = "user_verified"
        # 同步 price_origin，防止原 crawled 小区核实后被闭环指标同时计入 verified 与 crawled
        obj.price_origin = "user_verified"
        obj.price_as_of = datetime.now(timezone.utc).strftime("%Y-%m")
    if field == "name" and hasattr(obj, "pinyin_initials"):
        from app.services import search_service
        obj.pinyin_initials, obj.pinyin_full = search_service.pinyin_forms(obj.name or "")
    obj.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    return True


def hot_query_regions(db: Session, limit: int = 10, city: str | None = None) -> list[dict]:
    """统计查询热点区域（用于优化抓取策略：热门区域优先更新）。

    必须按城市收口。区县名只在城市内有意义：「福田区」属于深圳，与其它城市
    互不相干；不过滤时切到广州的洞察页会直接列出深圳的福田 / 南山排名，
    定时器也会拿着外市区县名去按 AMAP_CITY 抓取，抓回来的东西全是错的。

    早期日志有 city 为空但 district 已填的行（一句话查没解析出城市时）。
    这类行不能简单丢弃、也绝不能算进别的城市：用该城市真实存在的区县名单
    回补——名单来自库里的 Bank / Community，天然只含本市区县。
    """
    from sqlalchemy import and_, func, or_

    from app.models.poi import QueryLog
    from app.services.poi_service import _city_names

    q = (
        db.query(QueryLog.district, func.count(QueryLog.id))
        .filter(QueryLog.district != "")
    )
    names = _city_names(city) if city else ()
    if names:
        known = {
            d for (d,) in db.query(Bank.district).filter(
                Bank.city.in_(names), Bank.district != "").distinct()
        } | {
            d for (d,) in db.query(Community.district).filter(
                Community.city.in_(names), Community.district != "").distinct()
        }
        cond = QueryLog.city.in_(names)
        if known:
            cond = or_(cond, and_(QueryLog.city == "", QueryLog.district.in_(known)))
        q = q.filter(cond)
    rows = (
        q.group_by(QueryLog.district)
        .order_by(func.count(QueryLog.id).desc())
        .limit(limit)
        .all()
    )
    return [{"district": d, "count": c} for d, c in rows]


def batch_review_corrections(
    db: Session, ids: list[int], approve: bool, reviewer: str = "admin"
) -> dict:
    """批量审核纠错：去重保序逐条执行，单条失败不阻断其余条目。"""
    unique_ids = list(dict.fromkeys(int(i) for i in ids))
    results: list[dict] = []
    succeeded = 0
    failed = 0
    for cid in unique_ids:
        res = review_correction(db, cid, approve=approve, reviewer=reviewer)
        if "error" in res:
            failed += 1
            results.append({
                "id": cid,
                "ok": False,
                "error": res.get("detail") or res["error"],
            })
        else:
            succeeded += 1
            results.append({
                "id": cid,
                "ok": True,
                "status": res.get("status", "approved" if approve else "rejected"),
                "applied": bool(res.get("applied", False)),
            })
    return {
        "ok": failed == 0,
        "total": len(unique_ids),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }
