"""房价基准的来源登记与口径元数据（合规可追溯）。

本模块**不存放价格数值**，只登记「数值来自哪里、什么数据期、什么口径、
如何校准到最新公开数据、是否已复核」。价格结构表在
``app/data/shenzhen_plates.py``（50 板块）与
``estate_service.DISTRICT_RANGES_2024``（10 区县），校准规则在
``app/data/price_calibration.py``，三者必须以本登记为准。

口径（2026-11-09 确认；2026-11-15 因老师明确「可以使用爬虫」而更新定位）：
    本登记只覆盖**兜底预估**（estate_service）所用的公开基准：
    一律以住建部门公开月报 / 权威公开报道的最新数据为准，
    不凭空生成未见于公开来源的数值，没有可溯源公开基准的城市 / 区县
    一律不估价（avg_price 留 NULL）。
    真实房价已改由 price_crawl_service 从公开汇总页合规采集
    （域名白名单 + robots.txt + 限速 + 合理性清洗），逐条留存 price_quotes
    凭证；三层优先级为 user_verified > crawled > estimated，实采价不套用
    本登记的预估口径，也不受「不估价区县」闸门限制。

核查结论（2026-11-09，官方渠道）：
    深圳市住建局 / 深圳政府在线按月发布网签套数、同比环比、国家统计局
    价格指数，以及经官方渠道披露的全市二手住宅成交均价；
    **不发布逐区县 / 逐板块住宅均价区间**。区级与板块级数值只见于
    机构研究院的公开报道（乐有家 / 中指 / 深房协），且不同机构口径
    存在差异。因此本项目的板块级区间只能登记为「公开报道人工整理的
    相对结构 + 最新公开锚点校准」，不得称为住建局月报数据，也不得冒充
    实时行情或 2026 年区级 / 板块级实测值。

2026-11-09 已执行的刷新：
    找到与结构表同口径、同机构的双期全市成交均价点值
    （2024 全年 6.30 万/㎡ → 2026-10 5.64 万/㎡），用比值 ≈ 0.8952
    对整张价格带做整体缩放，把绝对水平对齐到最新公开数据期，
    同时完整保留 2024 人工整理的板块相对结构。结构表原文不改，
    校准过程可复算、可回退，未生成任何区级 / 板块级 2026 实测数字。

月度刷新制度（2026-12-10 补登记，P2）：
    每月 5 日前，用上月公开月报（同机构、同口径的全市二手住宅成交均价）
    刷新最新期锚点并重算校准系数；锚点账龄从所在月月末起算，超过 45 天
    即过期，前端价格来源徽章出警告（见 anchor_staleness / staleness 字段）。
    无可溯源公开点值时不编造数值，宁可过期告警。换数流程见
    ``docs/房价数据口径与来源登记.md`` §五。

完整规则、双期锚点、交叉校核与换数流程见
``docs/房价数据口径与来源登记.md``。
"""
from __future__ import annotations

import calendar
from datetime import date

from app.data.price_calibration import (
    ANCHOR_BASE_PERIOD,
    ANCHOR_BASE_SOURCE,
    ANCHOR_BASE_URL,
    ANCHOR_BASE_VALUE_WAN,
    ANCHOR_LATEST_PERIOD,
    ANCHOR_LATEST_SOURCE,
    ANCHOR_LATEST_URL,
    ANCHOR_LATEST_VALUE_WAN,
    STRUCTURE_AS_OF,
    calibration_detail,
    calibration_factor,
)
from app.data.shenzhen_plates import normalize_district

