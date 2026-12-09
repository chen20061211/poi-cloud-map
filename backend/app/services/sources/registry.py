"""数据源注册表：界面「数据源」下拉与 ``GET /api/poi/crawl/sources`` 的唯一口径。

把每个源的「是什么 / 合规边界 / 是否可用」集中声明，避免前端写死中文标签、
后端又有一套枚举，出现文档与实现不一致（本项目此前踩过口径漂移的坑）。
"""
from __future__ import annotations

from app.core.config import settings
from app.services.sources.base import SourceInfo

#: 允许出现在 POST /crawl 的 source 参数里的键
SOURCE_KEYS = ("amap", "baidu", "tianditu", "osm", "web", "seed", "manual")


def _source_definitions() -> list[SourceInfo]:
    amap_ready = bool(settings.AMAP_KEY) or bool(settings.SEED_CRAWL_MODE)
    baidu_ready = bool(getattr(settings, "BAIDU_MAP_AK", ""))
    tianditu_ready = bool(getattr(settings, "TIANDITU_TK", ""))
    return [
        SourceInfo(
            key="amap",
            label="高德开放平台 API",
            kind="official_api",
            description=(
                "调用高德地图开放平台官方 Web 服务接口 place/text，按城市 / 区县 / "
                "关键词分页拉取银行与住宅小区 POI，返回 GCJ-02 坐标。"
            ),
            compliance=[
                "使用官方开放 API 与合法 Key，遵守服务商调用频次与日配额",
                "全局串行 + 页间 0.4s 间隔 + QPS 超限指数退避",
                "日配额耗尽自动冷却至次日并持久化，重启不失效",
                "按 poi_id 增量去重，人工核实字段不被覆盖",
            ],
            available=amap_ready,
            requires_key=True,
            default=False,
        ),
        SourceInfo(
            key="baidu",
            label="百度地图开放平台 API",
            kind="official_api",
            description=(
                "调用百度地图开放平台官方 Place API v2（region 检索），按城市 / 区县 / "
                "关键词拉取银行与小区 POI；入库前自动执行 BD-09 → GCJ-02 坐标纠偏。"
            ),
            compliance=[
                "使用官方开放 API 与合法 AK，遵守服务商调用频次与日配额",
                "自动执行 BD-09 → GCJ-02 数学纠偏，与高德底图坐标基准一致",
                "单线程串行 + 页间限速 + 请求脱敏，不泄露 AK",
                "按 baidu:uid 增量去重，复用跨源同名合并与人工核实字段保护",
            ],
            available=baidu_ready,
            requires_key=True,
            default=False,
        ),
        SourceInfo(
            key="tianditu",
            label="国家天地图官方 API",
            kind="official_api",
            description=(
                "对接自然资源部国家地理信息公共服务平台（天地图）地名搜索 V2.0 接口（仅服务端调用），"
                "按国标行政区划代码与关键词检索；入库前自动执行 CGCS2000 → GCJ-02 坐标纠偏。"
            ),
            compliance=[
                "国家权威测绘公共服务平台官方接口，严格遵守服务端密钥（TK）不暴露给前端约束",
                "自动执行 CGCS2000 / WGS-84 → GCJ-02 数学纠偏，确保多源叠加零偏移",
                "单线程串行 + 页间限速 + 请求脱敏，不泄露 TK",
                "按 tianditu:hotPointID 增量去重，复用跨源同名合并与人工核实字段保护",
            ],
            available=tianditu_ready,
            requires_key=True,
            default=False,
        ),
        SourceInfo(
            key="osm",
            label="OpenStreetMap 开源采集（零额度）",
            kind="open_data",
            description=(
                "调用 OpenStreetMap 公共 Overpass API，免费拉取全国任意城市的银行网点与住宅小区，"
                "不消耗高德配额、无需 API Key；入库前自动执行 WGS-84 → GCJ-02 坐标纠偏。"
            ),
            compliance=[
                "基于 OpenStreetMap 开源开放许可（ODbL），无需商业 API 密钥与月度额度",
                "自动执行 WGS-84 → GCJ-02 数学纠偏，解决开源坐标在高德底图 300~500 米漂移",
                "支持多公共镜像容错与单次查询页数上限，不发起高并发暴力请求",
                "按 osm:type:id 增量去重，复用人工核实字段保护与版本留痕",
            ],
            available=True,
            requires_key=False,
            default=False,
        ),
        SourceInfo(
            key="web",
            label="网页爬虫（合规）",
            kind="web_crawler",
            description=(
                "真正的网页采集器：读取公开列表页 HTML，解析 POI 条目并逐页翻页。"
                "默认目标为随仓库分发的离线演示镜像，无外网也能完整跑通；"
                "配置 WEB_CRAWL_TARGETS 后可切换到白名单内的真实公开页面。"
            ),
            compliance=[
                "域名白名单：未列入 WEB_CRAWL_ALLOWED_DOMAINS 的域名一律拒绝",
                "遵守 robots.txt 的 Disallow 与 Crawl-delay（RFC 9309）",
                "单线程串行、页间强制间隔、页数 / 字节 / 超时三重上限",
                "携带显式 User-Agent 标识身份；不跟随重定向、不绕过登录与验证码",
                "拒绝内网 / 环回目标（SSRF 防护），只采集公开非个人信息字段",
                "禁止暴力抓取：界面可调间隔只能更保守，不能低于服务端下限",
            ],
            available=bool(settings.WEB_CRAWL_ENABLED),
            requires_key=False,
            # 评审现场零 Key / 零外网也能完整演示，且合规护栏最完整，故设为默认源
            default=True,
        ),
        SourceInfo(
            key="seed",
            label="离线演示种子",
            kind="fixture",
            description=(
                "与高德响应同构的本地 fixture，用于配额耗尽或断网环境确定性演示"
                "「反馈 → 审核 → 区域重抓 → 入库可见」。任务与版本显式标 seed，"
                "绝不伪装成真实抓取。"
            ),
            compliance=["本地文件读取，不发起任何外部请求", "所有记录显式标注 fixture 来源"],
            available=True,
            requires_key=False,
        ),
        SourceInfo(
            key="manual",
            label="人工录入 / 用户纠错",
            kind="manual",
            description=(
                "第三类数据来源：列表页每条记录的「纠错／补充」编辑入口与运营页的"
                "「新增 POI 申请」进入审核队列，AI 建议 + 人工通过后按字段白名单回写主表。"
            ),
            compliance=[
                "所有人工写入必须经过审核队列，不直接改主表",
                "字段白名单 + 数据版本留痕，可追溯",
            ],
            available=True,
            requires_key=False,
            supports_progress=False,
        ),
    ]


