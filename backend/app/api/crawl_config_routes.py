"""赛题四：爬虫内容配置的读取与热更新接口。

宣讲追问「爬虫内容能不能配置、能不能手动或自动触发」。此前可配置项只有
「单次任务级」参数（类别 / 范围 / 页数 / 间隔 / 目标页），全部随
``crawl_tasks.config_json`` 落库，改全局护栏只能改 ``.env`` 再重启容器，
评审现场无法演示「界面改配置 → 下一次抓取立即生效」。

本文件把**全局内容配置**升级为「落库 + 热更新」，与 ``crawl_config_service``
配套：

- ``GET  /poi/crawl/config``  公开只读：当前生效值 + 部署默认值 + 可编辑清单
  + 字段元信息 + 部署级锁定项 + 最后更新时间；前端据此渲染表单，不硬编码。
- ``PUT  /poi/crawl/config``  管理写：``require_admin`` 三态鉴权 + 10 次/60 秒
  限流；逐项校验，非法项返回 ``rejected`` 而整体仍 200，避免一条错配置把
  其它合法项一起回滚。

安全边界（与 service 层一致，路由层不重复实现规则）：
- 只能把护栏调得**更保守**——白名单只能收窄为部署级子集、间隔只能更慢、
  页数 / 字节 / 超时只能更小；
- ``allow_local`` / ``*_ENABLED`` / 端口白名单属部署级硬闸门，接口不开放，
  只在 ``deploy_locks`` 里说明「需改 .env 并重启」。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.poi_routes import require_admin
from app.core.database import get_db
from app.core.ratelimit import SlidingWindowLimiter, client_key
from app.services import crawl_config_service as config_service

router = APIRouter(prefix="/poi", tags=["crawl-config"])

#: 配置写入是「人点一下保存」的低频操作；10 次/60 秒足够演示与误点重试，
#: 又能挡住脚本反复写 system_state（与抓取 3 次/分钟分开计数）。
_CONFIG_LIMITER = SlidingWindowLimiter(limit=10, window_seconds=60)


def config_rate_limit(request: Request) -> None:
    """按客户端 IP 限制配置写入频率，返回 429 并带 Retry-After。"""
    retry_after = _CONFIG_LIMITER.hit(client_key(request))
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=(f"配置写入过于频繁（{_CONFIG_LIMITER.limit} 次/"
                    f"{int(_CONFIG_LIMITER.window_seconds)}秒），请 {retry_after} 秒后再试"),
            headers={"Retry-After": str(retry_after)},
        )


def _reset_config_rate_limit() -> None:
    """测试辅助：清空配置写入频控窗口。"""
    _CONFIG_LIMITER.reset()


def _fields_payload() -> dict:
    """把 ``CONFIG_KEYS`` 摊成前端可直接渲染的字段元信息。

    每项含 ``label / unit / type / min / max / description``，前端据 ``type``
    渲染数字框或文本框、据 ``min/max`` 设 HTML 边界，不再自己抄一份规则；
    规则真值仍在 service 层校验，前端边界只是提前拦住明显误填。
    """
    editable = set(config_service.EDITABLE_KEYS)
    return {
        key: {k: v for k, v in meta.items()}
        for key, meta in config_service.CONFIG_KEYS.items() if key in editable
    }


@router.get("/crawl/config", summary="查询爬虫内容配置（公开只读）")
def get_crawl_config(db: Session = Depends(get_db)):
    """当前生效配置：部署默认值 ∪ 库内覆盖，附带部署级锁定项说明。

    ``config`` 是**实际生效**值（含部署级只读项），``defaults`` 是部署默认值，
    ``editable`` 是运营页可改的键，``deploy_locks`` 说明只能改 ``.env`` 的项，
    ``updated_at`` 为最后一次成功写入时间。公开只读，便于评委在无令牌时核对
    「哪些能配、配成了什么、护栏在哪」。
    """
    return {
        "config": config_service.get_config(db),
        "defaults": config_service.deploy_defaults(),
        "editable": list(config_service.EDITABLE_KEYS),
        "fields": _fields_payload(),
        "deploy_locks": dict(config_service.DEPLOY_LOCKS),
        "updated_at": config_service.last_updated_at(db),
        "note": ("配置落库并热更新：下一次调度轮 / 下一次抓取构造合规护栏时即生效，"
                 "无需重启容器；接口只能把护栏调得更保守，部署级锁定项需改 .env。"),
    }


@router.put("/crawl/config", summary="更新爬虫内容配置（热更新，只允许更保守）")
def update_crawl_config(
    payload: dict[str, Any],
    request: Request,
    _: None = Depends(require_admin),
    __rl: None = Depends(config_rate_limit),
    db: Session = Depends(get_db),
):
    """逐项校验后写 ``system_state``（``cfg:`` 前缀），下一次抓取即生效。

    返回最新 ``config`` 与被拒绝项 ``rejected:[{key, reason}]``——非法项
    （越界、试图放宽部署护栏、未知键、部署级锁定项）只进 `rejected`，
    不整体 400，也不影响同批合法项落库。
    """
    config, rejected = config_service.update_config(db, payload)
    return {
        "config": config,
        "rejected": rejected,
        "updated_at": config_service.last_updated_at(db),
        "note": ("已生效于下一次抓取调度轮；rejected 中的项未写入，"
                 "越界 / 放宽部署护栏 / 未知键都会被逐条说明原因。"),
    }
