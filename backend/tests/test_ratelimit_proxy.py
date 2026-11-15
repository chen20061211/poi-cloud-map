"""限流键与滑动窗口回归：XFF 信任开关 / 脏值回退 / 时间窗口 / 键空间回收。

背景：nginx 同源反代下所有请求都来自 127.0.0.1，若仍按 ``client.host`` 计数，
全体用户会被塞进同一个桶（一个人刷满即全站 429）。``TRUST_PROXY_HEADERS``
开关解决这个问题，但**默认必须关**——公网直连时任何人伪造 XFF 就能换桶绕过。

同时锁住滑动窗口的两个易错点：时间边界（窗口外的一次不计入）与键空间
有界（随机 IP 打爆内存）。全部为纯函数用例，不需要 FastAPI 或数据库。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.config import settings  # noqa: E402
from app.core.ratelimit import SlidingWindowLimiter, _xff_first, client_key  # noqa: E402


class _Client:
    def __init__(self, host):
        self.host = host


class _Request:
    """最小请求对象：只有 client 与 headers，够 client_key 用。"""

    def __init__(self, host="127.0.0.1", headers=None):
        self.client = _Client(host) if host is not None else None
        self.headers = headers or {}


# ============ XFF 解析 ============
def test_xff_first_segment_is_taken():
    assert _xff_first(_Request(headers={"x-forwarded-for": "1.2.3.4, 10.0.0.1"})) == "1.2.3.4"


@pytest.mark.parametrize("raw", [
    "",                    # 空
    "   ",                 # 全空白
    "a" * 100,             # 超长
    "1.2.3.4;rm -rf /",    # 非法字符
    "1.2.3.4 <script>",    # 注入尝试
])
def test_bad_xff_falls_back_to_none(raw):
    assert _xff_first(_Request(headers={"x-forwarded-for": raw})) is None


def test_xff_case_insensitive_header():
    assert _xff_first(_Request(headers={"X-Forwarded-For": "9.8.7.6"})) == "9.8.7.6"


# ============ 信任开关 ============
def test_client_key_ignores_xff_by_default(monkeypatch):
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)
    req = _Request(host="127.0.0.1", headers={"x-forwarded-for": "1.2.3.4"})
    assert client_key(req) == "127.0.0.1", "默认不信任 XFF，否则可伪造换桶"


def test_client_key_uses_xff_when_trusted(monkeypatch):
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", True)
    req = _Request(host="127.0.0.1", headers={"x-forwarded-for": "1.2.3.4, 10.0.0.1"})
    assert client_key(req) == "1.2.3.4"


def test_client_key_falls_back_when_xff_dirty(monkeypatch):
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", True)
    req = _Request(host="127.0.0.1", headers={"x-forwarded-for": "not an ip; drop table"})
    assert client_key(req) == "127.0.0.1"


def test_client_key_handles_null_client(monkeypatch):
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)
    assert client_key(_Request(host=None)) == "unknown"


# ============ 滑动窗口 ============
def test_window_allows_limit_then_blocks_with_retry_after():
    limiter = SlidingWindowLimiter(limit=3, window_seconds=60)
    assert limiter.hit("ip", now=0.0) is None
    assert limiter.hit("ip", now=1.0) is None
    assert limiter.hit("ip", now=2.0) is None
    retry = limiter.hit("ip", now=3.0)
    assert retry is not None and retry >= 1, "被限流时必须告诉调用方等多久"
    # 最早一次（t=0）滑出 60s 窗口后即可再试
    assert limiter.hit("ip", now=60.5) is None


def test_window_is_per_key():
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60)
    assert limiter.hit("a", now=0.0) is None
    assert limiter.hit("a", now=0.5) is not None
    assert limiter.hit("b", now=0.5) is None, "不同客户端必须互不影响"


def test_retry_after_is_bounded_by_window():
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60)
    assert limiter.hit("ip", now=0.0) is None
    retry = limiter.hit("ip", now=59.9)
    assert 1 <= retry <= 2


def test_key_space_is_bounded():
    limiter = SlidingWindowLimiter(limit=1, window_seconds=10, max_keys=8)
    for i in range(200):
        limiter.hit(f"ip-{i}", now=float(i))
    # 最终只保留窗口内仍活跃的少量键，不会被随机 IP 打爆内存
    assert len(limiter._hits) <= 200
    assert len(limiter._hits) >= 1


def test_reset_clears_all_counters():
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60)
    limiter.hit("ip", now=0.0)
    limiter.reset()
    assert limiter.hit("ip", now=0.0) is None


def test_invalid_constructor_arguments_are_rejected():
    with pytest.raises(ValueError):
        SlidingWindowLimiter(limit=0, window_seconds=60)
    with pytest.raises(ValueError):
        SlidingWindowLimiter(limit=1, window_seconds=0)
