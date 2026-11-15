"""抓取内容明细接口回归：逐条 CrawlItem 落库 / 分页与 action 筛选 / 计数聚合。

既测接口层（GET /crawl/tasks/{id}/items 的分页、过滤、detail 解析、created_at
ISO，以及任务详情与列表新增字段），也测真实网页采集链路把每条 item 写成一行
CrawlItem（原始值 / 清洗值 / 动作 / 来源页脱敏 / 文本截断）。内存 SQLite，
不连 PostgreSQL；网页采集只读随仓库分发的离线镜像。
"""
import json
import os
import sys
import threading
from types import SimpleNamespace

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
from app.models.poi import CrawlItem, CrawlTask  # noqa: E402
from app.services import crawler  # noqa: E402
from app.services.sources import web_crawler as wc  # noqa: E402

import app.models.poi  # noqa: E402,F401  注册模型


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


def _task(factory, **kwargs):
    db = factory()
    try:
        data = dict(category="bank", city="深圳", district="", keyword="",
                    trigger_type="manual", status="done", source="web",
                    progress=100, config_json="{}", log_json="[]", items_json="[]")
        data.update(kwargs)
        task = CrawlTask(**data)
        db.add(task)
        db.commit()
        return task.id
    finally:
        db.close()


def _item(factory, task_id, *, action="inserted", page_no=1, poi_id="B-1", **kwargs):
    db = factory()
    try:
        data = dict(
            task_id=task_id, category="bank", page_no=page_no, source="web",
            poi_id=poi_id, name="招商银行科技园支行", district="南山区",
            action=action, raw_value="name=招商银行;address=科苑南路",
            clean_value="name=招商银行科技园支行;district=南山区",
            source_url="file://banks/index.html",
            detail=json.dumps({
                "changes": [{"field": "phone", "old": "", "new": "0755-1", "source": "web"}],
                "reason": "新点位入库" if action == "inserted" else "中文原因",
            }, ensure_ascii=False),
        )
        data.update(kwargs)
        row = CrawlItem(**data)
        db.add(row)
        db.commit()
        return row.id
    finally:
        db.close()


# ============ 明细分页 / 过滤 / 序列化 ============
def test_items_pagination_and_shape(client):
    c, factory = client
    tid = _task(factory)
    for i in range(5):
        _item(factory, tid, poi_id=f"B-{i}", page_no=1 if i < 3 else 2)

    r = c.get(f"/api/poi/crawl/tasks/{tid}/items", params={"page": 1, "page_size": 3})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["total"] == 5 and body["page"] == 1 and body["page_size"] == 3
    assert len(body["items"]) == 3
    first = body["items"][0]
    for key in ("id", "task_id", "category", "page_no", "source", "poi_id",
                "name", "district", "action", "raw_value", "clean_value",
                "source_url", "detail", "created_at"):
        assert key in first, key
    # detail 解析成对象，created_at 为 ISO 字符串
    assert isinstance(first["detail"], dict) and "changes" in first["detail"]
    assert "T" in first["created_at"]

    r2 = c.get(f"/api/poi/crawl/tasks/{tid}/items", params={"page": 2, "page_size": 3})
    assert len(r2.json()["items"]) == 2
    ids = {x["id"] for x in body["items"]} & {x["id"] for x in r2.json()["items"]}
    assert not ids  # 两页不重叠


def test_items_filter_by_action_and_page_no(client):
    c, factory = client
    tid = _task(factory)
    _item(factory, tid, action="inserted", poi_id="B-1", page_no=1)
    _item(factory, tid, action="updated", poi_id="B-2", page_no=1)
    _item(factory, tid, action="skipped", poi_id="B-3", page_no=2)
    _item(factory, tid, action="skipped", poi_id="B-4", page_no=2)

    skipped = c.get(f"/api/poi/crawl/tasks/{tid}/items",
                    params={"action": "skipped"}).json()
    assert skipped["total"] == 2
    assert all(x["action"] == "skipped" for x in skipped["items"])

    both = c.get(f"/api/poi/crawl/tasks/{tid}/items",
                 params={"action": "skipped", "page_no": 2}).json()
    assert both["total"] == 2
    assert all(x["page_no"] == 2 for x in both["items"])

    assert c.get(f"/api/poi/crawl/tasks/{tid}/items",
                 params={"action": "invalid"}).json()["total"] == 0


def test_items_page_size_is_capped_and_missing_task_is_404(client):
    c, factory = client
    tid = _task(factory)
    _item(factory, tid, poi_id="B-1")
    assert c.get(f"/api/poi/crawl/tasks/{tid}/items",
                 params={"page_size": 101}).status_code == 422
    assert c.get("/api/poi/crawl/tasks/99999/items").status_code == 404


def test_items_and_detail_require_admin(client, monkeypatch):
    c, factory = client
    tid = _task(factory)
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "secret-token")
    assert c.get(f"/api/poi/crawl/tasks/{tid}/items").status_code == 401
    assert c.get(f"/api/poi/crawl/tasks/{tid}").status_code == 401