# ------------------------------------------------------------------
# 当前基准登记（改数值 / 改锚点时必须同步改这里，否则 data_versions 留痕会失真）
# ------------------------------------------------------------------
BASELINE_ID = "shenzhen-plates-2026-10-v2"
BASELINE_CITY = "深圳"
BASELINE_AS_OF = ANCHOR_LATEST_PERIOD          # 最新公开锚点数据期 2026-10
BASELINE_STRUCTURE_AS_OF = STRUCTURE_AS_OF      # 板块相对结构仍为 2024
BASELINE_COMPILED_ON = "2026-11-09"            # 本次来源登记 / 校准日期
BASELINE_GRANULARITY = "10 个区县区间 + 50 个居住板块区间（按双期锚点整体校准）"
BASELINE_PRICE_KIND = (
    "二手住宅常见价格带（非成交均价、非实时挂牌价、非官方发布值）"
)
BASELINE_SOURCE_LAYER = "L2 权威公开报道双期锚点校准 + L3 本项目 2024 相对结构"
BASELINE_REVIEW_STATUS = "refreshed"           # 已按 2026-10 最新公开数据校准

# 来源分层：L1 官方发布 / L2 权威公开报道中的机构统计 / L3 本项目人工整理。
# L3 不得冒充 L1、L2；每条登记都必须能给出可访问的公开链接与「不提供什么」。
SOURCES = [
    {
        "layer": "L1",
        "name": "深圳市住房和建设局 · 楼市运行月度信息",
        "url": "https://zjj.sz.gov.cn/xxgk/gzdt/content/post_12967052.html",
        "provides": "新建 / 二手住宅网签套数、同比环比、国家统计局价格指数",
        "not_provides": "不发布逐区县 / 逐板块住宅均价区间",
    },
    {
        "layer": "L1",
        "name": "深圳政府在线 · 市住建局月度楼市数据（转载）",
        "url": "https://www.sz.gov.cn/cn/xxgk/zfxxgj/zwdt/content/post_13051300.html",
        "provides": "全市二手住宅网签套数、成交结构、公开渠道披露的成交均价",
        "not_provides": "不发布板块级价格区间",
    },
    {
        "layer": "L1",
        "name": "国家统计局 · 70 个大中城市住宅销售价格指数（2026-09）",
        "url": "https://www.stats.gov.cn/sj/zxfb/202610/t20261019_1965609.html",
        "provides": "深圳二手住宅环比 +0.2%、同比 -1.5%、1-9 月累计同比指数 95.0",
        "not_provides": "同质可比价格指数，非绝对价格；口径不同，不用于校准",
    },
    {
        "layer": "L2",
        "name": "乐有家研究中心《2024 深圳楼市年度报告》（羊城晚报刊载）",
        "url": "https://ep.ycwb.com/epaper/ywdf/html/2025-01/17/content_688_687240.htm",
        "provides": "2024 全年深圳二手住宅成交均价 6.30 万元/㎡（基准期锚点）",
        "not_provides": "机构门店签约样本，非住建部门发布值",
    },
    {
        "layer": "L2",
        "name": "乐有家研究中心 · 2026-10 月度楼市数据（2026-11-01 发布）",
        "url": "https://shenzhen.leyoujia.com/zx/detail/100536.html",
        "provides": "2026-10 全市二手住宅成交均价 5.64 万元/㎡，环比 -3.3%（最新期锚点）",
        "not_provides": "均价回落含中低总价房源占比上升的结构因素；不发布板块级区间",
    },
    {
        "layer": "L2",
        "name": "中指研究院 · 2026-10 百城价格指数",
        "url": "https://www.cnsonews.com.cn/h5/index/newDetail?id=262633",
        "provides": "深圳二手住宅样本平均价 62571 元/㎡、中位数 55492 元/㎡，同比 -4.43%",
        "not_provides": "挂牌样本口径，与成交均价不可直接等同，仅作区间合理性交叉校核",
    },
    {
        "layer": "L2",
        "name": "公开报道中的机构研究数据（乐有家 / 贝壳研究院 / 深房协）",
        "url": "https://shenzhen.leyoujia.com/zx/detail/100206.html",
        "provides": "区级二手住宅成交均价、部分片区涨跌（用于人工整理相对结构）",
        "not_provides": "机构样本口径互相存在差异，与官方月报不可直接等同",
    },
    {
        "layer": "L3",
        "name": "本项目板块区间表（人工整理相对结构 + 锚点校准）",
        "url": "backend/app/data/shenzhen_plates.py",
        "provides": "10 区县 + 50 板块的近似价格带，按 2026-10 锚点整体校准后用于可解释预估",
        "not_provides": (
            "非官方发布、非实时行情、非成交均价；相对结构数据期 2024，"
            "校准只调整全市整体水平，不代表各板块 2026 实测涨跌"
        ),
    },
]

