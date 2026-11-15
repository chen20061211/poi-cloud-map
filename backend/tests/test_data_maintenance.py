"""第四轮软件升级回归：批量导入 / 乐观锁 / 停用恢复 / 审计导出 / 失败任务重跑。

这四项补的是「数据维护闭环」上的断点，而不是新业务表：
- 人工录入从单条扩到批量，但每行仍走 create_poi 的完整校验与留痕；
- 编辑有版本号，两人并发时后提交者拿到 409 而不是静默覆盖；
- 停用后记录仍可在管理端找回并恢复；
- 失败采集任务能用原配置重跑，审计记录可导出成证据。

沿用 test_poi_edit.py 的内存 SQLite + StaticPool 模式，不连 PostgreSQL、
不启调度器、不发起任何真实网络请求。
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
from app.models.poi import Bank, Community, CrawlTask, DataEdit, DataVersion  # noqa: E402
from app.services import edit_service, import_service  # noqa: E402

import app.models.poi  # noqa: E402,F401


@pytest.fixture
def db_factory():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, future=True, expire_on_commit=False)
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
    data = dict(poi_id="B-MAINT", name="维护测试支行", city="深圳市",
                district="南山区", lng=113.95, lat=22.54,
                phone="0755-11111111", source="web", is_active=True)
    data.update(kwargs)
    obj = Bank(**data)
    db.add(obj)
    db.commit()
    oid = obj.id
    db.close()
    return oid


def _failed_task(factory, *, category="bank", status="failed", config=None):
    db = factory()
    task = CrawlTask(
        category=category, city="深圳市", district="南山区", keyword="银行",
        status=status, source="web", error="服务重启：任务中断",
        config_json=json.dumps(config or {
            "source": "web", "category": "bank", "city": "深圳市",
            "district": "南山区", "keyword": "银行", "max_pages": 7,
            "interval_ms": 1500, "targets": ["file://banks/index.html"],
            "trigger_type": "manual",
        }, ensure_ascii=False),
    )
    db.add(task)
    db.commit()
    tid = task.id
    db.close()
    return tid


# ============ 乐观锁 ============
def test_revision_starts_at_one_and_conflict_is_rejected(client, db_factory):
    c, factory = client
    oid = _bank(factory)

    r = c.put(f"/api/poi/banks/{oid}", json={
        "fields": {"phone": "0755-22222222"},
        "expected_revision": 1, "reason": "第一次改",
    })
    assert r.status_code == 200, r.text
    assert r.json()["item"]["revision"] == 2

    # 拿着旧版本再提交：必须 409，且不能覆盖第一次的改动
    stale = c.put(f"/api/poi/banks/{oid}", json={
        "fields": {"phone": "0755-33333333"},
        "expected_revision": 1, "reason": "用旧版本覆盖",
    })
    assert stale.status_code == 409
    assert "版本" in stale.json()["detail"]

    db = factory()
    assert db.get(Bank, oid).phone == "0755-22222222"
    assert db.get(Bank, oid).revision == 2
    db.close()

    # 不传 expected_revision 的旧客户端仍可正常写入，只是不参与并发控制
    ok = c.put(f"/api/poi/banks/{oid}", json={"fields": {"phone": "0755-44444444"}})
    assert ok.status_code == 200 and ok.json()["item"]["revision"] == 3


# ============ 停用 / 恢复 ============
def test_deactivate_hides_from_public_list_and_can_be_restored(client, db_factory):
    c, factory = client
    oid = _bank(factory)

    r = c.post(f"/api/poi/active/bank/{oid}", json={
        "enabled": False, "reason": "网点已撤销", "expected_revision": 1,
    })
    assert r.status_code == 200, r.text
    assert r.json()["item"]["is_active"] is False
    assert r.json()["item"]["revision"] == 2

    # 公共列表过滤掉已停用行
    names = [x["name"] for x in c.get("/api/poi/banks").json()["items"]]
    assert "维护测试支行" not in names

    # 管理端反向视图能找回，并给出恢复所需信息
    inactive = c.get("/api/poi/inactive").json()
    assert inactive["total"] == 1
    row = inactive["items"][0]
    assert row["id"] == oid and row["target_type"] == "bank"
    assert row["revision"] == 2

    back = c.post(f"/api/poi/active/bank/{oid}", json={
        "enabled": True, "reason": "误停用，恢复", "expected_revision": 2,
    })
    assert back.status_code == 200 and back.json()["item"]["is_active"] is True
    assert "维护测试支行" in [x["name"] for x in c.get("/api/poi/banks").json()["items"]]
    assert c.get("/api/poi/inactive").json()["total"] == 0

    # 停用两次不制造噪声留痕
    again = c.post(f"/api/poi/active/bank/{oid}", json={"enabled": True})
    assert again.status_code == 200 and again.json()["changed"] == []

    db = factory()
    assert db.query(DataEdit).count() == 2       # 停用 + 恢复各一条
    assert db.query(DataVersion).count() == 2
    assert db.get(Bank, oid).poi_id == "B-MAINT"  # 停用不删行
    db.close()


# ============ CSV 批量人工录入 ============
def test_import_template_is_bom_csv_and_driven_by_field_meta(client):
    c, _ = client
    r = c.get("/api/poi/import/template?target_type=community")
    assert r.status_code == 200
    assert r.content.startswith(b"\xef\xbb\xbf")
    text = r.content.decode("utf-8-sig")
    assert "均价（元/㎡）" in text and "是否有效" in text
    assert "示例花园" in text


def test_import_partial_success_reports_row_numbers_and_batch_audit(client, db_factory):
    c, factory = client
    csv_text = (
        "网点名称,区县,经度,纬度,联系电话\n"
        "A支行,南山区,113.9,22.5,111\n"
        "B支行,福田区,114.0,22.6,222\n"
        "坏行,南山区,abc,22.5,333\n"
    )
    r = c.post("/api/poi/import/bank", json={"csv": csv_text, "reason": "单元测试批次"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 3 and body["created"] == 2 and body["failed"] == 1
    assert body["batch_id"].startswith("imp-")
    assert body["errors"][0]["row"] == 4 and "经度" in body["errors"][0]["message"]

    db = factory()
    rows = db.query(Bank).filter(Bank.name.in_(["A支行", "B支行"])).all()
    assert len(rows) == 2
    assert all(x.source == "manual" and x.poi_id.startswith("manual-") for x in rows)
    # 每行都写了字段级审计，且带同一批次号
    edits = db.query(DataEdit).all()
    assert len(edits) == 2
    assert all(body["batch_id"] in e.reason for e in edits)
    db.close()


def test_import_accepts_english_headers_and_preserves_price_priority(client, db_factory):
    c, factory = client
    csv_text = (
        "name,district,lng,lat,avg_price\n"
        "人工核实小区,南山区,113.95,22.54,88000\n"
    )
    r = c.post("/api/poi/import/community", json={"csv": csv_text})
    assert r.status_code == 200 and r.json()["created"] == 1, r.text

    db = factory()
    row = db.query(Community).filter(Community.name == "人工核实小区").one()
    assert row.source == "user_verified" and row.price_origin == "user_verified"
    assert row.avg_price == 88000.0 and row.price_low is None
    db.close()


def test_import_rejects_unknown_header_and_oversize(client):
    c, _ = client
    bad = c.post("/api/poi/import/bank", json={"csv": "foo,bar\n1,2\n"})
    assert bad.status_code == 400 and "表头" in bad.json()["detail"]
    empty = c.post("/api/poi/import/bank", json={"csv": "  "})
    assert empty.status_code == 400


# ============ 变更审计导出 ============
def test_export_data_edits_guards_csv_injection(client, db_factory):
    _, factory = client
    db = factory()
    db.add(DataEdit(
        target_type="bank", target_id=1,
        poi_name='=HYPERLINK("http://example.com","点我")',
        action="create", changes_json=json.dumps([
            {"field": "phone", "label": "联系电话", "old": None, "new": "=1+1"},
        ], ensure_ascii=False),
        reason="=cmd", source="manual", actor="admin",
    ))
    db.commit()
    db.close()

    c, _ = client
    r = c.get("/api/poi/export/data-edits.csv")
    assert r.status_code == 200
    assert r.content.startswith(b"\xef\xbb\xbf")
    text = r.content.decode("utf-8-sig")
    assert "审计ID" in text and "字段级变更" in text
    # 公式前缀统一加单引号，Excel / WPS 打开不会执行
    assert "'=HYPERLINK" in text
    assert ",=HYPERLINK" not in text
    assert "联系电话：" in text


# ============ 失败任务重跑 ============
def test_retry_failed_task_reuses_original_config(client, db_factory, monkeypatch):
    c, factory = client
    tid = _failed_task(factory)
    calls = {}

    def fake_run(*args, **kwargs):
        calls["args"] = args
        calls["kwargs"] = kwargs
        return 999

    monkeypatch.setattr(poi_routes.crawler, "run_crawl", fake_run)
    r = c.post(f"/api/poi/crawl/tasks/{tid}/retry")
    assert r.status_code == 200, r.text
    assert r.json() == {"task_id": 999, "status": "started",
                        "retried_from": tid, "category": "poi"}
    assert calls["args"][0] == "bank"
    assert calls["kwargs"]["max_pages"] == 7
    assert calls["kwargs"]["interval_ms"] == 1500
    assert calls["kwargs"]["source"] == "web"
    assert calls["kwargs"]["targets"] == ["file://banks/index.html"]
    assert calls["kwargs"]["trigger_type"] == "retry"


def test_retry_price_task_dispatches_to_price_service(client, db_factory, monkeypatch):
    c, factory = client
    tid = _failed_task(factory, category="price", config={
        "category": "price", "city": "深圳市", "district": "", "keyword": "",
        "max_pages": 3, "interval_ms": 2000,
        "targets": "file://prices/index.html", "trigger_type": "scheduled",
    })
    calls = {}

    def fake_price_run(**kwargs):
        calls.update(kwargs)
        return 888

    from app.services import price_crawl_service
    monkeypatch.setattr(price_crawl_service, "run_price_crawl", fake_price_run)
    r = c.post(f"/api/poi/crawl/tasks/{tid}/retry")
    assert r.status_code == 200, r.text
    assert r.json()["category"] == "price" and r.json()["task_id"] == 888
    assert calls["max_pages"] == 3 and calls["interval_ms"] == 2000
    assert calls["targets"] == "file://prices/index.html"
    assert calls["trigger_type"] == "retry"


def test_retry_rejects_running_or_successful_tasks(client, db_factory):
    c, factory = client
    running = _failed_task(factory, status="running")
    r = c.post(f"/api/poi/crawl/tasks/{running}/retry")
    assert r.status_code == 409 and "仍在执行" in r.json()["detail"]

    done = _failed_task(factory, status="done")
    r2 = c.post(f"/api/poi/crawl/tasks/{done}/retry")
    assert r2.status_code == 409 and "只有失败" in r2.json()["detail"]

    missing = c.post("/api/poi/crawl/tasks/99999/retry")
    assert missing.status_code == 404


# ============ 路由注册 ============
def test_maintenance_routes_are_registered(client):
    c, _ = client
    paths = c.app.openapi()["paths"]
    for p in ("/api/poi/import/template", "/api/poi/import/{target_type}",
              "/api/poi/active/{target_type}/{target_id}", "/api/poi/inactive",
              "/api/poi/export/data-edits.csv",
              "/api/poi/crawl/tasks/{task_id}/retry"):
        assert p in paths, p


# ============ 服务层边界 ============
def test_service_level_conflict_and_inactive_listing(db_factory):
    db = db_factory()
    created = edit_service.create_poi(
        db, "bank", {"name": "服务层支行", "lng": 113.9, "lat": 22.5}, "冒烟",
    )
    oid = created["item"]["id"]
    with pytest.raises(edit_service.EditConflict):
        edit_service.update_poi(db, "bank", oid, {"phone": "123"},
                                expected_revision=99)
    edit_service.set_active(db, "bank", oid, False)
    assert edit_service.list_inactive(db)["total"] == 1
    assert len(edit_service.edits_for_export(db)) == 2
    db.close()
