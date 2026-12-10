"""多源字段融合、人工核实/编辑保护、跨源同名去重与抓取明细落库。"""
import json
import logging
from datetime import datetime, timezone

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.redaction import redact_text
from app.models.poi import Bank, Community, Correction, CrawlItem, DataEdit
from app.services.crawl_normalizer import (
    _clean_value_text,
    _clip,
    _distance_m,
    _normalize_name,
    _raw_text,
    _safe_error,
    _to_float,
)

logger = logging.getLogger("poi-crawler")

# 内部列：融合时一律不碰（主键、坐标、版本、来源标记、JSON 集合列等）
_INTERNAL_FIELDS = {
    "poi_id", "source", "id", "created_at", "updated_at", "revision",
    "version_id", "is_active", "lng", "lat", "tags", "facilities",
}
# 价格相关字段：price_origin=user_verified 的人工核实价不允许被 POI 抓取覆盖
_PRICE_FIELDS = {
    "avg_price", "price_low", "price_high", "confidence", "property_fee",
    "built_year", "price_origin", "price_as_of", "price_ref_url",
    "price_sample_count",
}

#: 哨兵：人工字段保护表不可用（查询异常），写入路径见到它必须 fail-closed
PROTECTION_UNAVAILABLE = object()
#: fail-closed 时写进 CrawlItem.detail.reason / 任务 error 的中文原因
PROTECTION_UNAVAILABLE_REASON = "字段保护表不可用，为避免覆盖人工核实数据已跳过"
#: 哨兵：调用方未传保护集（历史直连调用 / 单测）
_UNSET_PROTECTION = object()


def _approved_bank_fields(db) -> dict:
    """返回「人工已核实」的银行字段：{bank.id: {field, ...}}。"""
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


def _find_cross_source(db, model, item: dict):
    """跨源同名去重：归一化名相同 + 区县相同 + 坐标<100m（坐标缺失时仅名称+区县）。

    P1-6：此前每条新 POI 都把整个区县 ``.all()`` 拉回内存逐行比对，
    抓取呈 O(N²)。现在先在 DB 侧按「区县 + 名称子串」预过滤：归一化名
    的前 3 字在原始名称里几乎总是连续出现（名称开头的 3 字极少被标点
    隔断），再叠加「名称完全相等」的兜底分支，保证精确命中不丢；随后
    仍用 Python 侧的归一化名全等 + 100m 距离做最终判定，语义不变。
    候选集另设 200 条上限，避免异常名称（如空串核心）拉回整区县。
    """
    from app.services.poi_service import _like_contains

    name = _normalize_name(item.get("name"))
    if not name:
        return None
    district = (item.get("district") or "").strip()
    try:
        query = db.query(model)
        if district:
            query = query.filter(model.district == district)
        core = name[:3]
        conds = [model.name == (item.get("name") or "").strip()]
        if core:
            conds.append(_like_contains(model.name, core))
        query = query.filter(or_(*conds)).limit(200)
        candidates = query.all()
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(candidates, (list, tuple)):
        return None
    in_lng = _to_float(item.get("lng"), 0.0) or 0.0
    in_lat = _to_float(item.get("lat"), 0.0) or 0.0
    has_coord = bool(in_lng and in_lat)
    for row in candidates:
        try:
            if _normalize_name(getattr(row, "name", "")) != name:
                continue
            if (getattr(row, "district", "") or "").strip() != district:
                continue
            if getattr(row, "is_active", True) is False:
                continue
            r_lng = _to_float(getattr(row, "lng", 0), 0.0) or 0.0
            r_lat = _to_float(getattr(row, "lat", 0), 0.0) or 0.0
            if has_coord and r_lng and r_lat:
                if _distance_m(in_lng, in_lat, r_lng, r_lat) < 100:
                    return row
            else:
                return row
        except Exception:  # noqa: BLE001
            continue
    return None


def _protected_fields(db, category: str = "bank") -> dict | None:
    """人工锁定字段：Correction(approved) + DataEdit 改过的字段（fail-closed 返回 None）。"""
    result: dict = {}
    try:
        rows = (db.query(Correction.target_id, Correction.field)
                .filter(Correction.target_type == category,
                        Correction.status == "approved",
                        Correction.target_id.isnot(None)).all())
        for tid, field in rows:
            if tid is None or field is None:
                continue
            result.setdefault(int(tid), set()).add(str(field))
    except Exception as e:  # noqa: BLE001
        logger.error("读取人工纠错保护字段失败，本轮抓取将不写入任何字段: %s",
                     _safe_error(e))
        return None
    try:
        rows = (db.query(DataEdit.target_id, DataEdit.changes_json)
                .filter(DataEdit.target_type == category).all())
        for tid, raw in rows:
            if tid is None:
                continue
            try:
                changes = json.loads(raw or "[]")
            except (TypeError, ValueError):
                continue
            if not isinstance(changes, list):
                continue
            for change in changes:
                if not isinstance(change, dict):
                    continue
                field = change.get("field")
                if field:
                    result.setdefault(int(tid), set()).add(str(field))
    except Exception as e:  # noqa: BLE001
        logger.error("读取管理端编辑保护字段失败，本轮抓取将不写入任何字段: %s",
                     _safe_error(e))
        return None
    return result


