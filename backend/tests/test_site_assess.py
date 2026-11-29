"""B 端任意选点测算商圈 & 银行防跑空筛选接口回归测试。"""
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


def test_site_assess_radius_filter_and_distance_sort(client_and_db):
    client, db = client_and_db
    # 中心点：(114.0579, 22.5431)
    # 约 220m 处银行
    db.add(Bank(
        poi_id="sa-b1", name="近处招商银行", city="深圳市", district="福田区",
        bank_type="招商银行", lng=114.0599, lat=22.5431, is_active=True,
    ))
    # 约 2.5km 处银行（1000m 半径应排除）
    db.add(Bank(
        poi_id="sa-b2", name="远处中国银行", city="深圳市", district="福田区",
        bank_type="中国银行", lng=114.0820, lat=22.5431, is_active=True,
    ))
    # 约 350m 和 700m 处小区
    db.add(Community(
        poi_id="sa-c1", name="远一点小区", city="深圳市", district="福田区",
        avg_price=72000, built_year=2015, lng=114.0579, lat=22.5494, is_active=True,
    ))
    db.add(Community(
        poi_id="sa-c2", name="最近小区", city="深圳市", district="福田区",
        avg_price=85000, built_year=2019, lng=114.0579, lat=22.5462, is_active=True,
    ))
    db.commit()

    resp = client.get("/api/poi/site-assess", params={"lng": 114.0579, "lat": 22.5431, "radius": 1000})
    assert resp.status_code == 200
    data = resp.json()
    assert data["center"]["radius_m"] == 1000
    assert len(data["banks"]) == 1
    assert data["banks"][0]["name"] == "近处招商银行"
    assert data["banks"][0]["distance"] < 300
    assert [c["name"] for c in data["communities"]] == ["最近小区", "远一点小区"]
    assert data["communities"][0]["distance"] < data["communities"][1]["distance"]
    assert data["count"] == 3


def test_banks_anti_empty_trip_filters(client_and_db):
    client, db = client_and_db
    db.add(Bank(
        poi_id="f-b1", name="完整信息支行", city="深圳市", district="南山区",
        bank_type="招商银行", phone="0755-12345678", business_hours="09:00-17:00",
        lng=113.93, lat=22.53, is_active=True,
    ))
    db.add(Bank(
        poi_id="f-b2", name="仅有电话支行", city="深圳市", district="南山区",
        bank_type="招商银行", phone="0755-87654321", business_hours="",
        lng=113.93, lat=22.53, is_active=True,
    ))
    db.add(Bank(
        poi_id="f-b3", name="纯ATM自助点", city="深圳市", district="南山区",
        bank_type="招商银行", phone="", business_hours="",
        lng=113.93, lat=22.53, is_active=True,
    ))
    db.commit()

    r_all = client.get("/api/poi/banks", params={"city": "深圳市"}).json()
    assert r_all["total"] == 3

    r_phone = client.get("/api/poi/banks", params={"city": "深圳市", "has_phone": True}).json()
    assert r_phone["total"] == 2

    r_both = client.get(
        "/api/poi/banks", params={"city": "深圳市", "has_phone": True, "has_hours": True}
    ).json()
    assert r_both["total"] == 1
    assert r_both["items"][0]["name"] == "完整信息支行"
