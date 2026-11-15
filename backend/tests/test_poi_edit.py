"""人工录入 / 主表直接编辑 / 字段级变更审计的回归测试。

覆盖赛题四宣讲的四个追问：数据来源（爬虫 vs 人工录入）、每条信息可编辑、
编辑入口、变更可追溯。用内存 SQLite + StaticPool，不连 PostgreSQL、
不触发调度器；接口测试只挂 edit_router + poi_router 的轻量 FastAPI 应用。
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.api.edit_routes as edit_routes  # noqa: E402
import app.api.poi_routes as poi_routes  # noqa: E402
from app.api.edit_routes import router as edit_router  # noqa: E402
from app.api.poi_routes import router as poi_router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.models.poi import (Bank, Community, DataEdit, DataVersion,  # noqa: E402
                            PriceQuote)
from app.services import edit_service, estate_service, price_crawl_service  # noqa: E402

import app.models.poi  # noqa: E402,F401


@pytest.fixture
def db_factory():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True)
    yield factory
    engine.dispose()


@pytest.fixture
def client(monkeypatch, db_factory):
    app = FastAPI()
    app.include_router(poi_router, prefix="/api")
    app.include_router(edit_router, prefix="/api")

    def override_db():
        db = db_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "")
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", True)
    edit_routes._reset_edit_rate_limit()
    poi_routes._reset_crawl_rate_limit()
    with TestClient(app) as c:
        yield c, db_factory
    app.dependency_overrides.clear()


def _bank(factory, **kwargs):
    db = factory()
    data = dict(poi_id="B-TEST", name="测试支行", city="深圳市", district="南山区",
                lng=113.95, lat=22.54, phone="0755-11111111",
                source="web", is_active=True)
    data.update(kwargs)
    obj = Bank(**data)
    db.add(obj)
    db.commit()
    oid = obj.id
    db.close()
    return oid


def _community(factory, **kwargs):
    db = factory()
    data = dict(poi_id="C-TEST", name="测试小区", city="深圳市", district="南山区",
                lng=113.95, lat=22.54, avg_price=52000.0,
                price_low=48000.0, price_high=56000.0, confidence=0.8,
                source="crawled", price_origin="crawled", price_as_of="2026-10",
                price_ref_url="file://prices/index.html", price_sample_count=36,
                is_active=True)
    data.update(kwargs)
    obj = Community(**data)
    db.add(obj)
    db.commit()
    oid = obj.id
    db.close()
    return oid


# ============ 字段元数据 / 白名单 ============
def test_field_schema_exposes_whitelist_but_no_internal_columns():
    schema = edit_service.field_schema()
    assert set(schema["types"]) == {"bank", "community"}
    for target, meta in schema["types"].items():
        keys = {f["key"] for f in meta["fields"]}
        assert keys == edit_service.EDITABLE[target]
        assert not (keys & {"id", "poi_id", "source", "price_origin", "version_id",
                            "created_at", "updated_at", "tags", "facilities"})
        assert {f["key"] for f in meta["fields"] if f["required"]} == {"name", "lng", "lat"}
        assert all(f["label"] and f["hint"] for f in meta["fields"])


def test_field_schema_declares_data_sources_and_price_priority():
    schema = edit_service.field_schema()
    kinds = {s["kind"] for s in schema["sources"]}
    assert {"api", "crawler", "manual", "seed"} <= kinds
    assert any(s["key"] == "manual" for s in schema["sources"])
    assert schema["price_priority"] == ["user_verified", "crawled", "estimated"]


# ============ 人工录入 ============
def test_create_bank_is_marked_manual_and_writes_field_level_audit(db_factory):
    db = db_factory()
    result = edit_service.create_poi(
        db, "bank",
        {"name": "招商银行科技园支行", "district": "南山区",
         "lng": 113.95, "lat": 22.54, "phone": "0755-12345678"},
        reason="现场核实补录", actor="tester",
    )
    row = result["item"]
    assert row["source"] == "manual"
    assert row["poi_id"].startswith("manual-")
    assert row["city"] == "深圳" and row["is_active"] is True
    assert result["action"] == "create" and "name" in result["changed"]

    audit = db.query(DataEdit).order_by(DataEdit.id.desc()).first()
    assert audit.action == "create" and audit.source == "manual"
    assert audit.actor == "tester" and audit.reason == "现场核实补录"
    changes = json.loads(audit.changes_json)
    assert all(c["old"] is None and c["label"] for c in changes)
    assert {c["field"] for c in changes} >= {"name", "lng", "lat", "phone"}
    version = db.query(DataVersion).order_by(DataVersion.id.desc()).first()
    assert version.source == "manual" and version.record_count == 1
    db.close()


def test_create_community_with_price_is_user_verified_without_estimate_band(db_factory):
    db = db_factory()
    row = edit_service.create_poi(
        db, "community",
        {"name": "人工录入小区", "district": "福田区", "lng": 114.05,
         "lat": 22.53, "avg_price": 88000.0},
    )["item"]
    assert row["source"] == "user_verified"
    assert row["price_origin"] == "user_verified"
    assert row["avg_price"] == 88000.0
    assert row["price_low"] is None and row["price_high"] is None
    assert row["confidence"] == 1.0
    assert row["price_ref_url"] == "" and row["price_sample_count"] == 0
    assert row["price_as_of"]  # 数据期置为当前月
    db.close()


def test_create_rejects_duplicate_same_name_and_district(db_factory):
    db = db_factory()
    payload = {"name": "重复的网点", "district": "南山区", "lng": 113.9, "lat": 22.5}
    edit_service.create_poi(db, "bank", payload)
    with pytest.raises(edit_service.DuplicatePoi):
        edit_service.create_poi(db, "bank", payload)
    assert db.query(Bank).count() == 1
    db.close()


@pytest.mark.parametrize("payload, keyword", [
    ({"name": "缺坐标", "lng": 113.9}, "纬度"),
    ({"lng": 113.9, "lat": 22.5}, "名称"),
    ({"name": "越界坐标", "lng": 200, "lat": 22.5}, "经度"),
    ({"name": "非法年代", "lng": 113.9, "lat": 22.5, "avg_price": "abc"}, "须为数字"),
    ({"name": "未知字段", "lng": 113.9, "lat": 22.5, "poi_id": "hack"}, "白名单"),
])
def test_create_validates_required_range_and_whitelist(db_factory, payload, keyword):
    db = db_factory()
    target = "community" if "avg_price" in payload else "bank"
    with pytest.raises(edit_service.EditValidationError) as exc:
        edit_service.create_poi(db, target, payload)
    assert keyword in str(exc.value)
    db.close()


def test_coerce_bool_and_numeric_boundaries():
    assert edit_service._coerce("bank", "is_active", "是") is True
    assert edit_service._coerce("bank", "is_active", "false") is False
    assert edit_service._coerce("community", "built_year", "2008") == 2008
    assert edit_service._coerce("bank", "lng", "113.95") == 113.95
    with pytest.raises(edit_service.EditValidationError):
        edit_service._coerce("community", "property_fee", 999)
    with pytest.raises(edit_service.EditValidationError):
        edit_service._coerce("bank", "is_active", "maybe")


def test_reason_and_text_are_redacted_before_audit(db_factory):
    db = db_factory()
    secret = "https://restapi.amap.com/v3/place/text?key=SECRET_KEY_123"
    edit_service.create_poi(db, "bank",
                            {"name": "脱敏网点", "lng": 113.9, "lat": 22.5},
                            reason=secret)
    audit = db.query(DataEdit).first()
    assert "SECRET_KEY_123" not in audit.reason
    db.close()


# ============ 直接编辑 ============
def test_update_records_only_changed_fields(db_factory):
    db = db_factory()
    bid = _bank(db_factory)
    result = edit_service.update_poi(
        db, "bank", bid,
        {"phone": "0755-99999999", "name": "测试支行"}, reason="核实电话",
    )
    assert result["changed"] == ["phone"]
    assert result["item"]["phone"] == "0755-99999999"
    audit = db.query(DataEdit).order_by(DataEdit.id.desc()).first()
    changes = json.loads(audit.changes_json)
    assert changes == [{"field": "phone", "label": "联系电话",
                        "old": "0755-11111111", "new": "0755-99999999"}]
    assert audit.reason == "核实电话"
    db.close()


def test_update_noop_does_not_write_audit_or_version(db_factory):
    db = db_factory()
    bid = _bank(db_factory)
    result = edit_service.update_poi(db, "bank", bid, {"phone": "0755-11111111"})
    assert result["changed"] == []
    assert db.query(DataEdit).count() == 0
    assert db.query(DataVersion).count() == 0
    db.close()


def test_update_missing_poi_raises_not_found(db_factory):
    db = db_factory()
    with pytest.raises(edit_service.PoiNotFound):
        edit_service.update_poi(db, "bank", 999999, {"phone": "0755-00000000"})
    db.close()


def test_manual_price_edit_promotes_priority_and_keeps_original_quote(db_factory):
    """人工改价不能悄悄删掉合规采集凭证，也不能让估算/爬虫覆盖人工核实价。"""
    db = db_factory()
    cid = _community(db_factory)
    quote = PriceQuote(name="测试小区", avg_price=52000.0, as_of="2026-10",
                       community_id=cid, matched=True, applied=True,
                       signature="sig-fixed-0001")
    db.add(quote)
    db.commit()

    result = edit_service.update_poi(db, "community", cid,
                                     {"avg_price": 91000.0}, reason="业主核实")
    row = result["item"]
    assert row["avg_price"] == 91000.0
    assert row["source"] == "user_verified"
    assert row["price_origin"] == "user_verified"
    assert row["price_low"] is None and row["price_high"] is None
    assert row["confidence"] == 1.0
    assert row["price_ref_url"] == ""  # 现价不再是网页采集价
    # 原始凭证仍在，不会被人工改动抹掉
    assert db.query(PriceQuote).filter(PriceQuote.community_id == cid).count() == 1
    audit = json.loads(db.query(DataEdit).first().changes_json)
    assert audit[0]["old"] == 52000.0 and audit[0]["new"] == 91000.0

    # 兜底预估（含 force）只重估 estimated 行
    estate_service.run_estimation(db, force=True)
    db.expire_all()
    assert db.get(Community, cid).avg_price == 91000.0
    # 合规房价采集显式跳过人工核实价
    ok, why = price_crawl_service._can_apply(db.get(Community, cid),
                                             {"as_of": "2026-11", "avg_price": 70000.0})
    assert ok is False and "人工核实" in why
    db.close()


def test_list_edits_and_trace_are_time_ordered(db_factory):
    db = db_factory()
    bid = _bank(db_factory)
    edit_service.update_poi(db, "bank", bid, {"phone": "0755-22222222"})
    edit_service.update_poi(db, "bank", bid, {"phone": "0755-33333333"})
    rows = edit_service.list_edits(db, "bank", bid)
    assert len(rows) == 2
    assert rows[0]["changes"][0]["old"] == "0755-22222222"
    assert rows[0]["changes"][0]["new"] == "0755-33333333"
    trace = edit_service.edit_trace(db, "bank", bid)
    assert trace["total"] == 2 and trace["target_type"] == "bank"
    db.close()


# ============ 路由层 ============
def test_edit_fields_is_public_readonly(client):
    c, _ = client
    r = c.get("/api/poi/edit-fields")
    assert r.status_code == 200
    body = r.json()
    assert "types" in body and "sources" in body and "price_priority" in body


def test_create_bank_api_then_visible_in_list(client):
    c, _ = client
    r = c.post("/api/poi/banks", json={
        "fields": {"name": "人工录入支行", "district": "南山区",
                   "lng": 113.95, "lat": 22.54},
        "reason": "接口测试",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["item"]["source"] == "manual"
    listed = c.get("/api/poi/banks").json()["items"]
    assert any(x["source"] == "manual" for x in listed)


def test_create_duplicate_and_bad_field_return_standard_status(client):
    c, _ = client
    payload = {"fields": {"name": "重复支行", "district": "罗湖区",
                          "lng": 114.1, "lat": 22.55}}
    assert c.post("/api/poi/banks", json=payload).status_code == 200
    assert c.post("/api/poi/banks", json=payload).status_code == 409
    bad = c.post("/api/poi/banks", json={"fields": {"name": "X", "poi_id": "hack",
                                                    "lng": 114.1, "lat": 22.55}})
    assert bad.status_code == 400 and "白名单" in bad.json()["detail"]


def test_update_api_404_400_and_success(client):
    c, _ = client
    assert c.put("/api/poi/banks/999999", json={"fields": {"phone": "123"}}).status_code == 404
    assert c.put("/api/poi/banks/abc", json={"fields": {}}).status_code == 422
    bid = _bank(client[1])
    r = c.put(f"/api/poi/banks/{bid}", json={"fields": {"phone": "0755-88888888"}})
    assert r.status_code == 200 and r.json()["changed"] == ["phone"]
    r = c.put("/api/poi/communities/1", json={"fields": {"avg_price": -1}})
    assert r.status_code in (400, 404)


def test_edits_and_trace_require_admin_token(client, monkeypatch):
    c, factory = client
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "secret-token")
    assert c.get("/api/poi/edits").status_code == 401
    assert c.get("/api/poi/edits/bank/1").status_code == 401
    headers = {"X-Admin-Token": "secret-token"}
    assert c.get("/api/poi/edits", headers=headers).status_code == 200
    assert c.get("/api/poi/edits/bank/1", headers=headers).status_code == 200
    assert c.get("/api/poi/edit-fields").status_code == 200  # 字段清单仍公开


def test_edits_fail_closed_without_token(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "")
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", False)
    assert c.get("/api/poi/edits").status_code == 503
    assert c.post("/api/poi/banks", json={"fields": {
        "name": "X", "lng": 113.9, "lat": 22.5}}).status_code == 503


def test_edit_rate_limit_returns_429_with_retry_after(client, monkeypatch):
    c, _ = client
    edit_routes._reset_edit_rate_limit()
    monkeypatch.setattr(edit_routes._EDIT_LIMITER, "limit", 2)
    for i in range(2):
        assert c.put(f"/api/poi/banks/{100 + i}", json={
            "fields": {"phone": "0755-00000000"}}).status_code == 404
    r = c.put("/api/poi/banks/999", json={"fields": {"phone": "0755-00000000"}})
    assert r.status_code == 429
    assert "Retry-After" in r.headers and "编辑过于频繁" in r.json()["detail"]


def test_edit_trace_api_returns_field_level_history(client):
    c, factory = client
    bid = _bank(factory)
    c.put(f"/api/poi/banks/{bid}", json={"fields": {"phone": "0755-77777777"},
                                         "reason": "电话变更"})
    r = c.get(f"/api/poi/edits/bank/{bid}")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1
    assert body["items"][0]["changes"][0]["label"] == "联系电话"
    assert body["items"][0]["reason"] == "电话变更"


def test_full_openapi_registers_all_edit_paths(monkeypatch):
    """导入真实 main 应用确认路由已挂载，而不是只在单测的轻量 app 里可用。

    main.py 导入时会 create_all / 跑幂等迁移，默认 DATABASE_URL 指向本机
    PostgreSQL；这里先把 engine 与 SessionLocal 换成内存 SQLite，避免测试
    依赖外部数据库或卡在连接超时上。
    """
    import app.core.database as database
    import app.services.crawler as crawler_module
    import app.services.price_crawl_service as price_service_module
    sqlite_engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(sqlite_engine)
    local_session = sessionmaker(bind=sqlite_engine, expire_on_commit=False)
    monkeypatch.setattr(database, "engine", sqlite_engine)
    monkeypatch.setattr(database, "SessionLocal", local_session)
    # main.py 启动自愈会调用 crawler 的恢复函数；它在模块级就绑定了
    # SessionLocal，只改 database.SessionLocal 不够，仍会去连默认 PostgreSQL。
    monkeypatch.setattr(crawler_module, "SessionLocal", local_session)
    monkeypatch.setattr(price_service_module, "SessionLocal", local_session)
    sys.modules.pop("app.main", None)
    import app.main as main_module
    app = main_module.app
    paths = app.openapi()["paths"]
    assert "/api/poi/edit-fields" in paths
    assert "post" in paths["/api/poi/banks"]
    assert "put" in paths["/api/poi/banks/{bank_id}"]
    assert "post" in paths["/api/poi/communities"]
    assert "put" in paths["/api/poi/communities/{community_id}"]
    assert "/api/poi/edits" in paths
    assert "/api/poi/edits/{target_type}/{target_id}" in paths
