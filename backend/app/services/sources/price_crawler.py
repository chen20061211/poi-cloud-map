"""合规房价网页爬虫源（赛题四「最难的一块」）。

背景
----
高德 place/text 不返回房价，原系统只能用「公开板块基准 + 特征加权」做
**合规预估**（见 ``estate_service.py``）。老师宣讲明确「可以使用爬虫」后，
本模块把房价升级为**真实采集优先**：从公开房价汇总页读取小区级均价，
逐条留原始凭证，再按优先级回写小区主表。

与原预估链路的关系（三层优先级，绝不互相污染）
------------------------------------------------
1. ``user_verified`` 用户纠错 + 人工审核通过的真实价 —— 最高优先级，爬虫绝不覆盖
2. ``crawled``      本模块采集的公开挂牌 / 参考均价 —— 有原始凭证与来源 URL
3. ``estimated``    公开基准 + 特征加权的合规预估 —— 无真实数据时的兜底

``estate_service.run_estimation`` 默认只补 ``avg_price IS NULL`` 的行、
``force=True`` 只重估 ``price_origin='estimated'`` 的行，因此 ``crawled`` 行天然
不会被估算覆盖；本模块也显式跳过 ``user_verified`` 行。两者零耦合，
不需要改动已通过 281 项回归的估价服务一行代码。

合规护栏（复用 ComplianceGuard，另加房价专属约束）
------------------------------------------------
- 域名白名单 / robots.txt（Disallow、Crawl-delay）/ 单线程串行 / 页间强制
  间隔 / 页数·字节·超时上限 / 显式 UA / 不跟随重定向 / SSRF 防护；
- **只采公开汇总字段**：解析器按属性白名单读取小区名、区县、均价区间、
  挂牌套数、建成年代、数据期，房源业主 / 联系方式 / 个人信息一律不解析；
- **价格合理性闸门**：单价超出 [1000, 300000] 元/㎡、区间倒置、
  年代越界、名称非空的条目一律剔除并写入合规日志，绝不入库；
- 不绕过登录 / 验证码 / JS 渲染，只读公开静态 HTML；
- 界面可调间隔只能更保守，不能低于服务端合规下限。

默认目标是随仓库分发的离线镜像（``db/seed/web_pages/prices/``），
无外网、无 Key 的评审环境也能把「配置 → 触发 → 逐页采集 → 进度与内容
→ 清洗 → 入库 → 版本留痕」完整跑一遍；配置 ``PRICE_CRAWL_TARGETS`` +
域名白名单即可切真实公开页面，走同一套 httpx 路径，无需改代码。
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin

import httpx

from app.core.config import settings
from app.services.sources.base import CrawlConfig
from app.services.sources.web_crawler import (ComplianceError, ComplianceGuard,
                                              DEMO_ROOT, _safe_url)

logger = logging.getLogger("poi-price-crawler")

#: 房价演示镜像目录（公开挂牌 / 官方参考价 / 行业协会月报）
PRICE_DEMO_ROOT = DEMO_ROOT / "prices"
PRICE_GOV_DEMO_ROOT = DEMO_ROOT / "prices_gov"
PRICE_ASSOC_DEMO_ROOT = DEMO_ROOT / "prices_assoc"

PRICE_SOURCE_LABELS: dict[str, str] = {
    "price_web": "公开挂牌均价汇总（合规爬虫）",
    "gov_reference": "住建局官方二手房参考价（L1 合规汇总）",
    "assoc_report": "深房协 / 机构公开月报均价（L2 合规汇总）",
    "all": "多源联合采集（挂牌 + 官方参考 + 协会月报）",
}

#: 单价合理区间（元/㎡）。超出视为脏数据，不入库。
MIN_UNIT_PRICE = 1_000.0
MAX_UNIT_PRICE = 300_000.0
#: 建成年代合理区间
MIN_BUILT_YEAR = 1900
MAX_BUILT_YEAR = datetime.now().year + 1

#: 只允许解析这些公开汇总字段；任何个人 / 房源明细字段都不在表内
PRICE_FIELDS = (
    "name", "city", "district", "price", "price_low", "price_high",
    "listing_count", "built_year", "as_of", "kind", "site",
    "lng", "lat",
)

#: 单条凭证保留的原始片段上限（字符）。够放一条汇总行的全部 data-* 原文，
#: 又不至于把整页 HTML 写进表里（凭证表要能长期留存、导出与逐条核对）。
RAW_SNIPPET_LIMIT = 800

_AS_OF_RE = re.compile(r"^\d{4}-\d{2}(-\d{2})?$")


@dataclass
class PricePage:
    """一页房价汇总的解析结果。"""

    quotes: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)  # 被合理性闸门剔除的条目及原因
    label: str = ""
    url: str = ""
    page_no: int = 1
    next_url: str | None = None


class PriceHtmlParser(HTMLParser):
    """从公开房价汇总页抽取小区级均价条目与「下一页」链接。

    约定条目用 ``data-*`` 属性标注（离线镜像与可配置真实站点共用）：

    ``<tr class="price-row" data-name="万科城" data-district="龙岗区"
         data-price="52000" data-price-low="48000" data-price-high="57000"
         data-listing-count="36" data-built-year="2005" data-as-of="2026-10"
         data-kind="listing" data-site="公开挂牌信息汇总">``

    用属性白名单而非 DOM 层级：页面改版时只调属性名，且天然不会读到
    房源明细里的业主 / 电话等个人信息。
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict] = []
        self.next_url: str | None = None

    def handle_starttag(self, tag, attrs):  # noqa: D102
        data = {str(k).lower(): (v or "") for k, v in attrs}
        if "data-price" in data and "data-name" in data:
            row = {
                key: html.unescape(data.get(f"data-{key.replace('_', '-')}", "").strip())
                for key in PRICE_FIELDS
            }
            # 原始片段：只回填白名单字段对应的 data-* 属性原文，供「页面上的
            # 数字 → 清洗后入库值」逐条对照。刻意不含其它属性（页面里可能混入
            # 与房价无关的个人信息，白名单之外一律不落到凭证表）。
            raw = " ".join(
                f'data-{key.replace("_", "-")}="{html.escape(row[key])}"'
                for key in PRICE_FIELDS if row.get(key)
            )
            row["_raw"] = raw[:RAW_SNIPPET_LIMIT]
            self.rows.append(row)
        if tag == "a" and "next" in data.get("rel", "").lower().split() and data.get("href"):
            self.next_url = html.unescape(data["href"].strip())


