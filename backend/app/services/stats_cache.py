"""统计聚合接口进程内短缓存（版本指纹 + 有界 LRU + TTL）。

与 ``map_cache`` 保持相同设计：
- 进程内零外部依赖，线程安全；
- 以 ``(engine_id, latest_version_id, seed_mode, endpoint, params...)`` 为复合键：
  数据有任何写入（抓取 / 审核 / 预估 / 编辑）版本号递增即自动失效，且
  ``map_cache.invalidate_map_cache()`` 会同步清空本缓存；
- 纳入 ``engine_id`` 确保单测中多个独立内存库互不串用。
"""
import threading
import time
from collections import OrderedDict

_cache: "OrderedDict" = OrderedDict()
_lock = threading.Lock()
_TTL_SECONDS = 120
_MAX_ENTRIES = 64


def _purge_expired(now: float) -> None:
    expired = [k for k, (ts, _) in _cache.items() if now - ts > _TTL_SECONDS]
    for k in expired:
        _cache.pop(k, None)


def get_stats_cache(key):
    """命中返回缓存结果并刷新 LRU 顺序，未命中或过期返回 None。"""
    with _lock:
        item = _cache.get(key)
        if item is None:
            return None
        created_ts, payload = item
        if time.time() - created_ts > _TTL_SECONDS:
            _cache.pop(key, None)
            return None
        _cache.move_to_end(key)
        return payload


def set_stats_cache(key, payload) -> None:
    """写入缓存并执行过期清理与容量淘汰。"""
    with _lock:
        now = time.time()
        if key in _cache:
            _cache.pop(key, None)
        _cache[key] = (now, payload)
        _purge_expired(now)
        while len(_cache) > _MAX_ENTRIES:
            _cache.popitem(last=False)


def invalidate_stats_cache() -> None:
    """主动清空全部统计缓存。"""
    with _lock:
        _cache.clear()
