"""回填百度 / OSM / 天地图 POI 的 ``source`` 标记（P0-2 一次性修复脚本）。

背景
----
``crawler._current_source()`` 的白名单此前只认 ``amap/web/seed/manual``，
百度 / OSM / 天地图抓取的新入库行 ``source`` 被写成 ``amap``（插件自带的
``source`` 字段在归一化时被丢弃）。代码修复（白名单 + 归一化层认插件标记）
只拦住新增行；本脚本修复已入库的存量错标行。

安全与幂等
----------
- 只改同时满足两条的行：``poi_id`` 带 ``baidu:`` / ``osm:`` / ``tianditu:``
  前缀（插件生成规则，见 ``sources/baidu_map.py`` / ``osm_overpass.py`` /
  ``tianditu.py``），且当前 ``source == "amap"``（错标的唯一形态）。
  ``source`` 已是正确值、或为 ``seed`` / ``web`` / ``manual`` 的行一律不动；
- 跨源同名去重可能把百度行融合进既有高德行（``poi_id`` 仍是高德的），
  那类行无法从 ``poi_id`` 识别，**不在**本脚本处理范围，如实记录为
  ``unidentifiable``，不盲目改写；
- ``DataVersion`` 没有 ``poi_id``，无法按行识别，不处理（来源统计以主表为准）；
- 默认 ``--dry-run`` 只统计不写库；``--apply`` 才提交；重复执行第二次
  返回全 0（已无符合条件的行），可安全重跑。

用法（容器内 / 与后端同一数据库环境）::

    python -m scripts.backfill_poi_source            # 演练：只打印将改的行数
    python -m scripts.backfill_poi_source --apply    # 真正回填并提交
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import SessionLocal  # noqa: E402
from app.models.poi import Bank, Community, CrawlItem  # noqa: E402

#: poi_id 前缀 → 正确 source（与各插件 item_to_poi 的生成规则一致）
PREFIX_TO_SOURCE = {
    "baidu:": "baidu",
    "osm:": "osm",
    "tianditu:": "tianditu",
}


def backfill_poi_sources(db, *, apply: bool = False) -> dict:
    """回填主表 + 明细表的错标来源；返回各表命中 / 已改行数。

    只改 ``source == "amap"`` 且 ``poi_id`` 带已知前缀的行；其它行不动。
    ``apply=False`` 时只统计、不提交。
    """
    result: dict[str, int] = {}
    total_changed = 0
    for model, key in ((Bank, "banks"), (Community, "communities"),
                       (CrawlItem, "crawl_items")):
        changed = 0
        for prefix, source in PREFIX_TO_SOURCE.items():
            rows = (db.query(model)
                    .filter(model.source == "amap",
                            model.poi_id.like(f"{prefix}%"))
                    .all())
            for row in rows:
                row.source = source
                changed += 1
        result[key] = changed
        total_changed += changed
    if apply and total_changed:
        db.commit()
    elif apply:
        db.rollback()
    else:
        db.rollback()
    result["total"] = total_changed
    result["applied"] = bool(apply and total_changed)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="真正写库；缺省只演练统计")
    args = parser.parse_args(argv)
    db = SessionLocal()
    try:
        result = backfill_poi_sources(db, apply=args.apply)
    finally:
        db.close()
    mode = "已提交" if args.apply else "演练（未写库）"
    print(f"[{mode}] banks={result['banks']} communities={result['communities']} "
          f"crawl_items={result['crawl_items']} total={result['total']}")
    print("说明：仅 source='amap' 且 poi_id 带 baidu:/osm:/tianditu: 前缀的行被回填；"
          "跨源融合后 poi_id 已是高德的行无法识别，未改动。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
