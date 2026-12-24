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

实现上把「按区县分组的计数 / 完整率 / 价格来源占比」全部下沉为 SQL 聚合
（``count(*)`` + ``sum(case(...))``），只回传每个区县几行计数，不再把 4 千行
ORM 实例化到内存；用到的都是 ``CASE`` / ``count`` / ``trim`` 这类通用函数，
没有方言专有函数，因此 PostgreSQL 与 SQLite 单测结果一致。仅剩
``data_versions``（近 14 天）与 ``corrections``（审核队列）两张小表仍取行，
因为它们要按「日期 / 审核时长」逐条判定，聚合化收益为零。
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import String, and_, case, func, or_, select, tuple_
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


#: SQL 侧名称归一化要剥掉的字符（与 core.text 的括号/标点清洗对应）
_SQL_NORM_STRIP_CHARS = (
    " ", "　", "·", "・", "-", "—", "_", "、", ",", "，", "。", ".", ":",
    "：", "'", '"', "“", "”", "（", "(", "[", "【", "）", ")", "]", "】",
)


def _sql_norm_name(column):
    """SQL 侧近似 ``core.text.normalize_poi_name``：去括号/标点/空白 + 小写。

    供 ``detect_anomalies`` 的疑似重复分组用：PostgreSQL 与 SQLite 的
    ``replace()`` / ``lower()`` 语义一致。NFKC 全角字母转半角在 SQL 里
    表达不了，该类差异仍可能漏检；最终判定仍以 Python 侧严格归一化 +
    50m 距离为准，只漏检、不误报。
    """
    expr = func.lower(column)
    for ch in _SQL_NORM_STRIP_CHARS:
        expr = func.replace(expr, ch, "")
    return expr


def _expected_districts(city: str | None = None) -> tuple[str, ...]:
    """应覆盖的区县清单：优先读多城市注册表，未指定城市时回退默认深圳。"""
    try:
        from app.data.cities import DEFAULT_CITY, city_districts
        found = city_districts(city or DEFAULT_CITY)
        if found:
            return found
    except Exception as e:  # noqa: BLE001
        logger.warning("读取城市注册表区县失败: %s", e)
    try:
        from app.services.crawler import DISTRICTS
        return tuple(DISTRICTS) if not city else ()
    except Exception as e:  # noqa: BLE001 - 抓取引擎不可用时不能让统计接口 500
        logger.warning("读取区县清单失败，覆盖率按已出现区县计算: %s", e)
        return ()


def _filled_expr(column):
    """「字段已填充」的 SQL 判定，口径与原 Python 版 ``_filled`` 逐条对齐。

    - NULL 一律算缺失（数值列 ``count(col)`` 天然跳过 NULL，这里用
      ``sum(case(...))`` 是为了把「非 NULL 但等于空串」也算进去）；
    - 文本列（``Text`` 是 ``String`` 的子类）额外排除 ``''`` / ``'[]'`` /
      ``'{}'`` / ``'None'`` / ``'null'`` 这些「有值等于没填」的空壳值，
      并用 ``trim`` 复现 Python 侧 ``str(value).strip()`` 的语义；
    - 数值列（built_year / avg_price / property_fee）只可能是 NULL 缺失，
      0 与 0.0 在 Python 侧都算已填充，因此不做空串判断。
    """
    if isinstance(column.type, String):
        return func.trim(column).notin_(("", "[]", "{}", "None", "null"))
    return column.isnot(None)


def _empty_stat(fields: tuple[str, ...]) -> dict:
    """单个区县的聚合中间态；价格三计数只对社区有意义，银行侧恒为 0。"""
    return {
        "total": 0,
        "updated_7d": 0,
        "filled": {f: 0 for f in fields},
        "priced": 0,
        "verified": 0,
        "crawled": 0,
    }


