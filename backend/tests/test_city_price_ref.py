"""城市级参考均价登记回归测试。

锁住四件事，防止后续改城市清单 / 改数值时悄悄破坏口径：
1. 登记城市与 ``cities.py`` 的非深圳城市完全一致（新增城市不能漏登记）；
2. 每个登记都带齐来源、数据期、分层、口径说明（前端署名要用）；
3. 深圳不登记城市级参考价（它走小区级板块基准，套城市均价会混淆口径）；
4. 接口 ``/api/poi/cities`` 确实把 ``price_ref`` 透出，深圳为 null。
"""
import os
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.api import poi_routes  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.data import city_price_ref as ref  # noqa: E402
from app.data.cities import DEFAULT_CITY, list_cities  # noqa: E402


REQUIRED_FIELDS = (
    "avg_price", "median_price", "mom_pct", "as_of",
    "source", "source_short", "source_url", "layer", "price_kind",
    "granularity", "scope_note",
)


def test_all_non_default_cities_registered():
    """城市清单里除深圳外的每一座城市都必须有城市级参考价登记。"""
    expected = {c["name"] for c in list_cities()} - {DEFAULT_CITY}
    assert expected, "城市清单不应为空"
    assert set(ref.list_covered_cities()) == expected


def test_default_city_has_no_city_level_ref():
    """深圳走小区级板块基准，不登记城市级参考价（避免两套口径并存）。"""
    assert ref.get_city_price_ref(DEFAULT_CITY) is None
    assert ref.get_city_price_ref("深圳市") is None


def test_each_ref_carries_full_provenance():
    """每条登记都要能独立署名：来源、数据期、分层、口径、粒度缺一不可。"""
    for city in ref.list_covered_cities():
        item = ref.get_city_price_ref(city)
        assert item is not None, city
        for field in REQUIRED_FIELDS:
            assert field in item, f"{city} 缺字段 {field}"
        assert item["avg_price"] > 0
        assert item["median_price"] > 0
        assert item["as_of"] == ref.PRICE_REF_AS_OF
        assert item["source_url"].startswith("https://")
        assert item["layer"] == "L2"
        assert "样本" in item["price_kind"]      # 必须点明是样本均价，不是成交价


def test_price_range_is_plausible():
    """数值合理性兜底：手抄错一位数（如 60145 → 601450）能被这里挡下。"""
    for city in ref.list_covered_cities():
        item = ref.get_city_price_ref(city)
        assert 3000 <= item["avg_price"] <= 150000, f"{city} 均价越界"
        # 样本均价通常高于中位数（右偏），但不强制；只要求中位数不越界
        assert 3000 <= item["median_price"] <= item["avg_price"] * 1.2


def test_city_suffix_and_unknown_city():
    assert ref.get_city_price_ref("北京市") is not None
    assert ref.get_city_price_ref("重庆市") is not None
    assert ref.get_city_price_ref("不存在市") is None
    assert ref.get_city_price_ref("") is None
    assert ref.get_city_price_ref(None) is None


def test_chongqing_scope_note():
    """重庆登记的是主城区口径，必须在展示字段里点明，否则会被读成全市均价。"""
    item = ref.get_city_price_ref("重庆")
    assert item["scope_note"] == "主城区"


def test_price_ref_meta_lists_all_cities():
    meta = ref.price_ref_meta()
    assert meta["as_of"] == ref.PRICE_REF_AS_OF
    assert set(meta["cities"]) == set(ref.CITY_PRICE_REFS)
    assert DEFAULT_CITY in meta["excludes"]


def _make_client(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(settings, "SEED_CRAWL_MODE", False)

    app = FastAPI()
    app.include_router(poi_routes.router, prefix="/api")

    def _override_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app)


def test_cities_endpoint_exposes_price_ref(monkeypatch):
    """接口要真的透出 price_ref：非深圳有对象，深圳为 null。"""
    client = _make_client(monkeypatch)
    res = client.get("/api/poi/cities")
    assert res.status_code == 200
    payload = res.json()
    items = {i["name"]: i for i in payload["items"]}

    assert payload["default"] == DEFAULT_CITY
    assert items[DEFAULT_CITY]["price_ref"] is None

    beijing = items["北京"]["price_ref"]
    assert beijing is not None
    assert beijing["avg_price"] == 60145
    assert beijing["as_of"] == ref.PRICE_REF_AS_OF
    assert beijing["source_short"] == ref.PRICE_REF_SOURCE_SHORT


def test_cities_price_ref_endpoint(monkeypatch):
    """口径登记端点：单独可查，便于评委核对来源，不返回任何小区级价格。"""
    client = _make_client(monkeypatch)
    res = client.get("/api/poi/cities/price-ref")
    assert res.status_code == 200
    meta = res.json()
    assert meta["source"] == ref.PRICE_REF_SOURCE_NAME
    assert "深圳" in meta["excludes"]
    assert "avg_price" not in meta          # 只给口径，不给具体城市数值
