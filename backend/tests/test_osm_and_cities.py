"""多城市注册表、WGS-84→GCJ-02 坐标纠偏与 OSM Overpass 零额度采集源回归测试。"""
import asyncio
import os
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.api.poi_routes import router  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.core.geo import out_of_china, wgs84_to_gcj02  # noqa: E402
from app.data.cities import (  # noqa: E402
    city_districts,
    city_province,
    get_city,
    list_cities,
    normalize_city_name,
)
from app.models.poi import Bank, Community  # noqa: E402
from app.services.sources import osm_overpass  # noqa: E402
from app.services.sources.base import CrawlConfig  # noqa: E402


def test_wgs84_to_gcj02_conversion_and_overseas_guard():
    # 中国大陆坐标：纠偏后产生约 0.002~0.006° 偏移（300~600 米）
    lng, lat = 113.264385, 23.129112  # 广州
    assert out_of_china(lng, lat) is False
    gcj_lng, gcj_lat = wgs84_to_gcj02(lng, lat)
    assert gcj_lng != lng and gcj_lat != lat
    assert abs(gcj_lng - lng) < 0.01 and abs(gcj_lat - lat) < 0.01

    # 境外与港澳台坐标：采用 WGS-84，原样返回不做 GCJ-02 偏移
    for pt in [
        (-0.1278, 51.5074),   # 伦敦
        (121.5654, 25.0330),  # 台北
        (114.1588, 22.2819),  # 香港中环
        (113.5439, 22.1987),  # 澳门
    ]:
        assert out_of_china(*pt) is True, f"应排除非大陆 GCJ-02 区域: {pt}"
        assert wgs84_to_gcj02(*pt) == pt

    # 深圳福田/南山仍应正常走 GCJ-02 纠偏，不被香港边界误伤
    sz_lng, sz_lat = 114.057868, 22.543099
    assert out_of_china(sz_lng, sz_lat) is False
    assert wgs84_to_gcj02(sz_lng, sz_lat) != (sz_lng, sz_lat)


def test_city_registry_lookup_and_normalization():
    cities = list_cities()
    assert len(cities) >= 10
    assert cities[0]["name"] == "深圳"
    assert normalize_city_name("广州市") == "广州"
    assert normalize_city_name("北京市") == "北京"
    assert "天河区" in city_districts("广州")
    assert city_province("杭州") == "浙江省"
    assert get_city("不存在的城市") is None


def test_osm_query_and_element_conversion():
    # 已登记城市走 bbox 极速查询；未登记城市回退行政区名查询
    q_gz = osm_overpass.build_overpass_query("bank", "广州")
    assert 'node["amenity"="bank"](' in q_gz
    assert "area[" not in q_gz

    q_xm = osm_overpass.build_overpass_query("community", "厦门")
    assert 'area["name"~"^厦门市?$"]' in q_xm

    # 查询必须带输出上限，防止全城 residential 数万条打爆公共镜像
    assert f"out center tags {osm_overpass.QUERY_ELEMENT_LIMIT};" in q_gz
    assert "out center tags 20;" in osm_overpass.build_overpass_query("bank", "广州", element_limit=20)
    # 实测可达的 mail.ru 镜像必须排第一，避免默认节点 406/超时
    assert "maps.mail.ru" in osm_overpass.OVERPASS_ENDPOINTS[0]

    # node 银行转换 + WGS84→GCJ02 纠偏 + 从地址反推区县
    bank_elem = {
        "type": "node",
        "id": 10001,
        "lat": 23.1350,
        "lon": 113.3240,
        "tags": {
            "name": "招商银行(天河支行)",
            "brand": "招商银行",
            "addr:street": "天河区天河路100号",
            "phone": "020-88886666",
            "opening_hours": "Mo-Fr 09:00-17:00",
        },
    }
    poi = osm_overpass.element_to_poi(bank_elem, "bank", "广州")
    assert poi is not None
    assert poi["id"] == "osm:node:10001"
    assert poi["cityname"] == "广州市"
    assert poi["pname"] == "广东省"
    assert poi["adname"] == "天河区"
    assert poi["tel"] == "020-88886666"
    gcj_lng, gcj_lat = [float(x) for x in poi["location"].split(",")]
    assert gcj_lng != 113.3240 and gcj_lat != 23.1350

    # way 小区使用 center 坐标；无名节点被过滤
    com_elem = {
        "type": "way",
        "id": 20002,
        "center": {"lat": 31.2304, "lon": 121.4737},
        "tags": {"name": "仁恒滨江园", "addr:district": "浦东新区"},
    }
    cpoi = osm_overpass.element_to_poi(com_elem, "community", "上海")
    assert cpoi is not None
    assert cpoi["id"] == "osm:way:20002"
    assert cpoi["cityname"] == "上海市"
    assert cpoi["adname"] == "浦东新区"
    assert osm_overpass.element_to_poi({"type": "node", "id": 3, "lat": 23.1, "lon": 113.2, "tags": {}}, "bank", "广州") is None


