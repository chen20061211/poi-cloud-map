"""统一消息标准格式定义。

赛题 A 核心要求：将不同平台的消息体映射为内部标准格式。
这里定义各平台消息 → 内部标准消息（UnifiedMessage）的契约。
"""
from enum import Enum
from typing import Optional
from datetime import datetime

from pydantic import BaseModel, Field


class Platform(str, Enum):
    """支持的平台标识。"""
    FEISHU = "feishu"
    WECHAT = "wechat"
    DINGTALK = "dingtalk"


class MessageType(str, Enum):
    """消息类型。"""
    TEXT = "text"
    IMAGE = "image"
    FILE = "file"
    TODO = "todo"  # 待办事项


class MessageDirection(str, Enum):
    """消息方向：inbound=平台进来，outbound=统一入口发出。"""
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class UnifiedMessage(BaseModel):
    """内部标准消息格式：所有平台消息都映射到该结构。"""
    id: Optional[str] = None
    platform: Platform
    platform_message_id: str  # 平台侧原始消息 ID
    platform_conversation_id: str  # 会话/群/用户标识
    sender_id: str
    sender_name: str = ""
    type: MessageType = MessageType.TEXT
    content: str  # 已统一转换后的文本内容
    direction: MessageDirection = MessageDirection.INBOUND
    created_at: datetime = Field(default_factory=datetime.utcnow)
    raw: dict = Field(default_factory=dict)  # 平台原始 payload（可追溯）
