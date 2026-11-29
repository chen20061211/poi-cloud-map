"""空白微片区挖掘接口回归：路由可达、真实取数、seed 过滤、Top N 参数。"""
import os
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.api.poi_routes import router as poi_router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.models.poi import Bank, Community  # noqa: E402


@pytest.fixture()
def client_and_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    app = FastAPI()
    app.include_router(poi_router, prefix="/api")

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    try:
        yield TestClient(app), db
    finally:
        db.close()
        engine.dispose()


@pytest.fixture(autouse=True)
def _no_seed(monkeypatch):
    monkeypatch.setattr(settings, "SEED_CRAWL_MODE", False)


def test_blank_micro_areas_api_returns_real_cells(client_and_db):
    client, db = client_and_db
    # 一个空白网格：5 个高价小区、无银行
    for i in range(5):
        db.add(Community(
            poi_id=f"c{i}", name=f"小区{i}", city="深圳市", district="福田区",
            avg_price=85000, lng=114.050 + i * 0.0004, lat=22.540, is_active=True,
        ))
    db.commit()
    resp = client.get("/api/poi/stats/blank-micro-areas", params={"city": "深圳", "top_n": 3})
    assert resp.status_code == 200
    data = resp.json()
    assert data["city"] == "深圳"
    assert data["grid_edge_m"] == 1000
    assert len(data["items"]) <= 3
    assert data["items"][0]["neighborhood"]["banks"] == 0
    assert data["items"][0]["neighborhood"]["avg_price"] == 85000
    assert set(data["items"][0]["center"]) == {"lng", "lat"}


def test_seed_points_excluded_by_default(client_and_db):
    client, db = client_and_db
    # seed 小区全在一个网格 → 默认应被过滤掉，返回空
    for i in range(5):
        db.add(Community(
            poi_id=f"seed{i}", name=f"种子{i}", city="深圳市", district="南山区",
            avg_price=None, source="seed",
            lng=114.100 + i * 0.0004, lat=22.560, is_active=True,
        ))
    db.commit()
    data = client.get("/api/poi/stats/blank-micro-areas", params={"city": "深圳"}).json()
    assert data["items"] == []


def test_top_n_bounds(client_and_db):
    client, db = client_and_db
    for i in range(10):
        db.add(Community(
            poi_id=f"c{i}", name=f"小区{i}", city="深圳市", district="福田区",
            avg_price=70000, lng=114.050 + i * 0.02, lat=22.540, is_active=True,
        ))
    db.commit()
    assert client.get("/api/poi/stats/blank-micro-areas", params={"top_n": 0}).status_code == 422
    assert client.get("/api/poi/stats/blank-micro-areas", params={"top_n": 99}).status_code == 422
