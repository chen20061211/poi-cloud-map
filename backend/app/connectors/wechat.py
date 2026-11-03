"""微信公众号（测试号）连接器。

公众号消息模型：
- 接收：用户发消息 → 微信服务器 POST XML 到回调地址
- 被动回复：响应回调时返回 XML（5秒内）
- 客服消息：POST 到 cgi-bin/message/custom/send（用户交互后 48 小时内）

赛题 A 闭环：用户发消息 → 解析入库 → 统一入口回复 → 走客服消息接口发回。
"""
import hashlib
import time
import xml.etree.ElementTree as ET

import httpx

from app.core.config import settings
from app.connectors.base import BaseConnector
from app.schemas.message import UnifiedMessage, Platform, MessageType, MessageDirection


class WechatConnector(BaseConnector):
    platform = Platform.WECHAT.value

    def verify_callback(self, raw: dict) -> bool:
        """微信服务器配置时的 GET 验证：校验 signature。"""
        signature = raw.get("signature", "")
        timestamp = raw.get("timestamp", "")
        nonce = raw.get("nonce", "")
        token = settings.WECHAT_TOKEN
        tmp_list = sorted([token, timestamp, nonce])
        tmp_str = "".join(tmp_list)
        return hashlib.sha1(tmp_str.encode("utf-8")).hexdigest() == signature

    def parse_inbound(self, raw: dict) -> UnifiedMessage:
        """解析微信 XML 消息为统一格式。raw 为已解析的 dict（含 xml 字段）。"""
        xml_text = raw.get("xml", "") or raw.get("body", "")
        root = ET.fromstring(xml_text) if xml_text else None
        if root is None:
            raise ValueError("empty wechat message")

        def g(tag):
            node = root.find(tag)
            return node.text if node is not None else ""

        msg_type = g("MsgType")
        content = g("Content")
        if msg_type == "image":
            content = f"[图片] {g('PicUrl')}"

        mapped_type = {"text": MessageType.TEXT, "image": MessageType.IMAGE}.get(msg_type, MessageType.TEXT)

        return UnifiedMessage(
            platform=Platform.WECHAT,
            platform_message_id=g("MsgId"),
            platform_conversation_id=g("FromUserName"),  # 用户 openid 作为会话标识
            sender_id=g("FromUserName"),
            sender_name="",
            type=mapped_type,
            content=content,
            direction=MessageDirection.INBOUND,
            raw={"xml": xml_text, "to_user_name": g("ToUserName")},  # 保存公众号原始ID，供被动回复用
        )

    async def _get_access_token(self) -> str:
        url = "https://api.weixin.qq.com/cgi-bin/token"
        params = {
            "grant_type": "client_credential",
            "appid": settings.WECHAT_APP_ID,
            "secret": settings.WECHAT_APP_SECRET,
        }
        async with httpx.AsyncClient() as client:
            resp = await client.get(url, params=params)
            data = resp.json()
            return data.get("access_token", "")

    async def fetch_user_nickname(self, openid: str) -> str:
        """查询微信用户昵称（测试号可返回昵称，但无头像）。

        用 openid 调用户信息接口拿 nickname；失败/拿不到时返回空字符串，
        由前端降级显示「微信用户 + ID 尾号」。
        """
        if not openid:
            return ""
        try:
            token = await self._get_access_token()
            if not token:
                return ""
            url = "https://api.weixin.qq.com/cgi-bin/user/info"
            params = {"access_token": token, "openid": openid, "lang": "zh_CN"}
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, params=params)
                data = resp.json()
            # 无 errcode 字段表示成功；有 errcode 说明查询失败（如未关注）
            if "errcode" in data:
                return ""
            return data.get("nickname", "") or ""
        except Exception:  # noqa: BLE001
            return ""

    async def send_message(self, message: UnifiedMessage) -> dict:
        """通过客服消息接口向用户回复。"""
        token = await self._get_access_token()
        url = "https://api.weixin.qq.com/cgi-bin/message/custom/send"
        params = {"access_token": token}
        payload = {
            "touser": message.platform_conversation_id,
            "msgtype": "text",
            "text": {"content": message.content},
        }
        async with httpx.AsyncClient() as client:
            resp = await client.post(url, json=payload, params=params)
            return resp.json()

    def build_passive_reply(self, openid: str, content: str, to_user_name: str = "") -> str:
        """构造被动回复 XML（用于收到消息时 5 秒内直接回一句确认）。

        被动回复的 FromUserName 必须是公众号原始ID（即收到的消息里的 ToUserName，
        形如 gh_xxx），ToUserName 是用户 openid，两者互换。
        """
        to_user = openid
        from_user = to_user_name or settings.WECHAT_APP_ID or "gh_test"
        create_time = int(time.time())
        return (
            "<xml>"
            f"<ToUserName><![CDATA[{to_user}]]></ToUserName>"
            f"<FromUserName><![CDATA[{from_user}]]></FromUserName>"
            f"<CreateTime>{create_time}</CreateTime>"
            "<MsgType><![CDATA[text]]></MsgType>"
            f"<Content><![CDATA[{content}]]></Content>"
            "</xml>"
        )
