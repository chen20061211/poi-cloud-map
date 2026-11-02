"""飞书长连接（WebSocket）事件监听。

飞书开放平台推荐使用长连接模式接收事件，无需公网回调地址。
本模块在应用启动时建立长连接，监听消息事件并入库。
"""
import json
import logging
import threading

import lark_oapi as lark
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.message import Message

logger = logging.getLogger("feishu-ws")

# 长连接客户端（全局单例）
_ws_client = None


def _save_message(platform_message_id: str, chat_id: str, sender_id: str, content: str, msg_type: str):
    """将飞书消息写入数据库（复用统一的 messages 表）。"""
    db = SessionLocal()
    try:
        record = Message(
            platform="feishu",
            platform_message_id=platform_message_id,
            platform_conversation_id=chat_id,
            sender_id=sender_id,
            sender_name="",
            type=msg_type if msg_type in ("text", "image", "file") else "text",
            content=content,
            direction="inbound",
            status="received",
            raw={"via": "long_connection"},
        )
        db.add(record)
        db.commit()
        logger.info("飞书消息已入库: %s", platform_message_id)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.error("飞书消息入库失败: %s", e)
    finally:
        db.close()


def _do_message_handler(data: P2ImMessageReceiveV1) -> None:
    """处理收到的消息事件。"""
    msg = data.event.message
    message_id = msg.message_id
    chat_id = msg.chat_id
    sender = msg.sender
    sender_id = (sender.sender_id.open_id if sender and sender.sender_id else "")
    message_type = msg.message_type

    content = ""
    if message_type == "text":
        try:
            content = json.loads(msg.content).get("text", "")
        except Exception:  # noqa: BLE001
            content = msg.content
    else:
        content = f"[{message_type}]"

    _save_message(message_id, chat_id, sender_id, content, message_type)


def _run_ws_client():
    """在独立线程中运行飞书长连接客户端。

    注意：lark-oapi 的 ws.Client.start() 内部会自行创建并管理事件循环
    （等价于 asyncio.run），因此这里直接在新线程里调用即可，不能在外部
    再手动 new_event_loop + run_until_complete，否则会报
    "this event loop is already running"。
    """
    global _ws_client
    event_handler = lark.EventDispatcherHandler.builder("", "").register_p2_im_message_receive_v1(_do_message_handler).build()
    client = lark.ws.Client(
        settings.FEISHU_APP_ID,
        settings.FEISHU_APP_SECRET,
        event_handler=event_handler,
        log_level=lark.LogLevel.INFO,
    )
    _ws_client = client
    logger.info("飞书长连接启动中...")
    try:
        client.start()
    except Exception as e:  # noqa: BLE001
        logger.error("飞书长连接异常退出: %s", e)


def start_feishu_long_connection():
    """启动飞书长连接监听（在独立线程中运行，自带事件循环）。"""
    t = threading.Thread(target=_run_ws_client, daemon=True)
    t.start()
