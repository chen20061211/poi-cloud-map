"""AI 辅助纠错审核服务（可选能力，默认降级为规则引擎）。

设计目标
--------
1. **服务于业务闭环**：用户提交纠错后，系统先给出一条可解释的审核建议，
   管理员在「数据运营」页据此决定通过/拒绝，减少人工核对成本。
2. **零依赖可运行**：比赛要求纯净服务器「零依赖启动」。本模块在
   ``LLM_API_KEY`` 为空、网络不通、超时或返回异常时，自动降级为本地规则引擎，
   **主流程绝不因 AI 失败而中断**，也不需要评委准备任何大模型账号。
3. **可复现可说明**：所用服务、调用方式、集成位置在 docs/项目文档.md
   「AI 服务集成说明」一节完整记录。

集成位置
--------
``feedback_service.submit_correction()`` → ``assess_correction()``
→ 结果写入 ``corrections.ai_suggestion`` → 审核队列接口 → 前端 AdminView 展示。

调用方式
--------
OpenAI 兼容的 ``POST {LLM_BASE_URL}/chat/completions``（同步 httpx.Client，
超时由 LLM_TIMEOUT 控制），默认指向 DeepSeek，可换任意兼容服务。
"""
from __future__ import annotations

import logging
import re

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

# 允许被用户纠错修改的字段白名单。
# 安全要点：绝不允许改 id / poi_id / version_id / created_at / 内部状态，
# 否则攻击者可通过纠错接口篡改主键、伪造来源或破坏增量去重。
EDITABLE_FIELDS: dict[str, set[str]] = {
    "bank": {
        "name", "address", "district", "phone", "bank_type",
        "service_type", "business_hours", "lng", "lat", "is_active",
    },
    "community": {
        "name", "address", "district", "built_year", "avg_price",
        "property_fee", "lng", "lat", "is_active",
    },
}

# 数值型字段的合理区间（顺带防止离谱值污染统计图表）
NUMERIC_RANGES: dict[str, tuple[float, float]] = {
    "avg_price": (0, 1_000_000),
    "property_fee": (0, 100),
    "built_year": (1900, 2100),
    "lng": (73, 135),
    "lat": (3, 54),
}

_PHONE_RE = re.compile(r"^(?:0\d{2,3}-?\d{7,8}|1[3-9]\d{9})(?:[;,]\s*\S+)*$")

_LLM_SYSTEM_PROMPT = (
    "你是 POI（银行网点/小区）数据审核助手。用户会提交一条字段纠错，"
    "请只输出一句 25~60 字的中文审核建议：先说「建议通过」或「建议人工复核」或「建议拒绝」，"
    "再简述理由（关注格式是否合法、数值是否合理、是否存在明显篡改）。"
    "不要输出 JSON、不要换行、不要复述输入。"
)


def _rule_assess(target_type: str, field: str, old_value: str,
                 new_value: str, note: str = "") -> dict:
    """本地规则引擎：无需网络与密钥，给出可解释的降级建议。"""
    checks: list[str] = []
    risk = "low"

    allowed = EDITABLE_FIELDS.get(target_type, set())
    if target_type not in EDITABLE_FIELDS:
        return {
            "suggestion": "规则引擎：目标类型不在白名单内，建议拒绝（仅支持 bank / community 纠错）。",
            "source": "rules", "risk": "high", "checks": ["target_type 非法"],
        }
    if field not in allowed:
        return {
            "suggestion": f"规则引擎：字段 {field} 不在可纠错白名单内，建议拒绝（禁止修改主键/版本/内部字段）。",
            "source": "rules", "risk": "high", "checks": ["字段越权"],
        }
    checks.append("字段在白名单内")

    if not str(new_value).strip():
        return {
            "suggestion": "规则引擎：新值为空，建议拒绝；若确需清空该字段请联系管理员。",
            "source": "rules", "risk": "medium", "checks": checks + ["新值为空"],
        }
    if str(old_value).strip() == str(new_value).strip():
        return {
            "suggestion": "规则引擎：新旧值相同，纠错无实际变更，建议拒绝。",
            "source": "rules", "risk": "medium", "checks": checks + ["新旧值相同"],
        }
    checks.append("新旧值存在差异")

    if field == "phone" and not _PHONE_RE.match(str(new_value).strip()):
        risk = "medium"
        checks.append("电话格式疑似异常")
        suggestion = "规则引擎：电话格式疑似不合法（期望 0755-12345678 或 11 位手机号），建议人工复核。"
    elif field in NUMERIC_RANGES:
        lo, hi = NUMERIC_RANGES[field]
        try:
            num = float(new_value)
            if not (lo <= num <= hi):
                raise ValueError
            checks.append(f"数值在合理区间 [{lo}, {hi}]")
            suggestion = "规则引擎：格式与数值区间校验通过，建议核对后通过。"
        except (ValueError, TypeError):
            risk = "high"
            checks.append("数值非法或越界")
            suggestion = f"规则引擎：{field} 不是合法数值或超出合理区间 [{lo}, {hi}]，建议拒绝。"
    elif len(str(new_value)) > 500:
        risk = "medium"
        checks.append("文本过长")
        suggestion = "规则引擎：新值过长（>500 字），疑似误粘贴，建议人工复核。"
    else:
        checks.append("格式校验通过")
        suggestion = "规则引擎：格式校验通过且新旧值有差异，建议核对后通过。"

    if note.strip():
        checks.append("已附用户说明")
    return {"suggestion": suggestion, "source": "rules", "risk": risk, "checks": checks}


