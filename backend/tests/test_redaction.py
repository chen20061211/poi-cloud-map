"""脱敏与「历史数据清洗」的回归测试。

守的是安全口径：高德 Key 一旦落进 ``crawl_tasks.error`` 或 ``data_versions.detail``，
就会跟着接口响应、导出文件、截图一起泄露出去。这里覆盖三件事：

1. ``redact_text`` 的三种泄露形态（整段高德 URL / Key 字面值 / key=token= 参数）都能清干净，
   且不误伤正常文本；
2. ``redact_value`` 递归清 dict / list / tuple，嵌套层也能清到；
3. ``scrub_stored_secrets`` 只改「确实含密钥」的行、只 commit 一次，
   失败时回滚并返回 0（绝不因为启动清洗把服务搞挂）。
"""
import os
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core import redaction  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base  # noqa: E402
from app.models.poi import CrawlTask, DataVersion  # noqa: E402

KEY = "abcdef0123456789abcdef0123456789"


@pytest.fixture
def fake_key(monkeypatch):
    monkeypatch.setattr(settings, "AMAP_KEY", KEY, raising=False)
    return KEY


@pytest.fixture
def session():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, future=True)
    db = Session()
    try:
        yield db
    finally:
        db.close()


def test_redacts_whole_amap_url(fake_key):
    raw = f"请求失败: https://restapi.amap.com/v3/place/text?keywords=银行&key={KEY}&city=深圳"
    out = redaction.redact_text(raw)
    assert KEY not in out
    assert "restapi.amap.com" not in out
    assert "[AMAP_URL_REDACTED]" in out


def test_redacts_config_key_literal(fake_key):
    out = redaction.redact_text(f"key 明文打印: {KEY}")
    assert KEY not in out
    assert "[REDACTED]" in out


def test_redacts_sensitive_query_params(fake_key):
    out = redaction.redact_text("GET /x?api_key=xyz123&token=tok456&page=1")
    assert "xyz123" not in out
    assert "tok456" not in out
    assert "api_key=[REDACTED]" in out
    assert "token=[REDACTED]" in out
    assert "page=1" in out, "普通参数不能被牵连"


def test_does_not_mangle_ordinary_text():
    text = "深圳福田区 招商银行 华强北支行，共 1787 条"
    assert redaction.redact_text(text) == text


@pytest.mark.parametrize("value", [None, 0, 12.5, b"bytes"])
def test_non_string_values_are_safe(value):
    out = redaction.redact_text(value)
    assert isinstance(out, str)


def test_redact_value_walks_nested_structures(fake_key):
    payload = {
        "url": f"https://restapi.amap.com/v3/place/text?key={KEY}",
        "meta": {"token": "in-secret", "n": 3},
        "list": [f"key={KEY}", {"deep": "api_key=zzz"}],
        "tuple": ("plain", f"https://restapi.amap.com/v3/x?key={KEY}"),
    }
    out = redaction.redact_value(payload)
    assert KEY not in str(out)
    assert "in-secret" not in str(out), "键名是 token 时，藏在值里的密钥也必须掩掉"
    assert out["meta"]["token"] == "[REDACTED]"
    assert out["meta"]["n"] == 3, "非字符串值必须原样保留"
    assert isinstance(out["tuple"], tuple)


def test_scrub_only_touches_rows_with_secrets(fake_key, monkeypatch, session):
    session.add_all([
        CrawlTask(category="bank", error=f"失败: key={KEY}"),
        CrawlTask(category="bank", error="配额不足，请稍后重试"),
        DataVersion(source="amap", detail={"url": f"https://restapi.amap.com/v3/place/text?key={KEY}"}),
        DataVersion(source="amap", detail={"note": "正常记录", "count": 5}),
    ])
    session.commit()

    import app.core.database as database
    monkeypatch.setattr(database, "SessionLocal", lambda: session, raising=False)

    changed = redaction.scrub_stored_secrets()
    assert changed == 2, "只有两条真含密钥的记录应被计为变更"

    errors = [t.error for t in session.query(CrawlTask).all()]
    assert all(KEY not in e for e in errors)
    assert "配额不足，请稍后重试" in errors, "无关记录必须一字不改"

    details = [v.detail for v in session.query(DataVersion).all()]
    assert all(KEY not in str(d) for d in details)
    normal = [d for d in details if d.get("note") == "正常记录"][0]
    assert normal["count"] == 5


def test_scrub_returns_zero_when_nothing_to_clean(fake_key, monkeypatch, session):
    session.add(CrawlTask(category="bank", error="一切正常"))
    session.commit()

    import app.core.database as database
    monkeypatch.setattr(database, "SessionLocal", lambda: session, raising=False)

    assert redaction.scrub_stored_secrets() == 0


def test_scrub_swallows_failures(monkeypatch):
    """清洗失败不能把启动流程带崩：返回 0，且不抛异常。"""
    def boom():
        raise RuntimeError("数据库连不上")

    import app.core.database as database
    monkeypatch.setattr(database, "SessionLocal", boom, raising=False)
    assert redaction.scrub_stored_secrets() == 0
