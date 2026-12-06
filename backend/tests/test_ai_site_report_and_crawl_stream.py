"""AI 选址流式研报（DeepSeek SSE + 思考链 + 缓存 + 规则降级）与灵动岛采集流回归测试。"""
from __future__ import annotations

import json
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.api.deps import _reset_ask_rate_limit  # noqa: E402
from app.api.poi_routes import router as poi_router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.models.poi import CrawlTask  # noqa: E402
from app.services import site_report_service  # noqa: E402


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    cur_event = "message"
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(":"):
            continue
        if line.startswith("event:"):
            cur_event = line[6:].strip()
        elif line.startswith("data:"):
            events.append((cur_event, json.loads(line[5:].strip())))
    return events


@pytest.fixture()
def client_and_db():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, future=True)

    app = FastAPI()
    app.include_router(poi_router, prefix="/api")

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    site_report_service.invalidate_report_cache()
    _reset_ask_rate_limit()

    with TestClient(app) as c:
        yield c, SessionLocal

    site_report_service.invalidate_report_cache()
    _reset_ask_rate_limit()


_SAMPLE_PLAN = {
    "label": "南山科技园东片区",
    "kind": "point",
    "radius": 1000,
    "diagnosis_label": "高潜低饱和片区",
    "potential_score": 82,
    "bank_count": 3,
    "brand_count": 2,
    "community_count": 14,
    "avg_price": 86000,
    "factors": {"supply": 88, "price": 84, "competition": 70},
}

_SECOND_PLAN = {
    "label": "福田中心区南",
    "kind": "box",
    "diagnosis_label": "竞对密集区",
    "potential_score": 58,
    "bank_count": 12,
    "brand_count": 8,
    "community_count": 10,
    "avg_price": 92000,
    "factors": {"supply": 42, "price": 90, "competition": 35},
}


def test_site_report_offline_rules_and_cache(client_and_db, monkeypatch):
    client, _ = client_and_db
    monkeypatch.setattr(settings, "LLM_API_KEY", "")

    payload = {
        "mode": "compare",
        "city": "深圳市",
        "plans": [_SAMPLE_PLAN, _SECOND_PLAN],
        "enable_thinking": False,
    }
    r1 = client.post("/api/poi/ai/site-report/stream", json=payload)
    assert r1.status_code == 200
    assert "text/event-stream" in r1.headers["content-type"]

    ev1 = _parse_sse(r1.text)
    meta1 = next(d for e, d in ev1 if e == "meta")
    done1 = next(d for e, d in ev1 if e == "done")
    text1 = "".join(d["delta"] for e, d in ev1 if e == "delta")

    assert meta1["source"] == "rules"
    assert meta1["cached"] is False
    assert done1["degraded"] is False
    assert "【核心结论】" in text1
    assert "南山科技园东片区" in text1

    # 同参数二次请求应命中版本指纹缓存
    r2 = client.post("/api/poi/ai/site-report/stream", json=payload)
    assert r2.status_code == 200
    ev2 = _parse_sse(r2.text)
    done2 = next(d for e, d in ev2 if e == "done")
    assert done2["cached"] is True

    # force_refresh=True 强制绕过缓存
    r3 = client.post(
        "/api/poi/ai/site-report/stream",
        json={**payload, "force_refresh": True},
    )
    ev3 = _parse_sse(r3.text)
    done3 = next(d for e, d in ev3 if e == "done")
    assert done3["cached"] is False


def test_site_report_deepseek_streaming_with_thinking(client_and_db, monkeypatch):
    client, _ = client_and_db
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-test-dummy")
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setattr(settings, "LLM_MODEL", "deepseek-v4-pro")

    class _FakeResp:
        def raise_for_status(self):
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_lines(self):
            chunks = [
                {"choices": [{"delta": {"reasoning_content": "先核对小区与银行供需比..."}}]},
                {"choices": [{"delta": {"content": "【核心结论】\n首选南山科技园东片区。"}}]},
                {"choices": [{"delta": {"content": "\n【落地建议】\n建议布设智慧社区支行。"}}]},
            ]
            for c in chunks:
                yield f"data: {json.dumps(c, ensure_ascii=False)}"
            yield "data: [DONE]"

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, *args, **kwargs):
            return _FakeResp()

    monkeypatch.setattr(site_report_service.httpx, "AsyncClient", _FakeAsyncClient)

    r = client.post(
        "/api/poi/ai/site-report/stream",
        json={
            "mode": "single",
            "city": "深圳市",
            "plans": [_SAMPLE_PLAN],
            "enable_thinking": True,
        },
    )
    assert r.status_code == 200
    ev = _parse_sse(r.text)
    thinking = "".join(d["delta"] for e, d in ev if e == "thinking")
    content = "".join(d["delta"] for e, d in ev if e == "delta")
    done = next(d for e, d in ev if e == "done")

    assert "供需比" in thinking
    assert "首选南山科技园东片区" in content
    assert done["source"] == "llm"
    assert done["degraded"] is False


def test_site_report_degrades_gracefully_on_llm_error(client_and_db, monkeypatch):
    client, _ = client_and_db
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-test-dummy")

    class _BoomClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, *args, **kwargs):
            raise RuntimeError("network timeout")

    monkeypatch.setattr(site_report_service.httpx, "AsyncClient", _BoomClient)

    r = client.post(
        "/api/poi/ai/site-report/stream",
        json={"mode": "single", "city": "深圳市", "plans": [_SAMPLE_PLAN]},
    )
    assert r.status_code == 200
    ev = _parse_sse(r.text)
    done = next(d for e, d in ev if e == "done")
    content = "".join(d["delta"] for e, d in ev if e == "delta")
    assert done["source"] == "rules"
    assert done["degraded"] is True
    assert "【核心结论】" in content


def test_crawl_stream_requires_admin_and_pushes_tasks(client_and_db, monkeypatch):
    client, SessionLocal = client_and_db
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "secret-tok")
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", False)

    # 无令牌拒绝 401
    r_unauth = client.get("/api/poi/crawl/stream?max_seconds=3&poll_interval=0.2")
    assert r_unauth.status_code == 401

    with SessionLocal() as db:
        db.add(CrawlTask(
            category="bank", city="深圳市", status="running",
            progress=42, current_step="第 2/5 页", source="web",
        ))
        db.commit()

    r_ok = client.get(
        "/api/poi/crawl/stream?max_seconds=3&poll_interval=0.2",
        headers={"X-Admin-Token": "secret-tok"},
    )
    assert r_ok.status_code == 200
    assert "text/event-stream" in r_ok.headers["content-type"]
    ev = _parse_sse(r_ok.text)
    assert any(e == "tasks" for e, _ in ev)
    first_tasks = next(d["items"] for e, d in ev if e == "tasks")
    assert len(first_tasks) == 1
    assert first_tasks[0]["progress"] == 42
    assert first_tasks[0]["current_step"] == "第 2/5 页"
