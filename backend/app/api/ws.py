"""WebSocket 实时推送：新消息入库后向前端广播「刷新」信号。

架构说明：
- 前端建立 /api/ws 连接后，仅用于接收轻量「事件信号」（如 new_message），
  收到信号后前端主动调用 GET /api/messages 拉取最新列表（信号与数据分离）。
- 广播来源有两类：
  1. backend 进程内（微信 webhook 入库）→ 直接调用 broadcast()
  2. 独立进程 feishu-listener 入库 → 通过 HTTP 调 /api/internal/notify 触发 broadcast()
- 连接管理器记录每个连接所属的 event loop，用 call_soon_threadsafe 保证
  同步/跨线程调用也能安全投递发送任务。
"""
import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

logger = logging.getLogger("ws")

router = APIRouter()


class ConnectionManager:
    """维护所有活跃 WebSocket 连接，支持跨线程安全广播。"""

    def __init__(self):
        self._connections: set[WebSocket] = set()
        self._loops: dict[WebSocket, asyncio.AbstractEventLoop] = {}

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self._connections.add(ws)
        self._loops[ws] = asyncio.get_running_loop()
        logger.info("ws 连接建立，当前连接数=%d", len(self._connections))

    def disconnect(self, ws: WebSocket):
        self._connections.discard(ws)
        self._loops.pop(ws, None)
        logger.info("ws 连接断开，当前连接数=%d", len(self._connections))

    def broadcast(self, event: str, payload: dict | None = None):
        """向所有连接广播事件（线程安全，供同步/异步代码调用）。"""
        message = json.dumps({"event": event, "data": payload or {}})
        dead = []
        for ws in list(self._connections):
            loop = self._loops.get(ws)
            if loop is None or loop.is_closed():
                dead.append(ws)
                continue
            # 投递到该连接所属的事件循环里发送
            loop.call_soon_threadsafe(self._safe_send, ws, message)
        for ws in dead:
            self.disconnect(ws)

    def _safe_send(self, ws: WebSocket, message: str):
        """在目标事件循环里执行发送，失败则标记断开。"""
        try:
            asyncio.ensure_future(ws.send_text(message))
        except Exception as e:  # noqa: BLE001
            logger.warning("ws 发送失败: %s", e)
            self.disconnect(ws)


manager = ConnectionManager()


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await manager.connect(ws)
    try:
        while True:
            # 仅作为保活：收到任何客户端消息都忽略（或可做心跳应答）
            await ws.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(ws)
    except Exception:  # noqa: BLE001
        manager.disconnect(ws)
