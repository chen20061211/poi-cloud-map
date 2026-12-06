"""API 共享依赖、鉴权、滑动窗口限流与公共请求/响应模型。"""
import hmac
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.ratelimit import SlidingWindowLimiter, client_key

# 共享的 /poi 路由器：crawl_routes / poi_routes / stats_feedback_routes 各自直接注册
# 原生 APIRoute，避免 FastAPI 新版 include_router 产生的 _IncludedRouter 延迟包装
poi_router = APIRouter(prefix="/poi", tags=["poi"])


# ============ 请求 / 响应模型（Pydantic v2）============
class CorrectionIn(BaseModel):
    """用户提交的纠错 / 补充内容。"""

    target_type: Literal["bank", "community", "new_bank", "new_community"] = "bank"
    target_id: int | None = Field(None, ge=1, description="已有 POI 的主键 id")
    poi_name: str = Field("", max_length=200, description="POI 名称，便于审核人识别")
    field: str = Field("", max_length=64, description="纠错字段，须在白名单内")
    old_value: str = Field("", max_length=2000)
    new_value: str = Field("", max_length=2000)
    note: str = Field("", max_length=500, description="用户补充说明")


class ReviewIn(BaseModel):
    """审核动作。"""

    approve: bool
    reviewer: str = Field("admin", max_length=64)


class BatchReviewIn(BaseModel):
    """批量审核动作（单次最多 50 条）。"""

    ids: list[int] = Field(..., min_length=1, max_length=50, description="待审核的纠错 ID 列表")
    approve: bool
    reviewer: str = Field("admin", max_length=64)


class CancelIn(BaseModel):
    """停止采集的可选请求体。"""

    reason: str = Field("", max_length=500, description="停止原因，写入任务日志")


class ScheduleIn(BaseModel):
    """运营页「自动抓取」开关入参。"""

    enabled: bool


class AskIn(BaseModel):
    """「一句话查」入参：一条中文口语需求。"""

    q: str = Field(..., min_length=1, max_length=120,
                   description="如「南山区均价5万以下、2000年以后的小区，取最便宜的10个」")
    lng: float | None = Field(None, ge=73, le=135,
                              description="用户当前位置经度，与 lat 成对出现")
    lat: float | None = Field(None, ge=3, le=54, description="用户当前位置纬度")
    city: str | None = Field(None, max_length=64,
                             description="当前选中城市（上下文默认作用域，语句显式提及城市时以语句为准）")


class AskInterpreted(BaseModel):
    """系统对这句话的理解：结构化条件 + 人看的标签 + 被忽略条件的说明。"""

    intent: Literal["bank", "community", "both"]
    filters: dict
    chips: list[str]
    notes: list[str]


class AskResults(BaseModel):
    total: int = Field(0, description="满足条件的记录总数（不止当前返回的条数）")
    items: list[dict] = Field(default_factory=list)


class AskOut(BaseModel):
    """一句话查响应：结果 + 这次理解是谁做的、有没有降级。"""

    query: str
    source: Literal["llm", "rules"] = Field(..., description="解析来源：大模型 / 规则引擎")
    degraded: bool = Field(..., description="是否从大模型降级到规则引擎")
    fallback: bool = Field(..., description="是否连条件都没抓到、改走整句关键词检索")
    interpreted: AskInterpreted
    results: AskResults
    result_count: int
    latency_ms: int


class SitePlanFactIn(BaseModel):
    """单个候选选址方案的结构化真实指标（供 AI 研报严格基于事实推理）。"""

    label: str = Field(..., min_length=1, max_length=120)
    kind: Literal["point", "box"] = "point"
    radius: int | None = Field(None, ge=100, le=20000)
    diagnosis_label: str = Field("", max_length=64)
    potential_score: float | None = Field(None, ge=0, le=100)
    bank_count: int = Field(0, ge=0, le=100000)
    brand_count: int = Field(0, ge=0, le=1000)
    community_count: int = Field(0, ge=0, le=100000)
    avg_price: float | None = Field(None, ge=0, le=1_000_000)
    factors: dict | None = None


class SiteReportIn(BaseModel):
    """AI 流式选址研报入参。"""

    mode: Literal["single", "compare"] = "single"
    city: str = Field("", max_length=64)
    plans: list[SitePlanFactIn] = Field(..., min_length=1, max_length=6)
    enable_thinking: bool = Field(False, description="是否开启 DeepSeek 深度思考链（thinking）")
    force_refresh: bool = Field(False, description="跳过版本缓存强制重新生成")


# ============ 管理端三态鉴权 ============
def require_admin(
    x_admin_token: str | None = Header(None, alias="X-Admin-Token"),
    authorization: str | None = Header(None),
):
    """审核与管理接口鉴权（三态：token / locked / demo）。"""
    if settings.ADMIN_TOKEN:
        supplied = x_admin_token or (authorization or "").removeprefix("Bearer ").strip() or None
        if not supplied or not hmac.compare_digest(supplied, settings.ADMIN_TOKEN):
            raise HTTPException(status_code=401, detail="审核令牌无效")
        return
    if not settings.ALLOW_ANONYMOUS_ADMIN:
        raise HTTPException(
            status_code=503,
            detail="服务端未配置审核令牌（ADMIN_TOKEN），已按 fail-closed 禁用匿名审核",
        )


# ============ 限流（进程内滑动窗口）============
_CRAWL_LIMITER = SlidingWindowLimiter(limit=3, window_seconds=60)
_ASK_LIMITER = SlidingWindowLimiter(limit=30, window_seconds=60)
_CORRECTION_LIMITER = SlidingWindowLimiter(limit=10, window_seconds=60)


def crawl_rate_limit(request: Request) -> None:
    """按客户端 IP 限流触发抓取，防止误点 / 恶意请求烧掉高德配额。"""
    retry_after = _CRAWL_LIMITER.hit(client_key(request))
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=f"触发抓取过于频繁（{_CRAWL_LIMITER.limit} 次/"
                   f"{int(_CRAWL_LIMITER.window_seconds)}秒），请 {retry_after} 秒后再试",
            headers={"Retry-After": str(retry_after)},
        )


def ask_rate_limit(request: Request) -> None:
    """按客户端 IP 限流「一句话查」，防止连续点击 / 脚本刷爆大模型额度。"""
    retry_after = _ASK_LIMITER.hit(client_key(request))
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=f"一句话查过于频繁（{_ASK_LIMITER.limit} 次/"
                   f"{int(_ASK_LIMITER.window_seconds)}秒），请 {retry_after} 秒后再试",
            headers={"Retry-After": str(retry_after)},
        )


def correction_rate_limit(request: Request) -> None:
    """按客户端 IP 限流「提交纠错」：接口保持公开，但防刷（10 次/60 秒）。"""
    retry_after = _CORRECTION_LIMITER.hit(client_key(request))
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=f"提交纠错过于频繁（{_CORRECTION_LIMITER.limit} 次/"
                   f"{int(_CORRECTION_LIMITER.window_seconds)}秒），请 {retry_after} 秒后再试",
            headers={"Retry-After": str(retry_after)},
        )


def _reset_crawl_rate_limit() -> None:
    """测试辅助：清空抓取频控窗口。"""
    _CRAWL_LIMITER.reset()


def _reset_ask_rate_limit() -> None:
    """测试辅助：清空一句话查频控窗口。"""
    _ASK_LIMITER.reset()


def _reset_correction_rate_limit() -> None:
    """测试辅助：清空纠错频控窗口。"""
    _CORRECTION_LIMITER.reset()
