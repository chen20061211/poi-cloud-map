"""爬虫内容配置：默认值 / 公开读取 / 鉴权 / 逐项校验 / 热更新生效。

守的是「评审现场能演示界面改配置」这条承诺，以及「接口只能把护栏调得
更保守」这条安全铁律。全部用内存 SQLite，不连 PostgreSQL、不发真实请求。

覆盖点：
1. ``deploy_defaults`` 的键齐全、调度默认 6 小时、价格白名单为空时沿用 POI 白名单；
2. ``GET /crawl/config`` 公开可读，返回 config / defaults / editable / fields /
   deploy_locks / updated_at，且 editable 里每一项都在 fields 里；
3. ``PUT /crawl/config`` 在 fail-closed 下必须 503；配了令牌才放行；
4. 合法项落库、``updated_at`` 写入、下一次 ``GET`` 能读回（热更新的前提）；
5. 越界 / 放宽部署护栏 / 未知键 / 部署级锁定项逐条进 rejected，同批合法项照常落库；
6. 白名单只能收窄为部署级子集，且永不接受 localhost / 内网字面量；
7. 热更新真的影响 ``ComplianceGuard`` 的护栏取值（间隔更大、页数更少）；
8. 配置写入限流 10 次/60 秒，第 11 次 429 且带 Retry-After。
"""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.api import crawl_config_routes as cfg_routes  # noqa: E402
from app.api.crawl_config_routes import router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.services import crawl_config_service as svc  # noqa: E402
from app.services.sources.base import CrawlConfig  # noqa: E402
from app.services.sources.web_crawler import ComplianceGuard  # noqa: E402

import app.models.poi  # noqa: E402,F401  注册模型


@pytest.fixture
def session_factory(monkeypatch):
    """内存 SQLite + 把服务层的 SessionLocal 指到它，模拟「库里有覆盖值」。"""
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True)
    monkeypatch.setattr(svc, "SessionLocal", factory)
    # 清掉拨测缓存，避免上一个用例的「不可达」结论串味
    svc._probe_state.clear()
    yield factory
    svc._probe_state.clear()
    engine.dispose()


@pytest.fixture
def client(session_factory, monkeypatch):
    app = FastAPI()
    app.include_router(router, prefix="/api")

    def override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "")
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", True)
    # 用例默认把部署白名单清空：白名单「只能收窄」的用例自己再设
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOWED_DOMAINS", "")
    monkeypatch.setattr(settings, "PRICE_CRAWL_ALLOWED_DOMAINS", "")
    monkeypatch.setattr(settings, "WEB_CRAWL_MIN_INTERVAL_MS", 1000)
    monkeypatch.setattr(settings, "WEB_CRAWL_MAX_PAGES", 20)
    monkeypatch.setattr(settings, "WEB_CRAWL_MAX_BYTES", 2_000_000)
    monkeypatch.setattr(settings, "WEB_CRAWL_TIMEOUT", 10.0)
    monkeypatch.setattr(settings, "WEB_CRAWL_USER_AGENT", "POIYuntuCrawler/1.0")
    cfg_routes._reset_config_rate_limit()
    with TestClient(app) as c:
        yield c, session_factory
    app.dependency_overrides.clear()


# ============ 默认值 ============
def test_deploy_defaults_cover_every_editable_key():
    defaults = svc.deploy_defaults()
    assert set(svc.CONFIG_KEYS) <= set(defaults), "可编辑键必须都有部署默认值"
    assert defaults["schedule_interval_hours"] == 6.0, "POI 调度默认沿用历史 6 小时"
    assert defaults["min_interval_ms"] >= 500


def test_price_domains_fall_back_to_web_domains(monkeypatch):
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOWED_DOMAINS", "example.com")
    monkeypatch.setattr(settings, "PRICE_CRAWL_ALLOWED_DOMAINS", "")
    assert svc.deploy_defaults()["price_allowed_domains"] == "example.com"

    monkeypatch.setattr(settings, "PRICE_CRAWL_ALLOWED_DOMAINS", "price.example.org")
    assert svc.deploy_defaults()["price_allowed_domains"] == "price.example.org"


