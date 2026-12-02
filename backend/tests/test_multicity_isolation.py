"""多城市作用域隔离与空间距离精度回归测试（Isolation Assertions）。

锁定本轮后端审查修掉的 6 类缺陷：
1. quality_service._collect() 串城：广州新鲜度/调度优先级不得混入深圳福田/南山查询日志；
2. closed_loop_metrics 按城市收口：广州不混入深圳真实价占比与查询计数；
3. /poi/search 与 /poi/ask 按城市收口，且 ask 支持非深圳城市区县（如广州天河区）；
4. price_coverage / price_trend / CSV 导出统一用 _city_names + _visible，兼容「深圳/深圳市」且不泄露 seed 行；
5. assess_site_point Haversine 回退的经纬度顺序与精确球面距离（防 lat/lng 互换导致 2.5 倍畸变）。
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

from app.api.poi_routes import router as poi_router  # noqa: E402
from app.api.price_routes import router as price_router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.models.poi import Bank, Community, PriceQuote, QueryLog  # noqa: E402
from app.services import poi_service, price_crawl_service, quality_service  # noqa: E402


@pytest.fixture()
def client_and_db(monkeypatch):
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
    app.include_router(price_router, prefix="/api")

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    monkeypatch.setattr(settings, "SEED_CRAWL_MODE", False)
    monkeypatch.setattr(settings, "LLM_API_KEY", "")
    monkeypatch.setattr(poi_service, "POSTGIS_READY", False)
    try:
        yield TestClient(app), db
    finally:
        db.close()
        engine.dispose()


def test_freshness_isolates_query_logs_by_city(client_and_db):
    _, db = client_and_db
    db.add(Bank(
        poi_id="iso-b-sz", name="深圳招行", city="深圳", district="福田区",
        bank_type="招商银行", lng=114.05, lat=22.54, is_active=True, source="amap",
    ))
    db.add(Bank(
        poi_id="iso-b-gz", name="广州招行", city="广州", district="天河区",
        bank_type="招商银行", lng=113.32, lat=23.13, is_active=True, source="amap",
    ))
    db.add(QueryLog(query_type="list", city="深圳市", district="福田区", result_count=5))
    db.add(QueryLog(query_type="ask", city="", district="南山区", result_count=3))
    db.add(QueryLog(query_type="list", city="广州市", district="天河区", result_count=4))
    db.commit()

    gz = quality_service.freshness_snapshot(db, city="广州")
    gz_districts = {r["district"] for r in gz["districts"]}
    assert "天河区" in gz_districts
    assert "福田区" not in gz_districts
    assert "南山区" not in gz_districts

    sz = quality_service.freshness_snapshot(db, city="深圳")
    sz_by_d = {r["district"]: r["query_count_7d"] for r in sz["districts"]}
    assert sz_by_d.get("福田区") == 1
    assert sz_by_d.get("南山区") == 1
    assert "天河区" not in sz_by_d


def test_closed_loop_metrics_scoped_by_city(client_and_db):
    client, db = client_and_db
    db.add(Community(
        poi_id="cl-c-sz", name="深圳小区", city="深圳", district="福田区",
        avg_price=80000, price_origin="user_verified", source="amap",
        lng=114.05, lat=22.54, is_active=True,
    ))
    db.add(Community(
        poi_id="cl-c-gz", name="广州小区", city="广州", district="天河区",
        avg_price=None, source="amap", lng=113.32, lat=23.13, is_active=True,
    ))
    db.add(QueryLog(query_type="list", city="深圳市", district="福田区", result_count=1))
    db.add(QueryLog(query_type="list", city="深圳市", district="南山区", result_count=1))
    db.commit()

    r_gz = client.get("/api/poi/stats/closed-loop", params={"city": "广州"}).json()
    assert r_gz["feedback_loop"]["query_log_count"] == 0
    assert r_gz["data"]["verified_price_ratio"] == 0.0

    r_sz = client.get("/api/poi/stats/closed-loop", params={"city": "深圳"}).json()
    assert r_sz["feedback_loop"]["query_log_count"] == 2
    assert r_sz["data"]["verified_price_ratio"] == 1.0


def test_search_and_ask_scoped_by_city_and_multicity_districts(client_and_db):
    client, db = client_and_db
    db.add(Bank(
        poi_id="sa-sz", name="招商银行深圳福田支行", city="深圳", district="福田区",
        bank_type="招商银行", lng=114.05, lat=22.54, is_active=True, source="amap",
    ))
    db.add(Bank(
        poi_id="sa-gz", name="招商银行广州天河支行", city="广州", district="天河区",
        bank_type="招商银行", lng=113.32, lat=23.13, is_active=True, source="amap",
    ))
    db.commit()

    # /poi/search 按城市隔离
    sr = client.get("/api/poi/search", params={"keyword": "招商银行", "city": "广州"}).json()
    assert [it["name"] for it in sr["items"]] == ["招商银行广州天河支行"]

    # /poi/ask 识别广州天河区，不被深圳区县白名单丢弃
    ar = client.post("/api/poi/ask", json={"q": "天河区招商银行", "city": "广州"}).json()
    assert ar["interpreted"]["filters"].get("district") == "天河区"
    assert [it["name"] for it in ar["results"]["items"]] == ["招商银行广州天河支行"]


def test_price_coverage_and_csv_export_city_names_and_seed_visibility(client_and_db):
    client, db = client_and_db
    db.add(Community(
        poi_id="pc-sz-amap", name="深圳实采小区", city="深圳", district="南山区",
        avg_price=75000, price_origin="crawled", source="amap",
        lng=113.93, lat=22.53, is_active=True,
    ))
    db.add(Community(
        poi_id="pc-sz-seed", name="深圳离线种子小区", city="深圳", district="南山区",
        avg_price=60000, price_origin="estimated", source="seed",
        lng=113.94, lat=22.53, is_active=True,
    ))
    db.add(Community(
        poi_id="pc-gz-amap", name="广州实采小区", city="广州", district="天河区",
        avg_price=None, source="amap", lng=113.32, lat=23.13, is_active=True,
    ))
    db.add(PriceQuote(
        name="深圳实采小区", city="深圳", district="南山区", avg_price=75000,
        as_of="2026-10", matched=True, signature="sig-sz-1",
    ))
    db.commit()

    # 传入「深圳市」必须匹配库里的「深圳」，且排除 seed 行
    cov_sz = price_crawl_service.price_coverage(db, city="深圳市")
    assert cov_sz["total"] == 1
    assert cov_sz["quotes"] == 1

    # 广州凭证计数必须为 0，不能串入深圳凭证
    cov_gz = price_crawl_service.price_coverage(db, city="广州市")
    assert cov_gz["total"] == 1
    assert cov_gz["quotes"] == 0

    # CSV 导出同样兼容「深圳市」且不泄露 seed 行
    csv_resp = client.get("/api/poi/export/communities.csv", params={"city": "深圳市"})
    assert csv_resp.status_code == 200
    body = csv_resp.text
    assert "深圳实采小区" in body
    assert "深圳离线种子小区" not in body
    assert "广州实采小区" not in body


def test_site_assess_haversine_distance_is_accurate(client_and_db):
    client, db = client_and_db
    # 中心 (114.0579, 22.5431)，正北 0.004° 处球面距离 ≈ 444.8m
    # 旧 bug 把 (lat, lng) 传反导致算成 ~181m（2.5 倍畸变）
    db.add(Bank(
        poi_id="hv-b1", name="正北测试银行", city="深圳", district="福田区",
        bank_type="招商银行", lng=114.0579, lat=22.5471, is_active=True, source="amap",
    ))
    db.commit()

    resp = client.get("/api/poi/site-assess", params={"lng": 114.0579, "lat": 22.5431, "radius": 1000})
    assert resp.status_code == 200
    banks = resp.json()["banks"]
    assert len(banks) == 1
    assert 430 <= banks[0]["distance"] <= 460, f"距离异常：{banks[0]['distance']}"


def test_composite_multicity_indexes_created_idempotently(client_and_db):
    from sqlalchemy import inspect as sa_inspect
    from app.core.schema import ensure_indexes

    _, db = client_and_db
    bind = db.get_bind()
    assert ensure_indexes(bind) is True
    assert ensure_indexes(bind) is True  # 第二次幂等无错

    insp = sa_inspect(bind)
    bank_idx = {i["name"]: i["column_names"] for i in insp.get_indexes("banks")}
    log_idx = {i["name"]: i["column_names"] for i in insp.get_indexes("query_logs")}
    assert bank_idx.get("ix_banks_active_city_district") == ["is_active", "city", "district"]
    assert log_idx.get("ix_query_logs_city_district_created") == ["city", "district", "created_at"]
