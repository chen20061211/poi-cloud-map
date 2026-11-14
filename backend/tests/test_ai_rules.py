"""AI 审核的规则引擎与降级路径。

``ai_service`` 对主流程的承诺是「永不抛异常」：没有 Key、Key 错、超时、返回空内容，
都必须回退到规则引擎并打上 degraded，而不是让纠错提交失败。
这些分支以前只靠「线上没 Key 时看起来正常」来间接验证，没有断言。
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.config import settings  # noqa: E402
from app.services import ai_service  # noqa: E402


@pytest.mark.parametrize(
    "target_type,field,old_value,new_value,expect_risk,expect_word",
    [
        ("merchant", "phone", "1", "2", "high", "目标类型不在白名单"),
        ("bank", "id", "1", "2", "high", "不在可纠错白名单"),
        ("bank", "phone", "0755-1", "   ", "medium", "新值为空"),
        ("bank", "phone", "0755-12345678", "0755-12345678", "medium", "新旧值相同"),
        ("bank", "phone", "0755-12345678", "12345", "medium", "电话格式疑似不合法"),
        ("community", "avg_price", "50000", "9999999", "high", "超出合理区间"),
        ("community", "avg_price", "50000", "abc", "high", "不是合法数值"),
        ("community", "name", "A", "B", "low", "格式校验通过"),
    ],
)
def test_rule_assess_branches(target_type, field, old_value, new_value,
                              expect_risk, expect_word):
    result = ai_service._rule_assess(target_type, field, old_value, new_value)
    assert result["source"] == "rules"
    assert result["risk"] == expect_risk
    assert expect_word in result["suggestion"]


def test_rule_assess_notes_and_long_text():
    long_note = ai_service._rule_assess(
        "community", "name", "旧名", "新名", note="用户补充了一句说明"
    )
    assert "已附用户说明" in long_note["checks"]

    too_long = ai_service._rule_assess("community", "address", "旧地址", "长" * 501)
    assert too_long["risk"] == "medium"
    assert "文本过长" in " ".join(too_long["checks"])


def test_no_key_degrades_to_rules(monkeypatch):
    monkeypatch.setattr(settings, "LLM_API_KEY", "")
    result = ai_service.assess_correction("bank", "phone", "0755-1", "0755-2")
    assert result["source"] == "rules"
    assert "degraded" not in result  # 未配置 ≠ 降级失败


def test_llm_transport_error_degrades(monkeypatch):
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-test")
    monkeypatch.setattr(settings, "LLM_BASE_URL", "http://127.0.0.1:9/v1")

    def boom(*_a, **_k):
        raise RuntimeError("connect timeout")

    monkeypatch.setattr(ai_service.httpx, "Client", boom)
    result = ai_service.assess_correction("bank", "phone", "0755-1", "0755-2")
    assert result["source"] == "rules"
    assert result["degraded"] is True
    assert "降级" in ai_service.format_suggestion(result)


def test_llm_empty_content_degrades(monkeypatch):
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-test")

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": ""}}]}

    class _Client:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def post(self, *_a, **_kw):
            return _Resp()

    monkeypatch.setattr(ai_service.httpx, "Client", _Client)
    result = ai_service.assess_correction("community", "name", "旧", "新")
    assert result["source"] == "rules"
    assert result["degraded"] is True


def test_llm_success_is_truncated_and_labelled(monkeypatch):
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-test")
    monkeypatch.setattr(settings, "LLM_DISABLE_THINKING", True)

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": "建议通过：" + "长" * 400}}]}

    captured = {}

    class _Client:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def post(self, url, headers=None, json=None):
            captured["url"] = url
            captured["payload"] = json
            return _Resp()

    monkeypatch.setattr(ai_service.httpx, "Client", _Client)
    result = ai_service.assess_correction("bank", "phone", "0755-1", "0755-2")

    assert result["source"] == "llm"
    assert len(result["suggestion"]) <= 300
    assert captured["url"].endswith("/chat/completions")
    assert captured["payload"]["thinking"] == {"type": "disabled"}
    assert "大模型" in ai_service.format_suggestion(result)
