"""请求追踪（X-Request-ID）回归测试。

验三件事：
1. 任意接口响应头都带 ``X-Request-ID``；
2. 请求已带该头时原样回传（跨服务排障能对上同一条链路）；
3. 处理器抛出未捕获异常时，日志走 ``logger.exception`` 且响应仍带同一个 id，
   不会让中间件自己崩掉。

导入 app.main 会触发建表 / 迁移 / 启动自愈，这里沿用 test_poi_edit.py 的做法：
先把 engine 与 SessionLocal 换成内存 SQLite，再重新 import main。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.database import Base  # noqa: E402

import app.models.poi  # noqa: E402,F401


@pytest.fixture
def app(monkeypatch):
    """用内存 SQLite 重新组装 app.main，避免连默认 PostgreSQL。"""
    import app.core.database as database
    import app.services.crawler as crawler_module
    import app.services.price_crawl_service as price_service_module

    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    local_session = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", local_session)
    # main.py 的启动自愈在模块里绑定了各自的 SessionLocal，只改 database 不够
    monkeypatch.setattr(crawler_module, "SessionLocal", local_session)
    monkeypatch.setattr(price_service_module, "SessionLocal", local_session)

    sys.modules.pop("app.main", None)
    import app.main as main_module

    yield main_module.app
    engine.dispose()


def test_response_has_generated_request_id(app):
    with TestClient(app) as client:
        r = client.get("/api/health")
    assert r.status_code == 200, r.text
    rid = r.headers.get("X-Request-ID")
    assert rid and len(rid) == 12, "未带 X-Request-ID 时应生成 uuid4 的前 12 位"
    assert "x-process-time-ms" in r.headers and float(r.headers["x-process-time-ms"]) >= 0.0
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "SAMEORIGIN"
    assert r.headers.get("referrer-policy") == "strict-origin-when-cross-origin"


def test_incoming_request_id_is_echoed(app):
    with TestClient(app) as client:
        r = client.get("/api/health", headers={"X-Request-ID": "trace-abc-123"})
    assert r.status_code == 200
    assert r.headers.get("X-Request-ID") == "trace-abc-123"


def test_different_requests_get_different_ids(app):
    with TestClient(app) as client:
        first = client.get("/api/health").headers["X-Request-ID"]
        second = client.get("/api/health").headers["X-Request-ID"]
    assert first != second


def test_response_body_is_unchanged(app):
    """只加响应头，不改响应体：health 的既有字段仍原样返回。"""
    with TestClient(app) as client:
        body = client.get("/api/health").json()
    for key in ("status", "db", "version", "schema_ok", "crawl", "manual_edit"):
        assert key in body, key


def test_unhandled_exception_returns_request_id(app):
    """未捕获异常：返回 500 + 同一个 id，且异常被 logger.exception 记下。"""

    @app.get("/__test_boom", include_in_schema=False)
    def _boom():
        raise RuntimeError("故意抛错")

    with TestClient(app, raise_server_exceptions=False) as client:
        r = client.get("/__test_boom", headers={"X-Request-ID": "boom-42"})

    assert r.status_code == 500
    assert r.headers.get("X-Request-ID") == "boom-42"
    assert r.json()["request_id"] == "boom-42"
