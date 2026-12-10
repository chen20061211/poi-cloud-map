"""合同/安全修复回归（final，S1–S5 + P2 合同 7 项）。

与 test_backend_audit_fixes.py 的分工：那边守 P0/P1 修复，这边守
Wave 2 合同与安全项——CSV 前导空白绕过、SSRF 二次解析钉选、
actor/reviewer 服务端派生、ask/研报限流分桶、公开只读限流、
闭环逐字段口径、令牌轮换、S1/S2 配置默认值。
"""
from __future__ import annotations

import asyncio
import socket
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.api.deps as deps  # noqa: E402
from app.api.deps import _reset_ask_rate_limit, _reset_site_report_rate_limit  # noqa: E402
from app.api.edit_routes import router as edit_router  # noqa: E402
from app.api.poi_routes import router as poi_router  # noqa: E402
from app.api.price_routes import router as price_router  # noqa: E402
from app.core.config import Settings, settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.core.ratelimit import SlidingWindowLimiter  # noqa: E402
from app.models.poi import Community, Correction, DataVersion  # noqa: E402
from app.api.price_routes import _csv_cell  # noqa: E402
from app.services import site_report_service  # noqa: E402
from app.services.quality_service import closed_loop_metrics  # noqa: E402
from app.services.sources.base import CrawlConfig  # noqa: E402
from app.services.sources.web_crawler import ComplianceError, ComplianceGuard  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]


def _factory():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)


@pytest.fixture()
def client_and_db(monkeypatch):
    """挂 poi_router（含 map/stats/ask/研报/纠错审核）的最小应用。"""
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", True)
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "")
    factory = _factory()
    app = FastAPI()
    app.include_router(poi_router, prefix="/api")
    app.include_router(price_router, prefix="/api")
    app.include_router(edit_router, prefix="/api")

    def _override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    site_report_service.invalidate_report_cache()
    _reset_ask_rate_limit()
    _reset_site_report_rate_limit()
    with TestClient(app) as c:
        yield c, factory
    site_report_service.invalidate_report_cache()
    _reset_ask_rate_limit()
    _reset_site_report_rate_limit()


# ==================== CSV _csv_cell：前导空白绕过 ====================
@pytest.mark.parametrize("value", [
    " =2+2", "  =HYPERLINK(\"http://x\")", "\t=1+1", "   +86", " -1",
    " \n@SUM(A1)", " \r=cmd",
])
def test_csv_cell_quotes_formula_after_leading_whitespace(value):
    assert _csv_cell(value).startswith("'"), value


@pytest.mark.parametrize("value", [
    "正常名称", " 正常名称", "=2+2", "+86", "@SUM(A1)", "\t起点", " 123",
])
def test_csv_cell_keeps_previous_behaviour(value):
    out = _csv_cell(value)
    if value.lstrip(" \t\r\n")[:1] in ("=", "+", "-", "@") or value[:1] in ("\t", "\r"):
        assert out.startswith("'")
    else:
        assert out == value


# ==================== SSRF：二次解析钉选 ====================
@pytest.fixture()
def guard(monkeypatch):
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOWED_DOMAINS", "example.com")
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOW_LOCAL", False)
    monkeypatch.setattr(settings, "WEB_CRAWL_ALLOWED_PORTS", "80,443")
    return ComplianceGuard(CrawlConfig(source="web", category="bank"))


