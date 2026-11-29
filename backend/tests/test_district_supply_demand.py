"""B 端选址统计接口回归：各区县银行与社区供需比分析。"""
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


def test_district_supply_demand_signals_and_sorting(client_and_db):
    client, db = client_and_db
    # 福田区：4 家银行（2 品牌）+ 2 个小区 → ratio=0.5（竞争密集区）
    for i in range(4):
        db.add(Bank(
            poi_id=f"b-ft-{i}", name=f"福田银行{i}", city="深圳市", district="福田区",
            bank_type="招商银行" if i < 2 else "中国银行",
            lng=114.05 + i * 0.001, lat=22.54, is_active=True,
        ))
    for i in range(2):
        db.add(Community(
            poi_id=f"c-ft-{i}", name=f"福田小区{i}", city="深圳市", district="福田区",
            avg_price=80000, lng=114.05, lat=22.54, is_active=True,
        ))
    # 龙岗区：1 家银行 + 6 个小区 → ratio=6.0（潜在布点机会）
    db.add(Bank(
        poi_id="b-lg-0", name="龙岗银行0", city="深圳市", district="龙岗区",
        bank_type="建设银行", lng=114.25, lat=22.72, is_active=True,
    ))
    for i in range(6):
        db.add(Community(
            poi_id=f"c-lg-{i}", name=f"龙岗小区{i}", city="深圳市", district="龙岗区",
            avg_price=40000, lng=114.25, lat=22.72, is_active=True,
        ))
    # 坪山区：0 家银行 + 3 个小区 → blank（网点空白区）
    for i in range(3):
        db.add(Community(
            poi_id=f"c-ps-{i}", name=f"坪山小区{i}", city="深圳市", district="坪山区",
            avg_price=30000, lng=114.35, lat=22.69, is_active=True,
        ))
    # 停用记录不应计入
    db.add(Bank(
        poi_id="b-ps-off", name="停用银行", city="深圳市", district="坪山区",
        bank_type="农业银行", lng=114.35, lat=22.69, is_active=False,
    ))
    db.commit()

    resp = client.get("/api/poi/stats/district-supply-demand", params={"city": "深圳市"})
    assert resp.status_code == 200
    data = resp.json()

    assert data["summary"]["total_banks"] == 5
    assert data["summary"]["total_communities"] == 11
    assert data["summary"]["city_community_per_bank"] == 2.2
    # 加权均价 = (80000*2 + 40000*6 + 30000*3) / 11 = 490000 / 11 ≈ 44545
    assert data["summary"]["city_avg_price"] == 44545

    items = data["items"]
    assert [it["district"] for it in items] == ["坪山区", "龙岗区", "福田区"]
    assert items[0]["signal"] == "blank"
    assert items[0]["community_per_bank"] is None
    assert items[1]["signal"] == "underserved"
    assert items[1]["community_per_bank"] == 6.0
    assert items[2]["signal"] == "saturated"
    assert items[2]["bank_brand_count"] == 2
