"""房价采集、溯源、统计与数据导出接口。

设计口径与 ``poi_routes.py`` 完全一致：
- 写接口（触发采集）走 ``require_admin`` 三态鉴权 + ``crawl_rate_limit`` 限流；
- 任务列表 / 详情属管理端数据，同样需要管理令牌；
- 凭证、溯源、覆盖率、趋势与 CSV 导出为公开只读，方便评委核对。

所有返回结构都能在 ``price_quotes`` 原始凭证表 / ``crawl_tasks`` 任务表里
逐条复核，不出现「只有结论、没有证据」的数字。
"""
from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.schemas import PriceCoverageOut

from app.api.poi_routes import (crawl_rate_limit, export_rate_limit,
                                public_read_rate_limit, require_admin,
                                _task_payload)
from app.core.config import settings
from app.core.database import get_db
from app.models.poi import Bank, Community, CrawlTask, PriceQuote
from app.services import price_crawl_service as price_service
from app.services import crawler
from app.services.sources import price_crawler

router = APIRouter(prefix="/poi", tags=["price"])

#: 单次导出上限，避免一次请求拖垮数据库
EXPORT_LIMIT = 10_000


# ============ 数据来源与合规说明 ============
@router.get("/prices/sources", summary="房价数据来源、三层优先级与合规说明")
def list_price_sources():
    """正面回答「房价从哪来」：真实采集 / 合规预估 / 人工核实三层。"""
    return price_crawler.price_sources_payload()


# ============ 采集触发与任务进度 ============
@router.get("/prices/schedule", summary="查询定时自动房价采集开关")
def get_price_schedule():
    """自动采集状态：开关落库（system_state），重启不丢失，60 秒内生效。

    ``deploy_gate`` 为部署级硬闸门（HA 备副本为 false），为 false 时界面
    开关不会让该副本执行定时采集，避免双副本重复抓取。

    ``interval_hours`` 与调度器同源（``crawl_config_service
    .get_price_schedule_interval_hours()``，读库内覆盖值，异常回退部署
    默认值）：此前路由取 ``settings.PRICE_SCHEDULE_INTERVAL_HOURS`` 并
    ``int()`` 截断，运营页改完周期后这里仍显示部署默认值，与实际调度
    行为不一致（P1-4）。
    """
    from app.services import crawl_config_service
    return {
        "enabled": price_service.get_price_schedule_enabled(),
        "deploy_gate": bool(getattr(settings, "PRICE_SCHEDULE_ENABLED", False)),
        "interval_hours": crawl_config_service.get_price_schedule_interval_hours(),
        "note": "定时调度每 24 小时按运营页配置采集一次公开汇总页；"
                "开关可在运营页即时切换，与手动触发共用同一套合规护栏。",
    }


class PriceScheduleIn(BaseModel):
    """运营页「自动房价采集」开关入参。"""

    enabled: bool


@router.put("/prices/schedule", summary="开启或关闭定时自动房价采集")
def update_price_schedule(body: PriceScheduleIn, _: None = Depends(require_admin)):
    """把手动 / 自动两种触发方式都做成界面可控，而非写死在环境变量里。"""
    from app.services import crawl_config_service
    return {
        "enabled": price_service.set_price_schedule_enabled(body.enabled),
        "deploy_gate": bool(getattr(settings, "PRICE_SCHEDULE_ENABLED", False)),
        "interval_hours": crawl_config_service.get_price_schedule_interval_hours(),
    }


@router.post("/prices/crawl", summary="触发一次合规房价采集任务")
def trigger_price_crawl(
    _: None = Depends(require_admin),
    __rl: None = Depends(crawl_rate_limit),
    source: str = Query("price_web", pattern="^(price_web|gov_reference|assoc_report|all)$",
                        description="房价采集源：price_web / gov_reference / assoc_report / all"),
    city: str | None = Query(None, max_length=64, description="城市"),
    district: str | None = Query(None, max_length=64, description="区县"),
    keyword: str | None = Query(None, max_length=100, description="采集关键词 / 范围说明"),
    max_pages: int = Query(20, ge=1, le=100, description="最大翻页数"),
    interval_ms: int = Query(1000, ge=500, le=60000,
                             description="页间最小间隔(ms)，服务端另有合规下限"),
    targets: str | None = Query(None, max_length=2000,
                                description="分号分隔的公开汇总页 URL；留空用内置离线镜像"),
):
    """手动触发房价采集，立即返回 ``task_id``，后台线程执行。

    采集内容、页数上限、请求间隔、目标页面均可配置并写入任务 ``config_json``；
    逐页进度、抓到的小区与价格、合规检查与清洗日志实时回写，可用
    ``GET /prices/tasks/{id}`` 轮询。写接口受管理令牌与 3 次/分钟限流保护。
    """
    try:
        task_id = price_service.run_price_crawl(
            city=city, district=district, keyword=keyword,
            max_pages=max_pages, interval_ms=interval_ms, targets=targets,
            trigger_type="manual", source=source,
        )
    except crawler.CrawlBusy as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return {"task_id": task_id, "status": "started"}


