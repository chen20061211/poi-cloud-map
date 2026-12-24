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


# ============ 决赛补充：系统信息 / 空间关联 / 统计 类响应模型 ============
# 与上面「六个高频只读接口」同一套约定：字段全部可空 + extra="allow"，
# 只补类型与说明，绝不静默裁字段（新字段继续透传）。


class NearbyAnchor(BaseModel):
    """周边查询里的「中心对象」：小区或银行的最小标识。"""

    model_config = ConfigDict(extra="allow")

    id: int = Field(..., description="主键")
    name: str | None = Field(None, description="名称")
    lng: float | None = Field(None, description="经度（GCJ-02）")
    lat: float | None = Field(None, description="纬度（GCJ-02）")


class NearbyBankRow(MapBankRow):
    """周边银行：在地图行字段基础上追加 ``distance``（米）。"""

    distance: int | None = Field(None, description="球面距离（米），由 PostGIS ST_Distance 计算")


class NearbyCommunityRow(MapCommunityRow):
    """周边小区：在地图行字段基础上追加 ``distance``（米）。"""

    distance: int | None = Field(None, description="球面距离（米）")


class NearbyBanksOut(BaseModel):
    """``/poi/community/{id}/nearby-banks`` 响应。"""

    model_config = ConfigDict(extra="allow")

    community: NearbyAnchor | None = Field(None, description="中心小区；不存在时为 null")
    banks: list[NearbyBankRow] = Field(default_factory=list, description="按距离升序")
    count: int = Field(0, description="本次返回条数")
    truncated: bool = Field(False, description="是否超出返回上限被截断")


class NearbyCommunitiesOut(BaseModel):
    """``/poi/bank/{id}/nearby-communities`` 响应。"""

    model_config = ConfigDict(extra="allow")

    bank: NearbyAnchor | None = Field(None, description="中心银行；不存在时为 null")
    communities: list[NearbyCommunityRow] = Field(default_factory=list, description="按距离升序")
    count: int = Field(0, description="本次返回条数")
    truncated: bool = Field(False, description="是否超出返回上限被截断")


class CityPriceRef(BaseModel):
    """城市级参考价（公开指数口径，非小区成交均价）。"""

    model_config = ConfigDict(extra="allow")

    avg_price: float | None = Field(None, description="参考均价（元/㎡）")
    median_price: float | None = Field(None, description="中位数（元/㎡）")
    mom_pct: float | None = Field(None, description="环比（%）")
    as_of: str | None = Field(None, description="数据期，如 2026-10")
    source: str | None = Field(None, description="来源全称")
    source_short: str | None = Field(None, description="来源简称")
    source_url: str | None = Field(None, description="公开来源链接")


class CityItem(BaseModel):
    """一个支持城市的元信息与实时规模。"""

    model_config = ConfigDict(extra="allow")

    name: str = Field(..., description="城市名")
    province: str | None = Field(None, description="省份")
    center: list[float] = Field(default_factory=list, description="[经度, 纬度] 默认视野中心")
    zoom: int | None = Field(None, description="默认缩放级别")
    districts: list[str] = Field(default_factory=list, description="区县列表")
    bank_count: int | None = Field(None, description="该城市当前银行网点数")
    community_count: int | None = Field(None, description="该城市当前小区数")
    price_ref: CityPriceRef | None = Field(None, description="城市级公开参考价")


class CitiesOut(BaseModel):
    """``/poi/cities`` 响应。"""

    model_config = ConfigDict(extra="allow")

    default: str | None = Field(None, description="默认城市（取 AMAP_CITY）")
    items: list[CityItem] = Field(default_factory=list)


class DistrictCountItem(BaseModel):
    """区县 → 数量 的一行（银行密度 / 查询热点共用）。"""

    model_config = ConfigDict(extra="allow")

    district: str = Field(..., description="区县名")
    count: int = Field(0, description="数量")


class DistrictCountOut(BaseModel):
    """``/poi/stats/bank-density`` 与 ``/poi/stats/hot-regions`` 响应。"""

    items: list[DistrictCountItem] = Field(default_factory=list)