def _resolve_protected_fields(db, category: str):
    """取人工保护字段，并把「不可用」显式转成 fail-closed 哨兵。"""
    protected = _protected_fields(db, category)
    return PROTECTION_UNAVAILABLE if protected is None else protected


def write_crawl_item(db, task_id: int | None, page, cfg, poi: dict,
                     item: dict, result: dict, *, source: str) -> None:
    """把一条被处理 item 的原始值 / 清洗值 / 动作写一行 CrawlItem。"""
    if task_id is None:
        return
    changes = []
    for change in result.get("changes", [])[:20]:
        changes.append({
            "field": _clip(change.get("field", "")),
            "old": _clip(change.get("old", "")),
            "new": _clip(change.get("new", "")),
            "source": _clip(change.get("source", "")),
        })
    detail = {"changes": changes, "reason": _clip(result.get("reason", ""))}
    db.add(CrawlItem(
        task_id=int(task_id),
        category=_clip(cfg.category, 32),
        page_no=int(getattr(page, "page_no", 0) or 0),
        source=_clip(source, 64),
        poi_id=_clip(item.get("poi_id", ""), 64),
        name=_clip(item.get("name", "")),
        district=_clip(item.get("district", ""), 64),
        action=_clip(result.get("action", "invalid"), 16),
        raw_value=_raw_text(poi),
        clean_value=_clean_value_text(item),
        source_url=_clip(redact_text(getattr(page, "url", "") or "")),
        detail=json.dumps(detail, ensure_ascii=False, default=str),
        created_at=datetime.now(timezone.utc).replace(tzinfo=None),
    ))


def merge_item(db, item: dict, category: str, protected_fields=None,
               *, item_stats: dict | None = None) -> dict:
    """把一条清洗后的 POI 融合进主表，返回逐条动作结果（供 CrawlItem 明细）。"""
    def _bump(action: str) -> None:
        if item_stats is not None and action in item_stats:
            item_stats[action] += 1

    model = Bank if category == "bank" else Community
    pid = item.get("poi_id")
    if not pid:
        _bump("invalid")
        return {"action": "invalid", "changes": [], "existing_id": None,
                "reason": "缺少 poi_id，清洗后无法识别该条目"}

    if protected_fields is PROTECTION_UNAVAILABLE:
        _bump("skipped")
        return {"action": "skipped", "changes": [], "existing_id": None,
                "reason": PROTECTION_UNAVAILABLE_REASON}

    existing = None
    try:
        existing = db.query(model).filter(model.poi_id == pid).first()
    except Exception:  # noqa: BLE001
        existing = None
    matched_by_name = False
    if existing is None:
        existing = _find_cross_source(db, model, item)
        matched_by_name = existing is not None

    if existing is None:
        db.add(model(**item))
        _bump("inserted")
        return {"action": "inserted", "changes": [], "existing_id": None,
                "reason": "新点位入库"}

    existing_id = getattr(existing, "id", None)
    if getattr(existing, "is_active", True) is False:
        _bump("skipped")
        return {"action": "skipped", "changes": [], "existing_id": existing_id,
                "reason": "该记录已停用（is_active=False），抓取不修改停用行字段"}

    protected = set()
    if protected_fields:
        try:
            protected = set(protected_fields.get(existing_id, set()) or set())
        except Exception:  # noqa: BLE001
            protected = set()
    price_locked = (category == "community"
                    and (getattr(existing, "price_origin", "") or "") == "user_verified")

    changes: list[dict] = []
    locked: list[str] = []
    src = item.get("source", "") or ""
    for key, value in item.items():
        if key in _INTERNAL_FIELDS:
            continue
        if key in protected:
            locked.append(key)
            continue
        if price_locked and key in _PRICE_FIELDS:
            locked.append(key)
            continue
        if value in ("", None, [], {}):
            continue
        if not hasattr(existing, key):
            continue
        old = getattr(existing, key, None)
        if old != value:
            setattr(existing, key, value)
            changes.append({"field": key, "old": old, "new": value, "source": src})

    if changes:
        existing.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        action = "updated"
        reason = ("跨源同名去重命中既有记录，按字段级融合" if matched_by_name
                  else "命中既有记录，按字段级增量融合")
        if locked:
            reason += "（另有字段被人工锁定/价格保护跳过：" + ",".join(sorted(set(locked))) + "）"
    elif locked:
        action = "skipped"
        reason = ("字段已被人工锁定或价格优先级保护，整条跳过不覆盖："
                  + ",".join(sorted(set(locked))))
    else:
        action = "updated"
        reason = ("跨源同名去重命中，字段无变化" if matched_by_name
                  else "命中既有记录，字段无变化")
    _bump(action)
    return {"action": action, "changes": changes, "reason": reason,
            "existing_id": existing_id}


def upsert_poi(db: Session, item: dict, category: str,
               protected_fields=_UNSET_PROTECTION,
               *, item_stats: dict | None = None) -> bool:
    """增量更新 POI，返回是否新增。"""
    if protected_fields is _UNSET_PROTECTION:
        protected_fields = None
    elif protected_fields is None:
        protected_fields = PROTECTION_UNAVAILABLE
    return merge_item(
        db, item, category, protected_fields, item_stats=item_stats
    )["action"] == "inserted"