# ============ 任务详情 / 列表 新增字段 ============
def test_task_detail_exposes_counts_and_cancel_fields(client):
    c, factory = client
    tid = _task(factory, status="cancelled", cancel_requested=True,
                updated_count=2, skipped_count=3)
    _item(factory, tid, action="inserted", poi_id="B-1")
    _item(factory, tid, action="inserted", poi_id="B-2")
    _item(factory, tid, action="updated", poi_id="B-3")
    _item(factory, tid, action="skipped", poi_id="B-4")
    _item(factory, tid, action="invalid", poi_id="B-5")

    body = c.get(f"/api/poi/crawl/tasks/{tid}").json()
    assert body["counts"] == {"inserted": 2, "updated": 1, "skipped": 1, "invalid": 1}
    assert body["cancel_requested"] is True
    assert body["cancelled_at"] is None  # 造数据时未设，序列化为 null
    assert body["updated_count"] == 2 and body["skipped_count"] == 3
    # detail=True 仍保留原有逐页内容
    assert "logs" in body and "items" in body and "config" in body


def test_task_list_exposes_cancel_flag_and_three_counts(client):
    c, factory = client
    _task(factory, status="running", cancel_requested=True,
          updated_count=4, skipped_count=1, new_count=7)
    item = c.get("/api/poi/crawl/tasks").json()["items"][0]
    assert item["cancel_requested"] is True
    assert item["new_count"] == 7
    assert item["updated_count"] == 4 and item["skipped_count"] == 1
    assert "logs" not in item and "items" not in item


def test_poi_detail_rejects_price_category_task(client):
    c, factory = client
    tid = _task(factory, category="price")
    r = c.get(f"/api/poi/crawl/tasks/{tid}")
    assert r.status_code == 404
    assert "房价" in r.json()["detail"]


# ============ 真实网页采集链路写 CrawlItem ============
class _InlineThread:
    def __init__(self, target=None, daemon=None, **_kw):
        self._target = target

    def start(self):
        self._target()


@pytest.fixture
def crawl_db(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool, future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True)
    monkeypatch.setattr(crawler, "SessionLocal", factory)
    monkeypatch.setattr(crawler, "threading", type(
        "shim", (), {"Thread": _InlineThread, "Lock": threading.Lock}
    ))

    async def _noop(_delay):
        return None
    monkeypatch.setattr(wc.asyncio, "sleep", _noop)
    yield factory
    engine.dispose()


@pytest.fixture(autouse=True)
def _reset_slots():
    yield
    while True:
        try:
            crawler._crawl_slots.release()
        except ValueError:
            break


def test_web_crawl_writes_one_crawl_item_per_poi(crawl_db):
    """10 条演示 POI → 10 行 CrawlItem，动作真实、来源页脱敏、文本不超长。"""
    task_id = crawler.run_crawl("bank", source="web", max_pages=5, interval_ms=0)
    db = crawl_db()
    try:
        rows = db.query(CrawlItem).filter(CrawlItem.task_id == task_id).all()
        assert len(rows) == 10
        assert all(r.action == "inserted" for r in rows)
        assert all(r.task_id == task_id and r.category == "bank" for r in rows)
        assert all(r.page_no in (1, 2) for r in rows)
        assert all(len(r.raw_value) <= 500 and len(r.clean_value) <= 500 for r in rows)
        assert all("key=" not in (r.source_url or "") for r in rows)
        for r in rows:
            detail = json.loads(r.detail)
            assert isinstance(detail, dict) and "changes" in detail and "reason" in detail
            assert all(len(str(x.get("new", ""))) <= 500 for x in detail["changes"])

        task = db.get(CrawlTask, task_id)
        assert task.status == "done"
        assert task.new_count == 10
        assert task.updated_count == 0 and task.skipped_count == 0
    finally:
        db.close()


def test_write_crawl_item_clips_text_and_redacts_source_url(crawl_db):
    """_write_crawl_item 对所有文本截断到 500，来源页 URL 去掉 key= 等敏感值。"""
    db = crawl_db()
    try:
        long_text = "甲" * 900
        page = SimpleNamespace(
            page_no=7,
            url="https://a.example.com/banks?key=SECRET_TOKEN_9&city=x",
        )
        cfg = SimpleNamespace(category="bank")
        result = {
            "action": "skipped",
            "changes": [{"field": "phone", "old": long_text,
                         "new": long_text, "source": "web"}],
            "reason": long_text,
        }
        item = {"poi_id": "B-LONG", "name": long_text, "district": "南山区",
                "address": long_text}
        crawler._write_crawl_item(db, 4242, page, cfg,
                                  {"name": long_text, "address": long_text},
                                  item, result)
        db.commit()
        row = db.query(CrawlItem).filter(CrawlItem.poi_id == "B-LONG").one()
        assert len(row.name) <= 500
        assert len(row.raw_value) <= 500 and len(row.clean_value) <= 500
        assert len(row.source_url) <= 500
        assert "SECRET_TOKEN_9" not in row.source_url
        detail = json.loads(row.detail)
        assert len(detail["reason"]) <= 500
        assert len(detail["changes"][0]["old"]) <= 500
    finally:
        db.close()
