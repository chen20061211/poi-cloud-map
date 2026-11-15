"""房价「构成解释」回归：模型权重表与解释共用一份口径，接口把库值拆成可核对的步骤。

覆盖三层：
1. 纯函数 ``feature_factors`` —— 加成项逐条可数、老旧与高端互斥、配套独立累加；
2. 纯函数 ``explain_price`` —— 点估计与入库值逐元一致、可信度拆分可复算、区间
   上下界不越出公开带、无库值时明确标注为「理论值」；
3. 路由 ``GET /api/poi/community/{id}/price-explain`` —— 404 / 409 / 200 三态，
   以及返回体里的基准编号、特征项与口径边界（评委现场可核验）。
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

from app.api.poi_routes import router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.data import price_baseline  # noqa: E402
from app.services.estate_service import explain_price, feature_factors  # noqa: E402

import app.models.poi  # noqa: E402,F401  注册模型


# ============ 1. 权重表 ============
def test_feature_factors_old_and_luxury_are_exclusive():
    old = feature_factors("红岭职工宿舍", [])
    assert [f["key"] for f in old] == ["name_old"]
    assert old[0]["delta_pct"] == -15.0

    luxury = feature_factors("湾畔公馆", [])
    assert [f["key"] for f in luxury] == ["name_luxury"]
    assert luxury[0]["delta_pct"] == 18.0


def test_feature_factors_accumulate_facilities_independently():
    fs = feature_factors("科苑花园", ["地铁", "学校", "医院", "购物"])
    keys = [f["key"] for f in fs]
    assert keys == ["name_luxury", "fac_metro", "fac_school",
                    "fac_hospital", "fac_commerce"]
    # 18 + 8 + 6 + 3 + 7 = 42，与 estimate_one 使用的加成完全同源
    assert sum(f["delta_pct"] for f in fs) == 42.0


def test_feature_factors_empty_for_plain_name():
    assert feature_factors("梅林一村", []) == []


# ============ 2. 解释纯函数 ============
def test_explain_price_stored_value_is_reported_verbatim():
    info = explain_price("南山区", "科苑花园", ["地铁"], 113.95, 22.52,
                         price=48000, price_low=45000, price_high=51000,
                         confidence=0.75, source="estimated")
    point = next(s for s in info["steps"] if s["key"] == "point")
    assert point["value"] == 48000
    assert "入库值" in point["detail"]
    band = next(s for s in info["steps"] if s["key"] == "spread")
    assert band["value"] == [45000, 51000]
    assert "不是统计置信区间" in band["detail"]


def test_explain_price_confidence_parts_add_up():
    info = explain_price("南山区", "科苑花园", ["地铁", "学校", "医院", "购物"],
                         113.95, 22.52, price=48000, confidence=0.85,
                         source="user_verified")
    # 0.5 基础 + 0.15 板块 + 0.3 真实标注 + 0.1 配套 + 0.1 名称
    assert info["confidence"] == 0.85
    assert [p["label"] for p in info["confidence_parts"]][:2] == ["基础分", "板块级基准"]
    assert sum(p["weight"] for p in info["confidence_parts"]) == pytest.approx(1.0)


def test_explain_price_without_stored_value_flags_theoretical():
    info = explain_price("福田区", "梅林新村", [], 114.06, 22.57)
    point = next(s for s in info["steps"] if s["key"] == "point")
    assert "理论值" in point["detail"]
    assert info["confidence"] <= 1.0


def test_explain_price_baseline_is_registered():
    info = explain_price("南山区", "科苑花园", [], 113.95, 22.52, price=48000)
    assert info["baseline"]["id"] == price_baseline.BASELINE_ID
    assert info["baseline"]["granularity"]
    assert len(info["caveats"]) == 4


# ============ 3. 路由三态 ============
def _factory():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)


@pytest.fixture
def client():
    factory = _factory()
    from app.models.poi import Community

    session = factory()
    session.add_all([
        Community(poi_id="P1", name="科苑花园", city="深圳市", district="南山区",
                  lng=113.95, lat=22.52, avg_price=48000, price_low=45000,
                  price_high=51000, confidence=0.75, source="estimated",
                  facilities=["地铁", "学校"], built_year=2002, property_fee=2.5,
                  is_active=True),
        Community(poi_id="P2", name="待估小区", city="深圳市", district="南山区",
                  lng=113.96, lat=22.53, avg_price=None, is_active=True),
        # 合规实采价：不是模型算出来的，接口必须返回来源与凭证而非估算拆解
        Community(poi_id="P3", name="实采小区", city="深圳市", district="南山区",
                  lng=113.97, lat=22.54, avg_price=118000,
                  price_low=108000, price_high=129000, confidence=1.0,
                  source="crawled", price_origin="crawled",
                  price_as_of="2026-10", price_ref_url="file://prices/index.html",
                  price_sample_count=52, is_active=True),
    ])
    session.commit()
    session.close()

    app = FastAPI()
    app.include_router(router, prefix="/api")

    def _override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    monkey = pytest.MonkeyPatch()
    monkey.setattr(settings, "ADMIN_TOKEN", "", raising=False)
    monkey.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", True, raising=False)
    with TestClient(app) as c:
        yield c
    monkey.undo()


def test_price_explain_returns_full_breakdown(client):
    r = client.get("/api/poi/community/1/price-explain")
    assert r.status_code == 200
    body = r.json()
    assert body["avg_price"] == 48000
    assert body["baseline"]["id"] == price_baseline.BASELINE_ID
    assert [s["key"] for s in body["steps"]] == [
        "baseline", "feature", "point", "spread", "confidence"]
    # 花园 +18、地铁 +8、学校 +6
    assert body["bonus_pct"] == 32.0
    assert body["caveats"] and body["source"] == "estimated"


def test_price_explain_404_for_unknown_community(client):
    r = client.get("/api/poi/community/999/price-explain")
    assert r.status_code == 404


def test_price_explain_409_when_price_missing(client):
    r = client.get("/api/poi/community/2/price-explain")
    assert r.status_code == 409
    assert "尚无均价" in r.json()["detail"]


def test_price_explain_for_crawled_price_reports_source_not_model(client):
    """实采价绝不能被套上「基准带 + 特征加成」的估算解释。"""
    r = client.get("/api/poi/community/3/price-explain")
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "observed" and body["price_origin"] == "crawled"
    assert body["avg_price"] == 118000 and body["price_as_of"] == "2026-10"
    assert body["price_ref_url"] == "file://prices/index.html"
    assert body["price_sample_count"] == 52
    assert "steps" not in body and "bonus_pct" not in body
    assert any("不是" in c for c in body["caveats"])
