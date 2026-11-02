"""数据模型：消息与处理状态。"""
from datetime import datetime

from sqlalchemy import Column, String, Text, DateTime, Enum, Integer
from sqlalchemy.dialects.postgresql import JSONB

from app.core.database import Base


class Message(Base):
    """统一消息表：存储各平台汇聚来的消息。"""
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    platform = Column(String(20), nullable=False, index=True)  # feishu / wechat / dingtalk
    platform_message_id = Column(String(128), nullable=False)
    platform_conversation_id = Column(String(128), nullable=False, index=True)
    sender_id = Column(String(128), nullable=False)
    sender_name = Column(String(128), default="")
    type = Column(String(20), default="text")
    content = Column(Text, default="")
    direction = Column(String(10), default="inbound")  # inbound / outbound
    status = Column(String(20), default="received", index=True)  # received / replied / pending
    created_at = Column(DateTime, default=datetime.utcnow)
    raw = Column(JSONB, default=dict)  # 平台原始消息，用于追溯

    class Config:
        unique_together = ("platform", "platform_message_id")


class Reply(Base):
    """回复记录表：记录统一入口发出的回复及状态回流。"""
    __tablename__ = "replies"

    id = Column(Integer, primary_key=True, autoincrement=True)
    message_id = Column(Integer, nullable=False, index=True)  # 关联 messages.id
    platform = Column(String(20), nullable=False)
    platform_conversation_id = Column(String(128), nullable=False)
    content = Column(Text, default="")
    status = Column(String(20), default="pending")  # pending / sent / failed
    error = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    sent_at = Column(DateTime, nullable=True)
