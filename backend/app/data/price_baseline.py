"""房价基准的来源登记与口径元数据（合规可追溯）。

本模块**不存放价格数值**，只登记「数值来自哪里、什么数据期、什么口径、
是否已按最新公开数据复核」。价格表在 ``app/data/shenzhen_plates.py``
与 ``estate_service.DISTRICT_PRICE_RANGES``，二者必须以本登记为准。

口径（2026-11-09 确认）：
    房价基准一律以住建部门公开月报 / 权威公开报道的最新数据为准；
    不爬取房产网站、不凭空生成未见于公开来源的数值；
    没有可溯源公开基准的城市 / 区县一律不估价（avg_price 留 NULL）。

核查结论（2026-11-09，官方渠道）：
    深圳市住建局 / 深圳政府在线按月发布网签套数、同比环比、国家统计局
    价格指数，以及经官方渠道披露的全市二手住宅成交均价；
    **不发布逐区县 / 逐板块住宅均价区间**。区级与板块级数值只见于
    机构研究院的公开报道（乐有家 / 贝壳 / 深房协），且不同机构口径
    存在差异。因此本项目的板块级区间必须登记为「公开报道人工整理的
    近似价格带」，不得称为住建局月报数据，也不得冒充实时行情。

完整规则、来源清单与更新流程见 ``docs/房价数据口径与来源登记.md``。
"""

from app.data.shenzhen_plates import normalize_district

# ------------------------------------------------------------------
# 当前基准登记（改数值时必须同步改这里，否则 data_versions 留痕会失真）
# ------------------------------------------------------------------
BASELINE_ID = "shenzhen-plates-2024-v1"
BASELINE_CITY = "深圳"
BASELINE_AS_OF = "2024"                 # 数据期，不是编译日期
BASELINE_COMPILED_ON = "2026-11-09"     # 本次来源登记日期
BASELINE_GRANULARITY = "10 个区县区间 + 50 个居住板块区间"
BASELINE_PRICE_KIND = "二手住宅常见价格带（非成交均价、非实时挂牌价）"
BASELINE_SOURCE_LAYER = "L3 公开报道人工整理（以 L1 官方月报口径为锚）"
BASELINE_REVIEW_STATUS = "pending_refresh"  # 待按最新公开数据复核

# 来源分层：L1 官方发布 / L2 权威公开报道中的机构统计 / L3 本项目人工整理。
# L3 不得冒充 L1、L2；每条登记都必须能给出可访问的公开链接。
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
        "layer": "L2",
        "name": "公开报道中的机构研究数据（乐有家 / 贝壳研究院 / 深房协）",
        "url": "https://shenzhen.leyoujia.com/zx/detail/100206.html",
        "provides": "区级二手住宅成交均价、部分片区涨跌",
        "not_provides": "口径为机构样本，与官方月报不可直接等同，不同机构数值有差异",
    },
    {
        "layer": "L3",
        "name": "本项目板块区间表（人工整理近似值）",
        "url": "backend/app/data/shenzhen_plates.py",
        "provides": "10 区县 + 50 板块的二手住宅常见价格带，用于可解释预估",
        "not_provides": "非官方发布、非实时行情、非成交均价；数据期 2024",
    },
]

# 2026-11-09 核到的最新公开锚点：仅作校核参照，不直接覆盖区间表。
# 二者都是「全市成交均价点值」，与区间表的「常见价格带」口径不同，
# 混用会造成口径错位，故只登记、不替换。
LATEST_PUBLIC_ANCHORS = [
    {
        "period": "2026-10",
        "value": "全市二手住宅成交均价 5.64 万元/㎡，环比 -3.3%",
        "source": "深圳政府在线（贝壳研究院数据）",
        "url": "https://www.sz.gov.cn/cn/xxgk/zfxxgj/zwdt/content/post_13051300.html",
    },
    {
        "period": "2026-05",
        "value": "全市二手房成交均价 6.08 万元/㎡，环比 +5%",
        "source": "深圳政府在线（深圳市房地产中介协会统计）",
        "url": "https://www.sz.gov.cn/cn/xxgk/zfxxgj/zwdt/content/post_12817726.html",
    },
]

# 已登记公开基准的区县（与 estate_service.DISTRICT_PRICE_RANGES 一致）。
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
        # 区县缺失时走「深圳全市默认区间」，该默认区间同样已登记来源
        return True
    return normalize_district(d) in SUPPORTED_DISTRICTS


def baseline_label() -> str:
    """写进每条估算值 ``source`` 的短标签，保证前端也能追溯到数据期。"""
    return f"基准来源: {BASELINE_ID}({BASELINE_AS_OF}公开区间,待最新校核)"


def baseline_detail() -> dict:
    """写进 ``data_versions.detail`` 的溯源块（必须可 JSON 序列化）。"""
    return {
        "baseline_id": BASELINE_ID,
        "city": BASELINE_CITY,
        "as_of": BASELINE_AS_OF,
        "compiled_on": BASELINE_COMPILED_ON,
        "granularity": BASELINE_GRANULARITY,
        "price_kind": BASELINE_PRICE_KIND,
        "source_layer": BASELINE_SOURCE_LAYER,
        "review_status": BASELINE_REVIEW_STATUS,
        "rule": "仅采用住建部门公开月报 / 权威公开报道；不爬房产网站、不编造数值",
        "official_limitation": "住建部门月报不发布逐板块均价区间，板块级为公开报道人工整理近似值",
        "source_count": len(SOURCES),
        "latest_public_anchors": LATEST_PUBLIC_ANCHORS,
    }