def _llm_assess(target_type: str, field: str, old_value: str,
                new_value: str, note: str) -> dict | None:
    """调用 OpenAI 兼容大模型；任何异常都返回 None，由调用方降级。"""
    base = settings.LLM_BASE_URL.rstrip("/")
    payload = {
        "model": settings.LLM_MODEL,
        "messages": [
            {"role": "system", "content": _LLM_SYSTEM_PROMPT},
            {"role": "user", "content": (
                f"数据类型：{target_type}\n纠错字段：{field}\n"
                f"原值：{old_value or '（空）'}\n新值：{new_value}\n"
                f"用户说明：{note or '（无）'}"
            )},
        ],
        "temperature": 0.1,
        "max_tokens": settings.LLM_MAX_TOKENS,
        "stream": False,
    }
    # DeepSeek-V4 系列默认开启 thinking，思考链先占用 token 预算，会让正式回答
    # 的 content 变成空字符串，进而被误判为「调用失败」并降级。显式关闭；
    # 换用不支持该字段的 OpenAI 兼容服务时设 LLM_DISABLE_THINKING=false 即可。
    if settings.LLM_DISABLE_THINKING:
        payload["thinking"] = {"type": "disabled"}
    with httpx.Client(timeout=settings.LLM_TIMEOUT) as client:
        resp = client.post(
            f"{base}/chat/completions",
            headers={
                "Authorization": f"Bearer {settings.LLM_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        resp.raise_for_status()
        content = (resp.json()["choices"][0]["message"]["content"] or "").strip()
    if not content:
        return None
    # 防止模型输出超长内容撑爆审核页
    return {"suggestion": content[:300], "source": "llm", "risk": "review",
            "checks": ["大模型语义审核"]}


def assess_correction(target_type: str, field: str, old_value: str,
                      new_value: str, note: str = "") -> dict:
    """对外唯一入口：有 Key 走大模型，失败/未配置一律降级为规则引擎。

    返回 ``{"suggestion": str, "source": "llm"|"rules", "risk": str, "checks": list}``。
    该函数**不允许抛异常**，以保证纠错主流程永远可用。
    """
    if not settings.LLM_API_KEY:
        return _rule_assess(target_type, field, old_value, new_value, note)
    try:
        result = _llm_assess(target_type, field, old_value, new_value, note)
        if result:
            return result
        logger.warning("AI 审核返回空内容，降级为规则引擎")
    except Exception as e:  # noqa: BLE001
        logger.warning("AI 审核不可用，降级为规则引擎：%s", e)

    fallback = _rule_assess(target_type, field, old_value, new_value, note)
    fallback["degraded"] = True
    return fallback


def format_suggestion(result: dict) -> str:
    """把审核结果压成一个可直接展示/持久化的中文字符串。"""
    label = "大模型" if result["source"] == "llm" else "规则引擎"
    suffix = "（AI 服务不可用，已自动降级）" if result.get("degraded") else ""
    return f"[{label}] {result['suggestion']}{suffix}"