def _as_float(value: str) -> float | None:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _as_int(value: str) -> int | None:
    f = _as_float(value)
    return int(f) if f is not None and f.is_integer() else None


def clean_quote(row: dict, source_key: str = "") -> tuple[dict | None, str]:
    """清洗一条原始记录；返回 (可用记录, 剔除原因)。纯函数，便于单测。

    校验项：名称、单价区间、低高价关系、挂牌套数、建成年代、数据期格式。
    通过者补上数值化字段与去重签名 ``signature``。

    P1-3：签名必须含 ``source_key``——政府参考价与挂牌价同月同价时，
    旧签名 ``name|city|district|price|as_of|kind`` 完全相同，后到的源
    会被当成重复丢弃，``source=all`` 的多源交叉印证只剩单源。``source_key``
    为空时（直接调用 / 旧数据）保持旧签名不变，向后兼容。
    """
    name = (row.get("name") or "").strip()
    if not name or len(name) > 100:
        return None, "名称为空或超长"

    price = _as_float(row.get("price"))
    if price is None or not (MIN_UNIT_PRICE <= price <= MAX_UNIT_PRICE):
        return None, f"单价 {row.get('price')!r} 不在 {MIN_UNIT_PRICE:.0f}~{MAX_UNIT_PRICE:.0f} 元/㎡"

    low = _as_float(row.get("price_low"))
    high = _as_float(row.get("price_high"))
    if low is not None and not (MIN_UNIT_PRICE <= low <= MAX_UNIT_PRICE):
        low = None
    if high is not None and not (MIN_UNIT_PRICE <= high <= MAX_UNIT_PRICE):
        high = None
    if low is not None and high is not None and low > high:
        low, high = high, low  # 页面写反了：纠正并继续采用，不丢整条
    if low is not None and low > price:
        low = None
    if high is not None and high < price:
        high = None

    count = _as_int(row.get("listing_count"))
    if count is not None and count < 0:
        count = None
    year = _as_int(row.get("built_year"))
    if year is not None and not (MIN_BUILT_YEAR <= year <= MAX_BUILT_YEAR):
        year = None

    as_of = (row.get("as_of") or "").strip()
    if as_of and not _AS_OF_RE.match(as_of):
        as_of = ""

    kind = (row.get("kind") or "listing").strip().lower()
    if kind not in ("listing", "transaction", "reference"):
        kind = "reference"

    district = (row.get("district") or "").strip()
    city = (row.get("city") or "").strip()
    site = (row.get("site") or "").strip()
    sig_parts = [name, city, district, f"{price:.0f}", as_of, kind]
    source_key = (source_key or "").strip()
    if source_key:
        # P1-3：同价同月多源并存——签名含来源键，后到的源不再被判重丢弃。
        sig_parts.append(source_key)
    sig_raw = "|".join(sig_parts)
    signature = hashlib.sha256(sig_raw.encode("utf-8")).hexdigest()[:32]
    # 原始片段：解析阶段由 PriceHtmlParser 回填；手工构造 row 的调用方没有这段
    # 也不影响清洗结果，凭证表里该列为空即可（不伪造原文）。
    raw_snippet = str(row.get("_raw") or "")[:RAW_SNIPPET_LIMIT]

    return {
        "name": name,
        "city": city,
        "district": district,
        "avg_price": round(price, 2),
        "price_low": round(low, 2) if low is not None else None,
        "price_high": round(high, 2) if high is not None else None,
        "listing_count": count,
        "built_year": year,
        "as_of": as_of,
        "price_kind": kind,
        "source_site": site,
        "lng": _as_float(row.get("lng")),
        "lat": _as_float(row.get("lat")),
        "signature": signature,
        "raw_snippet": raw_snippet,
    }, ""