def test_crawl_osm_pages_filters_and_paginates(monkeypatch):
    fake_elements = [
        {
            "type": "node", "id": 1, "lat": 23.13, "lon": 113.32,
            "tags": {"name": "中国银行(天河支行)", "addr:district": "天河区"},
        },
        {
            "type": "node", "id": 2, "lat": 23.12, "lon": 113.26,
            "tags": {"name": "建设银行(越秀支行)", "addr:district": "越秀区"},
        },
    ]
    monkeypatch.setattr(
        osm_overpass,
        "_fetch_overpass",
        lambda q, timeout=30.0: (fake_elements, "https://overpass.mock/api", ""),
    )

    pages = []
    cfg = CrawlConfig(source="osm", category="bank", city="广州", district="天河区", max_pages=5)
    count, err = asyncio.run(osm_overpass.crawl_osm_pages(cfg, pages.append))
    assert err == ""
    assert count == 1
    assert len(pages) == 1
    assert pages[0].pois[0]["name"] == "中国银行(天河支行)"


def test_get_cities_api_returns_live_counts():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True)

    db = Session()
    try:
        db.add_all([
            Bank(poi_id="GZ-B1", name="招商银行广州分行", city="广州市", district="天河区",
                 lng=113.32, lat=23.13, is_active=True),
            Community(poi_id="GZ-C1", name="珠江新城小区", city="广州", district="天河区",
                      lng=113.32, lat=23.12, is_active=True),
            Bank(poi_id="SZ-B1", name="平安银行深圳分行", city="深圳市", district="福田区",
                 lng=114.05, lat=22.54, is_active=True),
        ])
        db.commit()
    finally:
        db.close()

    app = FastAPI()
    app.include_router(router, prefix="/api")

    def override_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = override_db
    client = TestClient(app)

    resp = client.get("/api/poi/cities")
    assert resp.status_code == 200
    body = resp.json()
    assert body["default"] == "深圳"
    by_name = {c["name"]: c for c in body["items"]}
    assert by_name["广州"]["bank_count"] == 1
    assert by_name["广州"]["community_count"] == 1
    assert by_name["深圳"]["bank_count"] == 1
    assert "天河区" in by_name["广州"]["districts"]
    engine.dispose()


def test_seed_multicity_osm_idempotent_and_honest_source():
    """多城市预采集落库：source=osm 如实标注、坐标纠偏、拼音索引、幂等不重复。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "seed_multicity_osm", os.path.join(os.path.dirname(__file__), "..", "scripts", "seed_multicity_osm.py")
    )
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)

    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True)
    db = Session()
    try:
        bank_poi = {
            "id": "osm:node:999", "name": "招商银行(广州支行)", "location": "113.324000,23.135000",
            "address": "天河路1号", "pname": "广东省", "adname": "天河区",
            "type": "金融保险服务;银行;招商银行", "tel": "020-1234", "business_hours": "",
        }
        com_poi = {
            "id": "osm:way:888", "name": "珠江花园", "location": "113.325000,23.134000",
            "address": "", "pname": "广东省", "adname": "天河区", "type": "商务住宅;住宅区;住宅小区",
        }
        vb = seed._version(db, "广州", "bank", 1)
        vc = seed._version(db, "广州", "community", 1)
        assert seed._seed_banks(db, "广州", [bank_poi], vb) == 1
        assert seed._seed_communities(db, "广州", [com_poi], vc) == 1
        # 二次执行：同 poi_id 不再新增（幂等）
        assert seed._seed_banks(db, "广州", [bank_poi], vb) == 0
        assert seed._seed_communities(db, "广州", [com_poi], vc) == 0
        db.commit()

        b = db.query(Bank).filter(Bank.poi_id == "osm:node:999").one()
        c = db.query(Community).filter(Community.poi_id == "osm:way:888").one()
        assert b.source == "osm" and b.city == "广州"
        assert b.pinyin_initials  # 拼音索引已生成
        assert c.source == "osm" and c.avg_price is None and c.price_origin == ""
    finally:
        db.close()


def test_multicity_seed_feed_map_api_per_city(monkeypatch):
    """种子数据灌库后，地图接口按 city 返回对应城市数据且不串城。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "seed_multicity_osm2", os.path.join(os.path.dirname(__file__), "..", "scripts", "seed_multicity_osm.py")
    )
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    from app.services import map_cache
    map_cache.invalidate_map_cache()

    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True)

    db = Session()
    try:
        for city, banks, comms in [
            ("广州", [{"id": "osm:g1", "name": "广州银行", "location": "113.30,23.13",
                       "address": "", "pname": "广东省", "adname": "天河区", "type": "银行",
                       "tel": "", "business_hours": ""}], []),
            ("北京", [{"id": "osm:b1", "name": "北京银行", "location": "116.40,39.90",
                       "address": "", "pname": "北京市", "adname": "朝阳区", "type": "银行",
                       "tel": "", "business_hours": ""}], []),
        ]:
            vb = seed._version(db, city, "bank", len(banks))
            seed._seed_banks(db, city, banks, vb)
            db.commit()
    finally:
        db.close()

    from app.api.poi_routes import router as poi_router
    app = FastAPI()
    app.include_router(poi_router, prefix="/api")

    def override_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[get_db] = override_db
    client = TestClient(app)

    gz = client.get("/api/poi/map?city=广州").json()
    bj = client.get("/api/poi/map?city=北京").json()
    gz_names = [b["name"] for b in gz["banks"]]
    bj_names = [b["name"] for b in bj["banks"]]
    assert "广州银行" in gz_names and "北京银行" not in gz_names
    assert "北京银行" in bj_names and "广州银行" not in bj_names
    map_cache.invalidate_map_cache()