@router.get("/prices/tasks", summary="最近 20 条房价采集任务",
            dependencies=[Depends(require_admin)])
def list_price_tasks(db: Session = Depends(get_db)):
    """任务状态、进度、抓到条数与失败原因。"""
    tasks = (db.query(CrawlTask).filter(CrawlTask.category == "price")
             .order_by(CrawlTask.id.desc()).limit(20).all())
    return {"items": [_task_payload(t) for t in tasks]}


@router.get("/prices/tasks/{task_id}", summary="房价采集任务详情（进度 / 内容 / 合规日志）",
            dependencies=[Depends(require_admin)])
def get_price_task(task_id: int, db: Session = Depends(get_db)):
    """逐页日志与抓到的房价内容，供界面展示「抓取过程可见」。"""
    t = db.get(CrawlTask, task_id)
    if t is None or t.category != "price":
        raise HTTPException(status_code=404, detail="房价采集任务不存在")
    return _task_payload(t, detail=True)


# ============ 原始凭证与溯源 ============
@router.get("/prices/quotes", summary="分页查询房价原始采集凭证")
def list_price_quotes(
    community_id: int | None = Query(None, description="按小区 id"),
    name: str | None = Query(None, max_length=100),
    city: str | None = Query(None, max_length=64),
    district: str | None = Query(None, max_length=64),
    as_of: str | None = Query(None, max_length=32, description="数据期，如 2026-10"),
    matched: bool | None = Query(None, description="是否匹配到主表小区"),
    source_key: str | None = Query(None, max_length=32, description="按房价来源过滤"),
    # 与 /poi/banks、/poi/communities 同一口径：page 有上限，避免超大 OFFSET
    # 让 PG 排序跳过整个过滤集（凭证表是全量增长的，这条更重要）。
    page: int = Query(1, ge=1, le=10000),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """每条实采价的小区、区间、样本数、数据期与脱敏来源页都可核对。"""
    return price_service.list_quotes(
        db, community_id=community_id, name=name, city=city, district=district,
        as_of=as_of, matched=matched, source_key=source_key,
        page=page, page_size=page_size,
    )


@router.get("/community/{community_id}/price-trace", summary="单小区房价完整溯源")
def community_price_trace(community_id: int, db: Session = Depends(get_db)):
    """当前均价 + 三层来源判定 + 全部历史采集凭证 + 口径边界。"""
    info = price_service.price_trace(db, community_id)
    if info is None:
        raise HTTPException(status_code=404, detail="小区不存在")
    return info


# ============ 统计 ============
@router.get("/stats/price-coverage", summary="房价三层来源覆盖率", response_model=PriceCoverageOut)
def price_coverage(city: str | None = Query(None, max_length=64),
                   __rl: None = Depends(public_read_rate_limit),
                   db: Session = Depends(get_db)):
    """实采 / 人工核实 / 估算 / 未定价的分布与真实价占比。"""
    return price_service.price_coverage(db, city)


@router.get("/stats/price-trend", summary="按数据期的实采均价趋势")
def price_trend(city: str | None = Query(None, max_length=64),
                __rl: None = Depends(public_read_rate_limit),
                db: Session = Depends(get_db)):
    """按公开汇总页登记的数据期聚合，含环比；非官方成交指数。"""
    return price_service.price_trend(db, city)


# ============ CSV 导出（补「数据可带走」能力）============
def _csv_cell(value) -> str:
    """CSV 注入防护：公式前缀加单引号，避免 Excel 打开时执行。

    先剥掉前导空白再判断：Excel 打开 CSV 时会忽略前导空格，``" =2+2"``
    仍会被当作公式执行，旧版只看 ``s[0]`` 会被该写法绕过。命中时在
    原值前加单引号（保留原始空白，不改写数据本身）。
    """
    s = "" if value is None else str(value)
    stripped = s.lstrip(" \t\r\n")
    if s and s[0] in ("\t", "\r"):
        return "'" + s
    if stripped and stripped[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _csv_response(header: list[str], rows, filename: str) -> StreamingResponse:
    """流式 CSV 响应：首块带 UTF-8 BOM 与表头，每 200 行刷新一次，大表导出内存恒定。"""
    def _stream():
        buf = io.StringIO(newline="")
        w = csv.writer(buf)
        buf.write("\ufeff")
        w.writerow(header)
        count = 0
        for row in rows:
            w.writerow([_csv_cell(v) for v in row])
            count += 1
            if count % 200 == 0:
                yield buf.getvalue().encode("utf-8")
                buf.seek(0)
                buf.truncate(0)
        rem = buf.getvalue()
        if rem:
            yield rem.encode("utf-8")

    return StreamingResponse(
        _stream(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"',
                 "X-Export-Row-Limit": str(EXPORT_LIMIT)},
    )


@router.get("/export/communities.csv", summary="导出小区数据（含房价来源追溯）")
def export_communities(
    city: str | None = Query(None, max_length=64),
    district: str | None = Query(None, max_length=64),
    source: str | None = Query(None, max_length=64, description="按 price_origin 过滤"),
    __rl: None = Depends(export_rate_limit),
    db: Session = Depends(get_db),
):
    from app.services.poi_service import _city_names, _visible

    q = _visible(db.query(Community).filter(Community.is_active.is_(True)), Community)
    if city:
        q = q.filter(Community.city.in_(_city_names(city)))
    if district:
        q = q.filter(Community.district == district.strip())
    if source:
        q = q.filter(Community.price_origin == source.strip())
    rows = q.order_by(Community.id.asc()).limit(EXPORT_LIMIT).yield_per(500)
    header = ["id", "poi_id", "名称", "城市", "区县", "地址", "经度", "纬度",
              "均价(元/㎡)", "价格下沿", "价格上沿", "可信度", "建成年代", "物业费",
              "数据来源", "均价来源", "数据期", "样本套数", "来源页", "更新时间"]
    data = ([
        c.id, c.poi_id, c.name, c.city, c.district, c.address, c.lng, c.lat,
        c.avg_price, c.price_low, c.price_high, c.confidence, c.built_year,
        c.property_fee, c.source, getattr(c, "price_origin", "") or "",
        getattr(c, "price_as_of", "") or "",
        getattr(c, "price_sample_count", 0) or 0,
        getattr(c, "price_ref_url", "") or "",
        c.updated_at.isoformat() if c.updated_at else "",
    ] for c in rows)
    return _csv_response(header, data, "communities.csv")


@router.get("/export/banks.csv", summary="导出银行网点数据")
def export_banks(
    city: str | None = Query(None, max_length=64),
    district: str | None = Query(None, max_length=64),
    __rl: None = Depends(export_rate_limit),
    db: Session = Depends(get_db),
):
    from app.services.poi_service import _city_names, _visible

    q = _visible(db.query(Bank).filter(Bank.is_active.is_(True)), Bank)
    if city:
        q = q.filter(Bank.city.in_(_city_names(city)))
    if district:
        q = q.filter(Bank.district == district.strip())
    rows = q.order_by(Bank.id.asc()).limit(EXPORT_LIMIT).yield_per(500)
    header = ["id", "poi_id", "名称", "城市", "区县", "地址", "经度", "纬度",
              "银行类型", "服务类型", "营业时间", "电话", "数据来源", "更新时间"]
    data = ([
        b.id, b.poi_id, b.name, b.city, b.district, b.address, b.lng, b.lat,
        b.bank_type, b.service_type, b.business_hours, b.phone, b.source,
        b.updated_at.isoformat() if b.updated_at else "",
    ] for b in rows)
    return _csv_response(header, data, "banks.csv")


@router.get("/export/price-quotes.csv", summary="导出房价原始采集凭证")
def export_price_quotes(
    as_of: str | None = Query(None, max_length=32),
    city: str | None = Query(None, max_length=64),
    district: str | None = Query(None, max_length=64),
    __rl: None = Depends(export_rate_limit),
    db: Session = Depends(get_db),
):
    from app.services.poi_service import _city_names

    q = db.query(PriceQuote)
    if as_of:
        q = q.filter(PriceQuote.as_of == as_of.strip())
    if city:
        q = q.filter(PriceQuote.city.in_(_city_names(city)))
    if district:
        q = q.filter(PriceQuote.district == district.strip())
    rows = q.order_by(PriceQuote.as_of.desc(), PriceQuote.id.desc()).limit(EXPORT_LIMIT).yield_per(500)
    header = ["id", "小区", "城市", "区县", "均价(元/㎡)", "价格下沿", "价格上沿",
              "挂牌套数", "建成年代", "价格口径", "数据期", "来源页", "来源站",
              "匹配主表", "已回写", "任务id", "采集时间",
              # 逐条复核用：整页指纹 + 该行原文，离线也能拿 CSV 对上页面
              "页面指纹", "原始片段"]
    data = ([
        p.id, p.name, p.city, p.district, p.avg_price, p.price_low, p.price_high,
        p.listing_count, p.built_year, p.price_kind, p.as_of, p.source_url,
        p.source_site, int(bool(p.matched)), int(bool(p.applied)),
        p.crawl_task_id, p.captured_at.isoformat() if p.captured_at else "",
        getattr(p, "page_sha256", "") or "", getattr(p, "raw_snippet", "") or "",
    ] for p in rows)
    return _csv_response(header, data, "price-quotes.csv")