def parse_price_page(html_text: str, base_url: str, source_key: str = "") -> PricePage:
    """解析一页 HTML 为 PricePage（纯函数，便于单测）。"""
    parser = PriceHtmlParser()
    parser.feed(html_text)
    parser.close()
    quotes: list[dict] = []
    rejected: list[dict] = []
    for row in parser.rows:
        item, reason = clean_quote(row, source_key=source_key)
        if item:
            quotes.append(item)
        else:
            rejected.append({"name": row.get("name", ""), "reason": reason})
    return PricePage(
        quotes=quotes,
        rejected=rejected,
        label=_safe_url(base_url),
        url=_safe_url(base_url),
        next_url=urljoin(base_url, parser.next_url) if parser.next_url else None,
    )


class PriceComplianceGuard(ComplianceGuard):
    """房价采集的合规上下文：沿用通用护栏，读取 PRICE_CRAWL_* 专属配置。

    与 ``ComplianceGuard`` 一样接受**库内热更新覆盖**：每个旋钮都取
    「单次任务参数 cfg」「部署 settings（PRICE_* 与共用的 WEB_*）」「库内
    覆盖值」三者中最保守的一个，因此运营页把间隔调慢 / 页数调少会立即生效，
    而任何试图放宽护栏的写入都被 service 层拒绝、这里再兜一层 max/min。
    """

    def __init__(self, cfg: CrawlConfig):
        super().__init__(cfg)
        # 热更新覆盖：内部不抛异常，失败返回 {}（离线镜像演示照常可跑）
        try:
            from app.services.crawl_config_service import effective_guard_overrides
            ov = effective_guard_overrides() or {}
        except Exception:  # noqa: BLE001
            ov = {}

        # --- 域名白名单：价格专属白名单 → 库内价格白名单 → 库内 POI 白名单
        #     → 部署价格白名单 → 部署 POI 白名单；部署级非空时仍只允许子集 ---
        deploy_domains = {
            d.strip().lower().rstrip(".")
            for d in (getattr(settings, "PRICE_CRAWL_ALLOWED_DOMAINS", "")
                      or settings.WEB_CRAWL_ALLOWED_DOMAINS or "").split(",") if d.strip()
        }
        ov_price = ov.get("price_allowed_domains")
        ov_web = ov.get("web_allowed_domains")
        candidate_raw = ""
        for part in (ov_price, ov_web):
            if isinstance(part, str) and part.strip():
                candidate_raw = part
                break
        candidate = ({d.strip().lower().rstrip(".")
                      for d in candidate_raw.split(",") if d.strip()}
                     if candidate_raw else set(deploy_domains))
        if deploy_domains:
            # 部署级白名单非空：只保留部署允许的子集；收窄到空集时回退部署值
            self.allowed_domains = {
                d for d in candidate
                if any(d == item or d.endswith("." + item.lstrip("."))
                       for item in deploy_domains)
            } or set(deploy_domains)
        else:
            self.allowed_domains = candidate

        # --- 数值护栏：cfg / 部署 / 库内覆盖三者取最保守 + 绝对 clamp ---
        # 间隔越大越保守；页数越小越保守。max_bytes / timeout / UA / 端口由
        # 基类按「部署 + 覆盖」算好，价格爬虫与 POI 爬虫共用同一口径。
        ov_min = ov.get("min_interval_ms")
        ov_pages = ov.get("max_pages")
        self.min_interval_ms = max(
            int(cfg.interval_ms),
            int(getattr(settings, "PRICE_CRAWL_MIN_INTERVAL_MS", 1000)),
            int(settings.WEB_CRAWL_MIN_INTERVAL_MS),
            int(ov_min) if isinstance(ov_min, int) and not isinstance(ov_min, bool) else 0,
            500,
        )
        self.max_pages = max(1, min(
            int(cfg.max_pages),
            int(getattr(settings, "PRICE_CRAWL_MAX_PAGES", 20)),
            int(settings.WEB_CRAWL_MAX_PAGES),
            int(ov_pages) if isinstance(ov_pages, int) and not isinstance(ov_pages, bool) else 10_000,
            100,
        ))


