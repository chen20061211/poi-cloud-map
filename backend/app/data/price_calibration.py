"""把 2024 结构基准校准到「最新公开数据」（2026-10）。

原理（可复算、不编造数值）
--------------------------
结构表 ``shenzhen_plates.PLATES``（50 个居住板块）与
``estate_service.DISTRICT_RANGES_2024``（10 个区县）是 **2024 年**公开报道
人工整理的「二手住宅常见价格带」，记录的是**板块之间的相对结构**。

公开渠道能查到与结构表同口径、同机构、且同时覆盖基准期与最新期的
「全市二手住宅成交均价」点值：

==================  ==================  ==========================================
期号                点值（万元/㎡）      来源
==================  ==================  ==========================================
2024 全年            6.30                乐有家研究中心《2024 深圳楼市年度报告》
2026-10              5.64                乐有家研究中心 2026-11-01 发布的 10 月月报
==================  ==================  ==========================================

两者相除得到**时间校准系数** 5.64 / 6.30 ≈ 0.8952，对每条价格带的上下界
做整体缩放，即把整张表的绝对水平对齐到最新公开期号，同时**完整保留**
2024 人工整理的板块相对结构。

这个做法的边界必须说清楚：
- 只刷新「全市整体价格水平」这一个维度，**不生成**任何 2026 年的
  区级 / 板块级实测数值；公开渠道本来就没有 50 个板块的细分值。
- 缩放后的区间是「按最新公开锚点校准的近似价格带」，不是官方发布值、
  不是成交均价、不是实时挂牌价，也不代表每个板块各自真实的涨跌幅度。
- 校准系数来自**成交均价点值**，含成交结构变化；国家统计局 70 城
  价格指数是同质可比价格指数，口径不同，仅作趋势交叉校核，**不参与**校准。
- 结构表数值一字不改地保留在源码里，随时可复算、可回退，改锚点只需改
  本模块两个常量并同步 ``price_baseline.py`` 登记。

换数流程与来源清单见 ``docs/房价数据口径与来源登记.md``。
"""

from __future__ import annotations

# ------------------------------------------------------------------
# 双期锚点（同一机构、同一口径：深圳二手住宅成交均价，单位万元/㎡）
# ------------------------------------------------------------------
ANCHOR_BASE_PERIOD = "2024"
ANCHOR_BASE_VALUE_WAN = 6.30
ANCHOR_BASE_SOURCE = "乐有家研究中心《2024 深圳楼市年度报告》（羊城晚报刊载）"
ANCHOR_BASE_URL = "https://ep.ycwb.com/epaper/ywdf/html/2025-01/17/content_688_687240.htm"
ANCHOR_BASE_CROSSCHECK_URL = "https://www.cnstock.com/commonDetail/339274"

ANCHOR_LATEST_PERIOD = "2026-10"
ANCHOR_LATEST_VALUE_WAN = 5.64
ANCHOR_LATEST_SOURCE = "乐有家研究中心 2026-11-01 月报（10 月数据，环比 -3.3%）"
ANCHOR_LATEST_URL = "https://shenzhen.leyoujia.com/zx/detail/100536.html"
ANCHOR_LATEST_CROSSCHECK_URL = (
    "https://www.sz.gov.cn/cn/xxgk/zfxxgj/zwdt/content/post_13051300.html"
)

# 结构表的数据期：相对结构仍来自 2024 年人工整理，不冒充最新实测
STRUCTURE_AS_OF = "2024"
STRUCTURE_SOURCE = "backend/app/data/shenzhen_plates.py + estate_service.DISTRICT_RANGES_2024"
STRUCTURE_NOTE = (
    "50 板块 + 10 区间的相对结构来自 2024 年公开报道人工整理；"
    "校准只调整全市整体价格水平，不生成任何区级/板块级 2026 实测值"
)

# 校准系数：保留 4 位小数，便于人工复核与单测断言
CALIBRATION_FACTOR = round(ANCHOR_LATEST_VALUE_WAN / ANCHOR_BASE_VALUE_WAN, 4)

# 交叉校核（只用于说明趋势与口径差异，不参与系数计算）
CROSS_CHECKS = [
    {
        "period": "2026-10",
        "name": "中指研究院百城价格指数 · 深圳二手住宅",
        "value": "样本平均价 62571 元/㎡、中位数 55492 元/㎡，环比 -0.50%、同比 -4.43%",
        "url": "https://www.cnsonews.com.cn/h5/index/newDetail?id=262633",
        "note": "样本挂牌口径，与成交均价不可直接等同，仅作区间合理性校核",
    },
    {
        "period": "2026-09",
        "name": "国家统计局 70 个大中城市 · 深圳二手住宅价格指数",
        "value": "环比 +0.2%、同比 -1.5%，1-9 月累计同比指数 95.0",
        "url": "https://www.stats.gov.cn/sj/zxfb/202610/t20261019_1965609.html",
        "note": "同质可比价格指数，剔除成交结构变化；口径不同，不用于校准",
    },
    {
        "period": "2026-10",
        "name": "乐有家 · 深圳二手住宅挂牌均价",
        "value": "5.77 万元/㎡，环比 -0.3%、同比 -7%",
        "url": "https://shenzhen.leyoujia.com/zx/detail/100536.html",
        "note": "挂牌价非成交价，用于说明成交均价回落含结构性因素",
    },
]


def calibration_factor() -> float:
    """返回当前时间校准系数（约 0.8952）。"""
    return CALIBRATION_FACTOR


def calibrate(lo_wan: float, hi_wan: float) -> tuple[float, float]:
    """按最新公开锚点校准一条价格带（输入/输出均为万元/㎡）。

    纯函数：缩放 → 保留 1 位小数 → 保证 lo < hi（极窄区间不退化）。
    ``None`` 或非数值由调用方保证不传入。
    """
    lo = round(lo_wan * CALIBRATION_FACTOR, 1)
    hi = round(hi_wan * CALIBRATION_FACTOR, 1)
    if hi <= lo:
        hi = round(lo + 0.5, 1)
    return lo, hi


def calibration_detail() -> dict:
    """写进 ``data_versions.detail`` 的校准溯源块（必须可 JSON 序列化）。"""
    return {
        "method": "同口径双期锚点比值 × 2024 相对结构（整体缩放，不生成板块实测值）",
        "formula": "calibrated = structure_2024 * (latest_anchor / base_anchor)",
        "calibration_factor": CALIBRATION_FACTOR,
        "base_anchor": {
            "period": ANCHOR_BASE_PERIOD,
            "value_wan_per_sqm": ANCHOR_BASE_VALUE_WAN,
            "source": ANCHOR_BASE_SOURCE,
            "url": ANCHOR_BASE_URL,
        },
        "latest_anchor": {
            "period": ANCHOR_LATEST_PERIOD,
            "value_wan_per_sqm": ANCHOR_LATEST_VALUE_WAN,
            "source": ANCHOR_LATEST_SOURCE,
            "url": ANCHOR_LATEST_URL,
        },
        "structure_as_of": STRUCTURE_AS_OF,
        "structure_source": STRUCTURE_SOURCE,
        "structure_note": STRUCTURE_NOTE,
        "official_limitation": (
            "住建部门月报不发布区级/板块级均价区间；校准结果仍为"
            "「按最新公开锚点校准的近似价格带」，非官方发布值、非成交均价"
        ),
        "cross_checks": CROSS_CHECKS,
    }
