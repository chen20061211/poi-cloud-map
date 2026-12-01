"""路由级 HTTP 回归：真正走 FastAPI 请求链路（依赖注入 / 参数校验 / 状态码 / 序列化），
不留「只有 service 有测试、路由层全靠手点」的缺口。

为什么要这一层：``poi_routes.py`` 有一半代码是**路由自身的行为**——参数互斥校验、
400/401/404/409/503 的语义、response_model 的字段裁剪、分页边界、鉴权三态。
这些用 service 单测永远测不到；而它们恰好是评委现场会点的按钮。

数据库用内存 SQLite 真实建表（与 test_ask.py / test_quality.py 同口径），
PostGIS 专属分支在 SQLite 下不可达，这里不假装覆盖。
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

import app.models.poi  # noqa: E402,F401  注册模型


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

    # 种子数据：两个区、两家银行、三个小区，价格与年代都拉开，便于验证筛选与排序
    from app.models.poi import Bank, Community

    session = factory()
    session.add_all([
        Bank(poi_id="B1", name="招商银行(科技园支行)", city="深圳市", district="南山区",
             lng=113.94, lat=22.53, address="科技园路1号", bank_type="招商银行",
             service_type="营业厅", business_hours="9-17", phone="0755-1", is_active=True),
        Bank(poi_id="B2", name="中国工商银行(福田支行)", city="深圳市", district="福田区",
             lng=114.05, lat=22.54, address="深南大道1号", bank_type="工商银行",
             service_type="营业厅", business_hours="9-17", phone="0755-2", is_active=True),
        Community(poi_id="C1", name="科苑花园", city="深圳市", district="南山区",
                  lng=113.95, lat=22.52, address="科苑路2号", avg_price=48000,
                  built_year=2002, property_fee=2.5, is_active=True),
        Community(poi_id="C2", name="梅林新村", city="深圳市", district="福田区",
                  lng=114.06, lat=22.57, address="梅林路3号", avg_price=72000,
                  built_year=1998, property_fee=1.8, is_active=True),
        Community(poi_id="C3", name="前海时代", city="深圳市", district="南山区",
                  lng=113.90, lat=22.51, address="前海路9号", avg_price=95000,
                  built_year=2015, property_fee=4.2, is_active=True),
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
    # 路由层测试默认放行审核接口（fail-closed 三态单独用 monkeypatch 测）
    monkey = pytest.MonkeyPatch()
    monkey.setattr(settings, "ADMIN_TOKEN", "", raising=False)
    monkey.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", True, raising=False)
    with TestClient(app) as c:
        yield c
    monkey.undo()


# ============ 列表 / 搜索 / 地图 ============
def test_banks_list_filters_and_paginates(client):
    r = client.get("/api/poi/banks", params={"district": "南山区", "page_size": 1})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1 and len(body["items"]) == 1
    assert body["items"][0]["name"] == "招商银行(科技园支行)"
    assert body["page"] == 1 and body["page_size"] == 1


def test_banks_sort_whitelist_falls_back_instead_of_500(client):
    r = client.get("/api/poi/banks", params={"sort_by": "'; drop table banks; --"})
    assert r.status_code == 200, "非法排序字段必须回退，不能 500"


def test_communities_rejects_inverted_price_range(client):
    r = client.get("/api/poi/communities", params={"price_min": 90000, "price_max": 40000})
    assert r.status_code == 400
    assert "price_min" in r.json()["detail"]


def test_communities_price_filter_returns_only_matches(client):
    r = client.get("/api/poi/communities", params={"price_max": 50000})
    assert r.status_code == 200
    names = [i["name"] for i in r.json()["items"]]
    assert names == ["科苑花园"]


def test_search_returns_scored_items_and_distance(client):
    r = client.get("/api/poi/search", params={"keyword": "招商", "limit": 5})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] >= 1
    assert body["items"][0]["name"].startswith("招商")
    assert "score" in body["items"][0]

    far = client.get("/api/poi/search", params={"keyword": "招商", "lng": 114.5})
    assert far.status_code == 400, "lng 缺 lat 必须 400，不能静默忽略"


def test_map_returns_both_layers_and_crops_by_bbox(client):
    r = client.get("/api/poi/map", params={"layers": "bank,community"})
    assert r.status_code == 200
    body = r.json()
    assert len(body["banks"]) == 2 and len(body["communities"]) == 3

    cropped = client.get("/api/poi/map", params={
        "layers": "community", "min_lng": 113.85, "min_lat": 22.48,
        "max_lng": 113.96, "max_lat": 22.53,
    }).json()
    # 视野裁剪：南山区两个小区在内，福田的梅林新村（114.06/22.57）必须被裁掉
    names = {c["name"] for c in cropped["communities"]}
    assert names == {"科苑花园", "前海时代"}


def test_map_etag_revalidation_returns_304(client):
    first = client.get("/api/poi/map", params={"layers": "bank"})
    etag = first.headers.get("etag")
    assert etag
    again = client.get("/api/poi/map", params={"layers": "bank"},
                       headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.content in (b"", None)


# ============ 框选 / 关联查询 ============
def test_bounds_returns_count_and_split_layers(client):
    r = client.get("/api/poi/bounds", params={
        "min_lng": 113.88, "min_lat": 22.50, "max_lng": 113.96, "max_lat": 22.54,
        "layers": "bank,community",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["count"] >= 2
    assert body["truncated"] is False
    assert any(b["name"].startswith("招商") for b in body["banks"])


def test_nearby_endpoints_return_distance(client):
    community_id = client.get("/api/poi/communities").json()["items"][0]["id"]
    banks = client.get(f"/api/poi/community/{community_id}/nearby-banks", params={"radius": 3000})
    assert banks.status_code == 200
    assert banks.json()["count"] >= 1
    assert banks.json()["banks"][0]["distance"] is not None

    bank_id = client.get("/api/poi/banks").json()["items"][0]["id"]
    comms = client.get(f"/api/poi/bank/{bank_id}/nearby-communities", params={"radius": 5000})
    assert comms.status_code == 200
    assert comms.json()["communities"][0]["distance"] >= 0


def test_nearby_unknown_id_returns_404_not_500(client):
    r = client.get("/api/poi/community/99999/nearby-banks")
    assert r.status_code == 404, "查不到目标 POI 应是 404，而不是拿空结果糊过去"


# ============ 统计接口 ============
def test_stats_bank_density_and_price_distribution(client):
    density = client.get("/api/poi/stats/bank-density").json()["items"]
    assert sum(d["count"] for d in density) == 2
    assert {d["district"] for d in density} == {"南山区", "福田区"}

    buckets = client.get("/api/poi/stats/price-distribution").json()["items"]
    assert [b["range"] for b in buckets] == ["<2万", "2-3万", "3-5万", "5-8万", ">8万"]
    assert sum(b["count"] for b in buckets) == 3


def test_price_baseline_is_traceable(client):
    body = client.get("/api/poi/price-baseline").json()
    # 价格卡旁边那枚「估算」徽标点开就是这个接口：必须能回溯到公开来源与口径边界
    assert body["source_layer"], "公开来源分层说明不能为空"
    assert body["headline"] and body["caveats"]
    assert body["baseline_id"] and body["as_of"]


def test_hot_regions_and_freshness_and_closed_loop(client):
    """热点 / 新鲜度 / 闭环三个统计接口。

    热点这块顺带守住一个线上报障：顶部切到广州后，洞察页「查询热点区域」
    仍列着深圳的福田区。原因是接口只按 district 分组、完全没管 city——
    区县名只在城市内可比，必须按城市收口。
    """
    # 深圳两条带城市的日志 + 一条「没解析出城市」的旧式日志（只带区县）
    client.get("/api/poi/banks", params={"city": "深圳市", "district": "南山区"})
    client.get("/api/poi/banks", params={"city": "深圳", "district": "福田区"})
    client.get("/api/poi/banks", params={"district": "南山区"})

    sz = {d["district"]: d["count"]
          for d in client.get("/api/poi/stats/hot-regions", params={"city": "深圳"}).json()["items"]}
    # 「深圳」与「深圳市」两种写法都要命中；空城市那条靠本市区县名单回补
    assert sz == {"南山区": 2, "福田区": 1}, sz

    # 广州：库里没有广州点位、也没有广州日志 → 必须为空，不能回落到深圳
    assert client.get("/api/poi/stats/hot-regions",
                      params={"city": "广州"}).json()["items"] == []

    # 不带 city 仍返回全量（管理端排障 / 旧前端兼容）
    all_rows = client.get("/api/poi/stats/hot-regions").json()["items"]
    assert {d["district"] for d in all_rows} == {"南山区", "福田区"}
    assert isinstance(all_rows, list)

    fresh = client.get("/api/poi/stats/freshness").json()
    summary = fresh["summary"]
    assert summary["record_count"] == 5
    assert summary["coverage_ratio"] > 0
    assert isinstance(fresh["districts"], list) and fresh["districts"]

    loop = client.get("/api/poi/stats/closed-loop").json()
    assert loop["corrections"]["adoption_rate"] >= 0
    assert loop["data"]["verified_price_ratio"] >= 0
    assert "query_log_count" in loop["feedback_loop"]


# ============ 纠错闭环 ============
def test_correction_submit_queue_and_review(client):
    bank_id = client.get("/api/poi/banks").json()["items"][0]["id"]
    submit = client.post("/api/poi/corrections", json={
        "target_type": "bank", "target_id": bank_id, "poi_name": "招商银行(科技园支行)",
        "field": "phone", "old_value": "0755-1", "new_value": "0755-99999999",
        "note": "网点电话变更",
    })
    assert submit.status_code == 200, submit.text
    body = submit.json()
    assert body["id"] >= 1
    assert body["status"] == "pending"
    assert body["ai_suggestion"], "AI 审核建议即使无 Key 也必须给出规则版结论"

    queue = client.get("/api/poi/corrections", params={"status": "pending"}).json()
    assert len(queue["items"]) >= 1

    review = client.post(f"/api/poi/corrections/{body['id']}/review", json={"approve": True})
    assert review.status_code == 200
    assert review.json()["status"] == "approved"

    # 采纳后主表字段真的被写回（闭环不能只改状态）
    after = client.get("/api/poi/banks", params={"keyword": "招商"}).json()["items"][0]
    assert after["phone"] == "0755-99999999"


def test_data_versions_endpoint_lists_history(client):
    body = client.get("/api/poi/data-versions").json()
    assert isinstance(body["items"], list)


# ============ 鉴权三态 ============
def test_admin_fail_closed_when_token_not_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "", raising=False)
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", False, raising=False)
    r = client.get("/api/poi/corrections")
    assert r.status_code == 503
    assert "ADMIN_TOKEN" in r.json()["detail"]


def test_admin_rejects_wrong_token(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "s3cret", raising=False)
    assert client.get("/api/poi/corrections").status_code == 401
    ok = client.get("/api/poi/corrections", headers={"X-Admin-Token": "s3cret"})
    assert ok.status_code == 200
    bearer = client.get("/api/poi/corrections", headers={"Authorization": "Bearer s3cret"})
    assert bearer.status_code == 200
