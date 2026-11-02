"""连接器基类：定义平台接入的统一契约。

每个平台连接器负责两件事：
1. parse_inbound(raw)  —— 把平台回调的原始消息，转换为 UnifiedMessage
2. send_message(...)    —— 把统一入口发出的消息，转换为平台格式并发送
"""
from abc import ABC, abstractmethod

from app.schemas.message import UnifiedMessage


class BaseConnector(ABC):
    platform: str = ""

    @abstractmethod
    def parse_inbound(self, raw: dict) -> UnifiedMessage:
        """将平台原始回调消息转换为内部统一格式。"""
        raise NotImplementedError

    @abstractmethod
    async def send_message(self, message: UnifiedMessage) -> dict:
        """将统一格式消息转换为平台格式并发送，返回平台回执。"""
        raise NotImplementedError

    def verify_callback(self, raw: dict) -> bool:
        """校验回调签名 / 令牌（可选覆写）。"""
        return True
