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
    # 仅为向后兼容保留：服务端不信任客户端提交的 reviewer（见 admin_actor），
    # 审核人一律取鉴权结果派生的标识；传任意值都会被服务端覆盖。
    reviewer: str = Field("admin", max_length=64, description="已废弃：服务端忽略，以鉴权结果为准")


class BatchReviewIn(BaseModel):
    """批量审核动作（单次最多 50 条）。"""

    ids: list[int] = Field(..., min_length=1, max_length=50, description="待审核的纠错 ID 列表")
    approve: bool
    # 与 ReviewIn.reviewer 同理：仅兼容保留，服务端忽略。
    reviewer: str = Field("admin", max_length=64, description="已废弃：服务端忽略，以鉴权结果为准")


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
    engine: Literal["auto", "rules"] = Field(
        "auto",
        description="解析引擎：auto（DeepSeek 优先并异常降级本地规则）| rules（强制仅本地规则，零数据外发）",
    )


class AskInterpreted(BaseModel):
    """系统对这句话的理解：结构化条件 + 人看的标签 + 被忽略条件的说明。"""

    intent: Literal["bank", "community", "both"]
    filters: dict
    chips: list[str]
    notes: list[str]


class AskResults(BaseModel):
    total: int = Field(0, description="满足条件的记录总数（不止当前返回的条数）")
    items: list[dict] = Field(default_factory=list)
    # P2-8：空间模式（按坐标半径过滤/按距离排序）下 total 是 500 条候选池
    # 内的半径命中数；候选池取满且列表侧仍有更多匹配时 total 只是下界，
    # 此时为 True。非空间模式恒为 False。
    total_is_lower_bound: bool = Field(
        False, description="空间模式下 total 是否只是下界（候选池 500 条已取满）")


class AskOut(BaseModel):
    """一句话查响应：结果 + 这次理解是谁做的、有没有降级 + 在线/AI 扩展。"""

    query: str
    source: Literal["llm", "rules"] = Field(..., description="解析来源：大模型 / 规则引擎")
    degraded: bool = Field(..., description="是否从大模型降级到规则引擎")
    fallback: bool = Field(..., description="是否连条件都没抓到、改走整句关键词检索")
    result_source: Literal["local", "online", "ai_only"] = Field(
        "local",
        description="结果来源：local（本地数据库）/ online（在线地图实时检索）/ ai_only（AI 知识参考）",
    )
    ai_answer: str | None = Field(
        None,
        description="非本地或本地无匹配时由大模型生成的参考摘要（明确标注非本地实测数据）",
    )
    interpreted: AskInterpreted
    results: AskResults
    result_count: int
    latency_ms: int


class SitePlanFactIn(BaseModel):
    """单个候选选址方案的结构化真实指标（供 AI 研报严格基于事实推理）。

    坐标字段（P1-5）：``kind="point"`` 时传 ``lng/lat``，``kind="box"``
    时传 ``min_lng/min_lat/max_lng/max_lat``，服务端按坐标重算
    ``bank_count/brand_count/community_count/avg_price``（复用
    ``assess_site_point`` / ``points_in_bounds``），客户端上报的数字
    会被重算值覆盖。未传坐标时沿用客户端上报值，但研报会明确标注
    “未经服务端复核”，且缓存键包含复核标记——伪造数字无法冒充实测
    数据，也无法污染已复核方案的缓存。
    """

    label: str = Field(..., min_length=1, max_length=120)
    kind: Literal["point", "box"] = "point"
    radius: int | None = Field(None, ge=100, le=20000)
    lng: float | None = Field(None, ge=73, le=135, description="选点经度（point 方案）")
    lat: float | None = Field(None, ge=3, le=54, description="选点纬度（point 方案）")
    min_lng: float | None = Field(None, ge=73, le=135, description="框选西经（box 方案）")
    min_lat: float | None = Field(None, ge=3, le=54, description="框选南纬（box 方案）")
    max_lng: float | None = Field(None, ge=73, le=135, description="框选东经（box 方案）")
    max_lat: float | None = Field(None, ge=3, le=54, description="框选北纬（box 方案）")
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
def admin_actor() -> str:
    """服务端派生的操作者标识：编辑 / 审核留痕的 actor/reviewer 一律取该值。

    客户端提交的 ``actor`` / ``reviewer`` 字段只为向后兼容保留在 API 里，
    服务端一律忽略、不写入审计记录——单令牌体系下无法区分“哪个管理员”，
    冒充他人之名写审计是伪造留痕。令牌模式下记 ``admin``；匿名演示模式
    （未配令牌且 ``ALLOW_ANONYMOUS_ADMIN=true``）下如实记 ``anonymous``，
    不冒充已鉴权管理员。
    """
    return "admin" if settings.admin_tokens else "anonymous"


