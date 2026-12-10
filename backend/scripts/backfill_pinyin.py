"""一次性回填 banks / communities 的拼音索引列（P2-9 前置步骤）。

背景
----
``search_service.search_pois`` 的 ASCII（拼音）路径曾含
``pinyin_initials IS NULL / = ""`` 的兜底分支，并一次拉 5000 行回内存
逐条打分；该分支已随 P2-9 修复去掉，ASCII 搜索只走拼音列下推过滤。
此前入库、且写入时未算拼音的存量行（拼音列为空）会因此搜不到，
跑一次本脚本即可补齐。

安全与幂等
----------
- 只改 ``pinyin_initials IS NULL 或 = ""`` 且 ``name`` 非空的行；
  已有拼音值的行一律不动；
- 名称算不出拼音（纯符号 / pypinyin 缺失）时写回空串，不报错、不中断；
- 默认 ``--dry-run`` 只统计；``--apply`` 才提交；重复执行第二次返回全 0。

用法::

    python -m scripts.backfill_pinyin            # 演练
    python -m scripts.backfill_pinyin --apply    # 真正回填
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import SessionLocal  # noqa: E402
from app.models.poi import Bank, Community  # noqa: E402
from app.services.search_service import pinyin_forms  # noqa: E402


def backfill_pinyin(db, *, apply: bool = False) -> dict:
    """回填两张主表的拼音列；返回各表命中行数。"""
    from sqlalchemy import or_

    result: dict[str, int] = {}
    total = 0
    for model, key in ((Bank, "banks"), (Community, "communities")):
        rows = (db.query(model)
                .filter(or_(model.pinyin_initials.is_(None),
                            model.pinyin_initials == ""),
                        model.name.isnot(None), model.name != "")
                .all())
        for row in rows:
            initials, full = pinyin_forms(row.name or "")
            row.pinyin_initials = (initials or "")[:128]
            row.pinyin_full = (full or "")[:256]
        result[key] = len(rows)
        total += len(rows)
    if apply and total:
        db.commit()
    else:
        db.rollback()
    result["total"] = total
    result["applied"] = bool(apply and total)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="真正写库；缺省只演练统计")
    args = parser.parse_args(argv)
    db = SessionLocal()
    try:
        result = backfill_pinyin(db, apply=args.apply)
    finally:
        db.close()
    mode = "已提交" if args.apply else "演练（未写库）"
    print(f"[{mode}] banks={result['banks']} communities={result['communities']} "
          f"total={result['total']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
