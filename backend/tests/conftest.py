"""后端测试公共 fixture。

S4 新增的公开只读 / 导出 / 研报限流器是模块级共享状态：同一个 pytest
进程跑完全套用例时，跨文件的 /poi/map、/poi/stats/*、/poi/export/* 调用
累计可能超过 300 次/分钟的阈值，导致无关用例偶发 429。每个用例开始前
清空这三个桶（ask / 纠错 / 抓取三个旧桶仍由各用例自己的 reset 负责，
避免掩盖真正的限流断言）。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.api.deps import (  # noqa: E402
    _reset_export_rate_limit,
    _reset_public_read_rate_limit,
    _reset_site_report_rate_limit,
)


@pytest.fixture(autouse=True)
def _reset_contract_rate_limiters():
    _reset_public_read_rate_limit()
    _reset_export_rate_limit()
    _reset_site_report_rate_limit()
    yield
    _reset_public_read_rate_limit()
    _reset_export_rate_limit()
    _reset_site_report_rate_limit()