def _grouped_stats(db: Session, model, fields: tuple[str, ...],
                   city_names: tuple[str, ...], since: datetime) -> dict[str, dict]:
    """一次分组聚合拿到「每区县记录数 + 各关键字段已填数 + 近 7 天更新数」。

    旧实现是 ``.all()`` 取回全部行再逐行 ``getattr`` 统计，复杂度
    O(行数 × 字段数) 且要把整表实例化成 ORM 对象；这里交给数据库做，
    回传行数等于区县数（≤10）。
    """
    columns = [
        model.district,
        func.count(),
        func.sum(case((model.updated_at >= since, 1), else_=0)),
    ]
    columns += [
        func.sum(case((_filled_expr(getattr(model, f)), 1), else_=0)).label(f"filled_{f}")
        for f in fields
    ]
    q = db.query(*columns).filter(model.is_active.is_(True))
    q = _visible(q, model)
    if city_names:
        q = q.filter(model.city.in_(city_names))

    out: dict[str, dict] = {}
    for row in q.group_by(model.district).all():
        # 与旧实现一致：district 为空归入「未知」，并去掉两端空白后再分组，
        # 避免「南山区」与「南山区 」被算成两个区县。
        key = (row[0] or "").strip() or "未知"
        stat = out.setdefault(key, _empty_stat(fields))
        stat["total"] += int(row[1] or 0)
        stat["updated_7d"] += int(row[2] or 0)
        for f, value in zip(fields, row[3:]):
            stat["filled"][f] += int(value or 0)
    return out


def _grouped_price_counts(db: Session, city_names: tuple[str, ...]) -> dict[str, dict]:
    """每区县「有均价 / 用户核实价 / 公开实采价」三条计数，一次查询取回。

    口径与原 ``_price_ratios`` 完全一致：分母只看 avg_price 非空的小区；
    ``user_verified`` 是人工核实真值，``crawled``（来源或 price_origin 命中）
    是合规实采价，剩下的才算 estimated 兜底估算。
    """
    priced = Community.avg_price.isnot(None)
    verified = and_(priced, or_(Community.price_origin == "user_verified",
                                Community.source == "user_verified"))
    crawled = and_(priced, or_(Community.price_origin == "crawled",
                               Community.source == "crawled"))
    q = db.query(
        Community.district,
        func.sum(case((priced, 1), else_=0)),
        func.sum(case((verified, 1), else_=0)),
        func.sum(case((crawled, 1), else_=0)),
    ).filter(Community.is_active.is_(True))
    q = _visible(q, Community)
    if city_names:
        q = q.filter(Community.city.in_(city_names))

    out: dict[str, dict] = {}
    for district, n, v, cr in q.group_by(Community.district).all():
        key = (district or "").strip() or "未知"
        stat = out.setdefault(key, _empty_stat(COMMUNITY_FIELDS))
        stat["priced"] += int(n or 0)
        stat["verified"] += int(v or 0)
        stat["crawled"] += int(cr or 0)
    return out


def _price_ratios_from_counts(priced: int, verified: int, crawled: int) -> dict:
    """真实价 / 估算价占比。分母只取有均价的小区，未估价的区不参与。

    房价升级为三层后，「真实价」包含两类：用户纠错审核通过（user_verified）
    与公开汇总页合规采集（crawled，带 price_quotes 原始凭证）。只有剩下的
    才是 estimated 兜底估算，否则会把实采价误报成估算、拉低数据质量分。
    旧字段 verified_* / estimated_* 保持兼容，新增 crawled_* / real_* 口径。
    """
    n, v, cr = int(priced), int(verified), int(crawled)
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


def _price_ratios_from_stats(groups) -> dict:
    """把若干区县的计数相加后算占比（整体口径用的是同一个函数）。"""
    n = v = cr = 0
    for g in groups:
        n += g["priced"]
        v += g["verified"]
        cr += g["crawled"]
    return _price_ratios_from_counts(n, v, cr)


def _group_completeness(stat: dict, fields: tuple[str, ...]) -> tuple[float, dict[str, int]]:
    """返回 (该区县完整率 0~1, 各字段缺失条数)。无记录时 0.0 与全零计数。"""
    total = stat["total"]
    cells = total * len(fields)
    if not cells:
        return 0.0, {f: 0 for f in fields}
    filled_total = sum(stat["filled"][f] for f in fields)
    return round(filled_total / cells, 4), {f: total - stat["filled"][f] for f in fields}


def _completeness_from_stats(groups, fields: tuple[str, ...]
                             ) -> tuple[float, dict[str, int]]:
    """整体完整率：先把各区县计数相加再除，等价于旧实现「全量行一起算」。

    逐区县四舍五入后再平均会引入舍入漂移，这里保持「总已填格数 / 总格数」。
    """
    groups = list(groups)
    total = sum(g["total"] for g in groups)
    cells = total * len(fields)
    if not cells:
        return 0.0, {f: 0 for f in fields}
    filled = {f: sum(g["filled"][f] for g in groups) for f in fields}
    return round(sum(filled.values()) / cells, 4), {f: total - filled[f] for f in fields}


