"""连接器注册表：根据平台名获取对应连接器。"""
from app.connectors.base import BaseConnector
from app.connectors.feishu import FeishuConnector
from app.connectors.wechat import WechatConnector


_CONNECTORS = {
    FeishuConnector.platform: FeishuConnector(),
    WechatConnector.platform: WechatConnector(),
}


def get_connector(platform: str) -> BaseConnector:
    conn = _CONNECTORS.get(platform)
    if conn is None:
        raise ValueError(f"unsupported platform: {platform}")
    return conn