# 已用于校准的双期锚点与仅作交叉校核的旁证。
# 完整计算式、口径边界与不参与校准的理由见 price_calibration.py。
LATEST_PUBLIC_ANCHORS = [
    {
        "period": "2024",
        "value": "全年深圳二手住宅成交均价 6.30 万元/㎡（基准期）",
        "source": "乐有家研究中心《2024 深圳楼市年度报告》",
        "url": "https://ep.ycwb.com/epaper/ywdf/html/2025-01/17/content_688_687240.htm",
        "role": "基准期锚点 · 参与校准",
    },
    {
        "period": "2026-10",
        "value": "全市二手住宅成交均价 5.64 万元/㎡，环比 -3.3%",
        "source": "乐有家研究中心 11-01 月报（与深圳政府在线披露值一致）",
        "url": "https://shenzhen.leyoujia.com/zx/detail/100536.html",
        "role": "最新期锚点 · 参与校准",
    },
    {
        "period": "2026-05",
        "value": "全市二手房成交均价 6.08 万元/㎡，环比 +5%",
        "source": "深圳政府在线（深圳市房地产中介协会统计）",
        "url": "https://www.sz.gov.cn/cn/xxgk/zfxxgj/zwdt/content/post_12817726.html",
        "role": "历史旁证 · 不参与校准（同为 2026 年，非基准期）",
    },
]

# 已登记公开基准的区县（与 estate_service.DISTRICT_RANGES_2024 一致）。
# 只有这些区县允许估价；未登记区县或未登记城市一律跳过，绝不套用深圳价。
SUPPORTED_DISTRICTS = frozenset({
    "南山区", "福田区", "罗湖区", "宝安区", "龙岗区",
    "龙华区", "盐田区", "坪山区", "光明区", "大鹏新区",
})

# 城市名兼容写法
_CITY_ALIASES = frozenset({BASELINE_CITY, "深圳市"})

# 面向 UI 的短来源署名：只写「双期锚点的公开出处」，不冒称板块级数据由该机构发布。
# 换锚点机构时必须同步改这里与 SOURCES / price_calibration.py，保证徽章与登记一致。
PUBLIC_SOURCE_ORG = "乐有家月报"


def has_price_baseline(city: str | None, district: str | None) -> bool:
    """该城市 / 区县是否存在可溯源的公开价格基准。

    纯函数，便于单测与回归。返回 False 时 ``run_estimation`` 必须跳过该行，
    让 ``avg_price`` 保持 NULL —— 宁可显示「暂无基准」，也不套用深圳价。
    """
    c = (city or "").strip()
    if c and c not in _CITY_ALIASES:
        return False
    d = (district or "").strip()
    if not d:
        # 区县缺失时走「深圳全市默认区间」，该默认区间同样已登记来源并校准
        return True
    return normalize_district(d) in SUPPORTED_DISTRICTS


# ------------------------------------------------------------------
# 锚点月度刷新制度（P2）：此前锚点只在 2026-11-09 人工刷新过一次，之后
# 没有任何「什么时候该换数」的约定，全市均价又是一个月一变的量，旧锚点
# 会悄悄过期。制度：每月 5 日前，用上月公开月报（同机构、同口径的全市
# 二手住宅成交均价）刷新最新期锚点并重算校准系数，同步更新 BASELINE_ID /
# BASELINE_AS_OF / BASELINE_COMPILED_ON，换数流程走
# docs/房价数据口径与来源登记.md §五（登记 → 校准 → 回归 → 留痕）。
# 新数值绝不凭空编造：没有可溯源的公开月报点值时宁可让锚点过期告警，
# 也不写一个没来源的数字。
# ------------------------------------------------------------------
# 锚点过期阈值（天）：从锚点所在月月末起算。月报一般次月 1 日发布，
# 5 日内应完成刷新；45 天≈「上上个月的数据还在用」，必须告警。
ANCHOR_STALE_AFTER_DAYS = 45
REFRESH_SCHEDULE = (
    "每月 5 日前刷新：以上月公开月报（同机构、同口径全市二手住宅成交均价）"
    "更新最新期锚点并重算校准系数；无可溯源公开点值时不编造数值，改为过期告警。"
)