def test_deploy_locks_are_not_editable():
    assert not set(svc.DEPLOY_LOCKS) & set(svc.EDITABLE_KEYS), (
        "部署级硬闸门不能出现在可编辑清单里")


# ============ 公开读取 ============
def test_get_config_is_public_and_self_describing(client):
    c, _ = client
    r = c.get("/api/poi/crawl/config")
    assert r.status_code == 200
    body = r.json()
    for key in ("config", "defaults", "editable", "fields", "deploy_locks", "updated_at"):
        assert key in body, f"GET 缺少字段 {key}"
    assert body["updated_at"] is None, "从未写入时 updated_at 应为 null"
    # editable 与 fields 必须一一对应，前端才不用自己抄一份规则
    assert set(body["editable"]) == set(body["fields"])
    for key, meta in body["fields"].items():
        for field in ("label", "unit", "type", "description"):
            assert field in meta, f"{key} 缺少元信息 {field}"
    # 部署级只读项虽然在 config 里能读到，但不能出现在 editable
    assert "allow_local" not in body["editable"]
    assert "allowed_ports" in body["deploy_locks"]


# ============ 鉴权三态 ============
def test_put_config_fails_closed_without_token(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", False)
    r = c.put("/api/poi/crawl/config", json={"max_pages": 5})
    assert r.status_code == 503
    assert "ADMIN_TOKEN" in r.json()["detail"]


def test_put_config_requires_matching_token(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", False)
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "s3cret")
    assert c.put("/api/poi/crawl/config", json={"max_pages": 5}).status_code == 401
    r = c.put("/api/poi/crawl/config", json={"max_pages": 5},
              headers={"X-Admin-Token": "wrong"})
    assert r.status_code == 401
    r = c.put("/api/poi/crawl/config", json={"max_pages": 5},
              headers={"X-Admin-Token": "s3cret"})
    assert r.status_code == 200


# ============ 落库与热更新 ============
def test_put_config_persists_and_is_readable(client):
    c, _ = client
    r = c.put("/api/poi/crawl/config", json={
        "max_pages": 5, "min_interval_ms": 1500,
        "schedule_interval_hours": 12.0,
    })
    assert r.status_code == 200
    assert r.json()["rejected"] == []
    assert r.json()["updated_at"]

    got = c.get("/api/poi/crawl/config").json()
    assert got["config"]["max_pages"] == 5
    assert got["config"]["min_interval_ms"] == 1500
    assert got["config"]["schedule_interval_hours"] == 12.0
    # 服务层的调度读取函数必须跟着变（main.py 的循环就调它）
    assert svc.get_schedule_interval_hours() == 12.0


def test_invalid_items_are_rejected_without_blocking_valid_ones(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(settings, "WEB_CRAWL_MAX_PAGES", 20)
    r = c.put("/api/poi/crawl/config", json={
        "max_pages": 999,        # 超过部署上限 → rejected
        "min_interval_ms": 800,  # 过了静态下限 500，但低于部署下限 1000 → rejected
        "user_agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120",  # 伪装浏览器 → rejected
        "allow_local": True,     # 部署级锁定 → rejected
        "no_such_key": 1,        # 未知键 → rejected
        "timeout": 5.0,          # 合法 → 落库
    })
    assert r.status_code == 200, "非法项不应整体 400"
    rejected = {item["key"]: item["reason"] for item in r.json()["rejected"]}
    assert set(rejected) == {"max_pages", "min_interval_ms", "user_agent",
                             "allow_local", "no_such_key"}
    assert "更少" in rejected["max_pages"]
    assert "更慢" in rejected["min_interval_ms"]
    assert "伪装" in rejected["user_agent"]
    assert "部署级锁定" in rejected["allow_local"]
    assert r.json()["config"]["timeout"] == 5.0, "合法项必须照常生效"


def test_domain_whitelist_can_only_narrow(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOWED_DOMAINS", "example.com,data.example.org")
    # 新增部署未允许的域名 → 拒绝
    r = c.put("/api/poi/crawl/config", json={"web_allowed_domains": "evil.test"})
    assert r.json()["rejected"][0]["key"] == "web_allowed_domains"
    assert "不能新增" in r.json()["rejected"][0]["reason"]
    # 收窄为子集 → 通过
    r = c.put("/api/poi/crawl/config", json={"web_allowed_domains": "data.example.org"})
    assert r.json()["rejected"] == []
    assert r.json()["config"]["web_allowed_domains"] == "data.example.org"


@pytest.mark.parametrize("bad", ["localhost", "127.0.0.1", "10.0.0.1", "2130706433"])
def test_domain_whitelist_rejects_local_literals(client, monkeypatch, bad):
    c, _ = client
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOWED_DOMAINS", "")  # 部署为空时也只能填公网域名
    r = c.put("/api/poi/crawl/config", json={"web_allowed_domains": bad})
    assert r.json()["rejected"][0]["key"] == "web_allowed_domains"
    assert "内网" in r.json()["rejected"][0]["reason"]


def test_user_agent_accepts_project_identity(client):
    c, _ = client
    ua = "POIYuntuCrawler/1.0 (+educational-project; contact: poi-yuntu@example.com)"
    r = c.put("/api/poi/crawl/config", json={"user_agent": ua})
    assert r.json()["rejected"] == []
    assert r.json()["config"]["user_agent"] == ua


def test_schedule_interval_is_clamped_to_sane_range(client, session_factory):
    """库里被写坏（超范围）时读取函数必须夹回 1~168 小时，不能让调度停摆。"""
    from app.models.poi import SystemState

    db = session_factory()
    for value in ("0.1", "999"):
        row = db.get(SystemState, "cfg:schedule_interval_hours")
        if row is None:
            db.add(SystemState(key="cfg:schedule_interval_hours", value=value))
        else:
            row.value = value
        db.commit()
        hours = svc.get_schedule_interval_hours()
        assert 1.0 <= hours <= 168.0
    db.close()


# ============ 热更新影响护栏 ============
def test_guard_reads_hot_overrides_and_stays_conservative(client):
    c, _ = client
    # 把页数调小、间隔调慢（更保守），下一次构造 guard 必须立刻生效
    r = c.put("/api/poi/crawl/config",
              json={"max_pages": 3, "min_interval_ms": 2500})
    assert r.json()["rejected"] == []

    guard = ComplianceGuard(CrawlConfig(source="web", category="bank"))
    assert guard.max_pages == 3, "库内覆盖必须生效（热更新的定义）"
    assert guard.min_interval_ms >= 2500, "间隔只能更慢"

    # 任务参数更大时仍取最保守者：cfg 的 5 页 / 500ms 不得放宽成 5 页
    guard2 = ComplianceGuard(CrawlConfig(source="web", max_pages=5, interval_ms=500))
    assert guard2.max_pages == 3
    assert guard2.min_interval_ms >= 2500


def test_guard_ignores_broken_overrides(client, session_factory):
    """库里写入坏值（类型不对）时 guard 必须回退部署值，绝不因坏数据放宽。"""
    from app.models.poi import SystemState

    db = session_factory()
    db.add(SystemState(key="cfg:max_pages", value="abc"))
    db.add(SystemState(key="cfg:min_interval_ms", value=""))
    db.commit()
    db.close()

    guard = ComplianceGuard(CrawlConfig(source="web", max_pages=20, interval_ms=1000))
    assert guard.max_pages == 20
    assert guard.min_interval_ms >= 1000


# ============ 限流 ============
def test_config_write_rate_limit_returns_429_with_retry_after(client):
    c, _ = client
    last = None
    for _ in range(11):
        last = c.put("/api/poi/crawl/config", json={"max_pages": 4})
    assert last.status_code == 429
    assert "Retry-After" in last.headers
    assert int(last.headers["Retry-After"]) >= 1
