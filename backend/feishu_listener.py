"""飞书长连接独立监听进程。

飞书 lark-oapi 的 ws.Client.start() 内部依赖 asyncio 事件循环，且是阻塞式调用。
若放在 FastAPI/uvicorn 的事件循环里会报 "this event loop is already running"。
因此将长连接作为【独立进程】运行：本脚本由 docker-compose 中的 feishu-listener
服务直接执行（干净的主进程环境），拥有独立事件循环，稳定收发飞书事件。

在 docker-compose.yml 中，feishu-listener 服务复用 backend 镜像，通过
command 覆盖为 `python feishu_listener.py` 来启动本脚本。
"""
import json
import logging
import sys

import httpx
import lark_oapi as lark
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1

from app.core.config import settings
from app.core.database import SessionLocal, Base, engine
from app.models.message import Message

logging.basicConfig(level=logging.INFO, stream=sys.stdout)
logger = logging.getLogger("feishu-listener")


def _ensure_tables():
    """确保数据库表已创建（与主应用一致）。"""
    Base.metadata.create_all(bind=engine)


def _fetch_feishu_username(open_id: str) -> str:
    """查询飞书发送者的真实姓名（需通讯录只读权限 contact:user.base:readonly）。

    用 open_id 直接查通讯录用户信息，返回 display name（中文名）。
    权限未开通 / 查不到 / 接口异常时，返回空字符串，由前端降级显示匿名 ID。
    """
    if not open_id:
        return ""
    try:
        token = _get_tenant_access_token()
        if not token:
            return ""
        url = "https://open.feishu.cn/open-apis/contact/v3/users/" + open_id
        headers = {"Authorization": f"Bearer {token}"}
        resp = httpx.get(url, headers=headers, params={"user_id_type": "open_id"}, timeout=5.0)
        data = resp.json()
        if data.get("code") != 0:
            logger.warning("查询飞书用户姓名失败（code=%s, msg=%s），降级显示匿名 ID", data.get("code"), data.get("msg"))
            return ""
        user = data.get("data", {}).get("user", {}) or {}
        return user.get("name", "") or ""
    except Exception as e:  # noqa: BLE001
        logger.warning("查询飞书用户姓名异常（降级显示匿名 ID）: %s", e)
        return ""


def _get_tenant_access_token() -> str:
    """获取飞书 tenant_access_token（与 FeishuConnector 一致，listener 独立进程内联一份）。"""
    try:
        url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
        resp = httpx.post(url, json={
            "app_id": settings.FEISHU_APP_ID,
            "app_secret": settings.FEISHU_APP_SECRET,
        }, timeout=5.0)
        data = resp.json()
        return data.get("tenant_access_token", "")
    except Exception as e:  # noqa: BLE001
        logger.warning("获取飞书 tenant_access_token 失败: %s", e)
        return ""


def _save_message(platform_message_id: str, chat_id: str, sender_id: str, content: str, msg_type: str, sender_name: str = ""):
    db = SessionLocal()
    try:
        record = Message(
            platform="feishu",
            platform_message_id=platform_message_id,
            platform_conversation_id=chat_id,
            sender_id=sender_id,
            sender_name=sender_name,
            type=msg_type if msg_type in ("text", "image", "file") else "text",
            content=content,
            direction="inbound",
            status="received",
            raw={"via": "long_connection"},
        )
        db.add(record)
        db.commit()
        logger.info("飞书消息已入库: %s", platform_message_id)
        _notify_backend_new_message()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.error("飞书消息入库失败: %s", e)
    finally:
        db.close()


def _notify_backend_new_message():
    """入库成功后通知 backend 广播 WebSocket（跨进程触发前端实时刷新）。

    独立进程无法直接访问 backend 进程内的 WebSocket 连接池，
    故通过 backend 的内部接口 /api/internal/notify 转发信号。
    失败不影响消息入库（实时推送是增强能力，降级为前端轮询）。
    """
    try:
        httpx.post(
            "http://backend:8000/api/internal/notify",
            json={"key": settings.SECRET_KEY, "event": "new_message", "data": {"platform": "feishu"}},
            timeout=3.0,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("通知 backend 广播失败（降级为前端轮询）: %s", e)


def _do_message_handler(data: P2ImMessageReceiveV1) -> None:
    msg = data.event.message
    message_id = msg.message_id
    chat_id = msg.chat_id
    # sender 在 event 顶层（EventSender），而非 message（EventMessage）内
    sender = data.event.sender
    sender_id = ""
    if sender and sender.sender_id:
        sender_id = sender.sender_id.open_id or sender.sender_id.user_id or sender.sender_id.union_id or ""

    message_type = msg.message_type

    content = ""
    if message_type == "text":
        try:
            content = json.loads(msg.content).get("text", "")
        except Exception:  # noqa: BLE001
            content = msg.content
    else:
        content = f"[{message_type}]"

    # 尝试拿发送者真实姓名（失败降级为匿名 ID，不阻塞消息入库）
    sender_name = _fetch_feishu_username(sender_id)

    _save_message(message_id, chat_id, sender_id, content, message_type, sender_name)


def main():
    _ensure_tables()
    logger.info("飞书长连接监听进程启动，App ID: %s", settings.FEISHU_APP_ID)
    event_handler = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(_do_message_handler)
        .build()
    )
    client = lark.ws.Client(
        settings.FEISHU_APP_ID,
        settings.FEISHU_APP_SECRET,
        event_handler=event_handler,
        log_level=lark.LogLevel.INFO,
    )
    # 阻塞运行，直到进程结束
    client.start()


if __name__ == "__main__":
    main()
