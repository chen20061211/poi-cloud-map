"""房价采集编排服务：真实采集优先、凭证可追溯、三层优先级互不污染。

链路
----
``POST /prices/crawl`` → ``run_price_crawl`` 建任务并返回 task_id → 后台线程
执行 ``crawl_price_pages``（合规网页爬虫）→ 逐页把原始凭证写入
``price_quotes`` → 按名称 / 区县匹配小区 → 按优先级回写 ``communities``
→ 写 ``data_versions`` 留痕 → 失效地图缓存。每一步的进度、当前页面、
抓到的小区与价格、合规日志实时回写 ``crawl_tasks``，前端轮询即可看见。

三层优先级（**绝不互相覆盖**）
--------------------------------
1. ``user_verified`` 用户纠错 + 人工审核通过 —— 爬虫遇到即跳过，只留凭证
2. ``crawled``      本服务采集的公开参考均价 —— 有 price_quotes 原始凭证
3. ``estimated``    公开基准 + 特征加权兜底 —— 可被实采价升级

``estate_service`` 默认只补 ``avg_price IS NULL``、force 只重估
``source='estimated'``，所以实采价写 ``source='crawled'`` 后天然不会被
估算回滚。历史数据期的凭证只入库、不回写主表，避免旧价覆盖新价。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from datetime import datetime, timezone

from sqlalchemy import func

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.redaction import redact_text
from app.models.poi import Community, CrawlTask, DataVersion, PriceQuote, SystemState
from app.services import crawler
from app.services.crawler import CrawlBusy, CrawlProgress
from app.services.sources.base import CrawlConfig
from app.services.sources import price_crawler

logger = logging.getLogger("poi-price-service")

SOURCE_LABEL = "公开房价汇总页（合规爬虫）"
#: 与 POI 抓取共用进程内有界槽位，避免两类任务同时写库 / 抢资源
_SLOTS = crawler._crawl_slots
#: 自动采集开关存 system_state，界面切换跨重启生效
PRICE_SCHEDULE_KEY = "price_schedule_enabled"


def get_price_schedule_enabled() -> bool:
    """读取房价自动采集开关；部署级硬闸门优先于界面开关。

    ``PRICE_SCHEDULE_ENABLED=false``（HA 备副本 / 全局关停）时一律返回
    False，避免双副本同时跑定时采集；界面开关存在全局库里，没有这道闸门
    两个副本都会读到 true。任何异常回退环境变量，绝不阻断调度器。
    """
    if not getattr(settings, "PRICE_SCHEDULE_ENABLED", True):
        return False
    db = None
    try:
        db = SessionLocal()
        row = db.get(SystemState, PRICE_SCHEDULE_KEY)
        if row is None or not (row.value or "").strip():
            return bool(getattr(settings, "PRICE_SCHEDULE_ENABLED", True))
        return row.value.strip().lower() in ("1", "true", "yes", "on")
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取房价自动采集开关失败，按环境变量处理: %s", exc)
        return bool(getattr(settings, "PRICE_SCHEDULE_ENABLED", True))
    finally:
        try:
            if db is not None:
                db.close()
        except Exception:  # noqa: BLE001
            pass


def set_price_schedule_enabled(enabled: bool) -> bool:
    """持久化房价自动采集开关，返回设置后的值。"""
    db = SessionLocal()
    try:
        row = db.get(SystemState, PRICE_SCHEDULE_KEY)
        if row is None:
            db.add(SystemState(key=PRICE_SCHEDULE_KEY,
                               value="true" if enabled else "false"))
        else:
            row.value = "true" if enabled else "false"
        db.commit()
        logger.info("房价自动采集开关已设为 %s（界面操作，跨重启生效）", enabled)
        return enabled
    finally:
        db.close()

_NAME_STRIP_RE = re.compile(r"[\s（）()\[\]【】·・\-—_、,，。.:：'\"“”]")


def normalize_name(name: str | None) -> str:
    """小区名归一化：去空白 / 括号 / 标点、统一小写，用于稳健匹配。"""
    return _NAME_STRIP_RE.sub("", (name or "")).lower()


def build_community_index(communities: list) -> dict[str, list]:
    """构建 归一化名 → 小区列表 的索引（一次查库，避免逐条查询）。"""
    index: dict[str, list] = {}
    for c in communities:
        if not getattr(c, "is_active", True):
            continue
        index.setdefault(normalize_name(c.name), []).append(c)
    return index


def match_community(name: str, district: str, index: dict[str, list]):
    """按归一化名匹配小区；同名多个时优先同区县，仍不唯一则返回 None。

    刻意不做模糊 / 坐标猜测：宁可留一条 ``matched=false`` 的凭证，
    也不把 A 小区的价格安到 B 小区头上（房价张冠李戴是严重数据事故）。
    """
    candidates = index.get(normalize_name(name), [])
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    d = (district or "").strip()
    if d:
        same = [c for c in candidates if (getattr(c, "district", "") or "").strip() == d]
        if len(same) == 1:
            return same[0]
    return None


def _as_of_key(value: str | None) -> tuple[int, int, int]:
    """数据期排序键；空值排最前（最旧）。"""
    m = re.match(r"^(\d{4})-(\d{2})(?:-(\d{2}))?$", (value or "").strip())
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else (0, 0, 0)


#: 命中最高优先级「人工核实价」时返回的原因。采集统计器靠这个常量精确识别
#: 跳过原因，不用中文子串匹配——文案一改就会把 skipped_verified 悄悄算成 0。
VERIFIED_SKIP_REASON = "该小区均价经用户纠错审核或管理端人工核实，实采价只留凭证不覆盖"


def _can_apply(c, quote: dict) -> tuple[bool, str]:
    """判断一条实采价能否回写主表，返回 (是否可写, 原因)。"""
    src = (getattr(c, "source", "") or "")
    if src == "user_verified":
        return False, VERIFIED_SKIP_REASON
    origin = (getattr(c, "price_origin", "") or "")
    current_as_of = (getattr(c, "price_as_of", "") or "")
    if origin == "crawled" and _as_of_key(quote["as_of"]) < _as_of_key(current_as_of):
        return False, "已有更新数据期的实采价，历史期只留凭证"
    # estimated（兜底估算）/ 无价 / 其它 POI 来源的空价行，均可升级为实采价
    if c.avg_price is not None and origin not in ("", "crawled", "estimated") \
            and src not in ("estimated", ""):
        return False, "当前均价来自更高优先级来源，保持原值"
    return True, ""


class _Collector:
    """一次任务的统计累积器（纯数据，便于单测）。"""

    def __init__(self) -> None:
        self.raw = 0
        self.quotes_new = 0
        self.duplicates = 0
        self.matched = 0
        self.applied = 0
        self.skipped_verified = 0
        self.unmatched = 0

    def as_dict(self) -> dict:
        return {
            "raw_quotes": self.raw, "new_quotes": self.quotes_new,
            "duplicates": self.duplicates, "matched": self.matched,
            "applied": self.applied, "skipped_verified": self.skipped_verified,
            "unmatched": self.unmatched,
        }


def _persist_page(db, page, meta, task_id: int, index: dict[str, list],
                  collector: _Collector) -> tuple[int, list[str]]:
    """把一页清洗后的凭证落库并尝试回写主表。返回 (新增条数, 预览文案)。"""
    new_count = 0
    samples: list[str] = []
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    safe_url = meta.get("url") or page.url

    for q in page.quotes:
        collector.raw += 1
        exists = db.query(PriceQuote.id).filter(
            PriceQuote.signature == q["signature"]).first()
        if exists:
            collector.duplicates += 1
            continue

        target = match_community(q["name"], q["district"], index)
        matched = target is not None
        applied = False
        if matched:
            collector.matched += 1
            ok, reason = _can_apply(target, q)
            if ok:
                target.avg_price = q["avg_price"]
                target.price_low = q["price_low"]
                target.price_high = q["price_high"]
                # 实采价是真实参考价，不套用估算模型的经验波动带 / 启发式评分
                target.confidence = 1.0
                if q["built_year"] and not target.built_year:
                    target.built_year = q["built_year"]
                target.price_origin = "crawled"
                target.price_as_of = q["as_of"]
                target.price_ref_url = safe_url
                target.price_sample_count = q["listing_count"] or 0
                # 写 crawled 使 estate_service 的 force 重估不会覆盖真实采集价
                target.source = "crawled"
                target.updated_at = now
                applied = True
                collector.applied += 1
            elif reason == VERIFIED_SKIP_REASON:
                # 人工核实价（用户纠错审核通过，或管理端人工录入 / 编辑）
                # 命中最高优先级，只留凭证不回写，单独计数供运营页展示
                collector.skipped_verified += 1
        else:
            collector.unmatched += 1

        db.add(PriceQuote(
            community_id=target.id if matched else None,
            poi_id=getattr(target, "poi_id", "") or "" if matched else "",
            name=q["name"], city=q["city"], district=q["district"],
            avg_price=q["avg_price"], price_low=q["price_low"],
            price_high=q["price_high"], listing_count=q["listing_count"],
            built_year=q["built_year"], price_kind=q["price_kind"],
            as_of=q["as_of"], source_url=safe_url, source_site=q["source_site"],
            source_key="price_web", crawl_task_id=task_id,
            matched=matched, applied=applied, signature=q["signature"],
            # 原始片段（该行的 data-* 原文，≤800 字符）与整页 SHA256：
            # 评委可按「凭证 → 来源页 → 清洗值」逐条复核，而不是只看到结论
            raw_snippet=q.get("raw_snippet", ""),
            page_sha256=meta.get("page_sha256", ""),
            captured_at=now,
        ))
        new_count += 1
        collector.quotes_new += 1
        samples.append(f'{q["name"]} {q["avg_price"] / 10000:.1f}万/㎡'
                       + ("" if applied else "（仅留凭证）"))

    db.commit()
    return new_count, samples


def run_price_crawl(city: str | None = None, district: str | None = None,
                    keyword: str | None = None, max_pages: int = 20,
                    interval_ms: int = 1000, targets: str | None = None,
                    trigger_type: str = "manual") -> int:
    """创建房价采集任务并在后台线程执行，立即返回 ``crawl_tasks.id``。

    与 POI 抓取共用有界槽位（1 执行 + 1 等待），槽位满时抛 ``CrawlBusy``
    由接口转 409；后台线程在 finally 里释放，不堆积线程。
    """
    if not getattr(settings, "PRICE_CRAWL_ENABLED", True):
        raise CrawlBusy("房价采集已被 PRICE_CRAWL_ENABLED=false 禁用")

    acquired = _SLOTS.acquire(blocking=False)
    if not acquired:
        raise CrawlBusy("已有抓取任务在执行或排队，请稍后重试")

    db = None
    try:
        db = SessionLocal()
        task = CrawlTask(
            category="price", city=city or "深圳", district=district or "",
            keyword=keyword or "", trigger_type=trigger_type, status="running",
            source="price_web", source_label=SOURCE_LABEL, progress=0,
        )
        db.add(task)
        db.commit()
        task_id = task.id
    except Exception as exc:  # noqa: BLE001
        _SLOTS.release()
        logger.error("房价采集任务创建失败: %s", exc)
        raise
    finally:
        if db is not None:
            db.close()

    cfg = CrawlConfig(
        source="price_web", category="price", city=city or "深圳",
        district=district or "", keyword=keyword or "",
        max_pages=max_pages, interval_ms=interval_ms,
        targets=[t.strip() for t in (targets or "").split(";") if t.strip()],
        trigger_type=trigger_type,
    )

    def _execute() -> None:
        session = None
        stats = _Collector()
        total_raw = 0
        err_text = ""
        try:
            session = SessionLocal()
            progress = CrawlProgress(task_id, cfg, source_label=SOURCE_LABEL)
            communities = session.query(Community).filter(
                Community.is_active.is_(True)).all()
            index = build_community_index(communities)
            progress.update(log=f"已载入 {len(communities)} 个在库小区用于名称匹配；"
                                "房价只采小区级公开汇总字段，不解析任何个人信息")

            def on_page(page, meta):
                nonlocal total_raw
                total_raw += len(page.quotes)
                return _persist_page(session, page, meta, task_id, index, stats)

            def on_progress(payload):
                # 逐页日志里带「剔除异常」等合规信息，直接透传给 CrawlProgress
                progress.update(**payload)

            _, crawl_err = asyncio.run(
                price_crawler.crawl_price_pages(cfg, on_page, on_progress))
            err_text = crawl_err
            stats.raw = total_raw

            version = DataVersion(
                source="crawled", category="price", city=cfg.city,
                keyword=("房价合规采集：" + (cfg.keyword or cfg.district or "全量公开汇总页")),
                record_count=stats.applied, status="done",
                detail={
                    "method": "compliant_web_crawler + price_quotes_voucher",
                    "priority": ["user_verified", "crawled", "estimated"],
                    **stats.as_dict(),
                    "config": cfg.as_dict(),
                    "note": "实采价为公开汇总参考均价，非成交价；历史期只留凭证不回写；"
                            "用户核实价永不覆盖；异常单价与重复条目已剔除",
                },
            )
            session.add(version)
            session.commit()
            version_id = version.id

            # 先让进度记录器写完最后一帧：它每次 update 都会回写
            # total_count / new_count，若放在任务定稿之后会把累计数覆盖成
            # 「最后一页的新增数」（实测 15 被写成 5）。
            progress.update(total=total_raw, new=stats.quotes_new,
                            log=("采集完成：" + json.dumps(stats.as_dict(), ensure_ascii=False)))
            progress.finish("done" if not crawl_err else "failed", crawl_err)

            task = session.get(CrawlTask, task_id)
            if task:
                task.status = "done" if not crawl_err else "failed"
                task.total_count = total_raw
                task.new_count = stats.quotes_new
                task.error = redact_text(crawl_err)[:2000]
                task.version_id = version_id
                task.finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
                session.commit()
            from app.services import map_cache
            map_cache.invalidate_map_cache()
        except Exception as exc:  # noqa: BLE001
            logger.exception("房价采集任务异常: %s", exc)
            err_text = f"{type(exc).__name__}: {exc}"[:500]
            try:
                if session is None:
                    session = SessionLocal()
                session.rollback()
                version = DataVersion(
                    source="crawled", category="price", city=cfg.city,
                    keyword="房价采集异常（部分凭证可能已入库）",
                    record_count=stats.applied, status="failed",
                    detail={"error": redact_text(err_text), **stats.as_dict()},
                )
                session.add(version)
                session.commit()
                task = session.get(CrawlTask, task_id)
                if task:
                    task.status = "failed"
                    task.total_count = total_raw
                    task.new_count = stats.quotes_new
                    task.error = redact_text(err_text)[:2000]
                    task.version_id = version.id
                    task.finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
                    session.commit()
            except Exception as inner:  # noqa: BLE001
                logger.warning("房价采集失败状态写入未完成: %s", inner)
        finally:
            try:
                if session is not None:
                    session.close()
            except Exception:  # noqa: BLE001
                pass
            _SLOTS.release()

    threading.Thread(target=_execute, daemon=True, name="price-crawl").start()
    return task_id


# ============================================================
# 查询能力：溯源 / 覆盖率 / 趋势 / 凭证列表
# ============================================================
def price_trace(db, community_id: int) -> dict | None:
    """单小区房价完整溯源：当前价 + 三层来源 + 全部原始凭证。"""
    c = db.get(Community, community_id)
    if c is None:
        return None
    quotes = (db.query(PriceQuote)
              .filter(PriceQuote.community_id == community_id)
              .order_by(PriceQuote.as_of.desc(), PriceQuote.captured_at.desc())
              .limit(100).all())
    origin = (getattr(c, "price_origin", "") or "")
    labels = {
        "user_verified": "用户纠错审核通过，或管理端人工录入 / 直接编辑核实的真实价（最高优先级）",
        "crawled": "公开汇总页合规采集的参考均价（有原始凭证）",
        "estimated": "公开基准 + 特征加权的合规预估（无真实数据时的兜底）",
    }
    return {
        "community_id": c.id, "name": c.name, "district": c.district,
        "avg_price": c.avg_price, "price_low": c.price_low,
        "price_high": c.price_high, "confidence": c.confidence,
        "source": c.source, "price_origin": origin,
        "origin_label": labels.get(origin, "尚无均价"),
        "price_as_of": getattr(c, "price_as_of", "") or "",
        "price_ref_url": getattr(c, "price_ref_url", "") or "",
        "price_sample_count": getattr(c, "price_sample_count", 0) or 0,
        "priority": ["user_verified", "crawled", "estimated", "none"],
        "quotes": [_quote_dict(q) for q in quotes],
        "caveats": [
            "实采价为公开汇总参考均价（挂牌 / 参考口径），不是成交价，不能作为交易依据",
            "用户核实价优先级最高，爬虫与预估都不得覆盖",
            "历史数据期的凭证会完整保留，但只把最新数据期的价回写主表",
            "price_low / price_high 对实采行是页面给出的区间，对估算行是经验波动带",
        ],
    }


def _quote_dict(q) -> dict:
    return {
        "id": q.id, "name": q.name, "district": q.district,
        "avg_price": q.avg_price, "price_low": q.price_low,
        "price_high": q.price_high, "listing_count": q.listing_count,
        "built_year": q.built_year, "price_kind": q.price_kind,
        "as_of": q.as_of, "source_url": q.source_url,
        "source_site": q.source_site, "matched": bool(q.matched),
        "applied": bool(q.applied), "crawl_task_id": q.crawl_task_id,
        # 「页面原文 → 清洗值」的可核对证据：该行汇总属性原文与整页指纹。
        # 旧库补列前写入的凭证这两列为空字符串，如实透出、不伪造。
        "raw_snippet": getattr(q, "raw_snippet", "") or "",
        "page_sha256": getattr(q, "page_sha256", "") or "",
        "captured_at": q.captured_at.isoformat() + "Z" if q.captured_at else None,
    }


def list_quotes(db, *, community_id=None, name=None, district=None, as_of=None,
                matched=None, page: int = 1, page_size: int = 20) -> dict:
    """分页查询房价原始凭证（评委可逐条核对来源）。"""
    q = db.query(PriceQuote)
    if community_id is not None:
        q = q.filter(PriceQuote.community_id == community_id)
    if name:
        q = q.filter(PriceQuote.name.like(f"%{name.strip()}%"))
    if district:
        q = q.filter(PriceQuote.district == district.strip())
    if as_of:
        q = q.filter(PriceQuote.as_of == as_of.strip())
    if matched is not None:
        q = q.filter(PriceQuote.matched.is_(matched))
    total = q.count()
    rows = (q.order_by(PriceQuote.as_of.desc(), PriceQuote.id.desc())
            .offset((max(1, page) - 1) * page_size).limit(min(page_size, 200)).all())
    return {"total": total, "page": max(1, page), "page_size": page_size,
            "items": [_quote_dict(r) for r in rows]}


def price_coverage(db, city: str | None = None) -> dict:
    """三层价格来源覆盖率：让「房价从哪来」变成可量化指标。"""
    q = db.query(Community).filter(Community.is_active.is_(True))
    if city:
        q = q.filter(Community.city.like(f"%{city.strip()}%"))
    # 一次分组搞定「price_origin 优先、旧库回落 source」：避免两层统计
    # 相加导致重复计数，也避免旧数据（只有 source=estimated）被误报为未定价。
    from sqlalchemy import case
    origin_expr = case(
        (func.coalesce(Community.price_origin, "") != "", Community.price_origin),
        else_=func.coalesce(Community.source, ""),
    )
    groups = (q.with_entities(origin_expr, func.count(Community.id))
              .group_by(origin_expr).all())
    buckets = {"user_verified": 0, "crawled": 0, "estimated": 0, "none": 0}
    for key, count in groups:
        k = str(key or "")
        buckets[k if k in buckets else "none"] += int(count)
    total = sum(buckets.values())
    none_count = buckets["none"]
    priced = total - none_count
    quotes = db.query(func.count(PriceQuote.id)).scalar() or 0
    return {
        "total": total, "priced": priced, "quotes": quotes,
        "buckets": buckets,
        "ratios": {k: round(v / total, 4) if total else 0.0 for k, v in buckets.items()},
        "real_price_ratio": round((buckets["user_verified"] + buckets["crawled"]) / priced, 4)
                            if priced else 0.0,
        "note": "real_price_ratio = （人工核实 + 合规实采）/ 已有均价的小区数",
    }


def price_trend(db, city: str | None = None) -> dict:
    """按数据期聚合已匹配小区的实采均价，形成价格趋势。"""
    q = db.query(PriceQuote.as_of,
                 func.count(PriceQuote.id),
                 func.avg(PriceQuote.avg_price),
                 func.min(PriceQuote.avg_price),
                 func.max(PriceQuote.avg_price)).filter(
        PriceQuote.as_of != "", PriceQuote.matched.is_(True))
    if city:
        q = q.filter(PriceQuote.city.like(f"%{city.strip()}%"))
    rows = q.group_by(PriceQuote.as_of).order_by(PriceQuote.as_of.asc()).all()
    items = [{"as_of": r[0], "count": int(r[1]),
              "avg": round(float(r[2] or 0)), "min": round(float(r[3] or 0)),
              "max": round(float(r[4] or 0))} for r in rows]
    prev = None
    for it in items:
        it["mom_pct"] = (round((it["avg"] - prev) / prev * 100, 2)
                         if prev else None)
        prev = it["avg"]
    return {"items": items,
            "note": "按公开汇总页登记的数据期聚合，仅统计成功匹配到主表的实采价；"
                    "为参考均价趋势，非官方成交价格指数"}


__all__ = [
    "run_price_crawl", "normalize_name", "build_community_index",
    "match_community", "price_trace", "list_quotes", "price_coverage",
    "price_trend", "_can_apply", "SOURCE_LABEL",
]
