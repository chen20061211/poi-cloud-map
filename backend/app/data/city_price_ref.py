"""城市级参考均价登记（非深圳城市的「城市口径」展示，不参与小区级估价）。

为什么只做到城市级
------------------
小区级真实挂牌价必须来自房产信息站，而主流站点 robots.txt 对通用爬虫是
明确禁止的（实测：``sz.lianjia.com`` 的 ``User-agent: *`` 段为
``Disallow: /``），部分站点虽对 ``*`` 放开，却在 robots 里点名封禁
``GPTBot`` / ``ClaudeBot`` / ``Go-http-client`` 等自动化 UA。赛题 D 的
硬性红线是「数据抓取不能违法、遵守 robots 协议」，因此本项目**不采集
小区级房产站价格**，也不认为「标注了来源」就能绕过 robots。

城市级数据不同：中指研究院按月公开发布《百城价格指数》，其中二手住宅
「样本平均价格」是行业与媒体广泛引用的机构统计口径，可正常引用并逐条
给出出处处，属本项目来源分层里的 L2（权威公开机构统计）。

口径边界（答辩必须如实说明，不可与深圳数值横向比较）
--------------------------------------------------
- 深圳：乐有家二手住宅**成交**均价双期锚点（2026-10 校准为 5.64 万/㎡），
  再叠加 50 板块相对结构做小区级估算，见 ``price_baseline.py``。
- 其他 9 城：中指院百城二手住宅**样本**平均价格（2026-10）。
- 两者抽样框与统计口径不同（样本挂牌 vs 门店成交），同一城市数值差异约
  10%，**不可混用、不可直接比较**，更不可拿城市均价给单个小区标价。
- 因此本模块**只供「城市参考均价」展示**，不写入任何小区的 ``avg_price``；
  9 城 OSM 小区保持 ``avg_price=NULL``，前端显示「暂无小区级基准」。

数据期与复核
------------
数据期 2026-10，登记日 2026-11-28。更新流程：拿最新一期百城指数 → 只改
``CITY_PRICE_REFS`` 数值与 ``PRICE_REF_AS_OF`` → 跑
``tests/test_city_price_ref.py``（会校验数值区间与登记完整性）。
"""
from __future__ import annotations

# ------------------------------------------------------------------
# 来源登记（改数值必须同步改这里，否则前端署名与实际出处不一致）
# ------------------------------------------------------------------
PRICE_REF_AS_OF = "2026-10"
PRICE_REF_SOURCE_NAME = "中指研究院 · 2026 年 10 月百城二手住宅价格指数"
PRICE_REF_SOURCE_SHORT = "中指院百城指数"
PRICE_REF_SOURCE_URL = "https://m.cih-index.com/research/indexresearch/"
PRICE_REF_SOURCE_LAYER = "L2"
PRICE_REF_PRICE_KIND = "二手住宅样本平均价格（非成交均价、非实时挂牌价）"
PRICE_REF_GRANULARITY = "城市级（主城区口径），不细分到区县 / 小区"

# 2026-10 百城二手住宅样本平均价格（元/㎡），按城市名索引。
# 只登记非深圳城市：深圳走小区级板块基准，不需要也不应套用城市级数值。
CITY_PRICE_REFS: dict[str, dict] = {
    "北京": {"avg_price": 60145, "median_price": 54041, "mom_pct": -0.69},
    "上海": {"avg_price": 55188, "median_price": 50472, "mom_pct": -0.24},
    "广州": {"avg_price": 32059, "median_price": 28571, "mom_pct": -0.79},
    "杭州": {"avg_price": 31071, "median_price": 27807, "mom_pct": -0.99},
    "南京": {"avg_price": 24363, "median_price": 22516, "mom_pct": -1.02},
    "苏州": {"avg_price": 20284, "median_price": 17577, "mom_pct": -0.18},
    "成都": {"avg_price": 15965, "median_price": 14622, "mom_pct": -0.80},
    "武汉": {"avg_price": 12630, "median_price": 11290, "mom_pct": -0.66},
    "重庆": {"avg_price": 10364, "median_price": 9707, "mom_pct": -0.67},
}

# 被采集口径覆盖的城市（主城区），标注在展示文案里，避免全国口径误读。
_SCOPE_NOTE = {"重庆": "主城区"}


def get_city_price_ref(city: str | None) -> dict | None:
    """取某城市的参考均价登记；未登记（含深圳）返回 None。

    纯函数，无数据库依赖，便于单测与前端接口直接透出。
    """
    name = (city or "").strip()
    if name.endswith("市"):
        name = name[:-1]
    item = CITY_PRICE_REFS.get(name)
    if not item:
        return None
    return {
        "avg_price": item["avg_price"],
        "median_price": item["median_price"],
        "mom_pct": item["mom_pct"],
        "as_of": PRICE_REF_AS_OF,
        "source": PRICE_REF_SOURCE_NAME,
        "source_short": PRICE_REF_SOURCE_SHORT,
        "source_url": PRICE_REF_SOURCE_URL,
        "layer": PRICE_REF_SOURCE_LAYER,
        "price_kind": PRICE_REF_PRICE_KIND,
        "granularity": PRICE_REF_GRANULARITY,
        "scope_note": _SCOPE_NOTE.get(name) or "",
    }


def list_covered_cities() -> list[str]:
    """已登记城市级参考均价的城市名列表（用于文档核对与回归断言）。"""
    return list(CITY_PRICE_REFS)


def price_ref_meta() -> dict:
    """来源口径元数据，供文档 / 答辩 / 接口说明复用。"""
    return {
        "as_of": PRICE_REF_AS_OF,
        "source": PRICE_REF_SOURCE_NAME,
        "source_url": PRICE_REF_SOURCE_URL,
        "layer": PRICE_REF_SOURCE_LAYER,
        "price_kind": PRICE_REF_PRICE_KIND,
        "granularity": PRICE_REF_GRANULARITY,
        "cities": list_covered_cities(),
        "excludes": "深圳（走小区级板块基准，不用城市级替代）",
    }
