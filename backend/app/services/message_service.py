"""消息服务：核心业务逻辑，实现「接收 → 展示 → 处理 → 发送反馈」闭环。"""
from sqlalchemy.orm import Session

from app.models.message import Message, Reply
from app.schemas.message import UnifiedMessage
from app.connectors import get_connector


def receive_message(db: Session, msg: UnifiedMessage) -> Message:
    """接收平台消息并入库（闭环第一步：消息接收）。"""
    record = Message(
        platform=msg.platform.value,
        platform_message_id=msg.platform_message_id,
        platform_conversation_id=msg.platform_conversation_id,
        sender_id=msg.sender_id,
        sender_name=msg.sender_name,
        type=msg.type.value,
        content=msg.content,
        direction=msg.direction.value,
        status="received",
        raw=msg.raw,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def list_messages(db: Session, platform: str | None = None, status: str | None = None, limit: int = 100):
    """统一展示：查询汇聚后的消息列表。"""
    q = db.query(Message).order_by(Message.created_at.desc())
    if platform:
        q = q.filter(Message.platform == platform)
    if status:
        q = q.filter(Message.status == status)
    return q.limit(limit).all()


async def reply_message(db: Session, message_id: int, content: str) -> Reply:
    """处理并回复某条消息（闭环：处理 → 发送反馈 → 状态回流）。"""
    msg = db.query(Message).filter(Message.id == message_id).first()
    if msg is None:
        raise ValueError(f"message {message_id} not found")

    # 构造回复消息（方向 outbound，目标会话与平台沿用原消息）
    reply_msg = UnifiedMessage(
        platform=msg.platform,
        platform_message_id="",
        platform_conversation_id=msg.platform_conversation_id,
        sender_id=msg.sender_id,
        type="text",
        content=content,
    )

    # 记录回复（先落库，状态 pending）
    reply = Reply(
        message_id=message_id,
        platform=msg.platform,
        platform_conversation_id=msg.platform_conversation_id,
        content=content,
        status="pending",
    )
    db.add(reply)
    db.commit()
    db.refresh(reply)

    # 调用对应平台连接器发送
    try:
        connector = get_connector(msg.platform)
        result = await connector.send_message(reply_msg)
        reply.status = "sent"
        reply.error = ""
        # 状态回流：把原消息标记为已回复
        msg.status = "replied"
    except Exception as e:  # noqa: BLE001
        reply.status = "failed"
        reply.error = str(e)
    db.commit()
    db.refresh(reply)
    return reply
