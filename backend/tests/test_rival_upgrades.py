"""五项对标升级回归：均价分位、服务半径覆盖率、核心字段完整率、公开纠错公示、一句话查仅本地规则模式。"""
import os
import sys
from datetime import datetime, timezone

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
from app.models.poi import Bank, Community, Correction  # noqa: E402
from app.services import ask_service, stats_cache  # noqa: E402


@pytest.fixture()
def client_and_db():
    stats_cache.clear_stats_cache() if hasattr(stats_cache, "clear_stats_cache") else None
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


def test_price_distribution_quantiles_exclude_null(client_and_db):
    client, db = client_and_db
    prices = [30000, 50000, 70000, 90000, 110000, None]
    for i, p in enumerate(prices):
        db.add(Community(
            poi_id=f"pq{i}", name=f"分位小区{i}", city="深圳市", district="南山区",
            avg_price=p, lng=113.93 + i * 0.001, lat=22.53, is_active=True,
        ))
    db.commit()

    resp = client.get("/api/poi/stats/price-distribution", params={"city": "深圳"})
    assert resp.status_code == 200
    data = resp.json()
    assert "items" in data
    q = data["quantiles"]
    assert q is not None
    assert q["count"] == 5
    assert q["mean"] == 70000
    assert q["p50"] == 70000
    assert q["p90"] == 102000
    assert q["min"] == 30000
    assert q["max"] == 110000
    assert "缺失值不计入 0" in q["note"]


def test_service_coverage_radii_and_blind_districts(client_and_db):
    client, db = client_and_db
    # 1 家银行
    db.add(Bank(
        poi_id="bk1", name="招商银行福田支行", city="深圳市", district="福田区",
        bank_type="招商银行", address="福华路1号", phone="0755-88888888",
        lng=114.050, lat=22.540, is_active=True,
    ))
    # 小区1：距银行 ~200m（500m/1km/2km 全覆盖）
    db.add(Community(
        poi_id="sc1", name="近邻小区", city="深圳市", district="福田区",
        lng=114.052, lat=22.540, is_active=True,
    ))
    # 小区2：距银行 ~1.4km（仅 2km 覆盖，1km 盲区）
    db.add(Community(
        poi_id="sc2", name="中距小区", city="深圳市", district="福田区",
        lng=114.063, lat=22.540, is_active=True,
    ))
    # 小区3：远离银行（> 2km，全部盲区）
    db.add(Community(
        poi_id="sc3", name="偏远小区", city="深圳市", district="坪山区",
        lng=114.350, lat=22.700, is_active=True,
    ))
    db.commit()

    resp = client.get("/api/poi/stats/service-coverage", params={"city": "深圳"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_communities"] == 3
    assert data["total_banks"] == 1
    by_r = {r["radius_m"]: r for r in data["radii"]}
    assert by_r[500]["covered"] == 1 and by_r[500]["blind"] == 2
    assert by_r[1000]["covered"] == 1 and by_r[1000]["blind"] == 2
    assert by_r[2000]["covered"] == 2 and by_r[2000]["blind"] == 1
    assert data["median_nearest_m"] is not None
    blind_names = {d["district"] for d in data["blind_1km_districts"]}
    assert blind_names == {"福田区", "坪山区"}


def test_freshness_includes_field_completeness(client_and_db):
    client, db = client_and_db
    db.add(Bank(
        poi_id="fb1", name="银行A", city="深圳市", district="南山区",
        address="科技园", phone="0755-1", business_hours="", bank_type="工商银行",
        lng=113.94, lat=22.54, is_active=True,
    ))
    db.add(Community(
        poi_id="fc1", name="小区A", city="深圳市", district="南山区",
        address="南山路", built_year=2015, avg_price=80000, property_fee=None,
        lng=113.94, lat=22.54, is_active=True,
    ))
    db.commit()

    resp = client.get("/api/poi/stats/freshness", params={"city": "深圳"})
    assert resp.status_code == 200
    fc = resp.json()["summary"]["field_completeness"]
    assert isinstance(fc, list) and len(fc) == 8
    fc_map = {(x["target"], x["field"]): x for x in fc}
    assert fc_map[("bank", "phone")]["ratio"] == 1.0
    assert fc_map[("bank", "business_hours")]["ratio"] == 0.0
    assert fc_map[("community", "avg_price")]["ratio"] == 1.0
    assert fc_map[("community", "property_fee")]["ratio"] == 0.0


def test_recent_approved_corrections_is_public_and_filtered(client_and_db):
    client, db = client_and_db
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(Correction(
        target_type="bank", target_id=1, poi_name="测试银行A", field="phone",
        old_value="0755-0001", new_value="0755-0002", status="approved",
        reviewer="admin", created_at=now, reviewed_at=now,
    ))
    db.add(Correction(
        target_type="bank", target_id=2, poi_name="待审银行B", field="address",
        old_value="旧路", new_value="新路", status="pending",
        created_at=now,
    ))
    db.add(Correction(
        target_type="community", target_id=3, poi_name="驳回小区C", field="avg_price",
        old_value="50000", new_value="999999", status="rejected",
        reviewer="admin", created_at=now, reviewed_at=now,
    ))
    db.commit()

    # 无管理令牌匿名请求必须返回 200 且仅含 approved 记录
    resp = client.get("/api/poi/corrections/recent-approved", params={"limit": 5})
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_approved"] == 1
    assert len(data["items"]) == 1
    assert data["items"][0]["poi_name"] == "测试银行A"
    assert data["items"][0]["old_value"] == "0755-0001"
    assert data["items"][0]["new_value"] == "0755-0002"
    assert "reviewer" not in data["items"][0]


def test_ask_rules_engine_skips_all_llm_calls(client_and_db, monkeypatch):
    client, db = client_and_db
    db.add(Community(
        poi_id="ak1", name="南山花园", city="深圳市", district="南山区",
        avg_price=45000, lng=113.93, lat=22.53, is_active=True,
    ))
    db.commit()

    monkeypatch.setattr(settings, "LLM_API_KEY", "fake-key-for-test")
    monkeypatch.setattr(settings, "AMAP_KEY", "")

    def _boom(*args, **kwargs):
        raise AssertionError("engine='rules' 不得调用任何外部大模型接口")

    monkeypatch.setattr(ask_service, "_llm_parse", _boom)
    monkeypatch.setattr(ask_service, "_llm_answer", _boom)

    resp = client.post("/api/poi/ask", json={
        "q": "南山区均价5万以下小区",
        "city": "深圳",
        "engine": "rules",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["source"] == "rules"
    assert data["degraded"] is False
    assert any("零数据外发" in n for n in data["interpreted"]["notes"])
    assert data["results"]["total"] == 1
    assert data["results"]["items"][0]["name"] == "南山花园"

    # 即使本地 0 命中，engine='rules' 也不能调用 _llm_answer
    resp2 = client.post("/api/poi/ask", json={
        "q": "不存在的南极洲银河系超级小区",
        "city": "深圳",
        "engine": "rules",
    })
    assert resp2.status_code == 200
    data2 = resp2.json()
    assert data2["source"] == "rules"
    assert data2["degraded"] is False
    assert data2["ai_answer"] is None