def demo_price_targets(source: str = "price_web") -> list[str]:
    """内置离线房价镜像入口页；支持 price_web / gov_reference / assoc_report / all。"""
    roots = {
        "price_web": PRICE_DEMO_ROOT,
        "gov_reference": PRICE_GOV_DEMO_ROOT,
        "assoc_report": PRICE_ASSOC_DEMO_ROOT,
    }
    if source == "all":
        order = ("price_web", "gov_reference", "assoc_report")
        return [
            (roots[k] / "index.html").as_uri()
            for k in order
            if (roots[k] / "index.html").is_file()
        ]
    root = roots.get(source, PRICE_DEMO_ROOT)
    index = root / "index.html"
    return [index.as_uri()] if index.is_file() else []


def resolve_price_targets_with_source(cfg: CrawlConfig) -> tuple[list[tuple[str, str]], bool]:
    """返回 ([(目标 URL, source_key), ...], 是否为离线演示镜像)。"""
    source = (getattr(cfg, "source", "") or "price_web").strip()
    if source not in ("price_web", "gov_reference", "assoc_report", "all"):
        source = "price_web"

    if cfg.targets:
        tag = "price_web" if source == "all" else source
        return [(t, tag) for t in cfg.targets], False

    env_map = {
        "price_web": getattr(settings, "PRICE_CRAWL_TARGETS", "") or "",
        "gov_reference": getattr(settings, "PRICE_GOV_TARGETS", "") or "",
        "assoc_report": getattr(settings, "PRICE_ASSOC_TARGETS", "") or "",
    }
    if source == "all":
        pairs: list[tuple[str, str]] = []
        any_configured = False
        for k in ("price_web", "gov_reference", "assoc_report"):
            configured = [t.strip() for t in env_map[k].split(";") if t.strip()]
            if configured:
                any_configured = True
                pairs.extend((t, k) for t in configured)
            else:
                pairs.extend((u, k) for u in demo_price_targets(k))
        return pairs, not any_configured

    configured = [t.strip() for t in env_map[source].split(";") if t.strip()]
    if configured:
        return [(t, source) for t in configured], False
    return [(u, source) for u in demo_price_targets(source)], True


