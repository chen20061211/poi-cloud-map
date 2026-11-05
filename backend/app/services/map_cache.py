"""地图全量点位缓存：降低高频只读接口对数据库与序列化的重复开销。

设计要点：
- 进程内内存缓存，单进程部署（uwsgi/uvicorn 单 worker）足够，不引入 Redis 等
  额外组件，符合「纯净服务器零依赖」原则。
- 缓存指纹用 data_versions 表的最新 id：抓取、用户纠错审核、房产字段预估
  都会写 data_versions，因此任何主表变更都会让指纹变化，缓存自然失效，
  无需在每个写入点埋失效 hook。
- 线程安全：缓存读写用一把 threading.Lock 保护；uvicorn 默认单事件循环，
  但抓取在后台线程执行，仍可能并发，故必须加锁。
"""
import threading
import time

# 缓存结构：{fingerprint: (created_ts, payload)}
# payload 为已序列化的 dict，供 map_points 直接返回。
_cache: dict = {}
_lock = threading.Lock()
# 缓存有效期（秒）：即使指纹不变也定时刷新，兜底进程内多 worker / 时钟漂移等边界
_TTL_SECONDS = 300  # 5 分钟


def get_map_cache(fingerprint) -> dict | None:
    """命中返回缓存 payload，未命中或过期返回 None。"""
    with _lock:
        item = _cache.get(fingerprint)
        if item is None:
            return None
        created_ts, payload = item
        if time.time() - created_ts > _TTL_SECONDS:
            _cache.pop(fingerprint, None)
            return None
        return payload


def set_map_cache(fingerprint, payload) -> None:
    """写入缓存。"""
    with _lock:
        _cache[fingerprint] = (time.time(), payload)


def invalidate_map_cache() -> None:
    """主动清空全部地图缓存（可选：数据变更后立即调用，避免最多 5 分钟陈旧窗口）。"""
    with _lock:
        _cache.clear()
