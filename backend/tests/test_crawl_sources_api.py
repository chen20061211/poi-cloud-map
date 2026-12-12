"""采集管理接口的路由级回归（数据源清单 / 可配置触发 / 进度详情 / 自动开关）。

只挂 POI 路由的轻量 FastAPI 应用 + 内存 SQLite，不触发 main.py 的建表与
调度器，因此不依赖线上 PostgreSQL，CI 里可毫秒级复现。
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.api.poi_routes as routes  # noqa: E402
from app.api.poi_routes import router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.models.poi import CrawlTask  # noqa: E402
from app.services import crawler  # noqa: E402

import app.models.poi  # noqa: E402,F401


@pytest.fixture
def client(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True)

    app = FastAPI()
    app.include_router(router, prefix="/api")

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    # 本地演示态：无令牌 + 放行匿名，聚焦路由行为而非鉴权三态
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "")
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", True)
    monkeypatch.setattr(crawler, "SessionLocal", factory)
    routes._reset_crawl_rate_limit()
    with TestClient(app) as c:
        yield c, factory
    app.dependency_overrides.clear()


def _seed_task(factory, **kwargs):
    db = factory()
    try:
        task = CrawlTask(
            category="bank", city="深圳", district="", keyword="",
            trigger_type="manual", status="done", source="web",
            source_label="网页爬虫（合规）", progress=100,
            current_step="抓取完成", total_count=5, new_count=5, error="",
            items_json=json.dumps(["招商银行深圳科技园支行"], ensure_ascii=False),
            log_json=json.dumps(["[10:00:00] 合规预检通过"], ensure_ascii=False),
            config_json=json.dumps({"source": "web", "max_pages": 5}),
            **kwargs,
        )
        db.add(task)
        db.flush()
        task_id = task.id
        db.commit()
        return task_id
    finally:
        db.close()


def test_sources_endpoint_declares_four_sources_and_compliance(client):
    c, _ = client
    resp = c.get("/api/poi/crawl/sources")
    assert resp.status_code == 200
    data = resp.json()
    assert [x["key"] for x in data["items"]] == ["amap", "baidu", "tianditu", "osm", "web", "seed", "manual"]
    assert data["default"] == "web"
    web = next(x for x in data["items"] if x["key"] == "web")
    assert web["kind"] == "web_crawler"
    assert any("robots" in line for line in web["compliance"])
    assert any("白名单" in line for line in web["compliance"])


def test_trigger_rejects_unknown_source(client):
    c, _ = client
    resp = c.post("/api/poi/crawl", params={"source": "evil"})
    assert resp.status_code == 400
    assert "未知数据源" in resp.json()["detail"]


def test_trigger_explains_manual_source_uses_review_queue(client):
    c, _ = client
    resp = c.post("/api/poi/crawl", params={"source": "manual"})
    assert resp.status_code == 400
    assert "纠错" in resp.json()["detail"]


def test_trigger_rejects_targets_on_non_web_source(client):
    c, _ = client
    resp = c.post("/api/poi/crawl", params={
        "source": "seed", "targets": "https://a.example.com/banks",
    })
    assert resp.status_code == 400
    assert "targets" in resp.json()["detail"]


def test_trigger_passes_full_config_to_engine(client, monkeypatch):
    c, _ = client
    captured = {}

    def fake_run(category, city=None, district=None, keyword=None,
                 trigger_type="manual", source="amap", max_pages=20,
                 interval_ms=1000, targets=None, deep=False):
        captured.update(
            category=category, city=city, district=district, keyword=keyword,
            trigger_type=trigger_type, source=source, max_pages=max_pages,
            interval_ms=interval_ms, targets=targets, deep=deep,
        )
        return 77

    monkeypatch.setattr(crawler, "run_crawl", fake_run)
    resp = c.post("/api/poi/crawl", params={
        "category": "community", "source": "web", "city": "深圳",
        "district": "南山区", "keyword": "花园", "max_pages": 7,
        "interval_ms": 1500, "deep": "true",
        "targets": "https://a.example.com/1;https://a.example.com/2",
    })
    assert resp.status_code == 200
    assert resp.json() == {"task_id": 77, "status": "started", "source": "web"}
    assert captured["category"] == "community"
    assert captured["source"] == "web"
    assert captured["max_pages"] == 7
    assert captured["interval_ms"] == 1500
    assert captured["deep"] is True
    assert captured["targets"] == ["https://a.example.com/1", "https://a.example.com/2"]


def test_trigger_maps_busy_to_409(client, monkeypatch):
    c, _ = client

    def busy(*_args, **_kwargs):
        raise crawler.CrawlBusy("抓取槽位已满")

    monkeypatch.setattr(crawler, "run_crawl", busy)
    resp = c.post("/api/poi/crawl", params={"source": "web"})
    assert resp.status_code == 409


def test_task_list_exposes_source_and_progress_without_logs(client):
    c, factory = client
    _seed_task(factory)
    resp = c.get("/api/poi/crawl/tasks")
    assert resp.status_code == 200
    item = resp.json()["items"][0]
    assert item["source"] == "web"
    assert item["source_label"] == "网页爬虫（合规）"
    assert item["progress"] == 100
    assert "logs" not in item and "items" not in item


def test_task_detail_exposes_logs_items_and_config(client):
    c, factory = client
    task_id = _seed_task(factory)
    resp = c.get(f"/api/poi/crawl/tasks/{task_id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["progress"] == 100
    assert data["current_step"] == "抓取完成"
    assert data["items"] == ["招商银行深圳科技园支行"]
    assert "合规预检" in data["logs"][0]
    assert data["config"]["source"] == "web"


def test_task_detail_missing_returns_404(client):
    c, _ = client
    resp = c.get("/api/poi/crawl/tasks/99999")
    assert resp.status_code == 404


def test_schedule_get_and_put(client, monkeypatch):
    """PUT 回显生效值，而不是「刚写入的值」。

    回归背景：曾经 PUT 返回 set_schedule_enabled() 的入参，而 get 读的是
    「.env 硬闸门 + 库内覆盖」的生效值。当 .env 里 SCHEDULE_CRAWL_ENABLED=false
    时，运营页会显示「已开启」而调度器根本不动——假成功比明确失败更难排查。
    """
    c, _ = client
    # 真实场景：.env 的硬闸门是 false，界面开关写了也生效不了
    monkeypatch.setattr(settings, "SCHEDULE_CRAWL_ENABLED", False)
    monkeypatch.setattr(crawler, "get_schedule_enabled", lambda: False)
    monkeypatch.setattr(crawler, "set_schedule_enabled", lambda value: value)
    assert c.get("/api/poi/crawl/schedule").json()["enabled"] is False
    resp = c.put("/api/poi/crawl/schedule", json={"enabled": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["requested"] is True        # 本次请求想设的值已落库
    assert body["enabled"] is False         # 但生效值仍是被闸门挡住的 False
    assert body["env_blocked"] is True      # 明确告知「被 .env 挡住」
    assert "SCHEDULE_CRAWL_ENABLED" in (body.get("detail") or "")
    assert body["interval_hours"] == 6


def test_schedule_put_reports_enabled_when_gate_open(client, monkeypatch):
    """闸门打开时 enabled 与 requested 都为 True，且不带 env_blocked 说明。"""
    c, _ = client
    monkeypatch.setattr(settings, "SCHEDULE_CRAWL_ENABLED", True)
    monkeypatch.setattr(crawler, "get_schedule_enabled", lambda: True)
    monkeypatch.setattr(crawler, "set_schedule_enabled", lambda value: value)
    body = c.put("/api/poi/crawl/schedule", json={"enabled": True}).json()
    assert body["enabled"] is True
    assert body["requested"] is True
    assert body["env_blocked"] is False
    assert not body.get("detail")  # 生效时不带原因说明（字段存在但为空）


def test_openapi_declares_all_new_crawl_routes(client):
    c, _ = client
    spec = c.get("/openapi.json").json()
    for path in ("/api/poi/crawl/sources", "/api/poi/crawl/schedule",
                 "/api/poi/crawl/tasks", "/api/poi/crawl/tasks/{task_id}"):
        assert path in spec["paths"], f"Swagger 缺少 {path}"
    assert "put" in spec["paths"]["/api/poi/crawl/schedule"]
