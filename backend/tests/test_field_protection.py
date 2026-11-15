"""多源字段融合与人工编辑保护回归：锁定字段 / 小区融合 / 跨源去重 / 停用 / 重跑校验。

覆盖本轮修复的数据质量硬伤：管理端直接编辑过的字段不再被重抓覆盖、小区与
银行对称的字段级增量融合、价格三层优先级、跨源同名去重、停用行跳过，以及
失败重跑重新走数据源合规预检。服务层用内存 SQLite 真跑 ORM，接口层只挂 POI
路由的轻量 FastAPI 应用，不连 PostgreSQL、不发起真实网络请求。
"""
import json
import os
import sys
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.api import poi_routes as routes  # noqa: E402
from app.api.poi_routes import router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.models.poi import Bank, Community, Correction, CrawlItem, CrawlTask, DataEdit  # noqa: E402
from app.services import crawler  # noqa: E402
from app.services.sources import web_crawler as wc  # noqa: E402

import app.models.poi  # noqa: E402,F401  注册模型


@pytest.fixture
def db_factory():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True, expire_on_commit=False)
    yield factory
    engine.dispose()


def _bank_item(**overrides):
    data = dict(
        poi_id="WEB-B-003", name="招商银行（科技园支行）", address="",
        province="", city="深圳市", district="南山区",
        lng=113.9469, lat=22.5406, bank_type="", service_type="",
        business_hours="", phone="0755-86000001", tags=[], source="web",
    )
    data.update(overrides)
    return data


def _community_item(**overrides):
    data = dict(
        poi_id="WEB-C-001", name="万科城", address="", province="",
        city="深圳市", district="龙岗区", lng=114.0622, lat=22.6421,
        built_year=None, avg_price=None, property_fee=None, facilities=[],
        source="web",
    )
    data.update(overrides)
    return data


def _add_bank(db, **overrides):
    data = dict(poi_id="B-1", name="科技园支行", address="", province="",
                city="深圳市", district="南山区", lng=113.94, lat=22.53,
                phone="人工核实电话", is_active=True, source="web")
    data.update(overrides)
    obj = Bank(**data)
    db.add(obj)
    db.commit()
    return obj.id


def _add_community(db, **overrides):
    data = dict(poi_id="C-1", name="万科城", address="旧地址", province="",
                city="深圳市", district="龙岗区", lng=114.0622, lat=22.6421,
                avg_price=52000.0, price_origin="crawled", built_year=2000,
                is_active=True, source="crawled")
    data.update(overrides)
    obj = Community(**data)
    db.add(obj)
    db.commit()
    return obj.id


# ============ 人工编辑字段锁定 ============
def test_protected_fields_merge_approved_correction_and_dataedit(db_factory):
    db = db_factory()
    bid = _add_bank(db)
    db.add(Correction(target_type="bank", target_id=bid, field="name",
                      status="approved"))
    db.add(DataEdit(target_type="bank", target_id=bid, action="update",
                    changes_json=json.dumps([
                        {"field": "phone", "label": "联系电话",
                         "old": "旧", "new": "人工核实电话"},
                        {"field": "business_hours", "label": "营业时间",
                         "old": "", "new": "09:00-17:00"},
                    ], ensure_ascii=False)))
    db.commit()
    protected = crawler._protected_fields(db, "bank")
    assert protected[bid] == {"name", "phone", "business_hours"}
    # 小区的目标类型隔离：bank 的编辑不会锁到 community 上
    assert crawler._protected_fields(db, "community") == {}
    db.close()


def test_dataedit_locked_field_is_not_overwritten_by_recrawl(db_factory):
    """管理端直接编辑过 phone，重抓不允许覆盖；整条记 skipped 并写明原因。"""
    db = db_factory()
    bid = _add_bank(db, poi_id="B-LOCK")
    db.add(DataEdit(target_type="bank", target_id=bid, action="update",
                    changes_json=json.dumps([
                        {"field": "phone", "old": "旧", "new": "人工核实电话"},
                    ], ensure_ascii=False)))
    db.commit()
    protected = crawler._protected_fields(db, "bank")
    item = _bank_item(poi_id="B-LOCK", name="科技园支行", phone="抓取电话")
    result = crawler._merge_item(db, item, "bank", protected)
    assert result["action"] == "skipped"
    assert "人工锁定" in result["reason"] and "phone" in result["reason"]
    assert result["changes"] == []
    assert db.get(Bank, bid).phone == "人工核实电话"
    db.close()