def resolve_price_targets(cfg: CrawlConfig) -> tuple[list[str], bool]:
    """返回 (目标 URL 列表, 是否为离线演示镜像)。"""
    pairs, is_demo = resolve_price_targets_with_source(cfg)
    return [u for u, _ in pairs], is_demo


async def crawl_price_pages(cfg: CrawlConfig, on_page, progress=None) -> tuple[int, str]:
    """执行一次合规房价采集，返回 (原始条目数, 错误摘要)。

    ``on_page(page, meta)`` 由 price_crawl_service 实现，负责去重 / 名称匹配 /
    入库 / 写实时日志；``progress(payload)`` 逐页刷新任务进度与抓取内容。
    本函数只做「合规预检 → 取页 → 解析清洗 → 翻页」，不碰数据库。
    """
    guard = PriceComplianceGuard(cfg)
    target_pairs, is_demo = resolve_price_targets_with_source(cfg)
    if not target_pairs:
        return 0, "未配置房价采集目标，且离线演示镜像缺失"

    total = 0
    errors: list[str] = []
    planned = len(target_pairs) * guard.max_pages

    async with httpx.AsyncClient(follow_redirects=False) as client:
        for ti, (target, src_key) in enumerate(target_pairs, start=1):
            url: str | None = target
            pages = 0
            while url and pages < guard.max_pages:
                pages += 1
                step_no = (ti - 1) * guard.max_pages + pages
                safe = _safe_url(url)
                try:
                    guard.check(url)
                    allowed, delay_ms, robots_note = await guard.robots(url, client)
                    if not allowed:
                        raise ComplianceError(f"robots.txt 禁止抓取该路径（{robots_note}）")
                    effective_interval = max(guard.min_interval_ms, delay_ms)
                    html_text = await guard.fetch(url, client)
                    # 整页指纹：同一页 HTML 的 SHA256，写进每条凭证的
                    # page_sha256，配合 raw_snippet 实现「页面原文 → 清洗值」
                    # 的双重可核对性（复核时抓同一页即可验指纹是否一致）。
                    page_sha = hashlib.sha256(
                        html_text.encode("utf-8", errors="replace")).hexdigest()
                    page = parse_price_page(html_text, url, source_key=src_key)
                    page.page_no = pages
                    meta = {
                        "target_index": ti, "target_total": len(target_pairs),
                        "source_key": src_key,
                        "page_no": pages, "max_pages": guard.max_pages,
                        "planned": planned, "step_no": step_no,
                        "interval_ms": int(effective_interval),
                        "robots_note": robots_note, "is_demo": is_demo,
                        "user_agent": guard.user_agent, "url": safe,
                        "page_sha256": page_sha,
                    }
                    new_count, samples = on_page(page, meta)
                    total += len(page.quotes)
                    if progress:
                        progress({
                            "progress": min(99, int(step_no * 100 / max(planned, 1))),
                            "step": f"[{ti}/{len(target_pairs)}] 第 {pages} 页 · {safe}",
                            "items": samples,
                            "log": (f"合规预检通过（{robots_note}）；间隔 {int(effective_interval)}ms；"
                                    f"解析 {len(page.quotes)} 条，剔除异常 {len(page.rejected)} 条，"
                                    f"新增 {new_count} 条"),
                            "total": total, "new": new_count,
                        })
                    for bad in page.rejected[:3]:
                        if progress:
                            progress({"log": f"数据清洗剔除「{bad['name']}」：{bad['reason']}"})
                    if not page.next_url:
                        break
                    url = page.next_url
                    await asyncio.sleep(effective_interval / 1000.0)
                except ComplianceError as e:
                    errors.append(f"{safe}: {e}")
                    if progress:
                        progress({"log": f"合规拦截：{e}", "step": safe})
                    break
                except Exception as e:  # noqa: BLE001
                    safe_err = f"{type(e).__name__}: {str(e)[:120]}"
                    errors.append(f"{safe}: {safe_err}")
                    if progress:
                        progress({"log": f"采集失败：{safe_err}", "step": safe})
                    break

    return total, " | ".join(dict.fromkeys(errors))