def _city_districts_set(db: Session, city: str, city_names: tuple[str, ...]) -> set[str]:
    """返回指定城市在注册表或主表中真实存在的区县集合，用于兜底 city 为空的旧查询日志。"""
    valid: set[str] = set(_expected_districts(city))
    if city_names:
        for model in (Bank, Community):
            rows = _visible(
                db.query(model.district)
                .filter(model.is_active.is_(True), model.city.in_(city_names), model.district != "")
                .distinct(),
                model,
            ).all()
            valid.update((r[0] or "").strip() for r in rows if r and (r[0] or "").strip())
    return valid


def _query_log_city_cond(db: Session, city: str, city_names: tuple[str, ...]):
    """构造 QueryLog 按城市收口的过滤条件：匹配本市 city，并用本市区县回补 city 为空的旧日志。"""
    valid_districts = _city_districts_set(db, city, city_names)
    empty_city = or_(QueryLog.city.is_(None), QueryLog.city == "")
    if valid_districts:
        return or_(
            QueryLog.city.in_(city_names),
            and_(empty_city, QueryLog.district.in_(valid_districts)),
        )
    return QueryLog.city.in_(city_names)


def _collect(db: Session, city: str | None, now: datetime) -> dict:
    """一次查库收齐所有信号（全部为聚合计数，不实例化主表行）。"""
    city_names = _city_names(city) if city else ()
    since = now - timedelta(days=STALE_DAYS)
    task_q = db.query(CrawlTask).filter(
        CrawlTask.status == "done",
        CrawlTask.category.in_(("bank", "community")),
        or_(CrawlTask.source.is_(None), CrawlTask.source != "seed"),
        CrawlTask.finished_at.isnot(None),
    )
    log_q = db.query(QueryLog.district, func.count(QueryLog.id)).filter(
        QueryLog.created_at >= since,
        QueryLog.district != "",
    )
    if city and city_names:
        task_q = task_q.filter(CrawlTask.city.in_(city_names))
        # 按城市收口查询日志：防止其它城市的查询区县串入当前城市的新鲜度明细与调度优先级
        log_q = log_q.filter(_query_log_city_cond(db, city, city_names))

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

    communities = _grouped_stats(db, Community, COMMUNITY_FIELDS, city_names, since)
    # 价格来源计数与前一条聚合同一分组键，合并进同一份区县中间态，
    # 保证 _signals 只读一次就能拿到「记录数 / 完整率 / 价格占比」。
    for key, price in _grouped_price_counts(db, city_names).items():
        stat = communities.setdefault(key, _empty_stat(COMMUNITY_FIELDS))
        stat["priced"] = price["priced"]
        stat["verified"] = price["verified"]
        stat["crawled"] = price["crawled"]

    return {
        "banks": _grouped_stats(db, Bank, BANK_FIELDS, city_names, since),
        "communities": communities,
        "last_by_district": last_by_district,
        "citywide_last": citywide_last,
        "query_7d": query_7d,
        "expected": _expected_districts(city),
    }


def _signals(data: dict, now: datetime) -> list[dict]:
    """把中间态组装成按区县的指标行（含 0 记录的待覆盖区县）。"""
    banks_by: dict[str, dict] = data["banks"]
    coms_by: dict[str, dict] = data["communities"]

    names = set(banks_by) | set(coms_by) | set(data["expected"])
    names |= set(data["last_by_district"]) | set(k for k in data["query_7d"] if k)

    blank_bank, blank_com = _empty_stat(BANK_FIELDS), _empty_stat(COMMUNITY_FIELDS)
    rows: list[dict] = []
    for name in names:
        banks = banks_by.get(name) or blank_bank
        coms = coms_by.get(name) or blank_com
        b_score, b_missing = _group_completeness(banks, BANK_FIELDS)
        c_score, c_missing = _group_completeness(coms, COMMUNITY_FIELDS)
        b_cells = banks["total"] * len(BANK_FIELDS)
        c_cells = coms["total"] * len(COMMUNITY_FIELDS)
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
            "bank_count": banks["total"],
            "community_count": coms["total"],
            "record_count": banks["total"] + coms["total"],
            "last_success_at": iso_utc(last),
            "stale_days": stale_days,
            "stale": stale_days is None or stale_days > STALE_DAYS,
            "completeness": completeness,
            "missing_fields": missing,
            "price": _price_ratios_from_counts(
                coms["priced"], coms["verified"], coms["crawled"]),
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