def anchor_staleness(today: date | None = None) -> dict:
    """最新公开锚点的新鲜度（纯函数，便于单测）。

    以锚点所在月月末起算账龄：``2026-10`` 锚点到 2026-12-10 为 40 天，
    未过期（45 天阈值，到期日 2026-12-15）；超过 45 天即 ``stale=True``，
    前端价格来源徽章据此出警告。``today`` 可注入，便于测试过期分支。
    """
    today = today or date.today()
    try:
        year, month = (int(p) for p in str(ANCHOR_LATEST_PERIOD).split("-")[:2])
        month_end = date(year, month, calendar.monthrange(year, month)[1])
    except (ValueError, TypeError):
        return {
            "as_of": ANCHOR_LATEST_PERIOD, "age_days": None, "stale": True,
            "stale_after_days": ANCHOR_STALE_AFTER_DAYS,
            "next_refresh_due": None,
            "refresh_schedule": REFRESH_SCHEDULE,
            "warning": "锚点数据期无法解析，请检查 ANCHOR_LATEST_PERIOD 登记。",
        }
    age_days = (today - month_end).days
    stale = age_days > ANCHOR_STALE_AFTER_DAYS
    due = month_end.fromordinal(month_end.toordinal() + ANCHOR_STALE_AFTER_DAYS)
    return {
        "as_of": ANCHOR_LATEST_PERIOD,
        "age_days": age_days,
        "stale": stale,
        "stale_after_days": ANCHOR_STALE_AFTER_DAYS,
        "next_refresh_due": due.isoformat(),
        "refresh_schedule": REFRESH_SCHEDULE,
        "warning": (
            f"最新公开锚点为 {ANCHOR_LATEST_PERIOD}，已过期 {age_days} 天"
            f"（超过 {ANCHOR_STALE_AFTER_DAYS} 天阈值），估算仍用旧锚点校准，"
            "请按月度刷新制度换数。"
            if stale else ""
        ),
    }


def baseline_label() -> str:
    """写进每条估算值 ``source`` 的短标签，保证前端也能追溯到数据期。"""
    return (f"基准来源: {BASELINE_ID}(锚点 {BASELINE_AS_OF} 校准, "
            f"结构 {BASELINE_STRUCTURE_AS_OF}, 系数 {calibration_factor()})")


def baseline_detail() -> dict:
    """写进 ``data_versions.detail`` 的溯源块（必须可 JSON 序列化）。"""
    return {
        "baseline_id": BASELINE_ID,
        "city": BASELINE_CITY,
        "as_of": BASELINE_AS_OF,
        "structure_as_of": BASELINE_STRUCTURE_AS_OF,
        "compiled_on": BASELINE_COMPILED_ON,
        "granularity": BASELINE_GRANULARITY,
        "price_kind": BASELINE_PRICE_KIND,
        "source_layer": BASELINE_SOURCE_LAYER,
        "review_status": BASELINE_REVIEW_STATUS,
        "rule": "兜底预估仅采用住建部门公开月报 / 权威公开报道，不编造数值；真实房价由合规网页采集（见 /prices/sources）",
        "official_limitation": "住建部门月报不发布逐板块均价区间，板块级为公开报道人工整理相对结构",
        "source_count": len(SOURCES),
        "latest_public_anchors": LATEST_PUBLIC_ANCHORS,
        "calibration": calibration_detail(),
    }


