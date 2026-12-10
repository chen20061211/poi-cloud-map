"""敏感信息脱敏工具（高德 Key / 令牌 / 请求 URL）。

设计约束：
- 本模块属于 core 层，**只依赖 config / database / models**，绝不 import
  crawler、poi_service、feedback_service 等业务服务，避免循环依赖。
- 数据库相关的重依赖（SessionLocal、ORM 模型）放在 scrub_stored_secrets()
  内部惰性导入，保证模块被任何层导入时都不会触发建连或循环导入。
- 所有对外函数都不会把异常抛给调用方：脱敏是「防御性」能力，失败时
  宁可返回原值/空结果，也不能让日志/接口/启动流程因此中断。
"""
import re

from app.core.config import settings

_REDACTED = "[REDACTED]"
_AMAP_URL_REDACTED = "[AMAP_URL_REDACTED]"
_BAIDU_URL_REDACTED = "[BAIDU_URL_REDACTED]"
_TIANDITU_URL_REDACTED = "[TIANDITU_URL_REDACTED]"

# 整段高德 / 百度 / 天地图 Web 服务 URL（含 query string）统一替换，避免 key/ak/tk 泄露。
# 匹配到空白或引号/尖括号等 URL 终止符为止。
_AMAP_URL_RE = re.compile(r"https?://restapi\.amap\.com/[^\s\"'<>;)]*")
_BAIDU_URL_RE = re.compile(r"https?://api\.map\.baidu\.com/[^\s\"'<>;)]*")
_TIANDITU_URL_RE = re.compile(r"https?://api\.tianditu\.gov\.cn/[^\s\"'<>;)]*")

# 敏感查询参数名（长名优先，避免 api_key 被 key 误匹配半截）。
# P2-5：llm_api_key / admin_token 也要进表——否则形如
# ``llm_api_key=sk-...`` / ``{"admin_token": "..."}`` 的字面值不会被掩码。
_PARAM_NAMES = (
    "llm_api_key", "admin_token",
    "access_token", "api_key", "apikey", "password", "secret",
    "signature", "token", "key", "sig", "pwd", "ak", "tk",
)
_PARAM_ALT = "|".join(re.escape(n) for n in sorted(_PARAM_NAMES, key=len, reverse=True))
# \b 保证参数名是独立词（不会把 monkey= 当成 key=）；值取到 & 或空白/引号为止。
_SENSITIVE_PARAM_RE = re.compile(r"(?i)\b(" + _PARAM_ALT + r")=([^&\s\"'<>;]+)")

#: 敏感键名（用于 dict 形态：{"token": "xxx"} 里的密钥藏在值里，正则扫不到）
_SENSITIVE_KEYS = {n.lower() for n in _PARAM_NAMES}


def _mask_param(match: re.Match) -> str:
    """保留参数名，仅把值替换成占位符。"""
    return match.group(1) + "=" + _REDACTED


def redact_text(value) -> str:
    """脱敏单段文本：移除配置 Key 字面值、敏感查询参数值、高德 URL。

    返回 str：None -> ""，非字符串先转字符串。处理顺序为
    高德 URL -> 配置 Key 字面值 -> 敏感参数值，确保三者叠加时都能清干净。
    """
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)

    def _apply(raw: str) -> str:
        # 1) 整段高德 / 百度 / 天地图 URL（里面的 key=/ak=/tk= 会随整段一起消失）
        raw = _AMAP_URL_RE.sub(_AMAP_URL_REDACTED, raw)
        raw = _BAIDU_URL_RE.sub(_BAIDU_URL_REDACTED, raw)
        raw = _TIANDITU_URL_RE.sub(_TIANDITU_URL_REDACTED, raw)
        # 2) settings 中的密钥字面值：高德 / 百度 / 天地图 + LLM Key / 管理令牌
        #    （P2-5：后两者此前未掩码，scrub_stored_secrets 走同一函数，同步补齐）
        for secret_val in (
            settings.AMAP_KEY,
            getattr(settings, "BAIDU_MAP_AK", ""),
            getattr(settings, "TIANDITU_TK", ""),
            getattr(settings, "LLM_API_KEY", ""),
            getattr(settings, "ADMIN_TOKEN", ""),
        ):
            if secret_val:
                raw = raw.replace(secret_val, _REDACTED)
        # 3) 其它来源的 key=/token=/api_key= 等敏感参数值
        raw = _SENSITIVE_PARAM_RE.sub(_mask_param, raw)
        return raw

    try:
        return _apply(text)
    except Exception:  # noqa: BLE001
        # 脱敏失败绝不向外抛；返回原文本，由调用方决定是否继续。
        return text


def redact_value(value):
    """递归脱敏 dict / list / tuple 中的字符串，其它类型原样返回。

    除了「值里带 key=xxx」这种形态，还要挡住「键本身就叫 token/api_key」的写法：
    ``{"token": "abc"}`` 里密钥藏在**值**里，光靠正则扫字符串是扫不到的，
    所以对敏感键名单独按白名单掩码（键名相同但值不是标量时继续递归）。
    """
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            key_text = redact_text(k) if isinstance(k, str) else k
            if (
                isinstance(k, str)
                and k.strip().lower() in _SENSITIVE_KEYS
                and isinstance(v, (str, int, float))
                and str(v) not in ("", _REDACTED)
            ):
                out[key_text] = _REDACTED
            else:
                out[key_text] = redact_value(v)
        return out
    if isinstance(value, list):
        return [redact_value(v) for v in value]
    if isinstance(value, tuple):
        return tuple(redact_value(v) for v in value)
    if isinstance(value, str):
        return redact_text(value)
    return value


def scrub_stored_secrets() -> int:
    """清洗历史持久化数据里泄露的高德 Key，返回被修改的记录条数。

    覆盖 crawl_tasks.error（文本）与 data_versions.detail（JSONB）。
    仅在确有变化时 commit；任何异常都吞掉并返回 0，绝不阻断服务启动。
    """
    # 惰性导入：core 模块被导入时不触碰业务/ORM 依赖。
    from app.core.database import SessionLocal
    from app.models.poi import CrawlTask, DataVersion

    changed = 0
    db = None
    try:
        db = SessionLocal()
        for task in db.query(CrawlTask).all():
            cleaned = redact_text(task.error)
            if cleaned != (task.error or ""):
                task.error = cleaned
                changed += 1

        for version in db.query(DataVersion).all():
            original = version.detail or {}
            cleaned = redact_value(original)
            if cleaned != original:
                version.detail = cleaned
                changed += 1

        if changed:
            db.commit()
        else:
            db.rollback()
        return changed
    except Exception:  # noqa: BLE001
        try:
            if db is not None:
                db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return 0
    finally:
        try:
            if db is not None:
                db.close()
        except Exception:  # noqa: BLE001
            pass
