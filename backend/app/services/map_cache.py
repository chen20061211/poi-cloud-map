"""地图全量点位缓存：降低高频只读接口对数据库与序列化的重复开销。

设计要点：
- 进程内内存缓存，单进程部署（uwsgi/uvicorn 单 worker）足够，不引入 Redis 等
  额外组件，符合「纯净服务器零依赖」原则。
- 线程安全：缓存读写用一把 threading.Lock 保护；uvicorn 默认单事件循环，
  但抓取在后台线程执行，仍可能并发，故必须加锁。
- 有界 LRU：最多 64 条，TTL 300s。get 命中 move_to_end 提升为最近使用；
  set 写入后清理**全部**过期项并把容量压回上限（淘汰最旧项），避免高频
  不同查询维度把缓存撑成无界字典导致内存泄漏。
- fingerprint 是可哈希的复合键：调用方用
  (data_versions 最新 id, city, tuple(sorted(layers))) 组合。版本号保证抓取、
  审核、房产预估等写操作后缓存自动失效；city 与 layers 保证不同查询维度互不串用，
  无需在每个写入点埋失效 hook。

失效（P-F3，两道防线，缺一不可）：
1. 版本号防线（主）：缓存键含 data_versions 最新 id；任何写路径入库后都
   写一条新版本记录，新版本 id 必然 miss 旧键——即使某处漏调了失效函数，
   数据也不会长期串用。这是跨进程也成立的防线：多 worker / HA 双副本下，
   各进程的内存缓存互不相通，但版本号来自同一个库，新版本一到，各进程
   的旧键自然失效，只剩各自 TTL（300s）内的旧版本命中窗口。
2. 主动失效（辅）：写路径完成后调 ``invalidate_map_cache()``，立刻清空
   本进程的全部地图缓存，并级联清空统计缓存与 AI 研报缓存（见函数内）。
   调用点：抓取入库（crawler）、人工编辑（edit_service）、房产预估
   （estate_service）、纠错审核回写（feedback_service）、房价采集
   （price_crawl_service）。新增写路径必须二选一：要么写 data_versions
   并调本函数，要么在评审里说明为什么不需要。
"""
import threading
import time
from collections import OrderedDict

# 缓存结构：OrderedDict{fingerprint: (created_ts, payload)}，最旧项在头、最新在尾。
# payload 为已序列化的 dict，供 map_points 直接返回。
_cache: "OrderedDict" = OrderedDict()
_lock = threading.Lock()
# 缓存有效期（秒）：即使指纹不变也定时刷新，兜底进程内多 worker / 时钟漂移等边界
_TTL_SECONDS = 300  # 5 分钟
# 容量上限：有界 LRU，超过即淘汰最久未使用项
_MAX_ENTRIES = 64


def _purge_expired(now: float) -> None:
    """清理全部过期项（调用方须已持有 _lock）。"""
    expired = [key for key, (ts, _) in _cache.items() if now - ts > _TTL_SECONDS]
    for key in expired:
        _cache.pop(key, None)


def get_map_cache(fingerprint) -> dict | None:
    """命中返回缓存 payload 并提升为最近使用，未命中或过期返回 None。"""
    with _lock:
        item = _cache.get(fingerprint)
        if item is None:
            return None
        created_ts, payload = item
        if time.time() - created_ts > _TTL_SECONDS:
            _cache.pop(fingerprint, None)
            return None
        _cache.move_to_end(fingerprint)
        return payload


def set_map_cache(fingerprint, payload) -> None:
    """写入缓存：清理全部过期项并把容量压回 64 条（淘汰最旧项）。"""
    with _lock:
        now = time.time()
        # 重复键先移除，再插到尾部，保证它是「最近使用」
        if fingerprint in _cache:
            _cache.pop(fingerprint, None)
        _cache[fingerprint] = (now, payload)
        _purge_expired(now)
        while len(_cache) > _MAX_ENTRIES:
            _cache.popitem(last=False)


def invalidate_map_cache() -> None:
    """主动清空全部地图缓存，并同步失效统计聚合与 AI 研报缓存。"""
    with _lock:
        _cache.clear()
    try:
        from app.services import stats_cache
        stats_cache.invalidate_stats_cache()
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.services import site_report_service
        site_report_service.invalidate_report_cache()
    except Exception:  # noqa: BLE001
        pass
