"""智能辅助回复：调用大模型（OpenAI 兼容接口）为收到的消息生成建议回复。

设计约束：
- 按需生成（用户点击时才调用），不做后台预生成，控制成本
- 带同一发送者的最近会话上下文，保证回复连贯
- 失败时抛出明确异常，由路由层转为业务错误返回
"""
from datetime import datetime

import httpx
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.message import Message, Reply

TIMEOUT = httpx.Timeout(30.0, connect=5.0)

SYSTEM_PROMPT = """你是多平台统一消息管理系统的智能客服助手，帮助客服人员快速回复来自飞书、微信公众号等平台的消息。
根据消息内容和会话上下文，生成一条回复建议。
要求：
- 直接输出回复内容本身，不要任何解释、前缀、引号或"好的，这是建议"之类的话
- 1~2 句话，简短自然，礼貌专业
- 如果对方的问题不明确，可以礼貌地请对方补充说明
- 使用中文回复"""


def _build_context(db: Session, msg: Message) -> str:
    """拼接同一会话的最近上下文（对方消息 + 我方回复混排，正序，最多 6 条）。

    通过 Reply.message_id 关联回 messages，把「对方发来的消息」和「我方回复」
    按时间正序混排，给大模型一个连贯的对话脉络。
    """
    # 我方已发出的回复
    replies = (
        db.query(Reply)
        .filter(
            Reply.platform == msg.platform,
            Reply.platform_conversation_id == msg.platform_conversation_id,
        )
        .order_by(Reply.id.asc())
        .limit(6)
        .all()
    )
    # 关联的对方原始消息
    reply_msg_ids = [r.message_id for r in replies]
    related_msgs = []
    if reply_msg_ids:
        related_msgs = (
            db.query(Message)
            .filter(Message.id.in_(reply_msg_ids))
            .all()
        )
    msg_by_id = {m.id: m for m in related_msgs}

    # 组装成 (时间, 角色, 内容) 时间线并排序
    timeline = []
    for r in replies:
        src = msg_by_id.get(r.message_id)
        if src is not None:
            timeline.append((src.created_at or datetime.min, "用户", src.content))
        timeline.append((r.created_at or datetime.min, "客服", r.content))

    if not timeline:
        return "（无历史会话）"

    timeline.sort(key=lambda x: x[0])
    lines = [f"{role}：{content}" for _, role, content in timeline]
    return "\n".join(lines)


async def suggest_reply(db: Session, message_id: int) -> str:
    """为指定消息生成 AI 回复建议。"""
    msg = db.query(Message).filter(Message.id == message_id).first()
    if msg is None:
        raise ValueError(f"message {message_id} not found")

    context = _build_context(db, msg)
    user_prompt = (
        f"平台：{msg.platform}\n"
        f"发送者：{msg.sender_name or msg.sender_id or '未知用户'}\n"
        f"最近会话：\n{context}\n\n"
        f"对方最新消息：「{msg.content}」\n\n"
        f"请生成回复建议。"
    )

    payload = {
        "model": settings.LLM_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": 200,
        "temperature": 0.7,
    }
    headers = {
        "Authorization": f"Bearer {settings.LLM_API_KEY}",
        "Content-Type": "application/json",
    }
    url = settings.LLM_BASE_URL.rstrip("/") + "/chat/completions"

    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        resp = await client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        suggestion = data["choices"][0]["message"]["content"].strip()

    if not suggestion:
        raise RuntimeError("模型返回了空内容")
    return suggestion