def _fake_dns(monkeypatch, ip: str):
    def _fake_getaddrinfo(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
    monkeypatch.setattr(
        "app.services.sources.web_crawler.socket.getaddrinfo", _fake_getaddrinfo)


def test_ssrf_revalidation_rejects_dns_rebind(guard, monkeypatch):
    """预检解析到公网 IP、发请求前被重绑到 127.0.0.1 时必须拒绝。"""
    _fake_dns(monkeypatch, "93.184.216.34")
    assert guard.check("http://example.com/page") == "http"
    _fake_dns(monkeypatch, "127.0.0.1")
    with pytest.raises(ComplianceError, match="二次解析"):
        guard._revalidate("http://example.com/page")


def test_ssrf_fetch_revalidates_before_request(guard, monkeypatch):
    """fetch() 发请求前同样比对，命中重绑时不发出 HTTP 请求。"""
    _fake_dns(monkeypatch, "93.184.216.34")
    assert guard.check("http://example.com/page") == "http"
    _fake_dns(monkeypatch, "127.0.0.1")

    class _ExplodingClient:
        async def get(self, *a, **kw):
            raise AssertionError("重绑后不应发出 HTTP 请求")

    with pytest.raises(ComplianceError, match="二次解析"):
        asyncio.run(guard.fetch("http://example.com/page", _ExplodingClient()))


def test_ssrf_fetch_passes_when_dns_unchanged(guard, monkeypatch):
    """二次解析一致时正常放行（不误伤正常抓取）。"""
    _fake_dns(monkeypatch, "93.184.216.34")
    assert guard.check("http://example.com/page") == "http"

    class _FakeResp:
        is_redirect = False
        status_code = 200
        headers = {"content-type": "text/html"}
        content = b"<html></html>"
        text = "<html></html>"

    class _FakeClient:
        async def get(self, *a, **kw):
            return _FakeResp()

    assert asyncio.run(guard.fetch("http://example.com/page", _FakeClient())) == "<html></html>"


# ==================== actor/reviewer：服务端派生 ====================
def test_admin_actor_ignores_client_reviewer(client_and_db, monkeypatch):
    """审核请求体里写 reviewer=mallory，落库必须是服务端派生的 anonymous。"""
    client, factory = client_and_db
    db = factory()
    poi = Community(poi_id="B0TEST", name="测试花园", lng=114.0, lat=22.6,
                    city="深圳", district="南山区", avg_price=50000.0)
    db.add(poi)
    db.commit()
    c = Correction(target_type="community", target_id=poi.id, poi_name="测试花园",
                   field="built_year", old_value="2005", new_value="2010",
                   status="pending")
    db.add(c)
    db.commit()
    cid = c.id
    db.close()
    r = client.post(f"/api/poi/corrections/{cid}/review",
                    json={"approve": True, "reviewer": "mallory"})
    assert r.status_code == 200, r.text
    db = factory()
    assert db.get(Correction, cid).reviewer == "anonymous"
    db.close()


def test_admin_token_rotation_accepts_old_and_new(client_and_db, monkeypatch):
    """ADMIN_TOKEN=新,旧 时新旧令牌都放行；陌生令牌 401。"""
    client, _ = client_and_db
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "tok-new,tok-old")
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", False)
    assert client.get("/api/poi/crawl/tasks",
                      headers={"X-Admin-Token": "tok-old"}).status_code == 200
    assert client.get("/api/poi/crawl/tasks",
                      headers={"X-Admin-Token": "tok-new"}).status_code == 200
    assert client.get("/api/poi/crawl/tasks",
                      headers={"X-Admin-Token": "tok-evil"}).status_code == 401
    # 轮换完成、旧令牌从列表删掉后，旧令牌即失效（= 吊销）。
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "tok-new")
    assert client.get("/api/poi/crawl/tasks",
                      headers={"X-Admin-Token": "tok-old"}).status_code == 401