def require_admin(
    x_admin_token: str | None = Header(None, alias="X-Admin-Token"),
    authorization: str | None = Header(None),
):
    """审核与管理接口鉴权（三态：token / locked / demo）。

    S3 轮换：``ADMIN_TOKEN`` 可为逗号分隔的令牌列表（新令牌在首位），
    列表中任意一个均有效；从列表里删掉旧令牌并重启即完成吊销。
    """
    tokens = settings.admin_tokens
    if tokens:
        supplied = x_admin_token or (authorization or "").removeprefix("Bearer ").strip() or None
        if not supplied or not any(hmac.compare_digest(supplied, t) for t in tokens):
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
# S4：AI 研报与一句话查此前共用 _ASK_LIMITER（30 次/分钟/IP），一次研报
# 就能把 ask 的桶打满。研报是流式 LLM 调用（900–1800 tokens/次），单
# 独给它一个更紧的桶（10 次/分钟/IP），两边互不饿死。
_SITE_REPORT_LIMITER = SlidingWindowLimiter(limit=10, window_seconds=60)
_CORRECTION_LIMITER = SlidingWindowLimiter(limit=10, window_seconds=60)
# S4：公开只读端点此前无后端限流，全靠 nginx 20r/s/IP 粗粒度兜底。
# 300 次/分钟/IP（≈5 次/秒持续）远高于正常浏览（地图拖动、统计页切城
# 一次约 10 个请求），只挡脚本全量扫库；导出是 1 万行重查询，单独给
# 20 次/分钟/IP。三个桶都按 client_key 计，与抓取/ask 同一口径。
_PUBLIC_READ_LIMITER = SlidingWindowLimiter(limit=300, window_seconds=60)
_EXPORT_LIMITER = SlidingWindowLimiter(limit=20, window_seconds=60)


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


def site_report_rate_limit(request: Request) -> None:
    """按客户端 IP 限流 AI 选址研报（独立于一句话查的桶，见 _SITE_REPORT_LIMITER）。"""
    retry_after = _SITE_REPORT_LIMITER.hit(client_key(request))
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=f"AI 研报过于频繁（{_SITE_REPORT_LIMITER.limit} 次/"
                   f"{int(_SITE_REPORT_LIMITER.window_seconds)}秒），请 {retry_after} 秒后再试",
            headers={"Retry-After": str(retry_after)},
        )


def public_read_rate_limit(request: Request) -> None:
    """按客户端 IP 限流公开只读重查询（/poi/map、/poi/bounds、/poi/stats/*）。

    正常浏览远低于该阈值；命中时返回 429 + Retry-After，前端按已有
    429 文案展示即可，不会静默丢数据。
    """
    retry_after = _PUBLIC_READ_LIMITER.hit(client_key(request))
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=f"查询过于频繁（{_PUBLIC_READ_LIMITER.limit} 次/"
                   f"{int(_PUBLIC_READ_LIMITER.window_seconds)}秒），请 {retry_after} 秒后再试",
            headers={"Retry-After": str(retry_after)},
        )


def export_rate_limit(request: Request) -> None:
    """按客户端 IP 限流 CSV 导出（单次最多 1 万行，属重查询，见 _EXPORT_LIMITER）。"""
    retry_after = _EXPORT_LIMITER.hit(client_key(request))
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=f"导出过于频繁（{_EXPORT_LIMITER.limit} 次/"
                   f"{int(_EXPORT_LIMITER.window_seconds)}秒），请 {retry_after} 秒后再试",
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


def _reset_site_report_rate_limit() -> None:
    """测试辅助：清空 AI 研报频控窗口。"""
    _SITE_REPORT_LIMITER.reset()


def _reset_public_read_rate_limit() -> None:
    """测试辅助：清空公开只读频控窗口。"""
    _PUBLIC_READ_LIMITER.reset()


def _reset_export_rate_limit() -> None:
    """测试辅助：清空 CSV 导出频控窗口。"""
    _EXPORT_LIMITER.reset()


def _reset_crawl_rate_limit() -> None:
    """测试辅助：清空抓取频控窗口。"""
    _CRAWL_LIMITER.reset()


def _reset_ask_rate_limit() -> None:
    """测试辅助：清空一句话查频控窗口。"""
    _ASK_LIMITER.reset()


def _reset_correction_rate_limit() -> None:
    """测试辅助：清空纠错频控窗口。"""
    _CORRECTION_LIMITER.reset()
