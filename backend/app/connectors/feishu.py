"""飞书连接器：飞书开放平台事件回调 → 统一消息格式。

飞书事件订阅地址：https://open.feishu.cn/document/...
需要开通：im:message 事件、im:message:send 权限。
"""
import httpx

from app.core.config import settings
from app.connectors.base import BaseConnector
from app.schemas.message import UnifiedMessage, Platform, MessageType, MessageDirection


class FeishuConnector(BaseConnector):
    platform = Platform.FEISHU.value

    async def _get_tenant_access_token(self) -> str:
        """获取飞书 tenant_access_token（生产环境应加缓存）。"""
        url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
        async with httpx.AsyncClient() as client:
            resp = await client.post(url, json={
                "app_id": settings.FEISHU_APP_ID,
                "app_secret": settings.FEISHU_APP_SECRET,
            })
            data = resp.json()
            return data.get("tenant_access_token", "")

    def parse_inbound(self, raw: dict) -> UnifiedMessage:
        """解析飞书事件回调。

        飞书事件回调结构：
        {"schema":"2.0","header":{"event_type":"im.message.receive_v1","token":...},
         "event":{"message":{"message_id":...,"chat_id":...,"sender":...,"content":...,"message_type":...}}}
        """
        header = raw.get("header", {})
        event = raw.get("event", {})
        msg = event.get("message", {})

        message_type = msg.get("message_type", "text")
        content = msg.get("content", "")
        # 飞书 content 是 JSON 字符串，这里做一层提取
        if message_type == "text" and content:
            try:
                import json
                content = json.loads(content).get("text", content)
            except Exception:
                pass

        mapped_type = {"text": MessageType.TEXT, "image": MessageType.IMAGE,
                       "file": MessageType.FILE}.get(message_type, MessageType.TEXT)

        return UnifiedMessage(
            platform=Platform.FEISHU,
            platform_message_id=msg.get("message_id", ""),
            platform_conversation_id=msg.get("chat_id", ""),
            sender_id=(msg.get("sender") or {}).get("id", ""),
            sender_name="",
            type=mapped_type,
            content=content,
            direction=MessageDirection.INBOUND,
            raw=raw,
        )

    async def send_message(self, message: UnifiedMessage) -> dict:
        """向飞书发送消息。"""
        token = await self._get_tenant_access_token()
        url = "https://open.feishu.cn/open-apis/im/v1/messages"
        params = {"receive_id_type": "chat_id"}
        payload = {
            "receive_id": message.platform_conversation_id,
            "msg_type": "text",
            "content": '{"text": "%s"}' % message.content,
        }
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient() as client:
            resp = await client.post(url, json=payload, params=params, headers=headers)
            return resp.json()

    def verify_callback(self, raw: dict) -> bool:
        # 飞书 URL 验证：header.token 需等于配置的 verification_token
        token = (raw.get("header") or {}).get("token", "")
        return token == settings.FEISHU_VERIFICATION_TOKEN if settings.FEISHU_VERIFICATION_TOKEN else True