class PriceRangeItem(BaseModel):
    """价格分档的一行。"""

    model_config = ConfigDict(extra="allow")

    range: str = Field(..., description="区间标签，如 <2万 / 2-3万 / >8万")
    count: int = Field(0, description="落在该区间的小区数")


class PriceDistributionOut(BaseModel):
    """``/poi/stats/price-distribution`` 响应。"""

    model_config = ConfigDict(extra="allow")

    items: list[PriceRangeItem] = Field(default_factory=list)
    quantiles: dict | None = Field(
        None, description="有效均价分位统计（mean/p50/p90/min/max，缺失值不计 0）"
    )


class PriceCoverageOut(BaseModel):
    """``/poi/stats/price-coverage`` 响应：房价来源三层覆盖率。"""

    model_config = ConfigDict(extra="allow")

    total: int = Field(0, description="小区总数")
    priced: int = Field(0, description="有均价（avg_price 非空）的小区数")
    quotes: int = Field(0, description="已入库的原始采集凭证条数")
    buckets: dict[str, int] = Field(default_factory=dict, description="按来源分桶计数")
    ratios: dict[str, float] = Field(default_factory=dict, description="按来源分桶占比")
    real_price_ratio: float = Field(0, description="（人工核实 + 合规实采）/ 有均价小区数")
    note: str | None = Field(None, description="口径说明")


class SourceStatItem(BaseModel):
    """一个采集源的数量统计。"""

    model_config = ConfigDict(extra="allow")

    key: str = Field(..., description="来源键，如 amap / baidu / osm")
    label: str | None = Field(None, description="来源中文名")
    kind: str | None = Field(None, description="来源类型")
    available: bool | None = Field(None, description="当前是否可用（Key / 开关就绪）")
    requires_key: bool | None = Field(None, description="是否需要外部 Key")
    bank_count: int = Field(0, description="已入库银行数")
    community_count: int = Field(0, description="已入库小区数")
    total_records: int | None = Field(None, description="合计记录数")
    task_count: int | None = Field(None, description="历史任务数")
    last_crawl_at: str | None = Field(None, description="最近一次抓取完成时间（UTC）")


class SourceStatsOut(BaseModel):
    """``/poi/crawl/source-stats`` 响应。"""

    model_config = ConfigDict(extra="allow")

    items: list[SourceStatItem] = Field(default_factory=list)
    available_crawler_sources: int | None = Field(None, description="可用采集源数量")
    total_sources: int | None = Field(None, description="登记来源总数")


class ScheduleOut(BaseModel):
    """``/poi/crawl/schedule`` 响应（回显的是**生效值**）。"""

    model_config = ConfigDict(extra="allow")

    enabled: bool = Field(False, description="调度器当前是否真正生效")
    interval_hours: float = Field(6.0, description="两轮定时抓取间隔（小时）")
    note: str | None = Field(None, description="口径说明")


class ScheduleUpdateOut(BaseModel):
    """``PUT /poi/crawl/schedule`` 响应：区分「写入值」与「生效值」。"""

    model_config = ConfigDict(extra="allow")

    enabled: bool = Field(False, description="调度器生效状态")
    requested: bool | None = Field(None, description="本次请求想要设置的值")
    env_blocked: bool = Field(False, description="是否被 .env 的 SCHEDULE_CRAWL_ENABLED 硬闸门挡住")
    interval_hours: float = Field(6.0, description="两轮定时抓取间隔（小时）")
    detail: str | None = Field(None, description="未生效时的原因说明")


class HealthOut(BaseModel):
    """``/health`` 与 ``/api/health`` 响应。"""

    model_config = ConfigDict(extra="allow")

    status: str = Field(..., description="ok / degraded")
    app: str | None = Field(None, description="应用名")
    version: str | None = Field(None, description="版本号")
    db: str | None = Field(None, description="数据库连通性")
    ai: str | None = Field(None, description="llm / rules")
    auth: str | None = Field(None, description="token / demo / locked")
    schema_ok: bool | None = Field(None, description="启动幂等迁移是否完成")
    crawl: dict | None = Field(None, description="采集子系统状态（来源、配额、调度）")
    manual_edit: dict | None = Field(None, description="人工编辑子系统状态")
