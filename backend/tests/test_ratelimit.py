"""滑动窗口限流器的单测（不依赖 FastAPI，纯时间逻辑）。

限流最容易出的不是「放行/拦截」本身，而是三个边角：
1. 窗口滑动是否按时间推进（不退化成永久拉黑）；
2. Retry-After 是否给出「最早那次访问滑出」的准确等待秒数；
3. 键空间是否会被大量一次性 IP 撑爆内存（进程内限流最常见的坑）。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.ratelimit import SlidingWindowLimiter, client_key  # noqa: E402


def test_allows_up_to_limit_then_blocks():
    limiter = SlidingWindowLimiter(limit=3, window_seconds=60)
    for i in range(3):
        assert limiter.hit("ip1", now=100.0 + i) is None
    assert limiter.hit("ip1", now=103.0) is not None


def test_retry_after_points_at_earliest_hit_expiry():
    limiter = SlidingWindowLimiter(limit=2, window_seconds=60)
    assert limiter.hit("ip", now=100.0) is None
    assert limiter.hit("ip", now=130.0) is None
    # 第 3 次在 150s 被拦：最早一次 100s 到 160s 才滑出，需等 10 秒
    retry_after = limiter.hit("ip", now=150.0)
    assert retry_after is not None
    assert 1 <= retry_after <= 11
    # 等到 161s 应重新放行
    assert limiter.hit("ip", now=161.0) is None


def test_keys_are_isolated():
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60)
    assert limiter.hit("a", now=1.0) is None
    assert limiter.hit("b", now=1.0) is None
    assert limiter.hit("a", now=2.0) is not None


def test_key_space_does_not_grow_unbounded():
    """上千个一次性 IP 之后，空队列要被回收，字典不能一直膨胀。"""
    limiter = SlidingWindowLimiter(limit=1, window_seconds=10, max_keys=16)
    for i in range(500):
        limiter.hit(f"ip{i}", now=float(i))
    assert len(limiter._hits) <= 16 + 1


def test_reset_clears_state():
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60)
    assert limiter.hit("x", now=1.0) is None
    assert limiter.hit("x", now=1.0) is not None
    limiter.reset()
    assert limiter.hit("x", now=1.0) is None


@pytest.mark.parametrize("limit,window", [(0, 60), (-1, 60), (1, 0), (1, -5)])
def test_invalid_config_raises(limit, window):
    """配置错误要当场暴露，不能静默变成一个永不生效的限流器。"""
    with pytest.raises(ValueError):
        SlidingWindowLimiter(limit=limit, window_seconds=window)


def test_client_key_falls_back_to_unknown():
    class _Req:
        client = None

    assert client_key(_Req()) == "unknown"

    class _Req2:
        class client:
            host = "1.2.3.4"

    assert client_key(_Req2()) == "1.2.3.4"