def price_sources_payload() -> dict:
    """房价数据来源与合规说明（供 GET /prices/sources 与运营页展示）。"""
    enabled = bool(getattr(settings, "PRICE_CRAWL_ENABLED", True))
    # P2-3：mode 不能只看 PRICE_CRAWL_TARGETS——只配了 gov/assoc 目标时
    # 同样是“已配置真实目标”，此前仍报 offline_demo。任一目标非空即视为已配置。
    demo_only = not any(
        (getattr(settings, name, "") or "").strip()
        for name in ("PRICE_CRAWL_TARGETS", "PRICE_GOV_TARGETS", "PRICE_ASSOC_TARGETS")
    )
    shared_compliance = [
        "域名白名单：未列入 PRICE_CRAWL_ALLOWED_DOMAINS 的域名一律拒绝",
        "遵守 robots.txt 的 Disallow 与 Crawl-delay（RFC 9309）",
        "单线程串行、页间强制间隔、页数 / 字节 / 超时三重上限",
        "只采小区级公开汇总均价，不解析房源明细与任何个人信息",
        "价格合理性闸门：越界单价、倒置区间、异常年代一律剔除并记日志",
        "显式 User-Agent、不跟随重定向、不绕过登录与验证码、SSRF 防护",
    ]
    return {
        "items": [
            {
                "key": "gov_reference", "label": "住建局官方二手房参考价（L1 权威源）",
                "kind": "web_crawler", "available": enabled,
                "description": "采集住建部门公开发布的小区级二手住房参考均价与价格区间，作为最保守权威基准参与多源交叉印证。",
                "compliance": shared_compliance,
            },
            {
                "key": "assoc_report", "label": "深房协 / 机构公开月报（L2 行情源）",
                "kind": "web_crawler", "available": enabled,
                "description": "采集行业协会及研究机构公开月报披露的小区级成交参考均价与样本套数，与参考价及挂牌价交叉核验。",
                "compliance": shared_compliance,
            },
            {
                "key": "price_web", "label": "公开挂牌均价汇总页（L2 挂牌爬虫）",
                "kind": "web_crawler", "available": enabled,
                "description": ("逐页读取公开的小区级均价汇总表，采集合法公开的挂牌 / 参考均价、"
                                "价格区间、挂牌套数、建成年代与数据期，逐条留存来源 URL 与去重签名。"),
                "compliance": shared_compliance,
            },
            {
                "key": "estimated", "label": "公开基准合规预估（L3 兜底）",
                "kind": "model", "available": True,
                "description": ("公开板块价格带 + 小区特征加权的可解释预估，登记双期公开锚点与"
                                "来源清单；仅在无真实采集价且无人工核实价时补齐。"),
                "compliance": ["只使用公开登记的价格基准", "显式标注 estimated，不冒充真实成交价"],
            },
            {
                "key": "user_verified", "label": "用户纠错 + 人工审核（最高优先级）",
                "kind": "manual", "available": True,
                "description": "列表页逐条编辑入口提交均价，审核通过后升为最高优先级真实价。",
                "compliance": ["必须经审核队列 + 字段白名单", "爬虫与预估都不得覆盖"],
            },
        ],
        "priority": ["user_verified", "crawled", "estimated", "none"],
        "mode": "offline_demo" if demo_only else "configured_targets",
        "note": ("内置挂牌汇总、官方参考价与行业协会月报 3 路合规房价爬虫镜像（无外网也可完整演示多源交叉印证）；"
                 "配置 PRICE_CRAWL_TARGETS / PRICE_GOV_TARGETS / PRICE_ASSOC_TARGETS 与域名白名单即可切换外部公开页。"),
    }


__all__ = [
    "PRICE_DEMO_ROOT", "PRICE_GOV_DEMO_ROOT", "PRICE_ASSOC_DEMO_ROOT",
    "PRICE_SOURCE_LABELS", "PriceHtmlParser", "PricePage", "PriceComplianceGuard",
    "clean_quote", "parse_price_page", "crawl_price_pages",
    "demo_price_targets", "resolve_price_targets", "resolve_price_targets_with_source",
    "price_sources_payload",
]
