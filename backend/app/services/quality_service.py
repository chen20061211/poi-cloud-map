"""数据质量 / 新鲜度 / 业务闭环量化服务（决赛批次 1）。

赛题闭环评分要求「有量化指标：纠错采纳率、覆盖率、新鲜度曲线」。
此前系统只有「留痕」——``data_versions`` / ``query_logs`` / ``corrections``
三张表都在，却没有把它们算成可展示的数。本模块把这些留痕聚合成三类指标：

1. :func:`freshness_snapshot` —— 按区县的**新鲜度 + 覆盖率 + 字段完整率 +
   估算占比**四维指标，以及近 14 天真实事件构成的更新趋势（不是拟合曲线）；
2. :func:`closed_loop_metrics` —— **纠错采纳率、平均审核时长、真实值占比**
   三个闭环数字，外加「查询热点确实驱动了定向抓取」的证据计数；
3. :func:`crawl_priority_regions` —— 供定时调度器使用的优先级：
   **stale（数据过期）优先，其次查询热点**，每个区县带可打印的判定理由。

口径诚实性约定（答辩时可直接照读）：
- 「字段完整率」只衡量**字段是否填充**，不等于「字段准确」；准确率由
  ``docs/决赛/真实用户测试/`` 的真实用户抽样另行证明，本接口不冒充。
- 「估算占比」分母是有均价的小区；``source=user_verified`` 才是用户核实真值。
- 「新鲜度分」= 近 ``STALE_DAYS`` 天内**被成功抓取覆盖过**的 POI 记录占比，
  按记录数加权；另给「7 天内字段实际更新占比」，两个口径都列出，不混用。
- 离线种子（``source=seed``）的任务与数据一律不计入新鲜度，避免演示数据
  把指标刷成「刚更新过」。

实现上只用 ORM 查询 + Python 聚合，不依赖 PostGIS / 数据库专有函数，
因此同一份代码在 PostgreSQL 与 SQLite 单测里结果一致。数据量约 4 千行 POI，
单次统计为 O(行数)，只读接口可按需加缓存，当前不做以免指标滞后。
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.poi import (
    Bank, Community, Correction, CrawlTask, DataVersion, QueryLog,
)
from app.services.poi_service import _city_names, _visible, iso_utc

logger = logging.getLogger(__name__)

# 超过这个天数没有成功抓取即判定 stale；与演示 / 文档口径保持一致。
STALE_DAYS = 7
TREND_DAYS = 14
# 关键字段：完整率只按这些字段算，避免把高德本来就不返回的冷门字段算成缺失。
BANK_FIELDS = ("address", "phone", "business_hours", "bank_type")
COMMUNITY_FIELDS = ("address", "built_year", "avg_price", "property_fee")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _expected_districts() -> tuple[str, ...]:
    """应覆盖的区县清单，直接复用抓取引擎的 adcode 表，避免两处口径漂移。"""
    try:
        from app.services.crawler import DISTRICTS
        return tuple(DISTRICTS)
    except Exception as e:  # noqa: BLE001 - 抓取引擎不可用时不能让统计接口 500
        logger.warning("读取区县清单失败，覆盖率按已出现区县计算: %s", e)
        return ()


def _filled(value) -> bool:
    """字段是否算「已填充」：None / 空串 / 空列表 / 字面量 '[]' 都算缺失。"""
    if value is None:
        return False
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) > 0
    return str(value).strip() not in ("", "[]", "{}", "None", "null")


def _completeness(rows: list, fields: tuple[str, ...]) -> tuple[float, dict[str, int]]:
    """返回 (完整率 0~1, 各字段缺失条数)。空数据集返回 0.0 与全零计数。"""
    missing = {f: 0 for f in fields}
    cells = len(rows) * len(fields)
    if not cells:
        return 0.0, missing
    filled = 0
    for row in rows:
        for field in fields:
            if _filled(getattr(row, field, None)):
                filled += 1
            else:
                missing[field] += 1
    return round(filled / cells, 4), missing


def _price_ratios(communities: list) -> dict:
    """真实价 / 估算价占比。分母只取有均价的小区，未估价的区不参与。

    房价升级为三层后，「真实价」包含两类：用户纠错审核通过（user_verified）
    与公开汇总页合规采集（crawled，带 price_quotes 原始凭证）。只有剩下的
    才是 estimated 兜底估算，否则会把实采价误报成估算、拉低数据质量分。
    旧字段 verified_* / estimated_* 保持兼容，新增 crawled_* / real_* 口径。
    """
    priced = [c for c in communities if c.avg_price is not None]
    verified = [c for c in priced if (c.source or "") == "user_verified"]
    crawled = [c for c in priced
               if (getattr(c, "price_origin", "") or "") == "crawled"
               or (c.source or "") == "crawled"]
    n, v, cr = len(priced), len(verified), len(crawled)
    est = max(0, n - v - cr)
    return {
        "priced_count": n,
        "verified_count": v,
        "crawled_count": cr,
        "real_price_count": v + cr,
        "estimated_count": est,
        "verified_price_ratio": round(v / n, 4) if n else 0.0,
        "crawled_price_ratio": round(cr / n, 4) if n else 0.0,
        "real_price_ratio": round((v + cr) / n, 4) if n else 0.0,
        "estimated_price_ratio": round(est / n, 4) if n else 0.0,
    }


def _collect(db: Session, city: str | None, now: datetime) -> dict:
    """一次查库收齐所有信号，供新鲜度快照与调度优先级共用。"""
    city_names = _city_names(city) if city else ()
    bank_q = _visible(db.query(Bank).filter(Bank.is_active.is_(True)), Bank)
    com_q = _visible(db.query(Community).filter(Community.is_active.is_(True)), Community)
    task_q = db.query(CrawlTask).filter(
        CrawlTask.status == "done",
        CrawlTask.category.in_(("bank", "community")),
        or_(CrawlTask.source.is_(None), CrawlTask.source != "seed"),
        CrawlTask.finished_at.isnot(None),
    )
    log_q = db.query(QueryLog.district, func.count(QueryLog.id)).filter(
        QueryLog.created_at >= now - timedelta(days=STALE_DAYS),
        QueryLog.district != "",
    )
    if city_names:
        bank_q = bank_q.filter(Bank.city.in_(city_names))
        com_q = com_q.filter(Community.city.in_(city_names))
        task_q = task_q.filter(CrawlTask.city.in_(city_names))
        # 查询日志**不按 city 过滤**：地图 / 框选 / 周边等查询写入时 city 为空，
        # 但它们同样是真实用户行为。系统当前只有深圳一个城市，按 district
        # 聚合已经足够，过滤 city 反而会把主要流量漏掉、把热点数算成 0。

    # 每个区县最后一次成功抓取；district='' 是全城任务，视为覆盖所有区县。
    last_by_district: dict[str, datetime] = {}
    citywide_last: datetime | None = None
    for district, finished in (
        task_q.with_entities(CrawlTask.district, func.max(CrawlTask.finished_at))
        .group_by(CrawlTask.district).all()
    ):
        if not finished:
            continue
        key = (district or "").strip()
        if not key:
            if citywide_last is None or finished > citywide_last:
                citywide_last = finished
        elif key not in last_by_district or finished > last_by_district[key]:
            last_by_district[key] = finished

    query_7d = {d or "": int(c) for d, c in log_q.group_by(QueryLog.district).all()}
    return {
        "banks": bank_q.all(),
        "communities": com_q.all(),
        "last_by_district": last_by_district,
        "citywide_last": citywide_last,
        "query_7d": query_7d,
        "expected": _expected_districts(),
    }


def _signals(data: dict, now: datetime) -> list[dict]:
    """把中间态组装成按区县的指标行（含 0 记录的待覆盖区县）。"""
    banks_by: dict[str, list] = {}
    coms_by: dict[str, list] = {}
    for b in data["banks"]:
        banks_by.setdefault((b.district or "").strip() or "未知", []).append(b)
    for c in data["communities"]:
        coms_by.setdefault((c.district or "").strip() or "未知", []).append(c)

    names = set(banks_by) | set(coms_by) | set(data["expected"])
    names |= set(data["last_by_district"]) | set(k for k in data["query_7d"] if k)

    rows: list[dict] = []
    for name in names:
        banks, coms = banks_by.get(name, []), coms_by.get(name, [])
        b_score, b_missing = _completeness(banks, BANK_FIELDS)
        c_score, c_missing = _completeness(coms, COMMUNITY_FIELDS)
        b_cells, c_cells = len(banks) * len(BANK_FIELDS), len(coms) * len(COMMUNITY_FIELDS)
        completeness = round(
            (b_score * b_cells + c_score * c_cells) / (b_cells + c_cells), 4
        ) if (b_cells + c_cells) else 0.0
        missing = {**{f"banks.{k}": v for k, v in b_missing.items()},
                   **{f"communities.{k}": v for k, v in c_missing.items()}}

        last = data["last_by_district"].get(name)
        citywide = data["citywide_last"]
        if last is None or (citywide is not None and citywide > last):
            last = citywide or last
        stale_days = round((now - last).total_seconds() / 86400, 2) if last else None
        rows.append({
            "district": name,
            "bank_count": len(banks),
            "community_count": len(coms),
            "record_count": len(banks) + len(coms),
            "last_success_at": iso_utc(last),
            "stale_days": stale_days,
            "stale": stale_days is None or stale_days > STALE_DAYS,
            "completeness": completeness,
            "missing_fields": missing,
            "price": _price_ratios(coms),
            "query_count_7d": int(data["query_7d"].get(name, 0)),
        })
    return rows


def _attach_priority(rows: list[dict]) -> list[dict]:
    """stale 权重 0.7 + 查询热度权重 0.3；从未抓取的区视作最高过期程度。"""
    max_hot = max((r["query_count_7d"] for r in rows), default=0) or 1
    for r in rows:
        stale_days = r["stale_days"]
        if stale_days is None:
            # 从未抓过：有数据/有查询的区最该补抓；完全空白的区降权，
            # 否则 9 个空区会一起挤掉真正的「过期 + 热点」区县。
            blank = r["record_count"] == 0 and r["query_count_7d"] == 0
            stale_score = 0.45 if blank else 2.0
        else:
            stale_score = min(max(stale_days / STALE_DAYS, 0.0), 2.0)
        hot_score = min(r["query_count_7d"] / max_hot, 1.0)
        r["priority"] = round(0.7 * stale_score + 0.3 * hot_score, 4)
        if stale_days is None:
            reason = ("尚未覆盖（无数据、无查询）" if
                      (r["record_count"] == 0 and r["query_count_7d"] == 0)
                      else "尚无成功抓取记录")
        elif stale_days > STALE_DAYS:
            reason = f"{stale_days:.1f} 天未更新（stale）"
        else:
            reason = f"{stale_days:.1f} 天前更新"
        if r["query_count_7d"]:
            reason += f"；近 7 天 {r['query_count_7d']} 次查询（hot）"
        r["reason"] = reason
        # 已新鲜、又没人查的区不必再消耗高德配额；调度器此时回退全城增量。
        r["eligible"] = bool(r["stale"] or r["query_count_7d"])
    return sorted(rows, key=lambda x: (-x["priority"], -x["record_count"], x["district"]))


def _trend(db: Session, now: datetime) -> list[dict]:
    """近 14 天更新趋势：只统计真实发生的事件，不插值、不拟合。"""
    days = [(now - timedelta(days=TREND_DAYS - 1 - i)).date() for i in range(TREND_DAYS)]
    buckets = {d: {"date": d.isoformat(), "success_crawls": 0,
                   "new_records": 0, "approved_corrections": 0} for d in days}
    try:
        versions = db.query(DataVersion).filter(
            DataVersion.created_at >= now - timedelta(days=TREND_DAYS)
        ).all()
    except Exception as e:  # noqa: BLE001 - 趋势是附加信息，失败不应拖垮主指标
        logger.warning("读取更新趋势失败: %s", e)
        versions = []
    for v in versions:
        if not v.created_at:
            continue
        bucket = buckets.get(v.created_at.date())
        if bucket is None:
            continue
        if (v.source or "") == "user_correction":
            if (v.status or "") == "done" and (v.record_count or 0) > 0:
                bucket["approved_corrections"] += 1
        elif (v.category or "") in ("bank", "community") and (v.source or "") != "seed":
            if (v.status or "") == "done":
                bucket["success_crawls"] += 1
                bucket["new_records"] += int(v.record_count or 0)
    return list(buckets.values())


def _updated_ratio(rows: list, now: datetime) -> float:
    """7 天内字段被实际 UPDATE 过的 POI 占比（与「扫描覆盖」口径区分）。"""
    if not rows:
        return 0.0
    since = now - timedelta(days=STALE_DAYS)
    hit = sum(1 for r in rows if r.updated_at and r.updated_at >= since)
    return round(hit / len(rows), 4)


def freshness_snapshot(db: Session, city: str | None = None,
                       now: datetime | None = None) -> dict:
    """数据质量四维指标 + 按区县明细 + 14 天趋势（公开只读，无个人信息）。"""
    now = now or _utcnow()
    data = _collect(db, city, now)
    rows = _attach_priority(_signals(data, now))
    banks, coms = data["banks"], data["communities"]
    total = len(banks) + len(coms)
    b_score, b_missing = _completeness(banks, BANK_FIELDS)
    c_score, c_missing = _completeness(coms, COMMUNITY_FIELDS)
    b_cells, c_cells = len(banks) * len(BANK_FIELDS), len(coms) * len(COMMUNITY_FIELDS)
    overall_score = round(
        (b_score * b_cells + c_score * c_cells) / (b_cells + c_cells), 4
    ) if (b_cells + c_cells) else 0.0
    overall_missing = {**{f"banks.{k}": v for k, v in b_missing.items()},
                       **{f"communities.{k}": v for k, v in c_missing.items()}}

    fresh_records = sum(r["record_count"] for r in rows
                        if r["last_success_at"] and not r["stale"])
    expected = list(data["expected"])
    covered = [d for d in expected if any(
        r["district"] == d and r["record_count"] > 0 for r in rows)]
    all_last = [r["last_success_at"] for r in rows if r["last_success_at"]]
    price = _price_ratios(coms)
    summary = {
        "generated_at": iso_utc(now),
        "city": city or "全部",
        "bank_count": len(banks),
        "community_count": len(coms),
        "record_count": total,
        "district_count": len([r for r in rows if r["record_count"] > 0]),
        "expected_district_count": len(expected),
        "coverage_ratio": round(len(covered) / len(expected), 4) if expected else 0.0,
        "uncovered_districts": [d for d in expected if d not in covered],
        "completeness": overall_score,
        "missing_fields": overall_missing,
        "estimated_price_ratio": price["estimated_price_ratio"],
        "verified_price_ratio": price["verified_price_ratio"],
        "freshness_score": round(fresh_records / total, 4) if total else 0.0,
        "updated_within_7d_ratio": _updated_ratio(banks + coms, now),
        "stale_district_count": sum(1 for r in rows if r["stale"]),
        "last_success_at": max(all_last) if all_last else None,
        "stale_threshold_days": STALE_DAYS,
        "next_crawl_priority": [
            {"district": r["district"], "priority": r["priority"], "reason": r["reason"]}
            for r in [x for x in rows if x["eligible"]][:3]
        ],
    }
    return {
        "summary": summary,
        "districts": rows,
        "trend": _trend(db, now),
        "definitions": {
            "freshness_score": "近 7 天内被成功抓取覆盖过的 POI 记录占比（按区县记录数加权）",
            "coverage_ratio": "有 POI 记录的期望区县数 / 期望区县数",
            "completeness": "关键字段已填充数 / (记录数 × 关键字段数)，不代表准确率",
            "estimated_price_ratio": "有均价的小区中来源非 user_verified 的占比",
            "priority": "0.7 × min(过期天数/7, 2) + 0.3 × 归一化查询热度；stale 优先于热点",
            "trend": "按 data_versions 真实事件逐日分桶，无数据日为 0，不做插值",
        },
    }


def closed_loop_metrics(db: Session, now: datetime | None = None) -> dict:
    """闭环三数：纠错采纳率、平均审核时长、真实值占比 + 查询驱动抓取证据。"""
    now = now or _utcnow()
    corrections = db.query(Correction).all()
    status = Counter((c.status or "pending").lower() for c in corrections)
    approved, rejected = status.get("approved", 0), status.get("rejected", 0)
    reviewed = approved + rejected
    durations = []
    for c in corrections:
        if (c.status or "") not in ("approved", "rejected"):
            continue
        if c.created_at and c.reviewed_at and c.reviewed_at >= c.created_at:
            durations.append((c.reviewed_at - c.created_at).total_seconds() / 60)

    coms = _visible(db.query(Community).filter(Community.is_active.is_(True)), Community).all()
    price = _price_ratios(coms)

    scheduled = (
        db.query(CrawlTask.district, func.count(CrawlTask.id))
        .filter(CrawlTask.trigger_type == "scheduled", CrawlTask.district != "")
        .group_by(CrawlTask.district).all()
    )
    last_scheduled = (
        db.query(CrawlTask.district, CrawlTask.finished_at)
        .filter(CrawlTask.trigger_type == "scheduled", CrawlTask.district != "")
        .order_by(CrawlTask.id.desc()).first()
    )
    version_count = db.query(func.count(DataVersion.id)).scalar() or 0
    query_count = db.query(func.count(QueryLog.id)).scalar() or 0
    hot_count = len(set(d for (d,) in (
        db.query(QueryLog.district).filter(QueryLog.district != "").distinct().all())))

    return {
        "generated_at": iso_utc(now),
        # 闭环三数按全库统计；当前部署只有深圳一个城市，与按 city 过滤的
        # 新鲜度卡片口径一致。将来扩城市时这里需同步加 city 维度。
        "scope": "全库（当前部署仅一个城市）",
        "corrections": {
            "total": len(corrections),
            "pending": status.get("pending", 0),
            "approved": approved,
            "rejected": rejected,
            "review_acceptance_rate": round(approved / reviewed, 4) if reviewed else 0.0,
            "adoption_rate": round(approved / len(corrections), 4) if corrections else 0.0,
            "avg_review_minutes": round(sum(durations) / len(durations), 2) if durations else None,
            "median_review_minutes": round(sorted(durations)[len(durations) // 2], 2) if durations else None,
            "timed_count": len(durations),
        },
        "data": {
            "community_count": len(coms),
            **price,
        },
        "feedback_loop": {
            "query_log_count": query_count,
            "hot_district_count": hot_count,
            "scheduled_district_crawl_count": sum(int(c) for _, c in scheduled),
            "scheduled_by_district": [
                {"district": d, "count": int(c)} for d, c in
                sorted(scheduled, key=lambda x: -x[1])
            ],
            "last_scheduled_district": last_scheduled[0] if last_scheduled else None,
            "last_scheduled_at": iso_utc(last_scheduled[1]) if last_scheduled else None,
        },
        "provenance": {"data_version_count": int(version_count)},
        "definitions": {
            "review_acceptance_rate": "审核通过数 / 已审核数（approved + rejected）",
            "adoption_rate": "审核通过数 / 全部提交数（含 pending）",
            "avg_review_minutes": "reviewed_at - created_at，仅统计时间完整且为正的已审核记录",
            "scheduled_district_crawl_count": "由定时调度器带 district 参数触发的抓取任务数，用于证明查询热点改变了抓取区域",
        },
    }


def crawl_priority_regions(db: Session, limit: int = 3,
                           city: str | None = None,
                           now: datetime | None = None) -> list[dict]:
    """定时抓取顺序：stale 区县优先，其次查询热点；每条带可写进日志的理由。"""
    now = now or _utcnow()
    rows = _attach_priority(_signals(_collect(db, city, now), now))
    result = []
    for r in [x for x in rows if x["eligible"]][:max(0, limit)]:
        result.append({
            "district": r["district"],
            "priority": r["priority"],
            "stale_days": r["stale_days"],
            "query_count_7d": r["query_count_7d"],
            "reason": r["reason"],
        })
    return result
