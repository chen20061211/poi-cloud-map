"""进程内滑动窗口限流器（单副本部署够用；多副本换 Redis 计数即可）。

为什么放在 core 层：
- 抓取触发与「一句话查」都要限流，各写一份滑动窗口容易出现两套口径；
- 逻辑是纯函数式的（只依赖传入的 ``now``），可以脱离 FastAPI / 数据库单测。

设计要点：
- **窗口内计数**：按 key（通常是客户端 IP）保留窗口内的时间戳队列；
- **键空间有界**：键数量超过 ``max_keys`` 时清掉窗口已空的键，避免被随机 IP
  打爆内存（这是「进程内限流」最常见的坑）；
- **返回 Retry-After**：被限流时告诉调用方还有几秒可以重试，而不是只给一个 429。
"""
import time
from collections import deque

from app.core.config import settings


class SlidingWindowLimiter:
    """窗口内最多 ``limit`` 次；超限返回需要等待的秒数。"""

    def __init__(self, limit: int, window_seconds: float, max_keys: int = 1024):
        if limit <= 0:
            raise ValueError("limit 必须为正数")
        if window_seconds <= 0:
            raise ValueError("window_seconds 必须为正数")
        self.limit = limit
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._hits: dict[str, deque] = {}

    def _prune_stale(self, current: float) -> None:
        """键数量过多时回收「整条队列已滑出窗口」的键。

        只删空队列是不够的：每个键的最后一次访问会一直被记住，字典照样只增
        不减。这里按时间判定——整个窗口都没有新访问的键已经不会再拦任何人，
        直接删掉；窗口内仍在活跃的键（真实攻击源）保留，否则等于给攻击者
        「换个计数桶就重置」的后门。
        """
        if len(self._hits) <= self.max_keys:
            return
        stale = [
            key for key, queue in self._hits.items()
            if not queue or current - queue[-1] > self.window_seconds
        ]
        for key in stale:
            del self._hits[key]

    def hit(self, key: str, now: float | None = None) -> int | None:
        """记一次访问。返回 None 表示放行；返回秒数表示被限流且需等待多久。"""
        current = time.monotonic() if now is None else now
        queue = self._hits.setdefault(key, deque())
        while queue and current - queue[0] > self.window_seconds:
            queue.popleft()
        if len(queue) >= self.limit:
            # 最早一次访问滑出窗口后就能再试
            retry_after = int(queue[0] + self.window_seconds - current) + 1
            return max(1, retry_after)
        queue.append(current)
        self._prune_stale(current)
        return None

    def reset(self) -> None:
        """测试辅助：清空所有计数。"""
        self._hits.clear()


def _xff_first(request) -> str | None:
    """取 ``X-Forwarded-For`` 首段并做基本合法性校验；非法返回 None 回退。

    只允许 IP / 主机名常见字符，且长度有界——避免把超长或注入字符当作
    限流键污染键空间。解析失败一律回退到 ``request.client.host``。
    """
    headers = getattr(request, "headers", None)
    if not headers:
        return None
    try:
        # Starlette Headers 大小写不敏感；普通 dict 可能只存了原始大小写，两种都试
        raw = headers.get("x-forwarded-for") or headers.get("X-Forwarded-For")
    except Exception:  # noqa: BLE001
        return None
    if not raw:
        return None
    first = str(raw).split(",", 1)[0].strip()
    if not first or len(first) > 64:
        return None
    if not all(c.isalnum() or c in ".:-_[]" for c in first):
        return None
    return first


def client_key(request) -> str:
    """取限流键：默认用客户端 IP；仅 ``TRUST_PROXY_HEADERS=True`` 时信任 XFF 首段。

    反向代理（nginx 同源反代）场景下所有请求都来自 127.0.0.1，若仍按
    ``client.host`` 计数会把全体用户塞进同一个桶；开启后按 XFF 首段区分。
    默认 False：完全不触碰 ``request.headers``（现有测试用最简请求对象，
    没有 headers 属性），行为与升级前逐字节一致，避免公网直连时伪造 XFF
    绕过限流。
    """
    if getattr(settings, "TRUST_PROXY_HEADERS", False):
        forwarded = _xff_first(request)
        if forwarded:
            return forwarded
    client = getattr(request, "client", None)
    host = getattr(client, "host", None) if client else None
    return host or "unknown"
