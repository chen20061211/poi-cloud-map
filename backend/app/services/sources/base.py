"""多源采集框架：统一的任务配置、分页结果结构与数据源描述。

赛题四追问「数据从哪来、爬虫能不能配置、抓取过程能不能看见」。本框架把
「抓取」抽象成 **数据源（CrawlSource）**，让系统在同一次任务编排里混用：

- ``amap``   高德开放平台官方 Web 服务 API（原有链路，零回归）
- ``web``    合规网页爬虫：robots.txt / 域名白名单 / 限速 / 公开页面解析
- ``seed``   离线演示种子（与高德响应同构的 fixture，显式标注，不伪装真实抓取）
- ``manual`` 人工录入 / 新增 POI 申请（数据第三类来源，走审核队列）

所有源最终都产出与高德 ``place/text`` 同构的 POI 字典，因而复用 crawler.py
里同一套「清洗 → 去重 → upsert → 版本留痕 → 地图缓存失效」逻辑，
保证数据来源不同但入库口径完全一致。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Callable


@dataclass
class CrawlConfig:
    """一次抓取任务的完整可配置项（界面上逐项可见、可改）。

    ``max_pages`` / ``interval_ms`` 是网页爬虫的合规旋钮：页数上限防止
    无限翻页，请求间隔下限防止高频请求，二者都不允许被调成「暴力抓取」。
    """

    source: str = "amap"
    category: str = "bank"          # bank / community
    city: str = "深圳"
    district: str = ""
    keyword: str = ""
    max_pages: int = 20
    interval_ms: int = 1000
    targets: list[str] = field(default_factory=list)
    trigger_type: str = "manual"
    # 深度全覆盖：官方 API 全城任务按区县逐一检索（仅深圳有 adcode 表）。
    # 单次高德检索最多返回约 250 条，全城检索会被中心城区挤占，
    # 低密度区（光明/盐田/坪山）几乎抓不到；拆区县后覆盖度显著提升，
    # 代价是检索次数与耗时约 9 倍。默认关闭，演示与日常增量用默认值。
    deep: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PageResult:
    """一个数据源抓到的「一页」结果。

    ``pois`` 与高德 place/text 的 ``pois`` 字段同构，可直接喂给
    ``crawler._normalize_bank / _normalize_community``。
    """

    pois: list[dict]
    label: str = ""                 # 当前页的人类可读标签，用于实时日志
    url: str = ""                   # 脱敏后的来源 URL（绝不含 Key / Token）
    page_no: int = 1
    next_url: str | None = None
    error: str = ""


@dataclass
class SourceInfo:
    """数据源的自我介绍，供 ``GET /api/poi/crawl/sources`` 与界面渲染。"""

    key: str
    label: str
    kind: str                       # official_api / web_crawler / fixture / manual
    description: str
    compliance: list[str]
    available: bool = True
    requires_key: bool = False
    supports_progress: bool = True
    default: bool = False


#: 进度回调：接收 ``{progress, step, items, logs, total, new}`` 字典。
#: 由 crawler.py 用独立 Session 落库，前端轮询即可看到「抓取过程与内容」。
ProgressCallback = Callable[[dict[str, Any]], None]
