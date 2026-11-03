"""统一消息管理平台 API 路由。"""
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.connectors import get_connector
from app.api.ws import manager
from app.services import ai_reply, message_service

router = APIRouter()


@router.get("/health")
def health():
    return {"status": "ok", "app": "message-hub", "ai_enabled": bool(settings.LLM_API_KEY)}


# ============ 飞书回调 ============
@router.post("/webhook/feishu")
async def feishu_webhook(payload: dict, db: Session = Depends(get_db)):
    """飞书事件回调入口。"""
    conn = get_connector("feishu")

    # URL 验证（首次配置时飞书会发 challenge）
    if payload.get("type") == "url_verification":
        return {"challenge": payload.get("challenge", "")}

    # 校验令牌
    if not conn.verify_callback(payload):
        return Response(status_code=401)

    msg = conn.parse_inbound(payload)
    message_service.receive_message(db, msg)
    return {"code": 0}


# ============ 微信回调 ============
@router.get("/webhook/wechat")
async def wechat_verify(signature: str, timestamp: str, nonce: str, echostr: str = ""):
    """微信服务器配置校验（GET）。"""
    conn = get_connector("wechat")
    ok = conn.verify_callback({"signature": signature, "timestamp": timestamp, "nonce": nonce})
    return PlainTextResponse(echostr if ok else "verify failed")


@router.post("/webhook/wechat")
async def wechat_webhook(request: Request, db: Session = Depends(get_db)):
    """微信消息回调（POST，XML body）。"""
    conn = get_connector("wechat")
    # 用 Request 对象读取原始 XML body
    xml_text = (await request.body()).decode("utf-8")
    msg = conn.parse_inbound({"xml": xml_text})
    record = message_service.receive_message(db, msg)
    manager.broadcast("new_message", {"platform": msg.platform.value})

    # 异步补查用户昵称并回填（不阻塞被动回复；测试号可拿昵称，无头像）
    if record and not record.sender_name:
        try:
            nickname = await conn.fetch_user_nickname(msg.sender_id)
            if nickname:
                record.sender_name = nickname
                db.commit()
        except Exception:  # noqa: BLE001
            pass

    # 被动回复：5 秒内回一句确认，让用户知道已收到
    reply_xml = conn.build_passive_reply(
        msg.platform_conversation_id,
        "已收到，将在统一入口处理",
        to_user_name=msg.raw.get("to_user_name", ""),
    )
    return Response(content=reply_xml, media_type="application/xml")


# ============ 统一入口（前端调用）============
@router.get("/messages")
def list_messages(
    platform: str | None = Query(None),
    status: str | None = Query(None),
    db: Session = Depends(get_db),
):
    """统一展示：消息列表。"""
    items = message_service.list_messages(db, platform=platform, status=status)
    return {
        "total": len(items),
        "items": [
            {
                "id": m.id,
                "platform": m.platform,
                "sender_name": m.sender_name,
                "sender_id": m.sender_id,
                "type": m.type,
                "content": m.content,
                "status": m.status,
                # created_at 存储为 naive UTC，输出时显式声明 Z（ISO8601 UTC），
                # 否则前端会按本地时区解释导致时间偏差
                "created_at": m.created_at.isoformat() + "Z",
            }
            for m in items
        ],
    }


@router.post("/messages/{message_id}/reply")
async def reply(message_id: int, body: dict, db: Session = Depends(get_db)):
    """处理并回复某条消息（闭环核心）。"""
    content = body.get("content", "")
    reply_record = await message_service.reply_message(db, message_id, content)
    return {
        "id": reply_record.id,
        "status": reply_record.status,
        "error": reply_record.error,
    }


# ============ 智能辅助回复 ============
@router.post("/messages/{message_id}/suggest")
async def suggest(message_id: int, db: Session = Depends(get_db)):
    """AI 生成回复建议（辅助处理，发送前仍需人工确认）。"""
    if not settings.LLM_API_KEY:
        return {"enabled": False, "error": "未配置大模型 API Key（服务器 .env 中设置 LLM_API_KEY）"}
    try:
        suggestion = await ai_reply.suggest_reply(db, message_id)
        return {"enabled": True, "suggestion": suggestion}
    except Exception as e:  # noqa: BLE001
        return {"enabled": True, "error": f"AI 建议生成失败：{e}"}


# ============ 内部通知（供独立进程飞书 listener 触发实时推送）============
@router.post("/internal/notify")
async def internal_notify(body: dict):
    """feishu-listener 独立进程入库后调用，触发前端 WebSocket 广播。

    仅转发一个「有新消息」信号，不做敏感操作；key 校验防止公网被随意调用。
    """
    secret = body.get("key", "")
    if secret != settings.SECRET_KEY:
        return Response(status_code=403)
    event = body.get("event", "new_message")
    manager.broadcast(event, body.get("data", {}))
    return {"ok": True}