def _trend(db: Session, now: datetime, city: str | None = None) -> list[dict]:
    """近 14 天更新趋势：只统计真实发生的事件，不插值、不拟合。

    P2-6：此前不按 ``city`` 过滤，但 ``freshness_snapshot`` 的
    ``summary.city`` 照写传入城市，趋势与摘要口径不一致；传入 ``city``
    时按 ``DataVersion.city`` 收口，不传时为全库（定义文案如实标注）。
    P2-2：演示预热样本（``detail.tag == "[demo-seed]"`` 或
    ``keyword == "demo_seed"``）不是真实抓取，从趋势里排除。
    """
    from app.services.poi_service import _city_names

    days = [(now - timedelta(days=TREND_DAYS - 1 - i)).date() for i in range(TREND_DAYS)]
    buckets = {d: {"date": d.isoformat(), "success_crawls": 0,
                   "new_records": 0, "approved_corrections": 0} for d in days}
    try:
        q = db.query(DataVersion).filter(
            DataVersion.created_at >= now - timedelta(days=TREND_DAYS))
        city_names = _city_names(city) if city else ()
        if city_names:
            q = q.filter(DataVersion.city.in_(city_names))
        versions = q.all()
    except Exception as e:  # noqa: BLE001 - 趋势是附加信息，失败不应拖垮主指标
        logger.warning("读取更新趋势失败: %s", e)
        versions = []
    for v in versions:
        if not v.created_at:
            continue
        detail = v.detail or {}
        if detail.get("tag") == "[demo-seed]" or (v.keyword or "") == "demo_seed":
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


def _updated_ratio(groups, now: datetime) -> float:
    """7 天内字段被实际 UPDATE 过的 POI 占比（与「扫描覆盖」口径区分）。

    分子分母都来自聚合查询（``updated_7d`` / ``total``），不再逐行比较时间。
    """
    groups = list(groups)
    total = sum(g["total"] for g in groups)
    if not total:
        return 0.0
    hit = sum(g["updated_7d"] for g in groups)
    return round(hit / total, 4)


