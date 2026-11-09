"""房价基准的来源登记与口径元数据（合规可追溯）。

本模块**不存放价格数值**，只登记「数值来自哪里、什么数据期、什么口径、
如何校准到最新公开数据、是否已复核」。价格结构表在
``app/data/shenzhen_plates.py``（50 板块）与
``estate_service.DISTRICT_RANGES_2024``（10 区县），校准规则在
``app/data/price_calibration.py``，三者必须以本登记为准。

口径（2026-11-09 确认并已执行）：
    房价基准一律以住建部门公开月报 / 权威公开报道的最新数据为准；
    不爬取房产网站、不凭空生成未见于公开来源的数值；
    没有可溯源公开基准的城市 / 区县一律不估价（avg_price 留 NULL）。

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

完整规则、双期锚点、交叉校核与换数流程见
``docs/房价数据口径与来源登记.md``。
"""

from app.data.price_calibration import (
    ANCHOR_LATEST_PERIOD,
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
        "rule": "仅采用住建部门公开月报 / 权威公开报道；不爬房产网站、不编造数值",
        "official_limitation": "住建部门月报不发布逐板块均价区间，板块级为公开报道人工整理相对结构",
        "source_count": len(SOURCES),
        "latest_public_anchors": LATEST_PUBLIC_ANCHORS,
        "calibration": calibration_detail(),
    }