def test_approved_correction_field_is_not_overwritten(db_factory):
    db = db_factory()
    bid = _add_bank(db, poi_id="B-CORR")
    db.add(Correction(target_type="bank", target_id=bid, field="name",
                      status="approved"))
    db.commit()
    item = _bank_item(poi_id="B-CORR", name="抓取改名", phone="人工核实电话")
    result = crawler._merge_item(db, item, "bank", crawler._protected_fields(db, "bank"))
    assert result["action"] == "skipped"
    assert db.get(Bank, bid).name == "科技园支行"
    db.close()


def test_manual_edit_lock_also_applies_to_community(db_factory):
    db = db_factory()
    # DataEdit 记录的 new 就是管理端人工改后的实际入库值
    cid = _add_community(db, poi_id="C-EDIT", address="人工核实地址")
    db.add(DataEdit(target_type="community", target_id=cid, action="update",
                    changes_json=json.dumps([
                        {"field": "address", "old": "旧地址", "new": "人工核实地址"},
                    ], ensure_ascii=False)))
    db.commit()
    protected = crawler._protected_fields(db, "community")
    assert "address" in protected[cid]
    item = _community_item(poi_id="C-EDIT", address="抓取地址")
    result = crawler._merge_item(db, item, "community", protected)
    assert result["action"] == "skipped"
    assert db.get(Community, cid).address == "人工核实地址"
    db.close()


# ============ 小区字段级增量融合 / 价格三层优先级 ============
def test_community_field_level_merge_updates_changed_field_only(db_factory):
    db = db_factory()
    cid = _add_community(db, poi_id="C-MERGE")
    before = db.get(Community, cid).updated_at
    item = _community_item(poi_id="C-MERGE", address="新采集地址", avg_price=None)
    result = crawler._merge_item(db, item, "community", None)
    assert result["action"] == "updated"
    assert [c["field"] for c in result["changes"]] == ["address"]
    row = db.get(Community, cid)
    assert row.address == "新采集地址"
    assert row.avg_price == 52000.0       # POI 抓取不带价，不覆盖既有均价
    assert row.built_year == 2000
    assert row.updated_at >= before
    assert db.query(Community).count() == 1
    # _upsert_community 保持 bool 返回语义
    assert crawler._upsert_community(db, _community_item(poi_id="C-MERGE",
                                                        address="新采集地址")) is False
    db.close()


def test_user_verified_avg_price_never_overwritten_by_poi_crawl(db_factory):
    cid = None
    db = db_factory()
    cid = _add_community(db, poi_id="C-USER", avg_price=91000.0,
                         price_origin="user_verified", source="user_verified")
    item = _community_item(poi_id="C-USER", avg_price=70000.0, built_year=2010)
    result = crawler._merge_item(db, item, "community", None)
    assert result["action"] == "skipped"
    assert "价格优先级保护" in result["reason"]
    row = db.get(Community, cid)
    assert row.avg_price == 91000.0
    assert row.price_origin == "user_verified"
    db.close()


# ============ 跨源同名去重 ============
def test_cross_source_same_name_merges_instead_of_inserting(db_factory):
    """B0SEED0003 / WEB-B-003 名称归一化相同 + 同区县 + 坐标<100m → updated。"""
    db = db_factory()
    bid = _add_bank(db, poi_id="B0SEED0003", name="招商银行(科技园支行)",
                    lng=113.9468, lat=22.5406, phone="旧电话")
    item = _bank_item(poi_id="WEB-B-003", name="招商银行（科技园支行）",
                      lng=113.9469, lat=22.5406, phone="新电话")
    result = crawler._merge_item(db, item, "bank", None)
    assert result["action"] == "updated"
    assert result["existing_id"] == bid
    assert "字段级融合" in result["reason"]
    assert db.query(Bank).count() == 1
    row = db.query(Bank).one()
    assert row.poi_id == "B0SEED0003"       # 内部列不改写
    assert row.phone == "新电话"
    db.close()