def test_admin_tokens_property_parses_list(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", " a ,b,a, ")
    assert Settings().admin_tokens == ["a", "b"]
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    assert Settings().admin_tokens == []


def test_edit_actor_ignores_client_value(client_and_db):
    """人工录入 actor=mallory，审计里必须是服务端派生的 anonymous。"""
    client, factory = client_and_db
    r = client.post("/api/poi/banks", json={
        "fields": {"name": "测试银行", "lng": 114.05, "lat": 22.54,
                   "district": "南山区"},
        "reason": "t", "actor": "mallory"})
    assert r.status_code == 200, r.text
    items = client.get("/api/poi/edits").json()["items"]
    assert items and items[0]["actor"] == "anonymous"


# ==================== ask / 研报限流分桶 ====================
def test_ask_and_site_report_have_separate_buckets(client_and_db):
    """ask 打满 30 次/分钟后研报仍放行；研报打满 10 次后 ask 仍放行。"""
    client, _ = client_and_db
    for _ in range(30):
        r = client.post("/api/poi/ask", json={"q": "南山区的小区"})
        assert r.status_code == 200, r.text
    assert client.post("/api/poi/ask", json={"q": "南山区的小区"}).status_code == 429
    payload = {"mode": "single", "city": "深圳",
               "plans": [{"label": "A", "kind": "point", "lng": 114.05,
                          "lat": 22.54, "radius": 1000}]}
    r = client.post("/api/poi/ai/site-report/stream", json=payload)
    assert r.status_code == 200, r.text  # 研报桶未被 ask 耗尽
    _reset_ask_rate_limit()
    for _ in range(9):  # 已有 1 次，再补 9 次打满 10 次/分钟
        assert client.post("/api/poi/ai/site-report/stream",
                           json=payload).status_code == 200
    assert client.post("/api/poi/ai/site-report/stream",
                       json=payload).status_code == 429
    assert client.post("/api/poi/ask", json={"q": "南山区的小区"}).status_code == 200


# ==================== S4：公开只读 / 导出限流 ====================
def test_public_read_limiter_blocks_map_after_threshold(client_and_db, monkeypatch):
    client, _ = client_and_db
    monkeypatch.setattr(deps, "_PUBLIC_READ_LIMITER",
                        SlidingWindowLimiter(limit=2, window_seconds=60))
    assert client.get("/api/poi/map").status_code == 200
    assert client.get("/api/poi/map").status_code == 200
    assert client.get("/api/poi/map").status_code == 429
    # 同一桶也覆盖 stats
    assert client.get("/api/poi/stats/bank-density").status_code == 429


def test_export_limiter_blocks_csv_after_threshold(client_and_db, monkeypatch):
    client, _ = client_and_db
    monkeypatch.setattr(deps, "_EXPORT_LIMITER",
                        SlidingWindowLimiter(limit=1, window_seconds=60))
    assert client.get("/api/poi/export/banks.csv").status_code == 200
    assert client.get("/api/poi/export/banks.csv").status_code == 429


# ==================== S5：闭环逐字段口径 ====================
def test_closed_loop_scope_detail_labels_corrections_as_full_db():
    """Correction 表无 city 列：传 city 时 corrections 仍为全库且如实标注；
    data_versions 有 city 列：传 city 时只计该城市。"""
    factory = _factory()
    db = factory()
    db.add(Correction(target_type="bank", target_id=1, poi_name="X",
                      field="phone", old_value="", new_value="1",
                      status="approved"))
    db.add(DataVersion(source="amap", category="bank", city="深圳",
                       keyword="k", record_count=1))
    db.add(DataVersion(source="amap", category="bank", city="广州",
                       keyword="k", record_count=1))
    db.commit()
    out = closed_loop_metrics(db, city="深圳")
    assert out["provenance"]["data_version_count"] == 1
    assert "全库" in out["scope_detail"]["corrections"]
    assert "深圳" in out["scope_detail"]["data_versions"]
    assert "全库" in out["scope_detail"]["corrections"]
    out_all = closed_loop_metrics(db)
    assert out_all["provenance"]["data_version_count"] == 2
    assert out_all["scope_detail"]["data_versions"].startswith("全库")
    db.close()


# ==================== S1 / S2：配置默认值 ====================
def test_trust_proxy_headers_defaults_to_false(monkeypatch):
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    assert Settings().TRUST_PROXY_HEADERS is False


def test_compose_has_no_weak_postgres_fallback():
    text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "${POSTGRES_PASSWORD:-postgres}" not in text
    assert "${POSTGRES_PASSWORD:?" in text  # 未设置时 fail-fast，不静默弱口令


def test_env_example_has_no_weak_postgres_password():
    values = {}
    for line in (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.startswith("POSTGRES_PASSWORD="):
            values["pw"] = line.split("=", 1)[1].strip()
    assert values.get("pw") == "", "示例里的弱口令 postgres 必须清空，改由部署时显式设置"
