"""多源采集框架（赛题四：数据来源可配置、抓取过程可见）。

- ``base``        CrawlConfig / PageResult / SourceInfo 数据结构
- ``registry``    数据源注册与校验，界面与接口共用一套口径
- ``web_crawler`` 合规网页爬虫（robots / 白名单 / 限速 / SSRF 防护 / HTML 解析）
"""
from app.services.sources.base import CrawlConfig, PageResult, SourceInfo
from app.services.sources.registry import (
    SOURCE_KEYS, as_payload, get_source, list_sources, validate_source,
)

__all__ = [
    "CrawlConfig", "PageResult", "SourceInfo",
    "SOURCE_KEYS", "as_payload", "get_source", "list_sources", "validate_source",
]
