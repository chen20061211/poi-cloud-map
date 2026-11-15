"""分页上限回归：``page`` 必须有上界，超大页码返回 422 而不是打穿数据库。

为什么加这道约束：``page=10_000_000`` 会被服务层换算成
``offset=(page-1)*page_size``，PostgreSQL 仍要把整个过滤集排序后跳过前 N 行，
等于让一次「翻到最后一页」的公开请求扫全表。上限设 10000 页（按每页 20 条
也有 20 万条结果），远超实际数据量，同时把放大攻击的成本压回去。

``page_size`` 的上限保持原值不变（这是既有接口契约）。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.models.poi  # noqa: E402,F401
from app.api.poi_routes import router as poi_router  # noqa: E402
from app.api.price_routes import router as price_router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.models.poi import CrawlTask  # noqa: E402


@pytest.fixture
def client(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True, expire_on_commit=False)

    db = factory()
    db.add(CrawlTask(category="bank", city="深圳市", district="南山区", status="done"))
    db.commit()
    task_id = db.query(CrawlTask.id).scalar()
    db.close()

    app = FastAPI()
    app.include_router(poi_router, prefix="/api")
    app.include_router(price_router, prefix="/api")

    def override_db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    # 管理端读接口（任务明细）需要令牌，测试里放开为匿名
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "")
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", True)
    with TestClient(app) as c:
        yield c, task_id
    app.dependency_overrides.clear()
    engine.dispose()


def test_banks_page_upper_bound(client):
    c, _ = client
    assert c.get("/api/poi/banks?page=1").status_code == 200
    over = c.get("/api/poi/banks?page=100000")
    assert over.status_code == 422, over.text
    # 上限内仍然放行（不是把 page 直接锁死成 1）
    assert c.get("/api/poi/banks?page=10000").status_code == 200


def test_communities_page_upper_bound(client):
    c, _ = client
    assert c.get("/api/poi/communities?page=1").status_code == 200
    assert c.get("/api/poi/communities?page=100000").status_code == 422


def test_price_quotes_page_upper_bound(client):
    c, _ = client
    assert c.get("/api/poi/prices/quotes?page=1").status_code == 200
    assert c.get("/api/poi/prices/quotes?page=100000").status_code == 422


def test_crawl_items_page_upper_bound(client):
    c, task_id = client
    assert c.get(f"/api/poi/crawl/tasks/{task_id}/items?page=1").status_code == 200
    assert c.get(f"/api/poi/crawl/tasks/{task_id}/items?page=100000").status_code == 422


def test_page_size_upper_bounds_unchanged(client):
    """page 加上限不能顺手改掉 page_size 的既有上限（前端依赖该契约）。"""
    c, _ = client
    assert c.get("/api/poi/banks?page_size=101").status_code == 422
    assert c.get("/api/poi/prices/quotes?page_size=201").status_code == 422