def test_cross_source_name_normalization_handles_bracket_fullwidth_and_space():
    assert crawler._normalize_name("招商银行（科技园支行）") == \
        crawler._normalize_name(" 招商银行(科技园支行) ")
    assert crawler._normalize_name("万科城（一期）") == "万科城"


def test_cross_source_different_district_or_far_coords_does_not_merge(db_factory):
    db = db_factory()
    _add_bank(db, poi_id="B0SEED0003", name="招商银行(科技园支行)",
              district="南山区", lng=113.9468, lat=22.5406)
    # 区县不同 → 不合并
    r1 = crawler._merge_item(db, _bank_item(poi_id="WEB-B-003",
                                            name="招商银行（科技园支行）",
                                            district="福田区"), "bank", None)
    assert r1["action"] == "inserted"
    assert db.query(Bank).count() == 2
    # 同名同区县但坐标相差 >100m → 不合并
    r2 = crawler._merge_item(db, _bank_item(poi_id="WEB-B-004",
                                            name="招商银行（科技园支行）",
                                            lat=22.55), "bank", None)
    assert r2["action"] == "inserted"
    assert db.query(Bank).count() == 3
    db.close()


def test_cross_source_missing_coords_matches_by_name_and_district(db_factory):
    db = db_factory()
    bid = _add_bank(db, poi_id="B0SEED0009", name="招商银行(科技园支行)",
                    lng=0.0, lat=0.0)
    item = _bank_item(poi_id="WEB-B-009", name="招商银行（科技园支行）")
    result = crawler._merge_item(db, item, "bank", None)
    assert result["action"] == "updated" and result["existing_id"] == bid
    assert db.query(Bank).count() == 1
    db.close()


# ============ 停用行 ============
def test_inactive_row_is_skipped_and_fields_unchanged(db_factory):
    db = db_factory()
    bid = _add_bank(db, poi_id="B-OFF", is_active=False, phone="停用前电话")
    result = crawler._merge_item(db, _bank_item(poi_id="B-OFF",
                                                phone="抓取新电话"), "bank", None)
    assert result["action"] == "skipped"
    assert "停用" in result["reason"]
    row = db.get(Bank, bid)
    assert row.phone == "停用前电话"
    assert row.is_active is False
    db.close()


# ============ 失败重跑重新校验数据源 / targets ============
@pytest.fixture
def client(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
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
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "")
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", True)
    routes._reset_crawl_rate_limit()
    with TestClient(app) as c:
        yield c, factory
    app.dependency_overrides.clear()
    engine.dispose()


def _failed_task(factory, config):
    db = factory()
    try:
        task = CrawlTask(
            category=config.get("category", "bank"), city="深圳市", district="",
            keyword="", trigger_type="manual", status="failed", source="web",
            error="服务重启：任务中断",
            config_json=json.dumps(config, ensure_ascii=False),
        )
        db.add(task)
        db.commit()
        return task.id
    finally:
        db.close()


def test_retry_rejects_invalid_source_that_bypasses_precheck(client, monkeypatch):
    c, factory = client
    tid = _failed_task(factory, {
        "source": "evil", "category": "bank", "city": "深圳市",
        "max_pages": 5, "interval_ms": 1000,
    })
    called = {"run": False}

    def fake_run(*args, **kwargs):
        called["run"] = True
        return 1

    monkeypatch.setattr(routes.crawler, "run_crawl", fake_run)
    r = c.post(f"/api/poi/crawl/tasks/{tid}/retry")
    assert r.status_code == 400
    assert "数据源" in r.json()["detail"]
    assert called["run"] is False