def freshness_snapshot(db: Session, city: str | None = None,
                       now: datetime | None = None) -> dict:
    """数据质量四维指标 + 按区县明细 + 14 天趋势（公开只读，无个人信息）。"""
    now = now or _utcnow()
    data = _collect(db, city, now)
    rows = _attach_priority(_signals(data, now))
    banks, coms = data["banks"], data["communities"]
    total = sum(g["total"] for g in banks.values()) + sum(g["total"] for g in coms.values())
    b_score, b_missing = _completeness_from_stats(banks.values(), BANK_FIELDS)
    c_score, c_missing = _completeness_from_stats(coms.values(), COMMUNITY_FIELDS)
    b_cells = sum(g["total"] for g in banks.values()) * len(BANK_FIELDS)
    c_cells = sum(g["total"] for g in coms.values()) * len(COMMUNITY_FIELDS)
    overall_score = round(
        (b_score * b_cells + c_score * c_cells) / (b_cells + c_cells), 4
    ) if (b_cells + c_cells) else 0.0
    overall_missing = {**{f"banks.{k}": v for k, v in b_missing.items()},
                       **{f"communities.{k}": v for k, v in c_missing.items()}}

    bank_total = sum(g["total"] for g in banks.values())
    com_total = sum(g["total"] for g in coms.values())
    bank_field_labels = {
        "address": "地址",
        "phone": "联系电话",
        "business_hours": "营业时间",
        "bank_type": "银行品牌",
    }
    community_field_labels = {
        "address": "地址",
        "built_year": "建成年代",
        "avg_price": "参考均价",
        "property_fee": "物业费",
    }
    field_completeness = [
        {
            "target": "bank",
            "field": f,
            "label": bank_field_labels.get(f, f),
            "filled": max(0, bank_total - b_missing.get(f, 0)),
            "total": bank_total,
            "ratio": round(max(0, bank_total - b_missing.get(f, 0)) / bank_total, 4) if bank_total else 0.0,
        }
        for f in BANK_FIELDS
    ] + [
        {
            "target": "community",
            "field": f,
            "label": community_field_labels.get(f, f),
            "filled": max(0, com_total - c_missing.get(f, 0)),
            "total": com_total,
            "ratio": round(max(0, com_total - c_missing.get(f, 0)) / com_total, 4) if com_total else 0.0,
        }
        for f in COMMUNITY_FIELDS
    ]

    fresh_records = sum(r["record_count"] for r in rows
                        if r["last_success_at"] and not r["stale"])
    expected = list(data["expected"])
    covered = [d for d in expected if any(
        r["district"] == d and r["record_count"] > 0 for r in rows)]
    all_last = [r["last_success_at"] for r in rows if r["last_success_at"]]
    price = _price_ratios_from_stats(coms.values())
    summary = {
        "generated_at": iso_utc(now),
        "city": city or "全部",
        "bank_count": bank_total,
        "community_count": com_total,
        "record_count": total,
        "district_count": len([r for r in rows if r["record_count"] > 0]),
        "expected_district_count": len(expected),
        "coverage_ratio": round(len(covered) / len(expected), 4) if expected else 0.0,
        "uncovered_districts": [d for d in expected if d not in covered],
        "completeness": overall_score,
        "missing_fields": overall_missing,
        "field_completeness": field_completeness,
        "estimated_price_ratio": price["estimated_price_ratio"],
        "verified_price_ratio": price["verified_price_ratio"],
        "freshness_score": round(fresh_records / total, 4) if total else 0.0,
        "updated_within_7d_ratio": _updated_ratio(
            list(banks.values()) + list(coms.values()), now),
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
        "trend": _trend(db, now, city=city),
        "definitions": {
            "freshness_score": "近 7 天内被成功抓取覆盖过的 POI 记录占比（按区县记录数加权）",
            "coverage_ratio": "有 POI 记录的期望区县数 / 期望区县数",
            "completeness": "关键字段已填充数 / (记录数 × 关键字段数)，不代表准确率",
            # P2-6：旧文案“有均价的小区中来源非 user_verified 的占比”与实现
            # 不符——实现是 estimated = priced - verified - crawled，分母
            # 为有均价小区数，分子还要再排除合规实采价。文案改为与实现一致。
            "estimated_price_ratio": "有均价的小区中既非人工核实、也非合规实采（即估算兜底）的占比",
            "priority": "0.7 × min(过期天数/7, 2) + 0.3 × 归一化查询热度；stale 优先于热点",
            "trend": ("按 data_versions 近 14 天真实事件逐日分桶，无数据日为 0，不做插值；"
                      + ("已按城市过滤" if city else "未传城市时为全库口径")
                      + "；演示预热样本已排除"),
        },
    }


