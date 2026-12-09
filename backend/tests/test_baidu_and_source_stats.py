"""百度地图开放平台数据源、BD-09→GCJ-02 纠偏与多源统计接口回归测试。"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.api.poi_routes import router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.core.geo import bd09_to_gcj02  # noqa: E402
from app.core.redaction import redact_text  # noqa: E402
from app.models.poi import Bank, Community, CrawlTask, PriceQuote  # noqa: E402
from app.services.sources import baidu_map, registry, tianditu  # noqa: E402
from app.services.sources.base import CrawlConfig  # noqa: E402


def test_bd09_to_gcj02_shenzhen_shift():
    # 深圳市民中心 BD-09 约 (114.066, 22.549)，转换后应回到 GCJ-02 附近（偏移约 0.0065/0.006）
    gcj_lng, gcj_lat = bd09_to_gcj02(114.0660, 22.5490)
    assert 114.058 < gcj_lng < 114.061
    assert 22.542 < gcj_lat < 22.545


def test_bd09_to_gcj02_outside_china_unchanged():
    assert bd09_to_gcj02(-122.4194, 37.7749) == (-122.4194, 37.7749)


def test_baidu_item_to_poi_converts_and_normalizes():
    raw = {
        "uid": "abc12345",
        "name": "招商银行(科技园支行)",
        "location": {"lng": 113.9565, "lat": 22.5460},
        "province": "广东省",
        "city": "深圳市",
        "area": "南山区",
        "address": "科苑路15号",
        "telephone": "0755-88889999",
        "detail_info": {"tag": "金融;银行", "shop_hours": "09:00-17:00"},
    }
    poi = baidu_map.item_to_poi(raw, "bank", "深圳")
    assert poi is not None
    assert poi["id"] == "baidu:abc12345"
    assert poi["source"] == "baidu"
    assert poi["adname"] == "南山区"
    assert poi["tel"] == "0755-88889999"
    assert poi["business_hours"] == "09:00-17:00"
    lng_s, lat_s = poi["location"].split(",")
    # 已从 BD-09 纠偏回 GCJ-02
    assert float(lng_s) < 113.9565
    assert float(lat_s) < 22.5460


def test_baidu_item_to_poi_rejects_missing_uid_or_location():
    assert baidu_map.item_to_poi({"name": "无UID"}, "bank", "深圳") is None
    assert baidu_map.item_to_poi({"uid": "1", "name": "无坐标"}, "bank", "深圳") is None


def test_registry_baidu_availability_follows_ak(monkeypatch):
    monkeypatch.setattr(settings, "BAIDU_MAP_AK", "")
    assert registry.get_source("baidu").available is False
    with pytest.raises(ValueError, match="BAIDU_MAP_AK"):
        registry.validate_source("baidu")

    monkeypatch.setattr(settings, "BAIDU_MAP_AK", "demo-ak-123456")
    assert registry.get_source("baidu").available is True
    assert registry.validate_source("baidu") == "baidu"


def test_crawl_baidu_pages_paginates_and_emits_pages(monkeypatch):
    monkeypatch.setattr(settings, "BAIDU_MAP_AK", "test-ak-xyz")

    def fake_fetch(_client, *, ak, query, region, page_num, page_size=20):
        assert ak == "test-ak-xyz"
        assert region == "深圳市"
        assert "南山区" in query
        if page_num == 0:
            return (
                [
                    {
                        "uid": "u1",
                        "name": "中国银行(南山支行)",
                        "location": {"lng": 113.94, "lat": 22.53},
                        "area": "南山区",
                        "address": "南海大道100号",
                    }
                ],
                1,
                "",
            )
        return [], 1, ""

    monkeypatch.setattr(baidu_map, "_fetch_baidu_page", fake_fetch)

    pages = []
    cfg = CrawlConfig(source="baidu", category="bank", city="深圳", district="南山区", max_pages=3)
    total, err = asyncio.run(baidu_map.crawl_baidu_pages(cfg, pages.append))
    assert err == ""
    assert total == 1
    assert len(pages) == 1
    assert pages[0].pois[0]["id"] == "baidu:u1"


@pytest.fixture
def stats_client():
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
    with TestClient(app) as c:
        yield c, factory
    app.dependency_overrides.clear()


def test_crawl_source_stats_aggregates_all_sources(stats_client):
    c, factory = stats_client
    db = factory()
    try:
        db.add_all([
            Bank(poi_id="a1", name="工行1", lng=114.0, lat=22.5, source="amap"),
            Bank(poi_id="b1", name="招行百度", lng=114.01, lat=22.51, source="baidu"),
            Community(poi_id="o1", name="OSM小区", lng=114.02, lat=22.52, source="osm"),
            Community(poi_id="w1", name="网页小区", lng=114.03, lat=22.53, source="web"),
            PriceQuote(name="万科城", avg_price=52000.0, source_url="file://prices/index.html", signature="sig-test-1"),
            CrawlTask(category="bank", city="深圳", source="osm", status="done", progress=100),
        ])
        db.commit()
    finally:
        db.close()

    resp = c.get("/api/poi/crawl/source-stats")
    assert resp.status_code == 200
    data = resp.json()
    by_key = {item["key"]: item for item in data["items"]}
    assert by_key["amap"]["bank_count"] == 1
    assert by_key["baidu"]["bank_count"] == 1
    assert by_key["osm"]["community_count"] == 1
    assert by_key["osm"]["task_count"] == 1
    assert by_key["web"]["community_count"] == 1
    assert by_key["price_web"]["total_records"] == 1
    # 至少 osm + web + price_web 三个无需 Key 即可用的合规数据源
    assert data["available_crawler_sources"] >= 3


def test_tianditu_item_to_poi_converts_cgcs2000_to_gcj02():
    raw = {
        "hotPointID": "tdt-9001",
        "name": "中国工商银行(深圳南山支行)",
        "lonlat": "113.9300,22.5320",
        "address": "南山区桃园路88号",
        "phone": "0755-26660000",
        "typeName": "金融;银行",
    }
    poi = tianditu.item_to_poi(raw, "bank", "深圳")
    assert poi is not None
    assert poi["id"] == "tianditu:tdt-9001"
    assert poi["source"] == "tianditu"
    assert poi["adname"] == "南山区"
    lng_s, lat_s = poi["location"].split(",")
    # CGCS2000/WGS-84 转 GCJ-02 在深圳有正向偏移
    assert float(lng_s) > 113.9300
    assert float(lat_s) < 22.5320


def test_crawl_tianditu_pages_and_redaction(monkeypatch):
    monkeypatch.setattr(settings, "TIANDITU_TK", "secret-tdt-tk-999")
    assert registry.get_source("tianditu").available is True
    assert registry.validate_source("tianditu") == "tianditu"

    def fake_fetch(_client, *, tk, keyword, city, start, count=20):
        assert tk == "secret-tdt-tk-999"
        if start == 0:
            return (
                [
                    {
                        "hotPointID": "tdt-1",
                        "name": "招商银行(科技园支行)",
                        "lonlat": "113.9500 22.5400",
                        "county": "南山区",
                        "address": "科苑路1号",
                    }
                ],
                1,
                "",
            )
        return [], 1, ""

    monkeypatch.setattr(tianditu, "_fetch_tianditu_page", fake_fetch)
    pages = []
    cfg = CrawlConfig(source="tianditu", category="bank", city="深圳", district="南山区", max_pages=2)
    total, err = asyncio.run(tianditu.crawl_tianditu_pages(cfg, pages.append))
    assert err == ""
    assert total == 1
    assert pages[0].pois[0]["id"] == "tianditu:tdt-1"

    leaked = "GET https://api.tianditu.gov.cn/v2/search?tk=secret-tdt-tk-999 failed with secret-tdt-tk-999"
    cleaned = redact_text(leaked)
    assert "secret-tdt-tk-999" not in cleaned
    assert "[TIANDITU_URL_REDACTED]" in cleaned


def test_list_endpoints_filter_by_source(stats_client):
    c, factory = stats_client
    db = factory()
    try:
        db.add_all([
            Bank(poi_id="a1", name="高德银行", city="深圳市", lng=114.0, lat=22.5, source="amap"),
            Bank(poi_id="t1", name="天地图银行", city="深圳市", lng=114.01, lat=22.51, source="tianditu"),
            Community(poi_id="b1", name="百度小区", city="深圳市", lng=114.02, lat=22.52, source="baidu"),
            Community(poi_id="o1", name="OSM小区", city="深圳市", lng=114.03, lat=22.53, source="osm"),
        ])
        db.commit()
    finally:
        db.close()

    r_bank = c.get("/api/poi/banks", params={"source": "tianditu"})
    assert r_bank.status_code == 200
    assert r_bank.json()["total"] == 1
    assert r_bank.json()["items"][0]["name"] == "天地图银行"

    r_comm = c.get("/api/poi/communities", params={"source": "baidu"})
    assert r_comm.status_code == 200
    assert r_comm.json()["total"] == 1
    assert r_comm.json()["items"][0]["name"] == "百度小区"
