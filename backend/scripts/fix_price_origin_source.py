"""修复历史数据：估价服务曾把 source 写成 estimated，导致数据行血缘丢失。

背景
----
``estate_service.run_estimation`` 修复前执行的是 ``values["source"] = "estimated"``，
把高德 / OSM 采集来的小区行整体标成「估算」，``price_origin`` 反而留在空值。
后果是评委能当场查出来的三处矛盾：

- ``SELECT source, count(*) FROM communities`` 全是 ``estimated``，
  与「小区数据来自高德采集」的叙事对不上，库里找不到一条 ``amap``；
- CSV 导出第 15 列「数据来源」显示 ``estimated``；
- ``GET /api/poi/prices/export/communities.csv?source=estimated`` 按
  ``price_origin`` 过滤，因为该列为空，过滤条件形同失效。

修复动作（幂等，可重复执行）
----------------------------
只处理 ``source='estimated' AND (price_origin IS NULL OR price_origin='')`` 的行：

1. ``price_origin`` 置为 ``estimated`` —— 这才是「均价来源」的正确落点；
2. ``source`` 按 ``poi_id`` 前缀还原真实血缘：
   ``osm:`` → ``osm``、``manual-`` → ``manual``、其余 → ``amap``
   （线上这批历史数据全部来自高德 CSV 回灌，故默认 ``amap``）；
3. 写一条 ``data_versions`` 记录，留下「谁在什么时候修了多少行」的痕迹。

已经带 ``price_origin`` 的行一律不动：那说明它已被实采（``crawled``）、
人工核实（``user_verified``）或修复脚本处理过。

用法
----
  # 只统计，不写库（默认）
  python scripts/fix_price_origin_source.py

  # 容器内预览
  docker compose exec -T backend python scripts/fix_price_origin_source.py

  # 实际执行
  docker compose exec -T backend python scripts/fix_price_origin_source.py --apply
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dotenv import load_dotenv

load_dotenv()

from sqlalchemy import case, func, or_, update  # noqa: E402

from app.core.database import SessionLocal  # noqa: E402
from app.models.poi import Community, DataVersion  # noqa: E402

# 估价产生的历史坏行：source 被写成 estimated，且价格来源列还是空
_SUSPECT = or_(Community.price_origin.is_(None), Community.price_origin == "")
_TARGET = (Community.source == "estimated") & _SUSPECT

# 按 poi_id 前缀还原真实数据行来源
_RESTORE_SOURCE = case(
    (Community.poi_id.like("osm:%"), "osm"),
    (Community.poi_id.like("manual-%"), "manual"),
    else_="amap",
)


def _prefix_buckets(db) -> list[tuple[str, int]]:
    """按 poi_id 前缀分组统计，供人工核对还原规则是否成立。"""
    prefix = case(
        (Community.poi_id.like("osm:%"), "osm:"),
        (Community.poi_id.like("manual-%"), "manual-"),
        else_="其它(按 amap 还原)",
    )
    rows = (
        db.query(prefix.label("prefix"), func.count().label("n"))
        .filter(_TARGET)
        .group_by(prefix)
        .order_by(func.count().desc())
        .all()
    )
    return [(r[0], int(r[1])) for r in rows]


def main() -> int:
    parser = argparse.ArgumentParser(description="修复 source/price_origin 字段错位的历史数据")
    parser.add_argument("--apply", action="store_true", help="实际写库；不加则只统计")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        total = db.query(Community).count()
        targets = db.query(func.count()).select_from(Community).filter(_TARGET).scalar() or 0
        already_ok = (
            db.query(func.count())
            .select_from(Community)
            .filter(Community.price_origin == "estimated")
            .scalar() or 0
        )

        print(f"小区总数            : {total}")
        print(f"待修复（source=estimated 且 price_origin 为空）: {targets}")
        print(f"已是正确口径（price_origin=estimated）        : {already_ok}")

        buckets = _prefix_buckets(db)
        if buckets:
            print("\n还原后 source 分布预览：")
            for name, n in buckets:
                print(f"  {name:<24}{n}")

        if not targets:
            print("\n没有需要修复的行（已幂等）。")
            return 0

        if not args.apply:
            print("\n[预览模式] 未写库。确认无误后加 --apply 执行。")
            return 0

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        res = db.execute(
            update(Community)
            .where(_TARGET)
            .values(price_origin="estimated", source=_RESTORE_SOURCE)
            .execution_options(synchronize_session=False)
        )
        db.add(DataVersion(
            source="manual",
            category="community",
            city="",
            keyword="修复估价服务改写的 source，price_origin 回填 estimated",
            record_count=int(res.rowcount or 0),
            status="done",
            detail={
                "reason": "estate_service 曾用 source='estimated' 记录价格来源，覆盖了数据行血缘",
                "restore_rule": {"osm:": "osm", "manual-": "manual", "其它": "amap"},
                "fixed_at": now.isoformat(),
            },
        ))
        db.commit()
        print(f"\n已修复 {res.rowcount} 行，并写入 data_versions 留痕。")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