def closed_loop_metrics(db: Session, now: datetime | None = None,
                        city: str | None = None) -> dict:
    """闭环三数：纠错采纳率、平均审核时长、真实值占比 + 查询驱动抓取证据。

    传入 ``city`` 时，小区真实值占比、定向抓取任务、查询日志与热点区县均按该城市收口；
    ``corrections`` 无 city 字段，保持全库口径（``scope`` 如实标注，不再
    写死“全库（当前部署仅一个城市）”）；``data_versions`` 有 city 字段，
    传 city 时按城市过滤（P2-7）。
    """
    now = now or _utcnow()
    city_names = _city_names(city) if city else ()
    # P-F4：纠错表此前 ``.all()`` 全量取行只为数状态 + 算审核时长。
    # 状态计数下推为 GROUP BY；时长只取已审核行的两列时间戳（仍在 Python
    # 里算差值，口径与原来逐行判定完全一致：仅 status 精确为
    # approved/rejected 且 reviewed_at >= created_at 的行计入）。
    # Correction 表无 city 列，传 city 也无法过滤，仍为全库口径（见 scope）。
    status_rows = db.query(
        func.lower(Correction.status), func.count(Correction.id),
    ).group_by(func.lower(Correction.status)).all()
    status = Counter({(s or "pending"): int(n) for s, n in status_rows})
    corrections_total = sum(status.values())
    approved, rejected = status.get("approved", 0), status.get("rejected", 0)
    reviewed = approved + rejected
    durations = []
    for created_at, reviewed_at in db.query(
        Correction.created_at, Correction.reviewed_at,
    ).filter(
        Correction.status.in_(["approved", "rejected"]),
        Correction.created_at.isnot(None),
        Correction.reviewed_at.isnot(None),
    ).all():
        if reviewed_at >= created_at:
            durations.append((reviewed_at - created_at).total_seconds() / 60)

    # 小区总量 + 价格三层来源计数：一条聚合，不再 .all() 全量取行
    priced = Community.avg_price.isnot(None)
    com_q = _visible(db.query(
        func.count(),
        func.sum(case((priced, 1), else_=0)),
        func.sum(case((and_(priced, or_(Community.price_origin == "user_verified",
                                        Community.source == "user_verified")), 1), else_=0)),
        func.sum(case((and_(priced, or_(Community.price_origin == "crawled",
                                        Community.source == "crawled")), 1), else_=0)),
    ).filter(Community.is_active.is_(True)), Community)
    if city_names:
        com_q = com_q.filter(Community.city.in_(city_names))
    com_row = com_q.one()
    community_count = int(com_row[0] or 0)
    price = _price_ratios_from_counts(com_row[1] or 0, com_row[2] or 0, com_row[3] or 0)

    sched_base = db.query(CrawlTask).filter(
        CrawlTask.trigger_type == "scheduled", CrawlTask.district != "",
    )
    if city_names:
        sched_base = sched_base.filter(CrawlTask.city.in_(city_names))
    scheduled = (
        sched_base.with_entities(CrawlTask.district, func.count(CrawlTask.id))
        .group_by(CrawlTask.district).all()
    )
    last_scheduled = (
        sched_base.with_entities(CrawlTask.district, CrawlTask.finished_at)
        .order_by(CrawlTask.id.desc()).first()
    )
    if city and city_names:
        qlog_cond = _query_log_city_cond(db, city, city_names)
        # P2-7：data_versions 有 city 列，传 city 时按城市过滤；corrections
        # 无 city 列，仍为全库（见 scope 文案）。
        version_count = (db.query(func.count(DataVersion.id))
                         .filter(DataVersion.city.in_(city_names)).scalar() or 0)
        query_count, hot_count = db.query(
            select(func.count(QueryLog.id)).where(qlog_cond).scalar_subquery(),
            select(func.count(func.distinct(QueryLog.district)))
            .where(and_(QueryLog.district != "", qlog_cond)).scalar_subquery(),
        ).one()
    else:
        # 三个「全表计数」合成一条语句：省两次往返，且同一个快照内读数一致。
        version_count, query_count, hot_count = db.query(
            select(func.count(DataVersion.id)).scalar_subquery(),
            select(func.count(QueryLog.id)).scalar_subquery(),
            select(func.count(func.distinct(QueryLog.district)))
            .where(QueryLog.district != "").scalar_subquery(),
        ).one()

    sorted_durations = sorted(durations)
    n_dur = len(sorted_durations)
    # P2-7：中位数此前取上中位数 sorted[len//2]；偶数个时取中间两值均值。
    median_minutes = (
        round(sorted_durations[n_dur // 2], 2) if n_dur % 2 == 1
        else round((sorted_durations[n_dur // 2 - 1] + sorted_durations[n_dur // 2]) / 2, 2)
    ) if n_dur else None
    scope = ("全库" if not city else
             f"{city}口径（小区价格 / 抓取 / 查询按城市过滤；"
             "纠错记录无城市字段，仍为全库）")
    # S5：单根 scope 字符串容易被前端只取一半误读，另给逐字段口径表。
    # corrections 的 Correction 表无 city 列（模型见 models/poi.py），
    # 传 city 也无法过滤，只能如实标全库；其余字段有 city 列，传 city
    # 时已按城市过滤，不传时为全库。
    city_scope = f"{city}口径" if city else "全库"
    scope_detail = {
        "corrections": "全库（纠错表无城市字段，无法按城市过滤）",
        "data_versions": city_scope + "（版本表有 city 列）",
        "community_price": city_scope,
        "feedback_loop": city_scope,
    }
    return {
        "generated_at": iso_utc(now),
        # 闭环三数按全库统计；当前部署只有深圳一个城市，与按 city 过滤的
        # 新鲜度卡片口径一致。将来扩城市时这里需同步加 city 维度。
        "scope": scope,
        "scope_detail": scope_detail,
        "corrections": {
            "total": corrections_total,
            "pending": status.get("pending", 0),
            "approved": approved,
            "rejected": rejected,
            "review_acceptance_rate": round(approved / reviewed, 4) if reviewed else 0.0,
            "adoption_rate": round(approved / corrections_total, 4) if corrections_total else 0.0,
            "avg_review_minutes": round(sum(durations) / len(durations), 2) if durations else None,
            "median_review_minutes": median_minutes,
            "timed_count": len(durations),
        },
        "data": {
            "community_count": community_count,
            **price,
        },
        "feedback_loop": {
            "query_log_count": int(query_count or 0),
            "hot_district_count": int(hot_count or 0),
            "scheduled_district_crawl_count": sum(int(c) for _, c in scheduled),
            "scheduled_by_district": [
                {"district": d, "count": int(c)} for d, c in
                sorted(scheduled, key=lambda x: -x[1])
            ],
            "last_scheduled_district": last_scheduled[0] if last_scheduled else None,
            "last_scheduled_at": iso_utc(last_scheduled[1]) if last_scheduled else None,
        },
        "provenance": {"data_version_count": int(version_count or 0)},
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


def detect_anomalies(db: Session, city: str | None = None, limit: int = 50) -> dict:
    """数据质量异常自动巡检：坐标异常 / 关键字段缺失 / 均价异常 / 疑似跨源重复。

    公开只读，用于支撑「发现问题 → 人工编辑 / 停用 / 定向重抓」的数据治理闭环。
    疑似重复判定采用严格档 ``normalize_poi_name``（保留括号内支行/期数信息，避免把
    同区县不同支行误判为重复）+ 坐标接近（< 50m，任一侧无有效坐标时退化为仅按名称）。

    P1-7：此前两张表全量 ``.all()`` 再逐行判定。现把坐标 / 缺失 / 均价三类
    异常下推为 SQL 过滤（计数与取行都在库内完成），疑似重复只取
    ``(district, SQL 归一化名)`` 分组计数 >1 的候选行。注意口径变化：
    SQL 归一化近似 Python 的 ``normalize_poi_name``（去括号/标点/空白 +
    小写），NFKC 全角字母等极少数差异表达不了，可能漏检；三类单行异常
    与重复最终判定的口径与此前完全一致。
    """
    from app.core.text import normalize_poi_name
    from app.services.poi_service import _city_names, _haversine, _visible

    city_names = _city_names(city) if city else ()
    summary = {
        "invalid_coord": 0,
        "missing_fields": 0,
        "abnormal_price": 0,
        "suspected_duplicate": 0,
    }
    items: list[dict] = []

    def _add(kind: str, target_type: str, row, reason: str) -> None:
        summary[kind] += 1
        if len(items) < limit:
            items.append({
                "kind": kind,
                "target_type": target_type,
                "id": row.id,
                "name": row.name or "",
                "district": row.district or "",
                "source": row.source or "",
                "reason": reason,
            })

    def _push_item(kind: str, target_type: str, row, reason: str) -> None:
        """只往 items 里追加一条展示用明细，不动 summary——三类单行异常的
        汇总数已由 SQL 计数给出，这里再 _add 会把同一条重复计两次。"""
        if len(items) < limit:
            items.append({
                "kind": kind,
                "target_type": target_type,
                "id": row.id,
                "name": row.name or "",
                "district": row.district or "",
                "source": row.source or "",
                "reason": reason,
            })

    def _coord_invalid(lng, lat) -> bool:
        try:
            x, y = float(lng), float(lat)
        except (TypeError, ValueError):
            return True
        if x == 0.0 and y == 0.0:
            return True
        return not (73.0 <= x <= 135.0 and 3.0 <= y <= 54.0)

    def _is_near(r1, r2, threshold_m: float = 50.0) -> tuple[bool, float | None]:
        """判断两点是否坐标接近；任一侧坐标无效时返回 (True, None) 退化为仅按名称。"""
        if _coord_invalid(r1.lng, r1.lat) or _coord_invalid(r2.lng, r2.lat):
            return True, None
        dist = _haversine(float(r1.lng), float(r1.lat), float(r2.lng), float(r2.lat))
        return dist < threshold_m, dist

    for target_type, model in (("bank", Bank), ("community", Community)):
        base = _visible(db.query(model).filter(model.is_active.is_(True)), model)
        if city_names:
            base = base.filter(model.city.in_(city_names))

        # --- 三类单行异常：SQL 过滤后计数 + 按 limit 取行（不再全表实例化）---
        coord_cond = or_(
            and_(model.lng == 0, model.lat == 0),
            or_(model.lng < 73.0, model.lng > 135.0,
                model.lat < 3.0, model.lat > 54.0),
        )
        if target_type == "bank":
            missing_cond = and_(or_(model.address.is_(None), model.address == ""),
                                or_(model.phone.is_(None), model.phone == ""))
            price_cond = None
        else:
            missing_cond = or_(model.address.is_(None), model.address == "")
            price_cond = and_(model.avg_price.isnot(None),
                              or_(model.avg_price < 1000.0, model.avg_price > 300000.0))
        summary["invalid_coord"] += int(
            base.with_entities(func.count(model.id)).filter(coord_cond).scalar() or 0)
        summary["missing_fields"] += int(
            base.with_entities(func.count(model.id)).filter(missing_cond).scalar() or 0)
        if price_cond is not None:
            summary["abnormal_price"] += int(
                base.with_entities(func.count(model.id)).filter(price_cond).scalar() or 0)

        anomaly_conds = [coord_cond, missing_cond]
        if price_cond is not None:
            anomaly_conds.append(price_cond)
        anomaly_rows = (base.filter(or_(*anomaly_conds))
                        .order_by(model.id.asc()).limit(max(limit, 1)).all())
        for row in anomaly_rows:
            if _coord_invalid(row.lng, row.lat):
                _push_item("invalid_coord", target_type, row,
                           f"经纬度缺失或越界（lng={row.lng}, lat={row.lat}）")

            if target_type == "bank":
                if not (row.address or "").strip() and not (row.phone or "").strip():
                    _push_item("missing_fields", target_type, row, "银行地址与电话均为空")
            else:
                if row.avg_price is not None and not (1000.0 <= float(row.avg_price) <= 300_000.0):
                    _push_item("abnormal_price", target_type, row,
                               f"小区均价 {row.avg_price} 超出合理范围（1000~300000 元/㎡）")
                if not (row.address or "").strip():
                    _push_item("missing_fields", target_type, row, "小区地址为空")

        # --- 疑似重复：只取 (district, 归一化名) 分组计数 >1 的候选行再做判定 ---
        # 归一化键用 SQL 的 replace 链近似 Python 的 normalize_poi_name
        # （去括号/标点/空白 + 小写），因此“中国银行(西乡支行)”与全角括号版
        # 能分到同一组；最终判定仍走 Python 侧严格归一化 + 50m 距离，语义不变。
        norm_expr = _sql_norm_name(model.name)
        dup_pairs = (base.with_entities(model.district, norm_expr,
                                        func.count(model.id))
                     .group_by(model.district, norm_expr)
                     .having(func.count(model.id) > 1)
                     .order_by(func.count(model.id).desc())
                     .limit(200).all())
        dup_rows: list = []
        if dup_pairs:
            dup_rows = (base.filter(tuple_(model.district, norm_expr).in_(
                [(d or "", n or "") for d, n, _ in dup_pairs]))
                .order_by(model.id.asc()).limit(500).all())
        seen_names: dict[tuple[str, str], list[object]] = {}
        for row in dup_rows:
            norm = normalize_poi_name(row.name)
            dist = (row.district or "").strip()
            if norm:
                key = (dist, norm)
                bucket = seen_names.setdefault(key, [])
                matched_prev = None
                matched_dist = None
                for prev in bucket:
                    near, d_m = _is_near(prev, row)
                    if near:
                        matched_prev = prev
                        matched_dist = d_m
                        break
                if matched_prev is not None:
                    dist_note = (f"且相距 {matched_dist:.1f}m"
                                 if matched_dist is not None else "（坐标缺失按名称判定）")
                    _add("suspected_duplicate", target_type, row,
                         f"与记录 #{matched_prev.id}（{matched_prev.name}）同区县同名{dist_note}，疑似重复")
                bucket.append(row)

    total = sum(summary.values())
    return {
        "total": total,
        "summary": summary,
        "items": items,
        "truncated": total > len(items),
    }