def test_retry_rejects_targets_on_non_web_source(client, monkeypatch):
    c, factory = client
    tid = _failed_task(factory, {
        "source": "seed", "category": "bank", "city": "深圳市",
        "targets": ["https://a.example.com/banks"], "max_pages": 5,
        "interval_ms": 1000,
    })
    called = {"run": False}
    monkeypatch.setattr(routes.crawler, "run_crawl",
                        lambda *a, **k: called.update(run=True) or 1)
    r = c.post(f"/api/poi/crawl/tasks/{tid}/retry")
    assert r.status_code == 400
    assert "targets" in r.json()["detail"]
    assert called["run"] is False


def test_retry_valid_web_source_still_dispatches(client, monkeypatch):
    c, factory = client
    tid = _failed_task(factory, {
        "source": "web", "category": "bank", "city": "深圳市",
        "targets": ["file://banks/index.html"], "max_pages": 7,
        "interval_ms": 1500,
    })
    captured = {}

    def fake_run(*args, **kwargs):
        captured.update(kwargs)
        return 777

    monkeypatch.setattr(routes.crawler, "run_crawl", fake_run)
    r = c.post(f"/api/poi/crawl/tasks/{tid}/retry")
    assert r.status_code == 200, r.text
    assert r.json()["task_id"] == 777
    assert captured["source"] == "web" and captured["max_pages"] == 7


# ============ 停用 / 锁定条目写 skipped CrawlItem（端到端）============
class _InlineThread:
    def __init__(self, target=None, daemon=None, **_kw):
        self._target = target

    def start(self):
        self._target()


@pytest.fixture(autouse=True)
def _reset_slots():
    yield
    while True:
        try:
            crawler._crawl_slots.release()
        except ValueError:
            break


def test_inactive_existing_row_writes_skipped_crawl_item(monkeypatch):
    """真实网页采集遇到停用行：不改字段、写一行 skipped 明细并写明中文原因。"""
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True, expire_on_commit=False)
    monkeypatch.setattr(crawler, "SessionLocal", factory)
    monkeypatch.setattr(crawler, "threading", type(
        "shim", (), {"Thread": _InlineThread, "Lock": threading.Lock}
    ))

    async def _noop(_delay):
        return None
    monkeypatch.setattr(wc.asyncio, "sleep", _noop)

    db = factory()
    db.add(Bank(poi_id="WEB-B-001", name="招商银行深圳科技园支行",
                address="", province="", city="深圳市", district="南山区",
                lng=113.9468, lat=22.5406, phone="停用前电话",
                is_active=False, source="manual"))
    db.commit()
    db.close()

    task_id = crawler.run_crawl("bank", source="web", max_pages=5, interval_ms=0)

    db = factory()
    try:
        rows = (db.query(CrawlItem)
                .filter(CrawlItem.task_id == task_id,
                        CrawlItem.poi_id == "WEB-B-001").all())
        assert len(rows) == 1
        assert rows[0].action == "skipped"
        assert "停用" in json.loads(rows[0].detail)["reason"]
        assert db.query(Bank).filter(Bank.poi_id == "WEB-B-001").one().phone == "停用前电话"
        assert db.query(Bank).count() == 10  # 1 条停用既有 + 9 条新增
        assert db.get(CrawlTask, task_id).skipped_count == 1
    finally:
        db.close()
    engine.dispose()


# ============ 人工字段保护 fail-closed（保护表不可用就不写）============
# 旧实现：Correction / DataEdit 两段查询各包一个 ``except: pass``，查询一失败就
# 退化成「空保护集」，下一轮抓取把人工核实过的字段静默覆盖。这类损失不可逆且
# 无任何日志，因此改为 fail-closed：拿不到保护信息，就不写任何字段。
def test_protected_fields_returns_none_when_query_raises():
    """任一查询异常都必须返回 None（不是空 dict），让上层能区分「不可用」。"""
    from unittest.mock import MagicMock

    boom = MagicMock()
    boom.query.side_effect = RuntimeError("db down")
    assert crawler._protected_fields(boom, "bank") is None

    # 只让第二段（DataEdit）查询失败，同样必须返回 None：半份保护信息等于没有
    half = MagicMock()
    corr_rows = [(1, "phone")]
    half.query.return_value.filter.return_value.all.side_effect = [
        corr_rows, RuntimeError("db down"),
    ]
    assert crawler._protected_fields(half, "bank") is None