def list_sources() -> list[SourceInfo]:
    """返回全部数据源定义（含实时可用性）。"""
    return _source_definitions()


def get_source(key: str) -> SourceInfo | None:
    for item in _source_definitions():
        if item.key == key:
            return item
    return None


def validate_source(key: str) -> str:
    """校验并返回规范化的 source 键，不合法时抛 ValueError。"""
    key = (key or "amap").strip().lower()
    if key not in SOURCE_KEYS:
        raise ValueError(f"未知数据源：{key}（可选 {', '.join(SOURCE_KEYS)}）")
    if key == "amap" and not (settings.AMAP_KEY or settings.SEED_CRAWL_MODE):
        raise ValueError("高德源不可用：未配置 AMAP_KEY，且未开启 SEED_CRAWL_MODE；"
                         "可改用 osm（开源采集）、web（网页爬虫）或 seed（离线种子）")
    if key == "baidu" and not getattr(settings, "BAIDU_MAP_AK", ""):
        raise ValueError("百度地图源不可用：未配置 BAIDU_MAP_AK；"
                         "可改用 amap、tianditu、osm（开源采集）或 web（网页爬虫）")
    if key == "tianditu" and not getattr(settings, "TIANDITU_TK", ""):
        raise ValueError("国家天地图源不可用：未配置 TIANDITU_TK；"
                         "可改用 amap、baidu、osm（开源采集）或 web（网页爬虫）")
    if key == "web" and not settings.WEB_CRAWL_ENABLED:
        raise ValueError("网页爬虫源已被 WEB_CRAWL_ENABLED=false 禁用")
    return key


def as_payload() -> dict:
    """序列化为接口响应。"""
    items = list_sources()
    return {
        "items": [
            {
                "key": s.key, "label": s.label, "kind": s.kind,
                "description": s.description, "compliance": s.compliance,
                "available": s.available, "requires_key": s.requires_key,
                "supports_progress": s.supports_progress, "default": s.default,
            }
            for s in items
        ],
        "default": "web",
        "note": (
            "系统支持高德官方 API、百度地图开放平台 API、OpenStreetMap 开源采集、"
            "合规网页爬虫（含独立房价凭证采集）、离线演示种子与人工录入多源融合；"
            "网页爬虫默认使用随仓库分发的离线镜像，切换真实公开页面需同时配置目标与域名白名单。"
        ),
    }
