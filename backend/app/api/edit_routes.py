"""赛题四：人工录入 / 主表直接编辑 / 字段级变更审计 REST 接口。

对应宣讲里对第四赛题的连续追问：数据从哪来（爬虫还是人工录入）、
每条银行和房产信息能不能编辑、编辑入口在哪、列表式查询入口在哪。
列表式查询由 ``GET /banks`` / ``GET /communities`` 提供，本文件补上
「录入 + 编辑 + 看得见的留痕」：

- ``GET  /poi/edit-fields``                 可编辑字段元数据（公开只读）
- ``POST /poi/banks``                       人工录入银行网点
- ``POST /poi/communities``                 人工录入小区
- ``PUT  /poi/banks/{id}``                  直接编辑银行网点
- ``PUT  /poi/communities/{id}``            直接编辑小区
- ``GET  /poi/edits``                       变更审计列表（管理端只读）
- ``GET  /poi/edits/{type}/{id}``           单条 POI 的完整变更历史（管理端只读）

写接口统一走 ``require_admin`` 三态鉴权 + 独立滑动窗口限流；管理端只读的
审计列表与写接口同一套鉴权，避免把操作者备注暴露到公网。字段白名单、
类型转换、区间校验一律在 ``edit_service`` 完成，路由层只负责错误码映射。
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.poi_routes import require_admin
from app.core.database import get_db
from app.core.ratelimit import SlidingWindowLimiter, client_key
from app.services import edit_service

router = APIRouter(prefix="/poi", tags=["edit"])

# 人工编辑是「人点一下改一条」的低频操作，30 次/分钟足够演示，
# 也能挡住脚本批量刷改主表（与抓取 3 次/分钟分开计数，互不影响）。
_EDIT_LIMITER = SlidingWindowLimiter(limit=30, window_seconds=60)


def edit_rate_limit(request: Request) -> None:
    """按客户端 IP 限制人工录入 / 直接编辑频率，返回 429 带 Retry-After。"""
    retry_after = _EDIT_LIMITER.hit(client_key(request))
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=f"编辑过于频繁（{_EDIT_LIMITER.limit} 次/"
                   f"{int(_EDIT_LIMITER.window_seconds)}秒），请 {retry_after} 秒后再试",
            headers={"Retry-After": str(retry_after)},
        )


def _reset_edit_rate_limit() -> None:
    """测试辅助：清空编辑频控窗口。"""
    _EDIT_LIMITER.reset()


class PoiWriteIn(BaseModel):
    """人工录入 / 直接编辑请求体。

    ``fields`` 用「字段名 -> 新值」的开放结构，是为了让界面直接消费
    ``GET /poi/edit-fields`` 的元数据动态渲染：新增字段时前后端都不必
    各改一遍 Pydantic 模型。安全性不依赖这个 dict 的结构，而依赖
    ``edit_service.FIELD_META`` 的显式白名单 + 逐字段类型/区间校验。
    """

    fields: dict = Field(default_factory=dict,
                         description="字段名 -> 新值；字段名须在 /poi/edit-fields 白名单内")
    reason: str = Field("", max_length=300, description="本次修改说明，写入变更审计")
    actor: str = Field("admin", max_length=64, description="操作者显示名（演示用）")


_WRITE_DEPS = [Depends(require_admin), Depends(edit_rate_limit)]


def _run(fn, *args, **kwargs):
    """把服务层的领域异常映射为标准 HTTP 状态码，不返回 200 + error。"""
    try:
        return fn(*args, **kwargs)
    except edit_service.EditValidationError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except edit_service.PoiNotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except edit_service.DuplicatePoi as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.get("/edit-fields", summary="可编辑字段清单与数据来源说明（界面同源）")
def edit_fields():
    """返回两类 POI 的可编辑字段（中文名 / 控件类型 / 必填 / 区间）、数据来源枚举
    与房价三层优先级。

    **公开只读**：前端「人工录入 / 编辑」抽屉由这份元数据动态生成，评委也可
    直接请求本接口核对「哪些字段允许改、改了算什么来源」。主键、poi_id、
    source、price_origin、版本号等内部列一律不在清单内。
    """
    return edit_service.field_schema()


@router.post("/banks", summary="人工录入一条银行网点", dependencies=_WRITE_DEPS)
def create_bank(body: PoiWriteIn, db: Session = Depends(get_db)):
    """管理端直接新建银行网点，``source='manual'``，逐字段写入变更审计。

    必填：``name`` / ``lng`` / ``lat``；其余字段可空。同名同区县的有效网点
    已存在时返回 409，引导调用方去编辑既有记录而不是制造重复数据。
    请求示例：``{"fields": {"name":"招商银行深圳科技园支行","district":"南山区",
    "lng":113.95,"lat":22.54,"phone":"0755-12345678"}, "reason":"现场核实补录"}``
    """
    return _run(edit_service.create_poi, db, "bank", body.fields, body.reason, body.actor)


@router.post("/communities", summary="人工录入一条小区", dependencies=_WRITE_DEPS)
def create_community(body: PoiWriteIn, db: Session = Depends(get_db)):
    """管理端直接新建小区，``source='manual'``，逐字段写入变更审计。

    若填写了 ``avg_price``，该价会被标记为 ``user_verified`` 人工核实价
    （三层优先级最高），不带估算模型的经验波动带，也不会被后续兜底预估
    或合规房价采集覆盖；原始采集凭证仍保留在 ``price_quotes`` 中可追溯。
    """
    return _run(edit_service.create_poi, db, "community", body.fields, body.reason, body.actor)


@router.put("/banks/{bank_id}", summary="直接编辑一条银行网点", dependencies=_WRITE_DEPS)
def update_bank(bank_id: int, body: PoiWriteIn, db: Session = Depends(get_db)):
    """按白名单修改银行网点字段，只记录真正发生变化的字段（改前 → 改后）。

    写一条 ``DataEdit`` 审计与一条 ``DataVersion``，并失效地图缓存，
    保证列表、地图、统计页立刻看到新值。无字段变化时返回空 ``changed``，
    不制造噪声留痕。请求示例：``{"fields":{"business_hours":"09:00-18:00"},
    "reason":"网点公告核实"}``
    """
    return _run(edit_service.update_poi, db, "bank", bank_id, body.fields,
                body.reason, body.actor)


@router.put("/communities/{community_id}", summary="直接编辑一条小区",
            dependencies=_WRITE_DEPS)
def update_community(community_id: int, body: PoiWriteIn,
                     db: Session = Depends(get_db)):
    """按白名单修改小区字段，逐字段留痕并写数据版本。

    特别地，人工改写 ``avg_price`` 会把该行提升为 ``user_verified``，
    清空估算区间并刷新数据期；实采价只保留原始凭证，不覆盖人工核实价。
    """
    return _run(edit_service.update_poi, db, "community", community_id, body.fields,
                body.reason, body.actor)


@router.get("/edits", summary="人工录入 / 直接编辑的字段级变更记录",
            dependencies=[Depends(require_admin)])
def list_edits(
    target_type: str | None = Query(None, description="bank / community"),
    target_id: int | None = Query(None, ge=1, description="只看某条 POI"),
    limit: int = Query(30, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """按时间倒序返回变更审计：谁、何时、把哪个字段从什么改成了什么。

    管理端数据（含操作者备注），与写接口共用三态鉴权：配置了 ADMIN_TOKEN
    时必须带 X-Admin-Token；fail-closed 时匿名不可读。
    """
    if target_type is not None and target_type not in edit_service._MODELS:
        raise HTTPException(status_code=400, detail="target_type 须为 bank / community")
    return {"items": edit_service.list_edits(db, target_type, target_id, limit)}


@router.get("/edits/{target_type}/{target_id}",
            summary="单条 POI 的完整变更历史",
            dependencies=[Depends(require_admin)])
def edit_trace(target_type: str, target_id: int, db: Session = Depends(get_db)):
    """按单条银行 / 小区回看全部人工录入与编辑记录，回答「这条数据怎么来的」。

    与 ``/community/{id}/price-trace`` 互补：那边看合规采集的原始价格凭证，
    这里看人工录入 / 编辑的字段级改动，两者合起来构成完整的数据血缘。
    """
    if target_type not in edit_service._MODELS:
        raise HTTPException(status_code=400, detail="target_type 须为 bank / community")
    return edit_service.edit_trace(db, target_type, target_id)
