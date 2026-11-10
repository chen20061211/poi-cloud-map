"""离线种子数据（source=seed）的统计与清理。

背景：`SEED_CRAWL_MODE=true` 时抓取引擎在 HTTP 边界改读 fixture，用于配额耗尽日
确定性演示「反馈 → 审核 → 重抓 → 入库」。种子行会以 `source='seed'` 入库，
公共查询在种子模式关闭后会自动隐藏它们（见 `poi_service._visible`）。

本模块提供两条运维能力：
- `count_seed_rows()`：演示前确认库里有多少种子行；
- `purge_seed_rows()`：演示后把种子行及其关联纠错一并清掉，并写一条
  `data_versions` 留痕，避免演示数据永久混进真实数据。

只删 `source='seed'` 的行，真实高德数据（source=amap/NULL）绝不受影响。
"""
from __future__ import annotations

import logging

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.poi import Bank, Community, Correction, DataVersion

logger = logging.getLogger("poi-seed")

SEED_SOURCE = "seed"


def count_seed_rows(db: Session) -> dict:
    """统计当前库里的种子行数量（演示前/后各跑一次即可确认干净）。"""
    return {
        "banks": int(db.query(func.count(Bank.id))
                     .filter(Bank.source == SEED_SOURCE).scalar() or 0),
        "communities": int(db.query(func.count(Community.id))
                           .filter(Community.source == SEED_SOURCE).scalar() or 0),
    }


def purge_seed_rows(db: Session) -> dict:
    """删除所有种子行及其关联纠错，写一条 data_versions 留痕。

    返回 `{"banks": n, "communities": m, "corrections": k}`。
    幂等：库里没有种子行时返回 0 且不写版本记录。
    """
    bank_ids = [r[0] for r in db.query(Bank.id).filter(Bank.source == SEED_SOURCE).all()]
    community_ids = [r[0] for r in db.query(Community.id)
                     .filter(Community.source == SEED_SOURCE).all()]

    # 先收拾指向种子行的纠错，避免留下悬空引用（审核队列里点开是 404）
    corrections = 0
    if bank_ids:
        corrections += (db.query(Correction)
                        .filter(Correction.target_type == "bank",
                                Correction.target_id.in_(bank_ids))
                        .delete(synchronize_session=False))
    if community_ids:
        corrections += (db.query(Correction)
                        .filter(Correction.target_type == "community",
                                Correction.target_id.in_(community_ids))
                        .delete(synchronize_session=False))

    deleted_banks = 0
    deleted_communities = 0
    if bank_ids:
        deleted_banks = (db.query(Bank).filter(Bank.id.in_(bank_ids))
                         .delete(synchronize_session=False))
    if community_ids:
        deleted_communities = (db.query(Community).filter(Community.id.in_(community_ids))
                               .delete(synchronize_session=False))

    result = {"banks": deleted_banks, "communities": deleted_communities,
              "corrections": int(corrections or 0)}
    if deleted_banks or deleted_communities:
        db.add(DataVersion(
            source="seed_purge", category="seed", city="", keyword="purge source=seed",
            record_count=deleted_banks + deleted_communities, status="done",
            detail=dict(result),
        ))
    db.commit()
    logger.info("种子数据清理完成: %s", result)
    return result
