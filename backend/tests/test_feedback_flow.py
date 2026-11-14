"""纠错审核的回写分支。

``review_correction`` 的三条硬承诺：回写失败要留 failed 留痕且保持 pending、
均价被用户核实后才许把 source 改成 user_verified、新增 POI 类反馈通过后要触发
重新抓取但抓取失败不能影响审核结果。都属于「错一次就破坏数据可信度」的分支。
"""

import os
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.database import Base  # noqa: E402
from app.models.poi import Bank, Community, Correction, DataVersion  # noqa: E402
from app.services import crawler, feedback_service  # noqa: E402

import app.models.poi  # noqa: E402,F401  注册模型


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, future=True)()
    try:
        yield session
    finally:
        session.close()


def _community(db, **kw):
    row = Community(poi_id="B0TEST", name="测试花园", lng=114.0, lat=22.6,
                    city="深圳", district="南山区", **kw)
    db.add(row)
    db.commit()
    return row


def _correction(db, **kw):
    row = Correction(status="pending", reviewer="", **kw)
    db.add(row)
    db.commit()
    return row


def test_avg_price_correction_marks_source_user_verified(db):
    poi = _community(db, avg_price=50000.0, source="estimated")
    c = _correction(db, target_type="community", target_id=poi.id,
                    poi_name=poi.name, field="avg_price",
                    old_value="50000", new_value="62000")

    result = feedback_service.review_correction(db, c.id, approve=True, reviewer="admin")
    assert result["status"] == "approved"
    db.refresh(poi)
    assert poi.avg_price == 62000.0
    assert poi.source == "user_verified"


def test_other_field_correction_leaves_price_source_alone(db):
    poi = _community(db, avg_price=50000.0, source="estimated")
    c = _correction(db, target_type="community", target_id=poi.id,
                    poi_name=poi.name, field="built_year",
                    old_value="2005", new_value="2010")

    feedback_service.review_correction(db, c.id, approve=True, reviewer="admin")
    db.refresh(poi)
    assert poi.built_year == 2010
    # 只核实建成年代时不得改 source：否则估算均价会被当成真实价格喂给插值
    assert poi.source == "estimated"


def test_out_of_range_value_stays_pending_with_failed_trace(db):
    poi = _community(db, avg_price=50000.0)
    c = _correction(db, target_type="community", target_id=poi.id,
                    poi_name=poi.name, field="avg_price",
                    old_value="50000", new_value="99999999")

    result = feedback_service.review_correction(db, c.id, approve=True, reviewer="admin")
    assert result["error"] == "apply failed"
    db.refresh(c)
    assert c.status == "pending"
    versions = db.query(DataVersion).filter(DataVersion.status == "failed").all()
    assert versions and versions[0].record_count == 0


@pytest.mark.parametrize(
    "field,new_value,expect_applied",
    [
        ("id", "12", False),              # 非白名单字段
        ("is_active", "false", True),     # 布尔字符串归一化
        ("built_year", "19", False),      # 越界
        ("built_year", "abc", False),     # 非数值
    ],
)
def test_apply_correction_whitelist_and_normalisation(db, field, new_value, expect_applied):
    bank = Bank(poi_id="B0BANK", name="测试支行", lng=114.0, lat=22.6,
                city="深圳", district="南山区", bank_type="招商银行")
    db.add(bank)
    db.commit()
    c = _correction(db, target_type="bank", target_id=bank.id,
                    poi_name=bank.name, field=field,
                    old_value="1", new_value=new_value)

    assert feedback_service._apply_correction(db, c) is expect_applied
    if field == "is_active" and expect_applied:
        # "false" 字符串必须归一化成 False，而不能被 bool("false") 判成 True
        assert bank.is_active is False


def test_new_bank_approval_triggers_recrawl(db, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        feedback_service.crawler, "run_crawl",
        lambda category, **kw: seen.update({"category": category, **kw}) or 1,
    )
    c = _correction(db, target_type="new_bank", target_id=None,
                    poi_name="招商银行科技园支行", field="name",
                    old_value="", new_value="招商银行科技园支行")

    result = feedback_service.review_correction(db, c.id, approve=True, reviewer="admin")
    assert result["status"] == "approved"
    assert result["applied"] is False  # 新增类反馈不回写主表，属预期
    assert seen["category"] == "bank"
    assert seen["keyword"] == "招商银行科技园支行"
    assert seen["trigger_type"] == "feedback"


def test_recrawl_busy_does_not_fail_review(db, monkeypatch):
    def busy(*_a, **_kw):
        raise crawler.CrawlBusy("槽位已满")

    monkeypatch.setattr(feedback_service.crawler, "run_crawl", busy)
    c = _correction(db, target_type="new_community", target_id=None,
                    poi_name="测试新村", field="name", old_value="", new_value="测试新村")

    result = feedback_service.review_correction(db, c.id, approve=True, reviewer="admin")
    # 抓取排队失败不能把审核结果拖下水
    assert result["status"] == "approved"


def test_reject_and_double_review(db):
    c = _correction(db, target_type="bank", target_id=1, poi_name="某支行",
                    field="phone", old_value="1", new_value="2")
    assert feedback_service.review_correction(db, c.id, approve=False, reviewer="admin")["status"] == "rejected"
    assert feedback_service.review_correction(db, c.id, approve=True, reviewer="admin")["error"] == "already reviewed"
    assert feedback_service.review_correction(db, 999999, approve=True)["error"] == "correction not found"
