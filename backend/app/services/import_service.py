"""赛题四：批量人工录入（CSV 导入）。

老师宣讲追问「银行网点和房地产信息是从哪里来的，是爬虫还是人工录入」。
单条人工录入（``edit_service.create_poi``）已能回答，但真实运营里一次补录
几十条网点更常见。本模块把「人工录入」补成可批量执行的完整路径：

- **模板同源**：表头直接由 ``edit_service.FIELD_META`` 生成，中文列名与英文
  字段名都接受，不会出现「界面能填但导入不认」或反过来；
- **逐行校验、逐行留痕**：每行都走 ``create_poi`` 的白名单 / 类型 / 区间 /
  必填 / 同名去重校验，并各自写 ``DataEdit`` + ``DataVersion``；
- **部分成功语义**：一行失败不影响已成功的行，返回精确行号与原因，便于
  现场改完错误行后只重传那几行，不必整批回滚；
- **批次可追溯**：所有审计 reason 带同一个 ``batch=imp-...`` 批次号，
  「这批数据是谁、什么时候、从哪个文件录进来的」在变更记录里能一次筛出。

不做「绕过校验的批量 INSERT」：导入与手工录入必须是同一条数据血缘，
否则三层价格优先级（``user_verified > crawled > estimated``）与地图缓存
失效都会被悄悄绕过。带来的代价是每行一次 commit，因此这里限制 200 行 /
200 KB，对演示与运营补录完全够用。

零新增第三方依赖：解析用标准库 ``csv`` / ``io``，前端读文件后以文本提交。
"""
from __future__ import annotations

import csv
import io
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.services import edit_service

logger = logging.getLogger(__name__)

MAX_ROWS = 200
MAX_BYTES = 200_000


class ImportValidationError(ValueError):
    """CSV 内容不合法（空文件 / 表头无法识别 / 超限 / 类型不支持）。"""


def _meta(target_type: str):
    fields = edit_service.FIELD_META.get(target_type)
    if not fields:
        raise ImportValidationError("不支持的数据类型，仅支持 bank / community")
    return fields


def _header_map(target_type: str) -> dict[str, str]:
    """中文列名与英文字段名都映射到白名单字段，便于直接改导出文件再导回。"""
    mapping: dict[str, str] = {}
    for entry in _meta(target_type):
        key, label = entry[0], entry[1]
        mapping[key] = key
        mapping[label] = key
    return mapping


def template_csv(target_type: str) -> str:
    """返回可直接用 Excel / WPS 打开的 CSV 模板（带 BOM，含一行示例）。"""
    meta = _meta(target_type)
    samples = {
        "bank": {
            "name": "招商银行深圳科技园支行", "city": "深圳", "district": "南山区",
            "address": "科苑南路 3099 号", "bank_type": "招商银行",
            "service_type": "营业厅", "business_hours": "09:00-17:00",
            "phone": "0755-12345678", "lng": "113.95", "lat": "22.54",
            "is_active": "是",
        },
        "community": {
            "name": "示例花园", "city": "深圳", "district": "福田区",
            "address": "香蜜湖街道示例路 1 号", "built_year": "2010",
            "avg_price": "88000", "property_fee": "3.5",
            "lng": "114.05", "lat": "22.53", "is_active": "是",
        },
    }
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow([entry[1] for entry in meta])          # 中文表头
    writer.writerow([samples[target_type].get(entry[0], "") for entry in meta])
    return "\ufeff" + buf.getvalue()


def parse_rows(target_type: str, text: str) -> tuple[list[dict], list[int], list[str]]:
    """解析 CSV 文本，返回 (逐行字段, 对应原始行号, 被忽略的表头)。

    行号从 2 开始（第 1 行是表头），错误信息直接告诉用户「第几行错了」。
    空单元格不写入 fields，让 ``create_poi`` 用默认值而不是把空串塞进数值列。
    """
    _meta(target_type)
    if not isinstance(text, str) or not text.strip():
        raise ImportValidationError("CSV 内容为空，请先下载模板并填写数据")
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ImportValidationError(
            f"CSV 超过 {MAX_BYTES // 1000} KB 上限，请拆分文件后分批导入"
        )

    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff"), newline=""))
    if not reader.fieldnames:
        raise ImportValidationError("CSV 缺少表头行，请使用模板的第一行作为表头")

    mapping = _header_map(target_type)
    columns: list[tuple[str, str]] = []
    ignored: list[str] = []
    for raw in reader.fieldnames:
        head = (raw or "").strip()
        if head in mapping:
            columns.append((raw, mapping[head]))
        else:
            ignored.append(head)
    if not columns:
        raise ImportValidationError(
            "表头没有可识别字段；请下载模板，或使用中文列名 / 英文字段名"
        )

    rows: list[dict] = []
    line_numbers: list[int] = []
    for line_no, row in enumerate(reader, start=2):
        if not any(isinstance(v, str) and v.strip() for v in row.values()):
            continue  # 跳过全空行
        fields: dict = {}
        for raw, key in columns:
            value = row.get(raw)
            if isinstance(value, str):
                value = value.strip()
            if value in (None, ""):
                continue
            fields[key] = value
        rows.append(fields)
        line_numbers.append(line_no)

    if not rows:
        raise ImportValidationError("CSV 没有数据行")
    if len(rows) > MAX_ROWS:
        raise ImportValidationError(
            f"单次最多导入 {MAX_ROWS} 行，当前 {len(rows)} 行，请拆分后分批导入"
        )
    return rows, line_numbers, ignored


def import_rows(db: Session, target_type: str, rows: list[dict],
                line_numbers: list[int], reason: str = "",
                actor: str = "admin") -> dict:
    """逐行人工录入，返回批次号、成功清单与逐行错误报告。

    单行失败后 ``db.rollback()`` 只清掉该行未提交的 session 状态；成功行
    已在 ``create_poi`` 内部 commit，不受影响。这正是「部分成功」语义。
    """
    _meta(target_type)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    batch_id = f"imp-{stamp}-{uuid.uuid4().hex[:6]}"
    tag = f"batch={batch_id}" + (f" | {reason}" if reason else "")

    created: list[dict] = []
    errors: list[dict] = []
    for fields, line_no in zip(rows, line_numbers):
        try:
            result = edit_service.create_poi(
                db, target_type, fields, tag, actor,
            )
            created.append({
                "row": line_no, "id": result["item"]["id"],
                "name": result["item"]["name"],
            })
        except (edit_service.EditValidationError,
                edit_service.DuplicatePoi) as exc:
            db.rollback()
            errors.append({
                "row": line_no, "name": str(fields.get("name", "")),
                "message": str(exc),
            })

    logger.info("CSV 批次 %s：%s 共 %s 行，成功 %s，失败 %s",
                batch_id, target_type, len(rows), len(created), len(errors))
    return {
        "batch_id": batch_id,
        "target_type": target_type,
        "total": len(rows),
        "created": len(created),
        "failed": len(errors),
        "items": created,
        "errors": errors,
    }