def test_upsert_does_not_write_when_protection_unavailable(db_factory):
    """保护集为 None（不可用）：已有点位一个字都不写，新点位也不插入。"""
    db = db_factory()
    bid = _add_bank(db, poi_id="B-FC", phone="人工核实电话", address="人工核实地址")
    item = _bank_item(poi_id="B-FC", name="抓取改名", phone="抓取电话",
                      address="抓取地址")
    # 显式传 None = 保护表不可用（不传则保持旧行为，见 test_poi.py）
    assert crawler._upsert_bank(db, item, None) is False
    row = db.get(Bank, bid)
    assert row.phone == "人工核实电话"
    assert row.address == "人工核实地址"
    assert row.name == "科技园支行"

    # 保护信息缺失时跨源去重不可信：新增也要放弃，避免重复插入同一点位
    assert crawler._upsert_bank(db, _bank_item(poi_id="B-FC-NEW"), None) is False
    assert db.query(Bank).filter(Bank.poi_id == "B-FC-NEW").count() == 0

    # 小区侧对称
    cid = _add_community(db, poi_id="C-FC", address="人工核实地址")
    assert crawler._upsert_community(
        db, _community_item(poi_id="C-FC", address="抓取地址"), None) is False
    assert db.get(Community, cid).address == "人工核实地址"
    db.close()


def test_merge_item_skips_with_reason_when_protection_unavailable(db_factory):
    """明细里必须写明原因，运营才能看懂「为什么一条都没更新」。"""
    db = db_factory()
    bid = _add_bank(db, poi_id="B-FC2", phone="人工核实电话")
    item = _bank_item(poi_id="B-FC2", phone="抓取电话")
    result = crawler._merge_item(db, item, "bank", crawler.PROTECTION_UNAVAILABLE)
    assert result["action"] == "skipped"
    assert result["changes"] == []
    assert "字段保护表不可用" in result["reason"]
    assert db.get(Bank, bid).phone == "人工核实电话"
    db.close()


def test_web_crawl_skips_everything_and_records_reason(monkeypatch):
    """真实网页采集：保护表不可用时逐条写 skipped 明细，且一条都不落库。"""
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True, expire_on_commit=False)
    monkeypatch.setattr(crawler, "SessionLocal", factory)
    monkeypatch.setattr(crawler, "threading", type(
        "shim", (), {"Thread": _InlineThread, "Lock": threading.Lock}
    ))
    # 模拟保护表查询失败：_protected_fields 返回 None → 上层 fail-closed
    monkeypatch.setattr(crawler, "_protected_fields",
                        lambda db, category="bank": None)

    async def _noop(_delay):
        return None
    monkeypatch.setattr(wc.asyncio, "sleep", _noop)

    db = factory()
    db.add(Bank(poi_id="WEB-B-001", name="招商银行深圳科技园支行",
                address="", province="", city="深圳市", district="南山区",
                lng=113.9468, lat=22.5406, phone="人工核实电话",
                is_active=True, source="manual"))
    db.commit()
    db.close()

    task_id = crawler.run_crawl("bank", source="web", max_pages=5, interval_ms=0)

    db = factory()
    try:
        rows = (db.query(CrawlItem)
                .filter(CrawlItem.task_id == task_id).all())
        assert rows  # 每条都留了明细，运营能看见原因
        assert all(r.action == "skipped" for r in rows)
        assert all("字段保护表不可用" in json.loads(r.detail)["reason"] for r in rows)
        # 一条都没写：既有行的电话没被覆盖，也没有新增行
        assert db.query(Bank).count() == 1
        assert db.query(Bank).filter(Bank.poi_id == "WEB-B-001").one().phone == \
            "人工核实电话"
        # 任务 error 里也要有可见原因，避免「0 条新增 = 成功」的静默假象
        assert "字段保护表不可用" in (db.get(CrawlTask, task_id).error or "")
    finally:
        db.close()
    engine.dispose()
