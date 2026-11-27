"""赛题四：主表直接编辑与人工录入（字段级变更留痕）。

老师宣讲对第四赛题的追问是「银行网点和房地产信息是从哪里来的，是爬虫
还是人工录入」「每条信息不能编辑吗，编辑入口在哪里」「列表式查询入口」。
原有 ``corrections`` 审核队列只覆盖「用户提议 → 管理员审核通过后回写」这一条
**间接**路径，管理端既不能直接新建一条 POI，也没有可逐字段核对的编辑记录。

本服务补齐另外两条路径，并把「可追溯」做到字段级：

- **人工录入**：``create_poi`` 直接新建银行 / 小区，``source='manual'``；
  ``import_service`` 基于它批量导入 CSV，逐行校验、逐行留痕；
- **直接编辑**：``update_poi`` 按字段白名单修改主表，逐字段记录改前 / 改后；
- **停用 / 恢复**：``set_active`` 显式切换 ``is_active``，``list_inactive`` 让停用记录
  仍可在管理端找回（公共查询只显示有效行，停用后不能就此「失联」）；
- **乐观锁**：每次写操作递增 ``revision``，界面回传 ``expected_revision``，
  两人同时编辑时后提交者收到 409 而不是静默覆盖对方；
- 每次写操作都写一条 ``DataEdit`` 审计、一条 ``DataVersion``，并失效地图缓存。

与房价三层优先级的关系（重点，避免把实采价悄悄改坏）：
人工改写 ``avg_price`` 会把该行提升为 ``user_verified``（最高优先级），
清空只属于估算模型的 ``price_low/price_high``，并把数据期置为当前月；
原来的合规采集凭证仍完整保留在 ``price_quotes`` 里供溯源，不删除、不篡改。
``estate_service.run_estimation(force=True)`` 只重估 ``estimated`` 行，
``price_crawl_service`` 显式跳过 ``user_verified`` 行，因此人工核实价不会被
兜底预估或下一轮爬虫覆盖。

安全约束：可写字段由 ``FIELD_META`` 显式白名单决定，主键 / ``poi_id`` /
``source`` / ``price_origin`` / 版本号等内部列一律不接受；数值字段统一做
类型转换与合理区间校验，防止离谱值污染统计图表。
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.redaction import redact_text
from app.models.poi import Bank, Community, DataEdit, DataVersion
from app.services import poi_service

logger = logging.getLogger(__name__)


class EditValidationError(ValueError):
    """字段不在白名单 / 类型或区间不合法 / 缺少必填项。"""


class PoiNotFound(LookupError):
    """目标主表记录不存在。"""


class DuplicatePoi(Exception):
    """同名同区县的有效 POI 已存在，拒绝重复人工录入。"""


class EditConflict(Exception):
    """乐观锁冲突：打开表单后被别人改过，拒绝用旧版本覆盖新数据。"""


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# (字段名, 中文名, 控件类型, 是否必填, 提示)
# 控件类型：text / number / bool。这份元数据同时驱动后端白名单、校验与前端
# 表单渲染，避免「后端能改但界面没有入口」或「界面有字段但后端拒绝」的错位。
FIELD_META: dict[str, list[tuple[str, str, str, bool, str]]] = {
    "bank": [
        ("name", "网点名称", "text", True, "必填，如「招商银行深圳科技园支行」"),
        ("city", "城市", "text", False, "默认深圳，与列表筛选口径一致"),
        ("district", "区县", "text", False, "如 南山区"),
        ("address", "详细地址", "text", False, "街道门牌，便于地图核对"),
        ("bank_type", "银行类型", "text", False, "如 招商银行 / 工商银行"),
        ("service_type", "服务类型", "text", False, "营业厅 / ATM / 自助网点"),
        ("business_hours", "营业时间", "text", False, "如 09:00-17:00（周一至周五）"),
        ("phone", "联系电话", "text", False, "多个号码用分号分隔"),
        ("lng", "经度", "number", True, "中国范围 73~135"),
        ("lat", "纬度", "number", True, "中国范围 3~54"),
        ("is_active", "是否有效", "bool", False, "关闭后不再出现在列表与地图"),
    ],
    "community": [
        ("name", "小区名称", "text", True, "必填，如「华润城润府」"),
        ("city", "城市", "text", False, "默认深圳，与列表筛选口径一致"),
        ("district", "区县", "text", False, "如 南山区"),
        ("address", "详细地址", "text", False, "街道门牌，便于地图核对"),
        ("built_year", "建成年代", "number", False, "1900~2100"),
        ("avg_price", "均价（元/㎡）", "number", False, "填写后标记为人工核实价，优先级最高"),
        ("property_fee", "物业费（元/㎡/月）", "number", False, "0~100"),
        ("lng", "经度", "number", True, "中国范围 73~135"),
        ("lat", "纬度", "number", True, "中国范围 3~54"),
        ("is_active", "是否有效", "bool", False, "关闭后不再出现在列表与地图"),
    ],
}

# 数值合理区间：与 ai_service.NUMERIC_RANGES 同口径，纠错审核与本服务共用一套边界
NUMERIC_RANGES: dict[str, tuple[float, float]] = {
    "avg_price": (0, 1_000_000),
    "property_fee": (0, 100),
    "built_year": (1900, 2100),
    "lng": (73, 135),
    "lat": (3, 54),
}

_TRUE_WORDS = ("1", "true", "yes", "是", "on", "y")
_FALSE_WORDS = ("0", "false", "no", "否", "off", "n")

_MODELS = {"bank": Bank, "community": Community}
_LABELS = {"bank": "银行网点", "community": "小区"}

EDITABLE: dict[str, set[str]] = {
    t: {f[0] for f in fields} for t, fields in FIELD_META.items()
}
_META: dict[str, dict[str, tuple[str, str, str, bool, str]]] = {
    t: {f[0]: f for f in fields} for t, fields in FIELD_META.items()
}


def field_schema() -> dict:
    """可编辑字段元数据：前端据此渲染表单，评委据此核对字段白名单。

    公开只读，不查库：字段清单是代码里的常量，保证「界面上能改的」与
    「后端允许改的」永远同源，不会出现两套清单漂移。
    """
    return {
        "types": {
            t: {
                "label": _LABELS[t],
                "fields": [
                    {
                        "key": key, "label": label, "type": kind,
                        "required": required, "hint": hint,
                        "range": list(NUMERIC_RANGES.get(key, ())) or None,
                    }
                    for key, label, kind, required, hint in fields
                ],
            }
            for t, fields in FIELD_META.items()
        },
        "sources": [
            {"key": "amap", "label": "高德官方 API", "kind": "api"},
            {"key": "web", "label": "合规网页爬虫", "kind": "crawler"},
            {"key": "crawled", "label": "房价合规采集", "kind": "crawler"},
            {"key": "seed", "label": "离线演示种子", "kind": "seed"},
            {"key": "manual", "label": "人工录入 / 直接编辑", "kind": "manual"},
            {"key": "user_verified", "label": "人工核实价", "kind": "manual"},
        ],
        "price_priority": ["user_verified", "crawled", "estimated"],
        "notice": (
            "人工录入与直接编辑仅对管理端开放，逐字段留痕；"
            "人工核实的均价优先级高于实采价与兜底预估，原始采集凭证不会被删除。"
        ),
    }


def _coerce(target_type: str, field: str, value):
    """把请求里的字符串/数字归一化为列类型，越界或不合法抛 EditValidationError。"""
    if target_type not in _META or field not in _META[target_type]:
        raise EditValidationError(f"字段 {field} 不在可编辑白名单内")
    kind = _META[target_type][field][2]
    if kind == "bool":
        if isinstance(value, bool):
            return value
        s = str(value).strip().lower()
        if s in _TRUE_WORDS:
            return True
        if s in _FALSE_WORDS:
            return False
        raise EditValidationError(f"「{_META[target_type][field][1]}」须为是/否")
    if kind == "number":
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        try:
            num = float(value)
        except (TypeError, ValueError) as e:
            raise EditValidationError(f"「{_META[target_type][field][1]}」须为数字") from e
        lo, hi = NUMERIC_RANGES.get(field, (0, 1_000_000))
        if not (lo <= num <= hi):
            raise EditValidationError(
                f"「{_META[target_type][field][1]}」须在 {lo:g}~{hi:g} 之间"
            )
        return int(num) if field == "built_year" else num
    # text：统一去首尾空白、限长，并做防御性脱敏（防把 Key 粘进审计）
    text = "" if value is None else redact_text(str(value).strip())
    if len(text) > 500:
        raise EditValidationError(f"「{_META[target_type][field][1]}」不能超过 500 字")
    return text


def _display(value) -> object:
    """审计里存的是可 JSON 序列化的值，不能塞 ORM 对象或 datetime。"""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _same(old, new) -> bool:
    """判断字段是否真的变化：空串与 NULL 视为同一个「空」。"""
    if old is None and (new is None or new == ""):
        return True
    if new is None and old == "":
        return True
    if isinstance(old, (int, float)) and isinstance(new, (int, float)):
        return abs(float(old) - float(new)) < 1e-9
    return old == new


def _check_revision(obj, expected) -> int:
    """返回当前乐观锁版本号；界面回传的旧版本与库中不符时抛冲突。

    ``expected=None`` 表示调用方不参与并发控制（脚本 / 旧客户端），此时只
    返回当前版本。旧库补列前或单测轻量桩对象没有 ``revision``，按 1 处理。
    """
    current = int(getattr(obj, "revision", 1) or 1)
    if expected is None:
        return current
    try:
        want = int(expected)
    except (TypeError, ValueError) as exc:
        raise EditValidationError("expected_revision 须为整数") from exc
    if want != current:
        raise EditConflict(
            f"该记录已被其他人修改（当前版本 {current}，打开表单时是 {want}），"
            "请刷新后重新编辑，避免覆盖已有改动"
        )
    return current


def _serialize(obj) -> dict:
    return (poi_service._bank_to_dict(obj) if isinstance(obj, Bank)
            else poi_service._community_to_dict(obj))


def _invalidate_cache() -> None:
    """主表变更后失效地图缓存，否则地图上还是旧点位 / 旧价格。"""
    from app.services import map_cache
    map_cache.invalidate_map_cache()


def _write_audit(db: Session, *, target_type: str, target_id: int, poi_name: str,
                 action: str, changes: list[dict], reason: str, actor: str) -> DataEdit:
    row = DataEdit(
        target_type=target_type, target_id=target_id, poi_name=poi_name,
        action=action, changes_json=json.dumps(changes, ensure_ascii=False),
        reason=redact_text(reason or "")[:300], actor=(actor or "admin")[:64],
        source="manual",
    )
    db.add(row)
    return row


def _write_version(db: Session, *, target_type: str, obj, action: str,
                   changed_fields: list[str]) -> None:
    db.add(DataVersion(
        source="manual", category=target_type,
        city=getattr(obj, "city", "") or "",
        keyword=f"{action}:{getattr(obj, 'name', '')}"[:200],
        record_count=1, status="done",
        detail={"action": action, "poi_id": getattr(obj, "poi_id", ""),
                "fields": changed_fields},
    ))


def create_poi(db: Session, target_type: str, fields: dict,
               reason: str = "", actor: str = "admin") -> dict:
    """人工录入一条银行 / 小区，逐字段留痕并标记为 ``source='manual'``。

    ``poi_id`` 用 ``manual-`` 前缀 + 内容/时间散列生成，既满足唯一约束，
    也能在数据库与导出 CSV 里一眼区分「这条是人工录入的，不是爬来的」。
    """
    if target_type not in _MODELS:
        raise EditValidationError("不支持的数据类型，仅支持 bank / community")
    if not isinstance(fields, dict):
        raise EditValidationError("fields 须为「字段名 -> 值」对象")

    unknown = set(fields) - EDITABLE[target_type]
    if unknown:
        raise EditValidationError(f"字段不在可编辑白名单内：{', '.join(sorted(unknown))}")

    values = {k: _coerce(target_type, k, v) for k, v in fields.items()}
    values.setdefault("city", "深圳")
    values.setdefault("is_active", True)
    for key in ("name", "lng", "lat"):
        if values.get(key) in (None, ""):
            raise EditValidationError(
                f"「{_META[target_type][key][1]}」为必填项，人工录入时必须提供"
            )

    model = _MODELS[target_type]
    duplicate = (db.query(model)
                 .filter(model.name == values["name"],
                         model.district == (values.get("district") or ""),
                         model.is_active.is_(True))
                 .first())
    if duplicate:
        raise DuplicatePoi(
            f"已存在同名同区县的{_LABELS[target_type]}（id={duplicate.id}），"
            "请直接编辑该记录，不要重复录入"
        )

    raw = f"{target_type}|{values['name']}|{values['lng']}|{values['lat']}|{time.time_ns()}"
    poi_id = "manual-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]

    obj = model(poi_id=poi_id, source="manual", version_id=0,
                created_at=_utcnow(), updated_at=_utcnow())
    for key, val in values.items():
        setattr(obj, key, val)
    # 人工录入时即时生成拼音索引列，确保新录入点位立刻支持首字母/全拼搜索
    if hasattr(obj, "pinyin_initials"):
        from app.services import search_service
        obj.pinyin_initials, obj.pinyin_full = search_service.pinyin_forms(obj.name or "")
    from app.data.cities import city_province
    resolved_province = city_province(values.get("city")) or "广东省"
    # JSONB 列显式给空列表，避免不同方言下 default 的序列化差异
    if target_type == "bank":
        obj.tags = []
        obj.province = resolved_province
    else:
        obj.facilities = []
        obj.province = resolved_province
        # 人工录入即人工核实价：优先级最高，不带估算模型的经验波动带。
        # source 沿用既有的 user_verified 取值，让 estate_service 的 force 重估
        # 与 price_crawl_service 的回写闸门都能显式识别；「人工录入」这一
        # 数据血缘不丢失，仍完整保存在 manual- 前缀的 poi_id、DataEdit 审计
        # 与 DataVersion(source='manual') 三处。
        if values.get("avg_price") is not None:
            obj.source = "user_verified"
            obj.price_origin = "user_verified"
            obj.price_as_of = datetime.now(timezone.utc).strftime("%Y-%m")
            obj.price_ref_url = ""
            obj.price_sample_count = 0
            obj.price_low = None
            obj.price_high = None
            obj.confidence = 1.0

    db.add(obj)
    db.flush()  # 先拿到自增 id，供审计行引用

    changes = [
        {"field": key, "label": _META[target_type][key][1],
         "old": None, "new": _display(val)}
        for key, val in values.items()
    ]
    _write_audit(db, target_type=target_type, target_id=obj.id, poi_name=obj.name,
                 action="create", changes=changes, reason=reason, actor=actor)
    _write_version(db, target_type=target_type, obj=obj, action="create",
                   changed_fields=sorted(values))
    db.commit()
    _invalidate_cache()
    logger.info("人工录入 %s id=%s name=%s", target_type, obj.id, obj.name)
    return {"item": _serialize(obj), "action": "create", "changed": [c["field"] for c in changes]}


def _apply_price_verification(obj: Community) -> None:
    """人工改写均价时提升为最高优先级，并清掉只属于估算模型的字段。

    原始采集凭证在 ``price_quotes`` 中保持原样，供 ``/community/{id}/price-trace``
    回看；这里只改主表当前生效值，符合「凭证 → 现价」的分层设计。
    """
    obj.source = "user_verified"
    obj.price_origin = "user_verified"
    obj.price_as_of = datetime.now(timezone.utc).strftime("%Y-%m")
    obj.price_ref_url = ""
    obj.price_sample_count = 0
    obj.price_low = None
    obj.price_high = None
    obj.confidence = 1.0


def update_poi(db: Session, target_type: str, target_id: int, fields: dict,
               reason: str = "", actor: str = "admin",
               expected_revision: int | None = None) -> dict:
    """直接编辑一条主表记录：只改传入字段，逐字段记录改前 / 改后。

    ``expected_revision`` 为打开表单时读到的版本号；不传则跳过校验（兼容
    脚本调用与旧客户端）。传了但和库中不一致说明期间有人改过，抛
    ``EditConflict`` 由接口转 409，避免「后保存的人静默盖掉先保存的人」。
    没有任何字段真正变化时直接返回空变更，不写审计、不制造噪声版本记录。
    """
    if target_type not in _MODELS:
        raise EditValidationError("不支持的数据类型，仅支持 bank / community")
    if not isinstance(fields, dict):
        raise EditValidationError("fields 须为「字段名 -> 值」对象")
    if not fields:
        raise EditValidationError("请至少提交一个要修改的字段")

    unknown = set(fields) - EDITABLE[target_type]
    if unknown:
        raise EditValidationError(f"字段不在可编辑白名单内：{', '.join(sorted(unknown))}")

    obj = db.get(_MODELS[target_type], int(target_id))
    if obj is None:
        raise PoiNotFound(f"{_LABELS[target_type]} id={target_id} 不存在")
    current_revision = _check_revision(obj, expected_revision)

    values = {k: _coerce(target_type, k, v) for k, v in fields.items()}
    changes = []
    for key, new in values.items():
        old = getattr(obj, key, None)
        if _same(old, new):
            continue
        changes.append({"field": key, "label": _META[target_type][key][1],
                        "old": _display(old), "new": _display(new)})
        setattr(obj, key, new)

    if not changes:
        return {"item": _serialize(obj), "action": "update", "changed": []}

    if target_type == "community" and any(c["field"] == "avg_price" for c in changes):
        _apply_price_verification(obj)
    if any(c["field"] == "name" for c in changes) and hasattr(obj, "pinyin_initials"):
        from app.services import search_service
        obj.pinyin_initials, obj.pinyin_full = search_service.pinyin_forms(obj.name or "")
    obj.revision = current_revision + 1
    obj.updated_at = _utcnow()

    _write_audit(db, target_type=target_type, target_id=obj.id, poi_name=obj.name,
                 action="update", changes=changes, reason=reason, actor=actor)
    _write_version(db, target_type=target_type, obj=obj, action="update",
                   changed_fields=[c["field"] for c in changes])
    db.commit()
    _invalidate_cache()
    logger.info("直接编辑 %s id=%s 字段=%s", target_type, obj.id,
                ",".join(c["field"] for c in changes))
    return {"item": _serialize(obj), "action": "update",
            "changed": [c["field"] for c in changes]}


def _edit_to_dict(row: DataEdit) -> dict:
    try:
        changes = json.loads(row.changes_json) if row.changes_json else []
    except (TypeError, ValueError):
        changes = []
    return {
        "id": row.id,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "poi_name": row.poi_name,
        "action": row.action,
        "changes": changes,
        "reason": redact_text(row.reason or ""),
        "actor": row.actor,
        "source": row.source,
        "created_at": poi_service.iso_utc(row.created_at),
    }


def list_edits(db: Session, target_type: str | None = None,
               target_id: int | None = None, limit: int = 30) -> list[dict]:
    """变更审计列表：按时间倒序，可按类型 / 单条 POI 过滤。"""
    q = db.query(DataEdit)
    if target_type in _MODELS:
        q = q.filter(DataEdit.target_type == target_type)
    if target_id is not None:
        q = q.filter(DataEdit.target_id == int(target_id))
    rows = q.order_by(DataEdit.id.desc()).limit(max(1, min(int(limit), 100))).all()
    return [_edit_to_dict(r) for r in rows]


def edit_trace(db: Session, target_type: str, target_id: int) -> dict:
    """单条 POI 的完整变更历史，供「这条数据怎么来的」逐条核对。"""
    items = list_edits(db, target_type=target_type, target_id=target_id, limit=100)
    return {
        "target_type": target_type, "target_id": int(target_id),
        "items": items, "total": len(items),
    }


def set_active(db: Session, target_type: str, target_id: int, enabled: bool,
               reason: str = "", actor: str = "admin",
               expected_revision: int | None = None) -> dict:
    """停用 / 恢复一条主表记录，留痕规格与直接编辑完全一致。

    公共查询、地图、统计与 CSV 导出都只取 ``is_active=True``，所以停用后
    记录会从正常界面消失；本服务与 ``list_inactive`` 一起保证管理端仍能
    找到并恢复它，不会「停用即失联」。停用不删除任何行，房价原始凭证、
    历史审计与变更版本全部保留。
    """
    if target_type not in _MODELS:
        raise EditValidationError("不支持的数据类型，仅支持 bank / community")
    obj = db.get(_MODELS[target_type], int(target_id))
    if obj is None:
        raise PoiNotFound(f"{_LABELS[target_type]} id={target_id} 不存在")
    current_revision = _check_revision(obj, expected_revision)

    old = bool(getattr(obj, "is_active", True))
    new = bool(enabled)
    if old == new:
        return {"item": _serialize(obj), "action": "active", "changed": []}

    obj.is_active = new
    obj.revision = current_revision + 1
    obj.updated_at = _utcnow()
    action = "activate" if new else "deactivate"
    word = "恢复" if new else "停用"
    changes = [{"field": "is_active", "label": "是否有效", "old": old, "new": new}]
    _write_audit(db, target_type=target_type, target_id=obj.id, poi_name=obj.name,
                 action="update", changes=changes,
                 reason=reason or f"{word}该记录", actor=actor)
    _write_version(db, target_type=target_type, obj=obj, action=action,
                   changed_fields=["is_active"])
    db.commit()
    _invalidate_cache()
    logger.info("%s %s id=%s", word, target_type, obj.id)
    return {"item": _serialize(obj), "action": action, "changed": ["is_active"]}


def list_inactive(db: Session, target_type: str | None = None,
                  limit: int = 100) -> dict:
    """管理端「已停用记录」清单：公共查询看不到，但这里能找回并恢复。"""
    types = [target_type] if target_type in _MODELS else list(_MODELS)
    cap = max(1, min(int(limit), 200))
    items: list[dict] = []
    for t in types:
        model = _MODELS[t]
        rows = (db.query(model).filter(model.is_active.is_(False))
                .order_by(model.id.desc()).limit(cap).all())
        for obj in rows:
            row = _serialize(obj)
            row["target_type"] = t
            items.append(row)
    return {"items": items, "total": len(items), "limit": cap}


def edits_for_export(db: Session, target_type: str | None = None,
                     limit: int = 10000) -> list[dict]:
    """变更审计导出数据源：与界面列表同源，只是放开条数上限。"""
    q = db.query(DataEdit)
    if target_type in _MODELS:
        q = q.filter(DataEdit.target_type == target_type)
    rows = (q.order_by(DataEdit.id.desc())
            .limit(max(1, min(int(limit), 10000))).all())
    return [_edit_to_dict(r) for r in rows]