def price_source_view() -> dict:
    """面向前端「价格来源」标签的只读溯源视图（必须可 JSON 序列化）。

    与 ``baseline_detail()`` 的区别：后者写给 ``data_versions.detail`` 供审计，
    本视图供 UI 直接展示，字段更扁平、带可点击的公开链接与明确的口径边界。
    **所有字段都从本模块的登记常量派生**，换锚点 / 换来源只改这里一处，
    前端不需要硬编码任何机构名或数值。

    合规红线：徽章只署名「双期锚点的公开出处」；住建部门月报不发布板块级
    均价，视图里必须显式写出这条限制，不得让 UI 看起来像是官方逐板块数据。
    """
    factor = calibration_factor()
    anchors = [
        {
            "period": ANCHOR_BASE_PERIOD,
            "value": f"{ANCHOR_BASE_VALUE_WAN:.2f} 万元/㎡（全市二手住宅成交均价）",
            "source": ANCHOR_BASE_SOURCE,
            "url": ANCHOR_BASE_URL,
            "external": ANCHOR_BASE_URL.startswith("https://"),
            "role": "基准期锚点 · 参与校准",
        },
        {
            "period": ANCHOR_LATEST_PERIOD,
            "value": f"{ANCHOR_LATEST_VALUE_WAN:.2f} 万元/㎡（全市二手住宅成交均价）",
            "source": ANCHOR_LATEST_SOURCE,
            "url": ANCHOR_LATEST_URL,
            "external": ANCHOR_LATEST_URL.startswith("https://"),
            "role": "最新期锚点 · 参与校准",
        },
    ]
    sources = [
        {
            "layer": s["layer"],
            "name": s["name"],
            "url": s["url"],
            "external": str(s["url"]).startswith("https://"),
            "provides": s["provides"],
            "not_provides": s["not_provides"],
        }
        for s in SOURCES
    ]
    return {
        "baseline_id": BASELINE_ID,
        "city": BASELINE_CITY,
        "as_of": BASELINE_AS_OF,
        "structure_as_of": BASELINE_STRUCTURE_AS_OF,
        "compiled_on": BASELINE_COMPILED_ON,
        "review_status": BASELINE_REVIEW_STATUS,
        "source_layer": BASELINE_SOURCE_LAYER,
        "price_kind": BASELINE_PRICE_KIND,
        "granularity": BASELINE_GRANULARITY,
        "calibration_factor": factor,
        # 徽章短文案：一眼能看到「数据来自哪里」，同时保留「校准」二字避免误读为直接抄录
        "badge": f"来源 · {PUBLIC_SOURCE_ORG}校准",
        "period_label": BASELINE_AS_OF,
        "headline": (
            f"以 {ANCHOR_BASE_PERIOD} 年全市成交均价 {ANCHOR_BASE_VALUE_WAN:.2f} 万/㎡ 与 "
            f"{ANCHOR_LATEST_PERIOD} 全市成交均价 {ANCHOR_LATEST_VALUE_WAN:.2f} 万/㎡ "
            f"两个公开锚点（比值 {factor}）整体校准 2024 年公开报道人工整理的板块相对结构；"
            f"结果为 {BASELINE_PRICE_KIND}。"
        ),
        "anchors": anchors,
        "sources": sources,
        "caveats": [
            "住建部门公开月报只发布网签量、价格指数与全市成交均价，不发布逐区县 / 逐板块均价区间；"
            "板块级为公开报道人工整理的相对结构（L3），不是官方发布值。",
            f"校准只调整全市整体价格水平（系数 {factor}），不生成任何区级 / 板块级 "
            f"{BASELINE_AS_OF} 实测数字，也不代表各板块真实涨跌。",
            "价格为「公开价格带 + 小区特征加权」的可解释参考值，非成交均价、非实时挂牌价；"
            "可通过「纠错 / 补充」提交真实成交价，审核通过后替换。",
        ],
        "official_limitation": (
            "住建部门月报不发布逐板块均价区间；板块级为公开报道人工整理相对结构，"
            "经最新公开锚点整体校准"
        ),
        # P2：锚点新鲜度（月度刷新制度见本模块顶部）：stale 时前端价格来源
        # 徽章出过期警告；age_days 由锚点所在月月末起算，阈值 45 天。
        "staleness": anchor_staleness(),
        "doc_path": "docs/房价数据口径与来源登记.md",
    }
