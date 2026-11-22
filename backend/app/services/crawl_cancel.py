"""采集任务协作式取消注册表（POI 抓取与房价采集共用）。

取消接口仅触发对应 ``threading.Event``，后台采集线程在每页请求与每次 sleep 前
检查该信号，命中即收尾并保留已入库数据，不做暴力 kill、不回滚事务。
"""
import threading

# 模块导入期即绑定 Event 类：单测可能将 crawler.threading 替换为轻量 shim
# （仅含 Thread/Lock），提前捕获可保证取消能力在测试与运行期始终可用。
_CancelEvent = threading.Event
_cancel_registry_lock = threading.Lock()
_cancel_events: dict[int, threading.Event] = {}


def register_cancel(task_id: int) -> threading.Event:
    """为任务登记一个未触发的停止信号；返回该 Event 供调用方持有。"""
    event = _CancelEvent()
    with _cancel_registry_lock:
        _cancel_events[task_id] = event
    return event


def request_cancel(task_id: int) -> bool:
    """请求停止：任务在注册表里则 set 事件并返回 True，否则返回 False。"""
    with _cancel_registry_lock:
        event = _cancel_events.get(task_id)
    if event is None:
        return False
    event.set()
    return True


def is_cancelled(task_id: int | None) -> bool:
    """查询任务是否已收到停止请求；未登记 / 未触发均返回 False。"""
    if task_id is None:
        return False
    with _cancel_registry_lock:
        event = _cancel_events.get(task_id)
    return bool(event is not None and event.is_set())


def unregister_cancel(task_id: int) -> None:
    """任务结束后注销停止信号，避免注册表无限增长。"""
    with _cancel_registry_lock:
        _cancel_events.pop(task_id, None)
