"""REST 接口的响应模型（Pydantic v2）。

为什么单独放一个模块：初赛接口一律直接返回 service 层的 dict，Swagger 里的
「响应示例」只能靠 docstring 手写，前端改字段时也没有任何契约保护。决赛给六个
高频只读接口补上 ``response_model``，收益有三个：

1. ``/api/docs`` 里每个字段都有类型、含义与必填/可空，评委不必翻源码；
2. 序列化前强制过一次校验，字段改名、类型漂移会在测试阶段炸出来，而不是让
   前端拿着 ``undefined`` 去算价格；
3. ``$ref`` 复用同一份模型，接口文档与代码不会各说各话。

两个刻意的取舍：

- **字段全部可空**。库里的真实数据本来就有大量 NULL（高德不返回物业费、
  建成年代、营业时间），把模型写成必填会让一条脏数据把整个接口打成 500。
- **``extra="allow"``**。service 层新加字段时，宁可让它透传出去，也不要在
  ``response_model`` 这一层被静默裁掉——「字段莫名消失」这种事故比「文档里少
  写一行」难查得多。
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Row(BaseModel):
    """所有行模型的共同配置：允许透传未声明字段（见模块 docstring）。"""

    model_config = ConfigDict(extra="allow")


class BankRow(_Row):
    """银行网点（列表查询 ``/poi/banks`` 的 items）。

    字段与 ``poi_service._bank_to_dict`` 一一对应；``tags`` 是高德 POI 的分类
    标签，``source`` 区分 amap（真实抓取）/ seed（离线种子）/ user_verified
    （用户纠错审核通过后的真值）。
    """

    id: int = Field(..., description="主键")
    poi_id: str | None = Field(None, description="来源侧 POI 唯一号（高德 B0…）")
    name: str | None = Field(None, description="网点名称")
    address: str | None = Field(None, description="地址")
    province: str | None = Field(None)
    city: str | None = Field(None)
    district: str | None = Field(None, description="区县，如「南山区」")
    lng: float | None = Field(None, description="经度（GCJ-02）")
    lat: float | None = Field(None, description="纬度（GCJ-02）")
    bank_type: str | None = Field(None, description="银行机构，如「招商银行」")
    service_type: str | None = Field(None, description="网点类型：营业厅 / 支行 / ATM…")
    business_hours: str | None = Field(None, description="营业时间（多为 NULL）")
    phone: str | None = Field(None, description="电话（多为 NULL）")
    tags: list[str] = Field(default_factory=list, description="分类标签")
    source: str | None = Field(None, description="数据来源")
    version_id: int | None = Field(None, description="写入时的 data_versions 版本号")
    revision: int | None = Field(None, description="乐观锁版本号，直接编辑时作为 expected_revision 回传")
    is_active: bool | None = Field(None, description="是否有效（无效行不参与查询）")
    created_at: str | None = Field(None, description="写入时间（UTC，带 Z）")
    updated_at: str | None = Field(None, description="最后更新时间（UTC，带 Z）")


class CommunityRow(_Row):
    """住宅小区（列表查询 ``/poi/communities`` 的 items）。

    均价有三层来源，优先级 ``user_verified > crawled > estimated``：
    ``crawled`` 为公开汇总页合规采集的真实参考均价（有 price_quotes 原始凭证），
    ``estimated`` 为 ``estate_service`` 按公开板块基准的合规预估（兜底），
    ``user_verified`` 为用户纠错并审核通过的真实价（最高优先）。
    实采 / 核实行的 ``price_low``/``price_high`` 是页面给出的价格区间而非经验
    波动带，``confidence`` 为 1.0；估算行两者才是经验带与启发式评分，
    均不等同于统计意义上的置信区间 / 置信度。
    """

    id: int = Field(..., description="主键")
    poi_id: str | None = Field(None, description="来源侧 POI 唯一号")
    name: str | None = Field(None, description="小区名称")
    address: str | None = Field(None)
    province: str | None = Field(None)
    city: str | None = Field(None)
    district: str | None = Field(None)
    lng: float | None = Field(None, description="经度（GCJ-02）")
    lat: float | None = Field(None, description="纬度（GCJ-02）")
    built_year: int | None = Field(None, description="建成年代（预估或用户核实）")
    avg_price: float | None = Field(None, description="均价，单位元/㎡")
    price_low: float | None = Field(None, description="经验波动带下沿（元/㎡），非统计区间")
    price_high: float | None = Field(None, description="经验波动带上沿（元/㎡）")
    confidence: float | None = Field(None, description="启发式可信度 0~1，非统计置信度")
    property_fee: float | None = Field(None, description="物业费，元/㎡·月")
    facilities: list[dict] = Field(default_factory=list, description="周边配套（完整列表）")
    source: str | None = Field(None, description="crawled / estimated / user_verified / amap / web / seed / manual（人工录入）")
    price_origin: str | None = Field(None, description="均价来源：crawled / estimated / user_verified / 空")
    price_as_of: str | None = Field(None, description="实采数据期，如 2026-10")
    price_ref_url: str | None = Field(None, description="脱敏后的公开来源页")
    price_sample_count: int | None = Field(None, description="挂牌 / 样本套数")
    version_id: int | None = Field(None)
    revision: int | None = Field(None, description="乐观锁版本号，直接编辑时作为 expected_revision 回传")
    is_active: bool | None = Field(None)
    created_at: str | None = Field(None)
    updated_at: str | None = Field(None)


class MapBankRow(_Row):
    """地图 / 框选用的轻量银行结构（只有弹窗要显示的字段）。"""

    id: int
    name: str | None = Field(None)
    lng: float | None = Field(None, description="经度（GCJ-02）")
    lat: float | None = Field(None, description="纬度（GCJ-02）")
    bank_type: str | None = Field(None)
    address: str | None = Field(None)
    district: str | None = Field(None)
    phone: str | None = Field(None)
    service_type: str | None = Field(None)
    business_hours: str | None = Field(None)


class MapCommunityRow(_Row):
    """地图 / 框选用的小区结构（含价格区间与配套类别）。"""

    id: int
    name: str | None = Field(None)
    lng: float | None = Field(None, description="经度（GCJ-02）")
    lat: float | None = Field(None, description="纬度（GCJ-02）")
    avg_price: float | None = Field(None, description="均价，元/㎡")
    built_year: int | None = Field(None)
    price_low: float | None = Field(None)
    price_high: float | None = Field(None)
    confidence: float | None = Field(None)
    property_fee: float | None = Field(None)
    facility_types: list[str] = Field(default_factory=list, description="配套类别去重列表")
    district: str | None = Field(None)
    address: str | None = Field(None)
    source: str | None = Field(None, description="数据行来源：amap / osm / web / seed / manual")
    # 弹窗要按「均价从哪来」显示徽章，必须与 source（数据行血缘）分开下发，
    # 否则前端只能拿 source 猜，估价行一旦不再改写 source 就全成空白。
    price_origin: str | None = Field(None, description="均价来源：crawled / estimated / user_verified / 空")
    price_as_of: str | None = Field(None, description="实采数据期，如 2026-10")
    price_ref_url: str | None = Field(None, description="脱敏后的公开来源页")
    price_sample_count: int | None = Field(None, description="挂牌 / 样本套数")


class BankPageOut(BaseModel):
    """``/poi/banks`` 的分页响应。"""

    total: int = Field(..., description="满足条件的总条数；with_total=false 时为 -1（沿用调用方同筛选上次的总数）")
    page: int = Field(..., description="当前页，从 1 开始")
    page_size: int = Field(..., description="每页条数")
    items: list[BankRow] = Field(default_factory=list)


class CommunityPageOut(BaseModel):
    """``/poi/communities`` 的分页响应。"""

    total: int = Field(..., description="满足条件的总条数；with_total=false 时为 -1（沿用调用方同筛选上次的总数）")
    page: int = Field(..., description="当前页，从 1 开始")
    page_size: int = Field(..., description="每页条数")
    items: list[CommunityRow] = Field(default_factory=list)


class SearchItem(_Row):
    """搜索结果的一条：银行或小区，附带相关度与可选距离。

    两个表的字段在这里合并成一个模型（``type`` 区分），因为前端下拉框用的是
    同一套渲染逻辑：名称 + 地址 + 距离。分两个模型会让前端多写一遍分支。
    """

    type: Literal["bank", "community"] = Field(..., description="结果类型")
    score: float = Field(0, description="相关度 0~1（拼音 / 子串 / trgm 取最高）")
    distance: int | None = Field(None, description="距离（米），传了 lng/lat 才有")
    id: int | None = Field(None)
    poi_id: str | None = Field(None)
    name: str | None = Field(None)
    address: str | None = Field(None)
    province: str | None = Field(None)
    city: str | None = Field(None)
    district: str | None = Field(None)
    lng: float | None = Field(None)
    lat: float | None = Field(None)
    bank_type: str | None = Field(None)
    service_type: str | None = Field(None)
    business_hours: str | None = Field(None)
    phone: str | None = Field(None)
    tags: list[str] | None = Field(None)
    built_year: int | None = Field(None)
    avg_price: float | None = Field(None)
    price_low: float | None = Field(None)
    price_high: float | None = Field(None)
    confidence: float | None = Field(None)
    property_fee: float | None = Field(None)
    facility_types: list[str] | None = Field(None)
    facilities: list[dict] | None = Field(None)
    source: str | None = Field(None)


class SearchOut(BaseModel):
    """``/poi/search`` 响应：``total`` 是本次返回条数（已按 limit 截断）。"""

    total: int = Field(..., description="本次返回条数")
    items: list[SearchItem] = Field(default_factory=list)


class MapPointsOut(BaseModel):
    """``/poi/map`` 响应：两个图层各自平铺，前端直接建索引。"""

    banks: list[MapBankRow] = Field(default_factory=list)
    communities: list[MapCommunityRow] = Field(default_factory=list)


class BoundsOut(BaseModel):
    """``/poi/bounds`` 响应：框选范围内的点位 + 是否被截断。"""

    banks: list[MapBankRow] = Field(default_factory=list)
    communities: list[MapCommunityRow] = Field(default_factory=list)
    count: int = Field(0, description="本次返回的点位总数")
    truncated: bool = Field(False, description="是否因上限被截断（部分结果仍返回）")
