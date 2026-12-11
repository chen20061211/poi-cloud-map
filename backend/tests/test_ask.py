"""决赛批次 2：「一句话查」解析 / 白名单 / 降级 / 日志回归测试。

覆盖的都是答辩时最容易被追问的几条边界：
- 模型吐出越权字段与越界数值 → 被白名单丢掉，不产生任何 SQL；
- 模型超时 / 返回空 / 返回非 JSON → 降级规则解析，接口照样出结果；
- 规则也抓不到条件 → 整句关键词兜底，并如实标 fallback；
- 一次请求只写一条 query_logs，且口径是 ask / ask_fallback。

数据库用内存 SQLite 真实建表，不 mock ORM：生产是 PostgreSQL，
两者口径必须一致（与 test_quality.py 的做法保持一致）。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.config import settings  # noqa: E402
from app.services import ask_service as ask_mod  # noqa: E402


# ============ 夹具 ============
def _db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.core.database import Base
    import app.models.poi  # noqa: F401  注册模型

    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)()


@pytest.fixture
def db():
    from app.models.poi import Bank, Community

    session = _db()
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
    return session


@pytest.fixture(autouse=True)
def _no_llm_by_default(monkeypatch):
    """默认无 Key：任何用例都不许真的打外网（大模型与在线高德）。"""
    monkeypatch.setattr(settings, "LLM_API_KEY", "")
    monkeypatch.setattr(settings, "AMAP_KEY", "")


def _logs(db):
    from app.models.poi import QueryLog
    return db.query(QueryLog).all()


# ============ 规则解析 ============
def test_rules_parse_full_sentence():
    """「南山区均价5万以下、2000年以后的小区，取最便宜的」应全部落成结构化条件。"""
    notes: list[str] = []
    plan = ask_mod._rules_plan(
        ask_mod._norm_text("南山区均价5万以下2000年以后的小区，取最便宜的10个"), notes)

    assert plan.intent == "community"
    assert plan.district == "南山区"
    assert plan.price_max == 50000
    assert plan.price_min is None
    assert plan.year_min == 2000
    assert plan.sort_by == "avg_price"
    assert plan.order == "asc"
    # 关键词不能被「小区」这类意图词污染，否则 LIKE 一查就是 0 条
    assert plan.keyword is None


def test_rules_parse_price_range_and_decade():
    """「5到8万」「90年代」这类口语区间要能识别成上下限。"""
    notes: list[str] = []
    plan = ask_mod._rules_plan(
        ask_mod._norm_text("福田区90年代建的房子，均价5到8万"), notes)
    assert plan.district == "福田区"
    assert (plan.price_min, plan.price_max) == (50000, 80000)
    assert (plan.year_min, plan.year_max) == (1990, 1999)
    # 「房子」是意图词，不算关键词
    assert plan.keyword is None


def test_rules_parse_bank_alias_and_keyword():
    """银行简称扩成全称；地名带特征词时才当关键词。"""
    notes: list[str] = []
    plan = ask_mod._rules_plan(ask_mod._norm_text("科技园路附近的招行网点"), notes)
    assert plan.intent == "bank"
    assert plan.bank_type == "招商银行"
    assert plan.keyword == "科技园路"


# ============ 大模型解析的白名单收口 ============
def test_llm_plan_rejects_privileged_and_illegal_fields(db, monkeypatch):
    """模型返回越权字段、非法排序、非法区县与注入串，一律被收口，且不动数据库。"""
    from app.models.poi import Bank

    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-test")
    monkeypatch.setattr(ask_mod, "_llm_parse", lambda text: {
        "intent": "community",
        # 越权：模型自作主张带上 SQL 与表名
        "sql": "SELECT * FROM banks",
        "table": "users",
        # 非法排序字段 / 非深圳区县 / 注入串
        "sort_by": "sql",
        "district": "南山区'; DROP TABLE banks; --",
        "price_min": -100,
        "price_max": 5_000_000,
        "limit": 999,
    })

    res = ask_mod.ask(db, "随便查点东西")

    assert res["source"] == "llm"
    # 区县不是合法区县 → 丢弃；排序字段不在白名单 → 回退默认
    assert "district" not in res["interpreted"]["filters"]
    assert "sort_by" not in res["interpreted"]["filters"]
    # 数值被夹回边界内：负价夹到 0，30 万以上夹到上限
    assert res["interpreted"]["filters"]["price_max"] == ask_mod.PRICE_CEIL
    assert res["interpreted"]["filters"]["limit"] == ask_mod.LIMIT_HI
    # 表还在，且没有任何注入痕迹
    assert db.query(Bank).count() == 2


def test_llm_timeout_degrades_to_rules(db, monkeypatch):
    """模型超时 → 降级规则解析，degraded=true，结果照常返回。"""
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-test")

    def boom(text):
        raise TimeoutError("LLM timeout")

    monkeypatch.setattr(ask_mod, "_llm_parse", boom)

    res = ask_mod.ask(db, "南山区的招商银行网点")
    assert res["source"] == "rules"
    assert res["degraded"] is True
    assert res["fallback"] is False
    assert res["interpreted"]["filters"]["district"] == "南山区"
    assert res["result_count"] >= 1


def test_llm_empty_or_non_json_degrades(db, monkeypatch):
    """模型返回空 / 非 JSON（_extract_json 拿不到对象）→ 同样降级。"""
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-test")
    monkeypatch.setattr(ask_mod, "_llm_parse", lambda text: None)

    res = ask_mod.ask(db, "福田区均价5万以下的小区")
    assert res["source"] == "rules"
    assert res["degraded"] is True
    assert res["interpreted"]["filters"]["district"] == "福田区"


def test_extract_json_tolerates_fence_and_trailing_text():
    """模型爱套 ```json 代码块并多嘴一句解释，必须能抠出对象。"""
    assert ask_mod._extract_json('```json\n{"intent": "bank"}\n```') == {"intent": "bank"}
    assert ask_mod._extract_json('好的：{"intent":"both"} 以上') == {"intent": "both"}
    assert ask_mod._extract_json("抱歉，我无法回答") is None
    assert ask_mod._extract_json("") is None


def test_llm_path_end_to_end_against_compatible_server(db, monkeypatch):
    """用本地假 OpenAI 兼容服务真跑一次大模型链路：协议、超时配置、解析都要对。

    不配真实 Key 也能证明「接得上」：请求确实打到 {base}/chat/completions，
    带 Bearer 令牌、关掉 thinking、拿到 JSON 后落进白名单模型。
    """
    import json as _json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    captured: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - 标准库要求的驼峰命名
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            captured["payload"] = _json.loads(raw)
            captured["auth"] = self.headers.get("Authorization")
            content = _json.dumps(
                {"intent": "community", "district": "南山区", "price_max": 70000},
                ensure_ascii=False)
            body = _json.dumps({"choices": [{"message": {"content": content}}]},
                               ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # 静音测试输出
            return

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(settings, "LLM_BASE_URL", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-test")
    try:
        res = ask_mod.ask(db, "南山区别太贵的小区")
    finally:
        srv.shutdown()

    assert res["source"] == "llm"
    assert res["degraded"] is False
    assert res["interpreted"]["filters"]["price_max"] == 70000
    assert res["interpreted"]["filters"]["district"] == "南山区"
    assert captured["auth"] == "Bearer sk-test"
    # V4 系列必须关掉 thinking，否则思考链吃光 token、content 为空会误判失败
    assert captured["payload"]["thinking"] == {"type": "disabled"}
    assert captured["payload"]["messages"][1]["content"] == "南山区别太贵的小区"


# ============ 关键词兜底 ============
def test_no_condition_falls_back_to_keyword_search(db):
    """一个条件都抓不到时，整句当关键词检索，并如实标 fallback。"""
    res = ask_mod.ask(db, "科苑花园")
    # 「花园」让意图落到小区，地名特征词让它变成关键词 —— 这条是条件路径
    assert res["fallback"] is False
    assert res["interpreted"]["filters"]["keyword"] == "科苑花园"
    assert res["results"]["items"][0]["name"] == "科苑花园"

    # 完全不可解析的输入才走兜底
    res2 = ask_mod.ask(db, "asdfgh")
    assert res2["fallback"] is True
    assert res2["result_count"] == 0
    assert res2["interpreted"]["notes"]


def test_keyword_fallback_is_logged_as_ask_fallback(db):
    res = ask_mod.ask(db, "asdfgh")
    assert res["fallback"] is True
    rows = _logs(db)
    assert len(rows) == 1
    assert rows[0].query_type == "ask_fallback"
    assert rows[0].filters["fallback"] is True


# ============ 执行与日志口径 ============
def test_ask_executes_against_existing_list_query(db):
    """价格 + 区县条件真的落到 SQL：只该返回南山区 5 万以下的那个小区。"""
    res = ask_mod.ask(db, "南山区均价5万以下的小区")
    names = [i["name"] for i in res["results"]["items"]]
    assert names == ["科苑花园"]
    assert res["results"]["total"] == 1
    assert res["results"]["items"][0]["type"] == "community"


def test_ask_writes_exactly_one_query_log(db):
    """复用 list_* 时关闭其内部日志，一次请求只留一条 ask 记录。"""
    ask_mod.ask(db, "南山区均价5万以下的小区")
    rows = _logs(db)
    assert len(rows) == 1
    row = rows[0]
    assert row.query_type == "ask"
    assert row.district == "南山区"
    assert row.filters["source"] == "rules"
    assert row.filters["fallback"] is False
    # 原始口语整句入库，热点分析能直接看到用户到底怎么问的
    assert row.keyword == "南山区均价5万以下的小区"


def test_bank_intent_drops_price_and_year_conditions(db):
    """银行网点没有价格 / 年代字段，带着它们查只会全空，必须剔除并说明。"""
    res = ask_mod.ask(db, "招商银行 5万以下 2000年以后")
    plan_notes = res["interpreted"]["notes"]
    assert "price_max" not in res["interpreted"]["filters"]
    assert "year_min" not in res["interpreted"]["filters"]
    assert any("银行网点没有价格" in n for n in plan_notes)
    assert res["result_count"] >= 1


def test_inverted_range_swapped_not_rejected(db):
    """上下限倒置不报错、不空结果，交换后照常查。"""
    notes: list[str] = []
    plan = ask_mod._normalize(
        ask_mod.AskPlan(intent="community", price_min=80000, price_max=50000), notes)
    assert (plan.price_min, plan.price_max) == (50000, 80000)
    assert any("倒置" in n for n in notes)


def test_unknown_district_is_dropped_with_note(db):
    notes: list[str] = []
    plan = ask_mod._normalize(ask_mod.AskPlan(intent="community", district="火星区"), notes)
    assert plan.district is None
    assert any("不在已支持城市区县清单" in n for n in notes)


def test_empty_query_returns_empty_without_error(db):
    res = ask_mod.ask(db, "   ")
    assert res["fallback"] is True
    assert res["result_count"] == 0
    assert res["results"]["total"] == 0


# ============ 接口契约 ============
def test_ask_route_registered_with_response_model():
    """路由存在且声明了 response_model（接口规范项）。"""
    from app.api.poi_routes import router, AskOut

    routes = [r for r in router.routes if getattr(r, "path", "") == "/poi/ask"]
    assert routes, "一句话查路由未注册"
    assert routes[0].methods == {"POST"}
    assert routes[0].response_model is AskOut


# ============ 跨城 / 非本地三级检索（本地 → 高德实时 → DeepSeek 参考）============
def test_rules_extracts_non_local_city():
    """规则解析也能识别跨城城市名，不再局限深圳。"""
    notes: list[str] = []
    plan = ask_mod._rules_plan(ask_mod._norm_text("杭州西湖区的招商银行"), notes)
    assert plan.city == "杭州"
    assert plan.district == "西湖区"
    assert plan.bank_type == "招商银行"

    plan2 = ask_mod._rules_plan(ask_mod._norm_text("青岛市海边的小区"), notes)
    assert plan2.city == "青岛"


def test_online_map_fallback_when_local_empty(db, monkeypatch):
    """本地库无匹配且配置了 AMAP_KEY → 触发在线实时检索，标注 result_source=online。"""
    monkeypatch.setattr(settings, "AMAP_KEY", "amap-test-key")
    monkeypatch.setattr(
        ask_mod,
        "_online_map_search",
        lambda text, plan, raw_city, raw_district, lng, lat: [
            {
                "id": None,
                "poi_id": "online:B0FF1234",
                "type": "bank",
                "name": "招商银行(杭州西湖支行)",
                "city": "杭州市",
                "district": "西湖区",
                "address": "杭州市西湖区曙光路1号",
                "phone": "0571-88888888",
                "lng": 120.145,
                "lat": 30.268,
                "online": True,
                "source": "amap_online",
                "category": "金融保险服务",
                "bank_type": "招商银行",
            }
        ],
    )

    res = ask_mod.ask(db, "杭州西湖区招商银行")
    assert res["result_source"] == "online"
    assert res["result_count"] == 1
    assert res["results"]["items"][0]["online"] is True
    assert res["results"]["items"][0]["name"] == "招商银行(杭州西湖支行)"
    assert any("高德地图实时检索" in n for n in res["interpreted"]["notes"])


def test_online_map_and_llm_summary_combined(db, monkeypatch):
    """在线命中非本地点位且配置了 DeepSeek → 同时给出点位列表与 AI 导览摘要。"""
    monkeypatch.setattr(settings, "AMAP_KEY", "amap-test-key")
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-test")
    monkeypatch.setattr(
        ask_mod,
        "_llm_parse",
        lambda text: {"intent": "bank", "city": "杭州", "district": "西湖区", "bank_type": "招商银行"},
    )
    monkeypatch.setattr(
        ask_mod,
        "_online_map_search",
        lambda text, plan, raw_city, raw_district, lng, lat: [
            {
                "id": None,
                "poi_id": "online:B0FF1234",
                "type": "bank",
                "name": "招商银行(杭州西湖支行)",
                "city": "杭州市",
                "district": "西湖区",
                "address": "杭州市西湖区曙光路1号",
                "phone": "",
                "lng": 120.145,
                "lat": 30.268,
                "online": True,
                "source": "amap_online",
                "category": "金融保险服务",
                "bank_type": "招商银行",
            }
        ],
    )
    monkeypatch.setattr(
        ask_mod,
        "_llm_answer",
        lambda text, items: "已为您定位到杭州西湖区的招商银行网点，营业时间建议以最新公示为准。",
    )

    res = ask_mod.ask(db, "杭州西湖区招商银行")
    assert res["source"] == "llm"
    assert res["result_source"] == "online"
    assert res["result_count"] == 1
    assert "杭州西湖区" in (res["ai_answer"] or "")


def test_ai_only_fallback_when_both_local_and_online_empty(db, monkeypatch):
    """本地与在线地图都无点位命中，但配置了 DeepSeek → 走 ai_only 参考回答。"""
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-test")
    monkeypatch.setattr(
        ask_mod,
        "_llm_parse",
        lambda text: {"intent": "both", "city": "上海", "district": "浦东新区", "keyword": None},
    )
    monkeypatch.setattr(
        ask_mod,
        "_llm_answer",
        lambda text, items: "上海浦东新区陆家嘴与张江板块商业成熟，具体楼盘均价与网点信息请以最新核实为准。",
    )

    res = ask_mod.ask(db, "上海浦东新区买房怎么选")
    assert res["result_source"] == "ai_only"
    assert res["result_count"] == 0
    assert "浦东新区" in (res["ai_answer"] or "")
    assert any("大模型生成参考回答" in n for n in res["interpreted"]["notes"])
