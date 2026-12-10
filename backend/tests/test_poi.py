"""POI 系统单元测试：覆盖数据清洗、归一化、距离计算、价格分布等核心逻辑。

运行方式（需先安装后端依赖，见 requirements.txt）：
    cd backend
    python -m pytest tests/ -v
"""
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

# 确保能导入 app 模块
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app.services.crawler as crawler_mod
from app.services.crawler import (
    _clean_text, _to_float, _normalize_bank, _normalize_community,
    _parse_district, _parse_business_hours,
)
from app.services.poi_service import _haversine
from app.services import estate_service as est
from app.services import poi_service as poi_svc
from app.data import shenzhen_plates as plates
from app.models.poi import Community


# ============ 数据清洗 ============
class TestDataClean:
    def test_clean_text_strips_whitespace(self):
        assert _clean_text("  中国银行  ") == "中国银行"
        assert _clean_text(None) == ""
        assert _clean_text("") == ""

    def test_to_float_normal(self):
        assert _to_float("123.45") == 123.45
        assert _to_float(100) == 100.0

    def test_to_float_invalid_returns_default(self):
        assert _to_float("abc", default=None) is None
        assert _to_float(None, default=0.0) == 0.0
        assert _to_float("", default=-1) == -1

    def test_clean_text_normalizes_amap_empty_list(self):
        """高德对缺失字段返回 []，清洗后应为空串而非字面量 '[]'。"""
        assert _clean_text([]) == ""
        assert _clean_text({}) == ""
        assert _clean_text("[]") == ""
        assert _clean_text("  招商银行  ") == "招商银行"


# ============ 归一化 ============
class TestNormalize:
    def test_normalize_bank(self):
        poi = {
            "id": "B0001",
            "name": "招商银行(科技园支行)",
            "address": "深圳市南山区",
            "pname": "广东省",
            "cityname": "深圳市",
            "adname": "南山区",
            "location": "113.94,22.53",
            "type": "金融保险服务;银行;招商银行",
            "tel": "0755-12345678",
            "biz_ext": {"opentime2": "周一至周五 09:00-17:00", "open_time": "09:00-17:00"},
        }
        item = _normalize_bank(poi)
        assert item["poi_id"] == "B0001"
        assert item["lng"] == 113.94
        assert item["lat"] == 22.53
        # 银行类型取具体银行名，前端按「招商银行」筛选才能命中
        assert item["bank_type"] == "招商银行"
        assert item["district"] == "南山区"
        assert item["business_hours"] == "周一至周五 09:00-17:00"
        assert item["phone"] == "0755-12345678"
        assert "银行" in item["tags"]

    def test_parse_district_uses_adname(self):
        """place/text 不返回 adcode_info，区县应从 adname 取。"""
        assert _parse_district({"adname": "罗湖区"}) == "罗湖区"
        assert _parse_district({"adcode_info": {"district": "福田区"}}) == "福田区"
        assert _parse_district({}) == ""

    def test_parse_business_hours(self):
        """opentime2 优先于简版 open_time，缺失值返回空串。"""
        assert _parse_business_hours({"biz_ext": {"opentime2": "对私 09:00-17:00", "open_time": "09:00-17:00"}}) == "对私 09:00-17:00"
        assert _parse_business_hours({"biz_ext": {"open_time": "09:00-17:00"}}) == "09:00-17:00"
        assert _parse_business_hours({"biz_ext": []}) == ""
        assert _parse_business_hours({}) == ""

    def test_normalize_bank_missing_location(self):
        poi = {"id": "B2", "name": "某银行", "location": ""}
        item = _normalize_bank(poi)
        assert item["lng"] == 0.0
        assert item["lat"] == 0.0

    def test_normalize_community_estate_fields_none(self):
        """小区房产字段（均价/年代/物业费）高德不返回，应初始化为 None。"""
        poi = {"id": "C1", "name": "阳光花园", "location": "113.9,22.5"}
        item = _normalize_community(poi)
        assert item["built_year"] is None
        assert item["avg_price"] is None
        assert item["property_fee"] is None


# ============ 房产字段合规预估（estate_service） ============
class TestEstateEstimate:
    def test_price_range_by_district(self):
        """均价区间按区县取，区县名带不带"区"字都兼容，未知区县回落默认。

        区间已按 2026-10 最新公开锚点校准，断言跟随校准函数而非写死数字。
        """
        from app.data.price_calibration import calibrate

        lo, hi = calibrate(8.0, 15.0)
        dlo, dhi = calibrate(4.0, 8.0)
        assert est._price_range("南山区") == (lo * 10000, hi * 10000)
        assert est._price_range("南山") == (lo * 10000, hi * 10000)
        assert est._price_range(None) == (dlo * 10000, dhi * 10000)
        assert est._price_range("不存在的区") == (dlo * 10000, dhi * 10000)

    def test_year_range_by_district(self):
        assert est._year_range("福田区") == (1995, 2022)
        assert est._year_range(None) == (1995, 2020)

    def test_luxury_keywords_raise_fee_and_price(self):
        """高端关键词：物业费 3.5，价格加成与年代偏移均为正向。"""
        bonus, fee, shift = est._extract_features("万科壹号公馆", None)
        assert fee == 3.5
        assert bonus > 0
        assert shift > 0

    def test_old_keywords_lower_fee(self):
        """老旧关键词：物业费 1.2，价格与年代均向下偏移。"""
        bonus, fee, shift = est._extract_features("某职工宿舍", None)
        assert fee == 1.2
        assert bonus < 0
        assert shift < 0

    def test_facilities_feature_boosts_price(self):
        """有地铁配套的小区价格加成应高于无配套的普通小区。"""
        base, _, _ = est._extract_features("普通小区", None)
        with_metro, _, _ = est._extract_features("普通小区", [{"type": "地铁"}])
        assert with_metro > base

    def test_estimate_one_reproducible_and_in_range(self):
        """同一种子两次生成结果一致，落在合理带（含特征加成幅度）内、取整到 500。"""
        est.random.seed(42)
        r1 = est.estimate_one("南山区", "阳光花园", None)
        est.random.seed(42)
        r2 = est.estimate_one("南山区", "阳光花园", None)
        assert r1 == r2
        p1, y1 = r1["price"], r1["year"]
        # 「阳光花园」命中高端关键词，加成 +18%，上界按 1.25 倍冗余放宽
        assert 80000 <= p1 <= 190000
        assert 2000 <= y1 <= 2023
        assert p1 % 500 == 0


# ============ 距离计算（Haversine） ============
class TestHaversine:
    def test_zero_distance(self):
        assert _haversine(113.94, 22.53, 113.94, 22.53) == 0.0

    def test_known_distance(self):
        """经度差 0.01 度在赤道附近约 1.1km，深圳纬度下约 1km。"""
        d = _haversine(114.057868, 22.543099, 114.067868, 22.543099)
        assert 900 < d < 1200

    def test_distance_symmetry(self):
        """距离应对称：A->B == B->A。"""
        d1 = _haversine(113.94, 22.53, 114.05, 22.55)
        d2 = _haversine(114.05, 22.55, 113.94, 22.53)
        assert abs(d1 - d2) < 1e-6
        assert d1 > 0


# ============ 抓取去重（回归：分页重复 POI 撞唯一约束） ============
def test_crawl_keyword_dedupes_repeated_poi(monkeypatch):
    """高德分页会返回重复 poi_id，同一批内必须去重，否则 commit 时
    批量 INSERT 触发 UniqueViolation，任务还会卡在 running。"""
    poi = {
        "id": "B001", "name": "招商银行(科技园支行)", "location": "113.94,22.53",
        "type": "金融保险服务;银行;招商银行", "adname": "南山区", "tel": "0755-12345678",
    }
    pages = [
        {"status": "1", "pois": [poi, dict(poi), dict(poi), {**poi, "id": "B002"}]},
        {"status": "1", "pois": []},
    ]

    async def fake_search(client, keyword, city, page, poi_types=None):
        return pages[page - 1] if page <= len(pages) else {"status": "1", "pois": []}

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(crawler_mod, "_search_poi", fake_search)
    monkeypatch.setattr(crawler_mod.asyncio, "sleep", no_sleep)

    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None

    total, new, err = asyncio.run(
        crawler_mod._crawl_keyword(db, "银行", "深圳", "bank")
    )
    assert total == 4          # 原始抓到 4 条（含 2 条重复）
    assert new == 2            # 只新增 2 个唯一 poi_id
    assert db.add.call_count == 2
    assert err == ""


# ============ 字段长度（回归：StringDataRightTruncation 导致抓取任务 failed） ============
def test_free_text_columns_are_unbounded():
    """高德 opentime2(营业时间)/type(服务类型)/address 长度不可控，
    早期 varchar(128) 会让整批 INSERT 报错、任务被判 failed。
    自由文本列必须用无长度上限的 Text。"""
    from sqlalchemy import Text
    from app.models.poi import Bank, Community, DataVersion, CrawlTask

    columns = (
        Bank.__table__.c.name, Bank.__table__.c.address,
        Bank.__table__.c.bank_type, Bank.__table__.c.service_type,
        Bank.__table__.c.business_hours, Bank.__table__.c.phone,
        Community.__table__.c.name, Community.__table__.c.address,
        DataVersion.__table__.c.keyword, CrawlTask.__table__.c.keyword,
    )
    for col in columns:
        assert isinstance(col.type, Text), f"{col.table.name}.{col.name} 应有无限长度"


# ============ 列表序列化（回归：commit 使 ORM 对象过期，接口返回 [{},{}]） ============
def test_poi_to_dict_returns_plain_fields():
    """显式序列化应输出完整字段，且不暴露 SQLAlchemy 内部状态。"""
    from app.models.poi import Bank, Community
    from app.services.poi_service import _bank_to_dict, _community_to_dict

    b = _bank_to_dict(Bank(id=1, poi_id="B1", name="招商银行", lng=113.9,
                           lat=22.5, phone="0755-123", tags=["银行"]))
    assert b["name"] == "招商银行" and b["phone"] == "0755-123"
    assert b["tags"] == ["银行"]
    assert not any(k.startswith("_sa_") for k in b)

    c = _community_to_dict(Community(id=2, poi_id="C1", name="阳光花园",
                                     lng=113.9, lat=22.5, avg_price=50000.0))
    assert c["name"] == "阳光花园" and c["avg_price"] == 50000.0


def test_list_banks_returns_dicts_not_expired_orm():
    """_log_query 会 commit 并使 ORM 实例过期；若 items 仍是对象，
    FastAPI 序列化后就是空 {}（前端列表页空白）。验证返回的是已序列化 dict。"""
    from app.services import poi_service
    from app.models.poi import Bank

    db = MagicMock()
    q = db.query.return_value
    q.filter.return_value = q
    q.count.return_value = 1
    q.order_by.return_value = q
    q.offset.return_value = q
    q.limit.return_value = q
    q.all.return_value = [Bank(id=1, poi_id="B1", name="招商银行",
                               lng=113.9, lat=22.5, tags=[])]

    result = poi_service.list_banks(db, page_size=2)
    assert result["total"] == 1
    assert isinstance(result["items"][0], dict)
    assert result["items"][0]["name"] == "招商银行"
    assert db.commit.called  # 确实走过了会 expire 的 commit 路径


def test_session_keeps_objects_after_commit():
    """底层防线：commit 后 ORM 实例不应过期（否则列表接口返回空 {}）。"""
    from app.core.database import SessionLocal
    assert SessionLocal.kw.get("expire_on_commit") is False


# ============ 安全：纠错字段白名单（防篡改主键 / 内部属性）============
def test_correction_whitelist_blocks_privileged_fields():
    """用户不得通过纠错接口改写 id / poi_id / version_id / _sa_* 等敏感属性。"""
    from app.models.poi import Bank, Correction
    from app.services import ai_service, feedback_service

    assert "id" not in ai_service.EDITABLE_FIELDS["bank"]
    assert "poi_id" not in ai_service.EDITABLE_FIELDS["bank"]
    assert "phone" in ai_service.EDITABLE_FIELDS["bank"]

    bank = Bank(id=7, poi_id="B7", name="原名称", lng=113.9, lat=22.5)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = bank

    for forbidden in ("id", "poi_id", "version_id", "_sa_instance_state", "created_at"):
        c = Correction(target_type="bank", target_id=7, field=forbidden, new_value="999")
        assert feedback_service._apply_correction(db, c) is False
    assert bank.id == 7 and bank.poi_id == "B7"


def test_apply_correction_validates_numeric_ranges():
    """数值字段必须能转换且落在合理区间，防止离谱值污染统计图表。"""
    from app.models.poi import Community, Correction
    from app.services import feedback_service

    community = Community(id=3, poi_id="C3", name="小区", lng=113.9, lat=22.5,
                          avg_price=50000.0)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = community

    bad = Correction(target_type="community", target_id=3,
                     field="avg_price", new_value="999999999")
    assert feedback_service._apply_correction(db, bad) is False
    assert community.avg_price == 50000.0

    bad2 = Correction(target_type="community", target_id=3,
                      field="avg_price", new_value="not-a-number")
    assert feedback_service._apply_correction(db, bad2) is False

    good = Correction(target_type="community", target_id=3,
                      field="avg_price", new_value="62000")
    assert feedback_service._apply_correction(db, good) is True
    assert community.avg_price == 62000.0


def test_correction_schema_rejects_invalid_payload():
    """Pydantic 请求模型应在边界拦截非法类型与超长输入。"""
    import pytest
    from pydantic import ValidationError
    from app.api.poi_routes import CorrectionIn

    with pytest.raises(ValidationError):
        CorrectionIn(target_type="not-a-type")
    with pytest.raises(ValidationError):
        CorrectionIn(target_type="bank", new_value="x" * 3000)
    valid = CorrectionIn(target_type="bank", target_id=1, field="phone",
                         new_value="0755-88888888")
    assert valid.target_id == 1


# ============ AI 服务：默认降级 / 失败降级 / 正常调用 ============
def test_ai_assess_falls_back_to_rules_without_key(monkeypatch):
    """纯净服务器不配置 LLM_API_KEY 时，必须走本地规则引擎且给出中文建议。"""
    from app.core.config import settings
    from app.services import ai_service

    monkeypatch.setattr(settings, "LLM_API_KEY", "")
    r = ai_service.assess_correction("bank", "phone", "", "0755-88888888")
    assert r["source"] == "rules"
    assert "规则引擎" in r["suggestion"]
    assert "规则引擎" in ai_service.format_suggestion(r)


def test_ai_assess_degrades_when_llm_fails(monkeypatch):
    """大模型超时 / 异常不得中断纠错主流程。"""
    from app.core.config import settings
    from app.services import ai_service

    monkeypatch.setattr(settings, "LLM_API_KEY", "fake-key")

    def boom(*_a, **_kw):
        raise TimeoutError("LLM timeout")

    monkeypatch.setattr(ai_service, "_llm_assess", boom)
    r = ai_service.assess_correction("bank", "phone", "", "0755-88888888")
    assert r["source"] == "rules" and r["degraded"] is True
    assert "自动降级" in ai_service.format_suggestion(r)


def test_ai_assess_uses_llm_when_available(monkeypatch):
    """配置密钥且服务正常时，返回大模型建议并标注来源。"""
    from app.core.config import settings
    from app.services import ai_service

    monkeypatch.setattr(settings, "LLM_API_KEY", "fake-key")
    monkeypatch.setattr(ai_service, "_llm_assess",
                        lambda *a, **kw: {"suggestion": "建议通过：电话格式合法。",
                                          "source": "llm", "risk": "review", "checks": []})
    r = ai_service.assess_correction("bank", "phone", "", "0755-88888888")
    assert r["source"] == "llm"
    assert "[大模型]" in ai_service.format_suggestion(r)



# ============ 大模型 payload 兼容性（DeepSeek-V4 thinking 回归）============
class _FakeLLMResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"choices": [{"message": {"content": "建议通过：号码格式合法。"}}]}


class _FakeLLMClient:
    captured: dict = {}

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, headers=None, json=None):
        _FakeLLMClient.captured = {"url": url, "headers": headers, "json": json}
        return _FakeLLMResponse()


def test_llm_payload_disables_thinking_and_uses_current_api(monkeypatch):
    """V4 默认 thinking 会吃光 token 使 content 为空；payload 必须显式关闭。"""
    from app.core.config import settings
    from app.services import ai_service

    monkeypatch.setattr(settings, "LLM_API_KEY", "fake-key")
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setattr(settings, "LLM_MODEL", "deepseek-flash")
    monkeypatch.setattr(settings, "LLM_MAX_TOKENS", 400)
    monkeypatch.setattr(settings, "LLM_DISABLE_THINKING", True)
    monkeypatch.setattr(ai_service.httpx, "Client", _FakeLLMClient)

    result = ai_service._llm_assess("bank", "phone", "0755-1111", "0755-2222", "")

    assert result["source"] == "llm"
    sent = _FakeLLMClient.captured
    assert sent["url"] == "https://api.deepseek.com/chat/completions"
    assert "/v1/" not in sent["url"]
    assert sent["json"]["thinking"] == {"type": "disabled"}
    assert sent["json"]["max_tokens"] == 400
    assert sent["json"]["model"] == "deepseek-flash"
    assert sent["headers"]["Authorization"] == "Bearer fake-key"


def test_llm_payload_omits_thinking_when_disabled_by_config(monkeypatch):
    """换用不支持 thinking 字段的兼容服务时，可由配置去掉该字段。"""
    from app.core.config import settings
    from app.services import ai_service

    monkeypatch.setattr(settings, "LLM_API_KEY", "fake-key")
    monkeypatch.setattr(settings, "LLM_DISABLE_THINKING", False)
    monkeypatch.setattr(ai_service.httpx, "Client", _FakeLLMClient)

    ai_service._llm_assess("bank", "phone", "a", "b", "")
    assert "thinking" not in _FakeLLMClient.captured["json"]


def test_llm_empty_content_returns_none_for_degrade(monkeypatch):
    """模型返回空 content 时返回 None，由 assess_correction 降级为规则引擎。"""
    from app.core.config import settings
    from app.services import ai_service

    class _Empty(_FakeLLMClient):
        def post(self, url, headers=None, json=None):
            _FakeLLMClient.captured = {"url": url, "headers": headers, "json": json}

            class R:
                def raise_for_status(self):
                    return None

                def json(self):
                    return {"choices": [{"message": {"content": ""}}]}

            return R()

    monkeypatch.setattr(settings, "LLM_API_KEY", "fake-key")
    monkeypatch.setattr(ai_service.httpx, "Client", _Empty)
    assert ai_service._llm_assess("bank", "phone", "a", "b", "") is None


# ============ 排序白名单 / 新列 ============
def test_sort_column_whitelist_falls_back_to_pk():
    """非法排序字段应回退主键，不能把 getattr 拿到的非列属性送进 ORDER BY。"""
    from app.models.poi import Bank
    from app.services.poi_service import BANK_SORTABLE, _sort_column

    assert _sort_column(Bank, "name", BANK_SORTABLE, Bank.id) is Bank.name
    assert _sort_column(Bank, "__table__", BANK_SORTABLE, Bank.id) is Bank.id
    assert _sort_column(Bank, "metadata", BANK_SORTABLE, Bank.id) is Bank.id


def test_correction_has_ai_suggestion_column():
    """AI 建议列必须是无长度上限的 Text（旧库由启动时幂等迁移补列）。"""
    from sqlalchemy import Text
    from app.models.poi import Correction

    assert isinstance(Correction.__table__.c.ai_suggestion.type, Text)


# ============ 地图框选查询 ============
def test_points_in_bounds_filters_by_latlng():
    """框选查询应按经纬度矩形过滤，返回范围内银行/小区并计数。"""
    from app.models.poi import Bank
    from app.services import poi_service

    db = MagicMock()
    q_bank = MagicMock()
    q_bank.filter.return_value = q_bank
    q_bank.order_by.return_value = q_bank  # 结果上限：order_by().limit().all()
    q_bank.limit.return_value = q_bank
    q_bank.all.return_value = [
        Bank(id=1, poi_id="B1", name="银行A", lng=114.0, lat=22.5, tags=[]),
    ]
    q_community = MagicMock()
    q_community.filter.return_value = q_community
    q_community.order_by.return_value = q_community
    q_community.limit.return_value = q_community
    q_community.all.return_value = []
    # points_in_bounds 先 query(Bank) 再 query(Community)
    db.query.side_effect = [q_bank, q_community]

    result = poi_service.points_in_bounds(db, 113.9, 22.4, 114.1, 22.6)
    assert result["count"] == 1
    assert len(result["banks"]) == 1
    assert result["banks"][0]["name"] == "银行A"
    assert result["communities"] == []


def test_points_in_bounds_respects_layers():
    """只查 bank 图层时，不应查询小区表。"""
    from app.services import poi_service

    db = MagicMock()
    q_bank = MagicMock()
    q_bank.filter.return_value = q_bank
    q_bank.order_by.return_value = q_bank
    q_bank.limit.return_value = q_bank
    q_bank.all.return_value = []
    db.query.return_value = q_bank

    result = poi_service.points_in_bounds(db, 113.9, 22.4, 114.1, 22.6, layers=["bank"])
    assert result["communities"] == []
    assert db.query.call_count == 1  # 只查了 bank，没查 community


# ============ 地址 / 名称智能搜索（本地库，零高德配额）============
def test_search_pinyin_and_bank_alias():
    """拼音（zs / zhaos）与银行简称（招行）应能命中全称。"""
    from app.services.search_service import _aliases, _pinyin_relevance, pinyin_forms

    initials, full = pinyin_forms("招商银行科技园支行")
    assert initials == "zsyhkjyzx"
    assert full.startswith("zhaoshang")
    assert _pinyin_relevance("zs", "招商银行") == 1.0
    assert _pinyin_relevance("zhaos", "招商银行") == 1.0
    assert _pinyin_relevance("zk", "招商银行") == 0.0
    assert _aliases("招行") == ["招行", "招商银行"]
    # 单字不做别名展开，避免「招」把所有银行都拉出来
    assert _aliases("招") == ["招"]


def test_search_relevance_prefers_prefix_and_tolerates_typos():
    """前缀命中最高分，错别字靠字符相似度兜底，无关项被阈值挡掉。"""
    from app.services.search_service import _relevance

    assert _relevance("招商银行", "招商银行科技园支行", "") == 1.0
    assert _relevance("科技园", "招商银行科技园支行", "") == 0.9
    assert _relevance("招商很行", "招商银行", "") >= 0.7
    assert _relevance("学校", "招商银行", "") < 0.3


def test_search_pois_ranks_and_caps_results():
    """中文检索按相关度排序，带坐标时返回 distance，并遵守 limit。"""
    from app.models.poi import Bank
    from app.services import search_service

    db = MagicMock()
    ban_q = MagicMock()
    ban_q.filter.return_value = ban_q
    ban_q.limit.return_value = ban_q
    ban_q.all.return_value = [
        Bank(id=1, poi_id="B1", name="招商银行", address="深南大道",
             lng=114.0, lat=22.5, tags=[]),
        Bank(id=2, poi_id="B2", name="平安银行", address="",
             lng=114.2, lat=22.6, tags=[]),
    ]
    com_q = MagicMock()
    com_q.filter.return_value = com_q
    com_q.limit.return_value = com_q
    com_q.all.return_value = []
    db.query.side_effect = [ban_q, com_q]

    result = search_service.search_pois(db, "招商", lng=114.05, lat=22.55, limit=1)
    assert result["total"] == 1
    assert result["items"][0]["name"] == "招商银行"
    assert result["items"][0]["type"] == "bank"
    assert result["items"][0]["distance"] is not None


def test_search_alias_uses_expanded_term_for_scoring():
    """简称「招行」匹配带括号后缀的真实名称时，评分须用展开后的全称。

    回归背景：真实银行名如「招商银行(深圳龙岗支行)」带括号后缀，
    若评分仍用原始简称「招行」去比字符相似度，SequenceMatcher 会被长后缀
    稀释到 0.28 附近，低于 0.3 阈值导致简称搜索返回空集（线上已复现）。
    """
    from app.models.poi import Bank
    from app.services import search_service

    db = MagicMock()
    ban_q = MagicMock()
    ban_q.filter.return_value = ban_q
    ban_q.limit.return_value = ban_q
    ban_q.all.return_value = [
        Bank(id=1, poi_id="B1", name="招商银行(深圳龙岗支行)",
             address="", lng=114.0, lat=22.5, tags=[]),
    ]
    com_q = MagicMock()
    com_q.filter.return_value = com_q
    com_q.limit.return_value = com_q
    com_q.all.return_value = []
    db.query.side_effect = [ban_q, com_q]

    result = search_service.search_pois(db, "招行", limit=5)
    assert result["total"] == 1
    assert result["items"][0]["name"] == "招商银行(深圳龙岗支行)"


def test_search_pois_pinyin_mode_drops_unrelated_rows():
    """纯字母查询走拼音匹配，非拼音命中的候选不得混入结果。"""
    from app.models.poi import Bank
    from app.services import search_service

    db = MagicMock()
    ban_q = MagicMock()
    ban_q.filter.return_value = ban_q
    ban_q.limit.return_value = ban_q
    # P-F2 两段式：候选阶段只取 (id, name, address, 拼音两列, lng, lat) 7 列元组，
    # 入选后按 id 批量补整行（第三次 db.query），序列化仍走整行。
    ban_q.with_entities.return_value = ban_q
    ban_q.all.return_value = [
        (1, "招商银行", "", "zsyh", "zhaoshangyinhang", 114.0, 22.5),
        (2, "平安银行", "", "payh", "pinganyinhang", 114.2, 22.6),
    ]
    com_q = MagicMock()
    com_q.filter.return_value = com_q
    com_q.limit.return_value = com_q
    com_q.with_entities.return_value = com_q
    com_q.all.return_value = []
    ban_fetch_q = MagicMock()
    ban_fetch_q.filter.return_value = ban_fetch_q
    ban_fetch_q.all.return_value = [
        Bank(id=1, poi_id="B1", name="招商银行", lng=114.0, lat=22.5, tags=[]),
    ]
    db.query.side_effect = [ban_q, com_q, ban_fetch_q]

    result = search_service.search_pois(db, "zs", limit=5)
    assert [i["name"] for i in result["items"]] == ["招商银行"]


# ============ 地图缓存 ============
class TestMapCache:
    def test_cache_set_get_invalidate(self):
        """地图缓存：写、读、失效的基本行为。"""
        from app.services import map_cache
        map_cache.invalidate_map_cache()
        assert map_cache.get_map_cache(123) is None
        map_cache.set_map_cache(123, {"banks": [1], "communities": [2]})
        assert map_cache.get_map_cache(123) == {"banks": [1], "communities": [2]}
        map_cache.invalidate_map_cache()
        assert map_cache.get_map_cache(123) is None

    def test_map_points_cache_key_separates_layers_and_city(self):
        """回归：全量点位缓存键必须区分 layers / city。

        线上曾出现「先点银行、再点小区，一个小区都不显示」：缓存仅以
        data_versions 版本号为键，layers=bank 结果里空的 communities 被
        layers=community 命中。这里验证查询维度参与键构造。
        """
        from unittest.mock import MagicMock, patch
        from app.services import poi_service

        db = MagicMock()
        q = MagicMock()
        q.filter.return_value = q
        q.order_by.return_value = q
        q.all.return_value = []
        db.query.return_value = q

        with patch.object(poi_service, "_latest_version_id", return_value=42), \
             patch("app.services.map_cache.get_map_cache", return_value=None) as get_mock, \
             patch("app.services.map_cache.set_map_cache") as set_mock:
            poi_service.map_points(db, "深圳", layers=["bank"])
            key_bank = get_mock.call_args[0][0]

            poi_service.map_points(db, "深圳", layers=["community"])
            key_comm = get_mock.call_args[0][0]

            assert key_bank != key_comm
            assert key_bank[1] == "深圳"
            assert key_bank[2] == ("bank",)
            assert key_comm[2] == ("community",)
            # 写入缓存用的键必须与读取一致，否则永远命中不了
            assert set_mock.call_args[0][0] == key_comm

            poi_service.map_points(db, "深圳", layers=["bank"])
            assert get_mock.call_args[0][0] == key_bank  # 相同查询仍复用同一键

            poi_service.map_points(db, "广州", layers=["bank"])
            assert get_mock.call_args[0][0] != key_bank  # 跨城市也不串

    def test_bank_rank_hierarchy(self):
        """银行网点层级权重：总行(4)>分行(3)>支行/营业厅(2)>其它(1)。

        _bank_rank 返回 SQLAlchemy CASE 表达式，验证其结构为 4 个 WHEN + ELSE
        （对应总行/分行/支行/营业厅 4 档 + 兜底 1），权重值按 4/3/2/2/1 递减。
        """
        from app.services.poi_service import _bank_rank
        expr = _bank_rank()
        assert expr is not None
        sql = str(expr)
        # CASE 表达式应有 4 个 WHEN 分支 + 1 个 ELSE 兜底
        assert sql.count("WHEN") == 4
        assert "ELSE" in sql


def test_map_cache_module_importable():
    """map_cache 模块可独立导入，不依赖数据库连接。"""
    from app.services import map_cache
    assert hasattr(map_cache, "get_map_cache")
    assert hasattr(map_cache, "set_map_cache")
    assert hasattr(map_cache, "invalidate_map_cache")


def test_latest_version_id_no_records_returns_zero():
    """缓存指纹：无 data_versions 记录时为 0。"""
    from unittest.mock import MagicMock
    from app.services.poi_service import _latest_version_id

    db = MagicMock()
    q = MagicMock()
    q.scalar.return_value = None
    db.query.return_value = q
    assert _latest_version_id(db) == 0



# ============ 房产估算：可解释性与真实标注闭环 ============
class TestEstimationVerifiedReference:
    def test_estimate_one_returns_explainable_dict(self):
        """返回可解释 dict：经验波动带包住估算价，来源口径不含伪置信区间。"""
        est.random.seed(42)
        r = est.estimate_one("南山区", "阳光花园", None)
        assert r["price_low"] <= r["price"] <= r["price_high"]
        assert "经验波动带" in r["source"]
        assert "置信区间" not in r["source"]
        assert 0 <= r["confidence"] <= 1

        # 回归：高端名称 / 配套特征会把点估计推到板块上界之外，历史实现
        # 仍把波动带 clamp 到 [lo, hi]，导致 price_low > price_high 的倒置
        # 区间、均价落在区间之外（线上存量估算行曾大量出现）。修复后点估计
        # 必须留在公开价格带内，且区间恒自洽。
        lux = [{"name": "购物中心", "type": "商业"},
               {"name": "三甲医院", "type": "医院"},
               {"name": "地铁站", "type": "地铁站"},
               {"name": "名校", "type": "学校"}]
        for district, name, lng, lat in (("福田区", "黄埔雅苑翠悠园", 114.05, 22.54),
                                         ("南山区", "天鹅湖花园3期", 113.95, 22.53)):
            plate = plates.nearest_plate(district, lng, lat)
            assert plate is not None, "回归用例需命中板块基准"
            lo, hi = plate[1], plate[2]
            for seed in (42, 7, 2026, 1, 20241106):
                x = est.estimate_one(district, name, lux, lng, lat,
                                     rng=est.random.Random(seed))
                assert x["price_low"] <= x["price"] <= x["price_high"]
                assert lo - 500 <= x["price"] <= hi + 500
                assert x["price_low"] >= lo - 500
                assert x["price_high"] <= hi + 500

    def test_idw_interpolate_only_uses_nearby_points(self):
        """IDW 只受近邻主导；超距点被忽略；无参考点返回 None。"""
        pts = [(114.05, 22.54, 100000), (114.20, 22.70, 50000)]
        near = est._idw_interpolate(114.051, 22.5401, pts)
        assert near is not None and near > 90000
        assert est._idw_interpolate(114.05, 22.54, []) is None
        assert est._idw_interpolate(113.0, 22.0, pts) is None

    def test_verified_reference_narrows_band_and_raises_score(self):
        """有真实标注时评分提高、波动带不宽于无参考时，并在来源说明中留痕。"""
        est.random.seed(42)
        plain = est.estimate_one("南山区", "阳光花园", None)
        est.random.seed(42)
        with_ref = est.estimate_one(
            "南山区", "阳光花园", None,
            lng=114.05, lat=22.54,
            nearby_prices=[(114.05, 22.54, 120000)],
        )
        assert "真实标注插值" in with_ref["source"]
        assert "真实标注插值" not in plain["source"]
        assert with_ref["confidence"] > plain["confidence"]
        assert (with_ref["price_high"] - with_ref["price_low"]) <= (
            plain["price_high"] - plain["price_low"])

    def test_estimation_never_feeds_estimates_back(self):
        """回归：估算结果不得回流为插值基准，避免「用估算推估算」。"""
        import inspect
        src = inspect.getsource(est.run_estimation)
        assert "nearby_prices.append" not in src
        assert "user_verified" in src

    def test_correction_marks_verified_source(self):
        """回归：审核通过房产字段后打上 user_verified，闭环才有真实基准。"""
        import inspect
        from app.services import feedback_service
        src = inspect.getsource(feedback_service._apply_correction)
        assert "user_verified" in src


# ============ 板块级基准价（shenzhen_plates + estimate 集成） ============
class TestPlatePriceModel:
    def test_nearest_plate_hit_by_coordinates(self):
        """科技园质心附近的小区命中「科技园」板块，区间已按最新锚点校准。"""
        from app.data.price_calibration import calibrate

        plate = plates.nearest_plate("南山区", 113.948, 22.540)
        assert plate is not None
        name, lo, hi = plate
        assert name == "科技园"
        # PLATES 保留 2024 结构原值 (9.0, 14.0)，对外输出经 calibrate() 校准；
        # 断言跟随校准函数，换锚点时无需改测试。
        lo_wan, hi_wan = calibrate(9.0, 14.0)
        assert lo == lo_wan * 10000 and hi == hi_wan * 10000

    def test_nearest_plate_district_name_compatible(self):
        """区县名带不带「区」字都能匹配（与高德 district 字段两种写法兼容）。"""
        assert plates.nearest_plate("南山", 113.948, 22.540) is not None
        assert plates.nearest_plate("南山区", 113.948, 22.540) is not None

    def test_nearest_plate_far_coordinate_falls_back(self):
        """坐标距板块质心超阈值（或区县与坐标不符）返回 None，调用方回退区县基准。"""
        # 罗湖东部坐标按南山区查：距所有南山板块 >8km，不硬匹配
        assert plates.nearest_plate("南山区", 114.30, 22.60) is None
        # 缺坐标 / 未知区县 / 未知坐标都安全返回 None
        assert plates.nearest_plate("南山区", None, None) is None
        assert plates.nearest_plate("不存在的区", 113.948, 22.540) is None

    def test_estimate_one_with_plate_narrows_band_and_explains(self):
        """命中板块时：区间更窄、可信度更高、来源说明带板块名（可当场解释）。"""
        est.random.seed(42)
        plain = est.estimate_one("南山区", "阳光花园", None)
        est.random.seed(42)
        with_plate = est.estimate_one(
            "南山区", "阳光花园", None, lng=113.948, lat=22.540)
        assert "板块基准" in with_plate["source"]
        assert "科技园" in with_plate["source"]
        assert "板块基准" not in plain["source"]
        # 板块级区间(校准后仍窄于区县级)：波动带同步收窄
        assert (with_plate["price_high"] - with_plate["price_low"]) <= (
            plain["price_high"] - plain["price_low"])
        assert with_plate["confidence"] > plain["confidence"]
        # 板块命中价仍落在校准后的板块区间内（含高端关键词加成冗余）
        from app.data.price_calibration import calibration_factor
        f = calibration_factor()
        assert 90000 * f <= with_plate["price"] <= 140000 * f * 1.25 + 1

    def test_estimate_one_returns_band_and_score_fields(self):
        """无论是否命中板块，返回值都带 price_low / price_high / confidence 字段。"""
        est.random.seed(42)
        r = est.estimate_one("龙岗区", "某小区", None, lng=114.250, lat=22.720)
        assert r["price_low"] <= r["price"] <= r["price_high"]
        assert 0 <= r["confidence"] <= 1
        assert r["plate"] == "龙岗中心城"


# ============ force 重估：板块表更新后刷新存量估算，真值绝不触碰 ============
class TestForceReestimation:
    @staticmethod
    def _make_db(priced_all, targets):
        """构造 mock Session：Correction 查询返回空、Community 分 priced/targets 两路。

        注意 Community 三次查询（priced/count/targets）必须共享同一个 mock，
        否则各自的 all() side_effect 互不消耗，targets 会错拿 priced 的返回。
        """
        db = MagicMock()
        community_q = MagicMock()
        community_q.filter.return_value = community_q
        community_q.limit.return_value = community_q
        # P-F4：run_estimation 改走 with_entities 列裁剪，mock 也要把该方法
        # 接回同一条链，否则 .all() 的 side_effect 排布会被打乱。
        community_q.with_entities.return_value = community_q
        # 调用序：priced_candidates(all) -> total(count) -> targets(all)
        community_q.all.side_effect = [priced_all, targets]
        community_q.count.return_value = len(priced_all) + len(targets)

        def fake_query(model, *a, **kw):
            if model is Community:
                return community_q
            # Correction.target_id 等其它查询：审核记录为空
            q = MagicMock()
            q.filter.return_value = q
            q.all.return_value = []
            return q

        db.query.side_effect = fake_query
        # 原子条件更新按 rowcount 生效
        db.execute.return_value = SimpleNamespace(rowcount=1)
        return db

    def test_force_reestimates_estimated_only(self, monkeypatch):
        """force=True 时 WHERE 守卫是 price_origin='estimated'，user_verified 不可被覆盖。"""
        from app.services import map_cache
        monkeypatch.setattr(map_cache, "invalidate_map_cache", lambda: None)

        estimated = SimpleNamespace(
            id=1, district="南山区", name="测试小区", facilities=[],
            lng=113.948, lat=22.540, built_year=None, property_fee=None,
            source="amap", price_origin="estimated", avg_price=80000.0)
        verified = SimpleNamespace(
            id=9, district="南山区", name="真值小区", facilities=[],
            lng=113.950, lat=22.542, built_year=2020, property_fee=3.0,
            source="user_verified", price_origin="user_verified", avg_price=120000.0)
        priced_all = [verified]
        db = self._make_db(priced_all, [estimated, verified])

        report = est.run_estimation(db, force=True)
        assert report["force"] is True
        assert db.commit.call_count == 1

        # WHERE 条件：force 模式必须只允许估算行更新，绝不触碰真值
        stmt = db.execute.call_args_list[0][0][0]
        sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        assert "price_origin" in sql       # price_origin='estimated' 守卫
        assert "estimated" in sql
        assert "avg_price IS NULL" not in sql   # 不再是「补缺失」语义

    def test_estimation_never_rewrites_source(self, monkeypatch):
        """估价只写 price_origin，绝不改写 source（数据行血缘必须保留）。

        回归背景：修复前 ``values["source"] = "estimated"`` 会把高德 / OSM 采集
        的行标成「估算」，线上 2000+ 条小区因此丢失 amap 来源，按 source 一查
        就与「数据来自高德采集」的叙事矛盾。
        """
        from app.services import map_cache
        monkeypatch.setattr(map_cache, "invalidate_map_cache", lambda: None)

        c = SimpleNamespace(
            id=1, district="南山区", name="测试小区", facilities=[],
            lng=113.948, lat=22.540, built_year=None, property_fee=None,
            source="amap", price_origin="", avg_price=None)
        db = self._make_db([], [c])

        est.run_estimation(db)
        stmt = db.execute.call_args_list[0][0][0]
        sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        set_clause = sql.split("WHERE")[0]
        assert "source" not in set_clause, "SET 子句不得出现 source 赋值"
        assert "price_origin" in set_clause, "应写入 price_origin='estimated'"

    def test_default_mode_fills_null_only(self, monkeypatch):
        """默认模式保持幂等语义：WHERE 含 avg_price IS NULL，只补缺失。"""
        from app.services import map_cache
        monkeypatch.setattr(map_cache, "invalidate_map_cache", lambda: None)

        estimated = SimpleNamespace(
            id=1, district="南山区", name="缺失小区", facilities=[],
            lng=113.948, lat=22.540, built_year=None, property_fee=None,
            source="amap", price_origin="", avg_price=None)
        db = self._make_db([], [estimated])

        report = est.run_estimation(db)
        assert report["force"] is False
        stmt = db.execute.call_args_list[0][0][0]
        sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        assert "IS NULL" in sql

    def test_estimation_persists_band_columns(self, monkeypatch):
        """UPDATE 写入 price_low / price_high / confidence，接口层才能透出区间。"""
        from app.services import map_cache
        monkeypatch.setattr(map_cache, "invalidate_map_cache", lambda: None)

        estimated = SimpleNamespace(
            id=1, district="南山区", name="测试小区", facilities=[],
            lng=113.948, lat=22.540, built_year=None, property_fee=None,
            source="amap", price_origin="", avg_price=None)
        db = self._make_db([], [estimated])

        est.run_estimation(db)
        stmt = db.execute.call_args_list[0][0][0]
        sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        for col in ("price_low", "price_high", "confidence"):
            assert col in sql


# ============ 序列化透出估价区间 ============
class TestSerializationBandFields:
    def test_community_to_dict_exposes_band(self):
        from types import SimpleNamespace
        obj = SimpleNamespace(
            id=1, poi_id="P1", name="测试", address="", province="", city="深圳市",
            district="南山区", lng=113.948, lat=22.54, built_year=2008,
            avg_price=112000.0, price_low=98000.0, price_high=126000.0,
            confidence=0.75, property_fee=2.0, facilities=[],
            source="estimated", version_id=1, is_active=True,
            created_at=None, updated_at=None)
        d = poi_svc._community_to_dict(obj)
        assert d["price_low"] == 98000
        assert d["price_high"] == 126000
        assert d["confidence"] == 0.75
        assert d["source"] == "estimated"

    def test_map_community_exposes_band(self):
        from types import SimpleNamespace
        obj = SimpleNamespace(
            id=1, name="测试", lng=113.948, lat=22.54, avg_price=112000.0,
            built_year=2008, price_low=98000.0, price_high=126000.0,
            confidence=0.75, property_fee=2.0, facilities=[{"type": "学校"}],
            district="南山区", address="", source="estimated")
        d = poi_svc._map_community(obj)
        assert d["price_low"] == 98000
        assert d["price_high"] == 126000
        assert d["confidence"] == 0.75


# ============ /poi/map ETag 缓存维度 ============
# ETag 指纹已下沉到 poi_service.map_payload_fingerprint（版本 + 查询维度 + 硬限制
# 的纯函数）。这里用它守住「参数变化必须换 ETag」——换成纯函数后不必建库，
# 覆盖的维度与改造前完全一致。
def _etag(**kw):
    from app.services import poi_service
    base = dict(
        city="深圳", district=None, layers=["bank"],
        min_lng=None, min_lat=None, max_lng=None, max_lat=None,
        limit=None, per_district=None, version_id=42,
    )
    base.update(kw)
    return poi_service.map_payload_fingerprint(**base)


class TestMapETag:
    def test_etag_is_stable_for_same_dimensions(self):
        assert _etag() == _etag()
        # 32 位十六进制短串：够短又足够难碰撞（API 层再包一层双引号）
        assert len(_etag()) == 32 and all(c in "0123456789abcdef" for c in _etag())

    def test_etag_varies_by_layers_city_district_and_version(self):
        base = _etag()
        assert base != _etag(layers=["community"])
        assert base != _etag(layers=["bank", "community"])
        assert base != _etag(city="广州")
        assert base != _etag(district="南山区")
        assert base != _etag(version_id=43)

    def test_etag_varies_by_bounds_and_limits(self):
        base = _etag()
        assert base != _etag(min_lng=113.9, min_lat=22.4, max_lng=114.2, max_lat=22.7)
        assert base != _etag(limit=100)
        assert base != _etag(per_district=3)

    def test_etag_ignores_layer_order(self):
        assert _etag(layers=["bank", "community"]) == _etag(
            layers=["community", "bank"])

    def test_cache_headers_force_revalidation(self):
        """回归：不得用 public + max-age 跳过校验，破坏「抓取→地图更新」实时性。"""
        import inspect
        from app.api import poi_routes
        src = inspect.getsource(poi_routes.get_map_points)
        assert "private, no-cache" in src
        assert "max-age=300" not in src
        assert "Vary" in src


# ============ 2026-11-07 全量体检回归 ============
# 对应修复：估算值回流、审核状态机、配额退避、输入加固、结果上限
class TestVerifiedPriceSource:
    def test_only_avg_price_correction_marks_verified(self):
        """只核实建成年代 / 物业费时不得把整行标成真实标注。

        否则该行由本服务估算出来的 avg_price 会被 IDW 当成真实价格使用，
        形成「用估算推估算」，直接违背设计文档的合规承诺。
        """
        from types import SimpleNamespace
        from app.services import feedback_service as fb

        obj = SimpleNamespace(avg_price=80000.0, built_year=2000, property_fee=2.0,
                              source="estimated", updated_at=None)
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = obj

        c = SimpleNamespace(target_type="community", target_id=1,
                            field="built_year", new_value="2010")
        assert fb._apply_correction(db, c) is True
        assert obj.built_year == 2010
        assert obj.source == "estimated"

        c2 = SimpleNamespace(target_type="community", target_id=1,
                             field="property_fee", new_value="3.5")
        assert fb._apply_correction(db, c2) is True
        assert obj.source == "estimated"

        c3 = SimpleNamespace(target_type="community", target_id=1,
                             field="avg_price", new_value="95000")
        assert fb._apply_correction(db, c3) is True
        assert obj.source == "user_verified"

    def test_real_price_points_requires_approved_correction(self):
        """插值基准必须有 avg_price 的审核通过记录，脏数据一律排除。"""
        from types import SimpleNamespace

        good = SimpleNamespace(id=7, lng=114.0, lat=22.5, avg_price=90000.0)
        dirty = SimpleNamespace(id=8, lng=114.0, lat=22.5, avg_price=80000.0)
        invalid = SimpleNamespace(id=7, lng=None, lat=None, avg_price=None)

        assert est._real_price_points([good], {7}) == [(114.0, 22.5, 90000.0)]
        assert est._real_price_points([good], set()) == []
        assert est._real_price_points([dirty], {7}) == []
        assert est._real_price_points([invalid], {7}) == []

    def test_estimation_never_overwrites_verified_fields(self):
        """估算只补空缺字段，用户核实过的年代 / 物业费必须原样保留。"""
        import inspect

        src = inspect.getsource(est.run_estimation)
        assert "_verified_price_ids" in src
        assert "if c.built_year is None" in src
        assert "if c.property_fee is None" in src
        # 估价只写 price_origin，绝不把 source（数据行血缘）改成 estimated
        assert 'values["price_origin"] = "estimated"' in src
        assert 'values["source"] = "estimated"' not in src


class TestReviewStateMachine:
    @staticmethod
    def _pending_correction():
        from types import SimpleNamespace
        return SimpleNamespace(
            id=1, status="pending", target_type="bank", target_id=999,
            field="name", poi_name="某网点", new_value="", ai_suggestion="",
            reviewer="", reviewed_at=None,
        )

    def test_failed_apply_keeps_pending_and_leaves_no_fake_version(self):
        """回写失败不能标 approved，也不能写「变更 1 条」的假留痕。"""
        from unittest.mock import patch
        from app.services import feedback_service as fb

        c = self._pending_correction()
        db = MagicMock()
        db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = c
        with patch.object(fb, "_apply_correction", return_value=False):
            result = fb.review_correction(db, 1, True)
        assert result["error"] == "apply failed"
        assert c.status == "pending"
        versions = [call.args[0] for call in db.add.call_args_list]
        assert len(versions) == 1
        assert versions[0].status == "failed"
        assert versions[0].record_count == 0

    def test_successful_apply_marks_approved_with_true_count(self):
        from unittest.mock import patch
        from app.services import feedback_service as fb

        c = self._pending_correction()
        db = MagicMock()
        db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = c
        with patch.object(fb, "_apply_correction", return_value=True):
            result = fb.review_correction(db, 1, True)
        assert result["status"] == "approved"
        assert c.status == "approved"
        versions = [call.args[0] for call in db.add.call_args_list]
        assert len(versions) == 1 and versions[0].record_count == 1


class TestQuotaBackoff:
    def test_detects_daily_quota_error(self):
        assert crawler_mod._is_quota_error(
            "高德返回异常: USER_DAILY_QUERY_OVER_LIMIT (infocode=10044)") is True
        assert crawler_mod._is_quota_error(None) is False
        assert crawler_mod._is_quota_error("请求超时") is False

    def test_quota_block_default_is_zero(self):
        assert crawler_mod._quota_block_remaining() >= 0

    def test_quota_marker_sets_next_day_reset(self, monkeypatch):
        # 持久化落库在独立测试里验证；这里替换为 no-op，避免连真实数据库
        monkeypatch.setattr(crawler_mod, "_persist_quota_block", lambda ts: None)
        monkeypatch.setattr(crawler_mod, "_quota_block_until", 0.0)
        crawler_mod._mark_quota_exhausted()
        assert crawler_mod._quota_block_remaining() > 0


class TestInputHardening:
    def test_escape_like_treats_wildcards_literally(self):
        from app.services.poi_service import _escape_like

        assert _escape_like("100%") == r"100\%"
        assert _escape_like("a_b") == r"a\_b"
        assert _escape_like("a\\b") == "a\\\\b"

    def test_clip_prevents_varchar_overflow(self):
        from app.services.poi_service import _clip

        assert len(_clip("区" * 200, 64)) == 64
        assert _clip(None, 64) == ""

    def test_query_log_clips_district(self):
        """district 超长时异步/同步日志都不得触发 varchar(64) 溢出 500。"""
        from app.services import poi_service

        db = MagicMock()
        db.get_bind.return_value.dialect.name = "sqlite"
        poi_service._log_query(db, "list", "k", "深圳", "区" * 200, {}, 3)
        logged = db.add.call_args.args[0]
        assert len(logged.district) == 64
        assert len(logged.city) == len("深圳")


class TestResultCaps:
    def test_bounds_caps_each_layer_and_flags_truncation(self):
        from unittest.mock import patch
        from app.services import poi_service

        cap = poi_service.BOUNDS_PER_LAYER_LIMIT
        q = MagicMock()
        q.filter.return_value = q
        q.order_by.return_value = q
        q.limit.return_value = q
        q.all.return_value = [object()] * (cap + 1)
        db = MagicMock()
        db.query.return_value = q
        with patch.object(poi_service, "_map_bank", side_effect=lambda b: {"id": 1}), \
             patch.object(poi_service, "_map_community", side_effect=lambda c: {"id": 2}):
            result = poi_service.points_in_bounds(db, 113.9, 22.4, 114.1, 22.6)
        assert result["truncated"] is True
        assert len(result["banks"]) == cap
        assert len(result["communities"]) == cap
        assert q.limit.call_args.args[0] == cap + 1

    def test_nearby_and_map_have_hard_caps(self):
        from app.services import poi_service

        assert poi_service.NEARBY_RESULT_LIMIT == 200
        assert poi_service.MAP_HARD_LIMIT == 5000


# ============ 2026-11-08 安全加固 / 有界缓存 / 单事务审核 ============
def test_redact_text_removes_config_key_and_secret_params(monkeypatch):
    """redact_text 移除配置 Key 字面值、敏感查询参数值，整段高德 URL 打码。"""
    from app.core.config import settings
    from app.core.redaction import redact_text

    monkeypatch.setattr(settings, "AMAP_KEY", "LIVE_AMAP_KEY_9988")
    text = (
        "请求 https://restapi.amap.com/v3/place/text?key=SECRET&city=x 失败；"
        "token=abc123 api_key=xyz apikey=q secret=ss 配置 LIVE_AMAP_KEY_9988；"
        "独立参数 key=SECRET 也要脱敏"
    )
    out = redact_text(text)
    assert "LIVE_AMAP_KEY_9988" not in out
    assert "SECRET" not in out
    assert "restapi.amap.com" not in out
    assert "abc123" not in out
    assert "xyz" not in out
    assert "[AMAP_URL_REDACTED]" in out
    assert "key=[REDACTED]" in out


def test_redact_value_recurses_dict_list_tuple(monkeypatch):
    """redact_value 递归脱敏 dict / list / tuple，非字符串原样保留。"""
    from app.core.config import settings
    from app.core.redaction import redact_value

    monkeypatch.setattr(settings, "AMAP_KEY", "CFGKEY777")
    data = {
        "err": "https://restapi.amap.com/v3/place/text?key=SECRET",
        "items": ["token=abc", ("key=xyz", 3, None)],
    }
    out = redact_value(data)
    assert "SECRET" not in str(out)
    assert "abc" not in str(out)
    assert "xyz" not in str(out)
    assert "restapi.amap.com" not in str(out)
    assert out["items"][1][1] == 3
    assert out["items"][1][2] is None
    assert isinstance(out["items"][1], tuple)


def test_crawl_keyword_redacts_httpstatus_error(monkeypatch, caplog):
    """httpx 503（URL 带 key=SECRET）：err / 日志 / 任务错误都不含敏感串。"""
    import logging
    import httpx
    from app.core.config import settings

    monkeypatch.setattr(settings, "AMAP_KEY", "LIVE_KEY_FOR_TEST")

    async def fake_search(client, keyword, city, page, poi_types=None):
        request = httpx.Request(
            "GET", "https://restapi.amap.com/v3/place/text?key=SECRET&city=x"
        )
        response = httpx.Response(503, request=request)
        raise httpx.HTTPStatusError("boom", request=request, response=response)

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(crawler_mod, "_search_poi", fake_search)
    monkeypatch.setattr(crawler_mod.asyncio, "sleep", no_sleep)

    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None

    with caplog.at_level(logging.WARNING):
        total, new, err = asyncio.run(
            crawler_mod._crawl_keyword(db, "银行", "深圳", "bank")
        )

    # err（即写入 crawl_tasks.error / DataVersion.detail.errors 的来源）+ 日志
    combined = err + " " + caplog.text
    assert "SECRET" not in combined
    assert "restapi.amap.com" not in combined
    assert "LIVE_KEY_FOR_TEST" not in combined
    assert "高德 HTTP 503" in err

    # _safe_error 对 HTTPStatusError 只保留状态码，彻底丢弃含 key= 的原始 URL
    req = httpx.Request("GET", "https://restapi.amap.com/v3/place/text?key=SECRET")
    resp = httpx.Response(503, request=req)
    safe = crawler_mod._safe_error(
        httpx.HTTPStatusError("boom", request=req, response=resp)
    )
    assert safe == "高德 HTTP 503"
    assert "SECRET" not in safe and "restapi.amap.com" not in safe


def test_run_crawl_outer_error_is_redacted_via_safe_error():
    """外层异常日志 / 任务 error / DataVersion.detail.error 统一走 _safe_error。"""
    import inspect

    src = inspect.getsource(crawler_mod.run_crawl)
    assert "_safe_error(e)" in src
    assert "str(e)" not in src            # 不再把原始异常落库/记录
    assert "logger.exception" not in src  # traceback 会连带泄露 URL
    assert 'detail={"error": safe' in src


def test_approved_bank_fields_aggregates_and_is_safe(monkeypatch):
    """_approved_bank_fields 聚合 (id, field)，查询异常时安全返回空 dict。"""
    from app.services import crawler as crawler_module

    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = [
        (5, "phone"), (5, "name"), (7, "address"), (None, "phone"), (8, None),
    ]
    assert crawler_module._approved_bank_fields(db) == {
        5: {"phone", "name"}, 7: {"address"},
    }
    # MagicMock 不可迭代 / 查询异常时退化为不保护
    assert crawler_module._approved_bank_fields(MagicMock()) == {}
    boom = MagicMock()
    boom.query.side_effect = RuntimeError("db down")
    assert crawler_module._approved_bank_fields(boom) == {}


def test_upsert_bank_protects_approved_phone_but_updates_name():
    """审核过 phone 的银行重抓时 phone 不变，未审核的 name 仍可增量更新。"""
    from app.models.poi import Bank
    from app.services import crawler as crawler_module

    item = {
        "poi_id": "B5", "name": "新名称", "phone": "抓取电话",
        "address": "新地址", "source": "amap", "lng": 113.9, "lat": 22.5,
        "bank_type": "", "service_type": "", "business_hours": "", "tags": [],
    }

    existing = Bank(id=5, poi_id="B5", name="旧名称", phone="人工核实电话",
                    lng=113.9, lat=22.5)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = existing
    assert crawler_module._upsert_bank(db, item, protected_fields={5: {"phone"}}) is False
    assert existing.phone == "人工核实电话"
    assert existing.name == "新名称"

    # 默认 protected_fields=None 保持旧行为：phone 可被抓取值更新
    default_bank = Bank(id=6, poi_id="B6", name="旧名", phone="旧电话",
                        lng=113.9, lat=22.5)
    db.query.return_value.filter.return_value.first.return_value = default_bank
    assert crawler_module._upsert_bank(db, item) is False
    assert default_bank.phone == "抓取电话"


def test_map_etag_uses_fingerprint_not_full_payload_hash():
    """get_map_points 不再把 1MB payload 序列化一遍算摘要。

    旧实现每次请求（含缓存命中）都要 ``json.dumps`` 全量点位再 sha256，官方
    量级 2~6ms 且 GC 压力大；改为「版本号 + 查询维度」指纹后这是一次标量
    查询。这里守住「不能再退回内容哈希」，同时守住 304 相关头没被误删。
    """
    import inspect
    from app.api import poi_routes

    src = inspect.getsource(poi_routes.get_map_points)
    assert "map_points_with_fingerprint" in src
    # 指纹与载荷出自同一次版本号读取，不允许「先取指纹再单独取载荷」的错配写法
    assert "poi_service.map_points(" not in src
    # 不得再对全量响应做内容摘要
    assert "json.dumps(result" not in src
    assert "payload=result" not in src
    assert "private, no-cache" in src
    assert "Vary" in src
    assert "304" in src


def test_map_cache_bounded_lru_evicts_oldest():
    """连续写 70 个 key 后最多保留 64 个，最新 key 仍在、最旧被淘汰。"""
    from app.services import map_cache

    map_cache.invalidate_map_cache()
    for i in range(70):
        map_cache.set_map_cache("k%d" % i, {"i": i})
    assert len(map_cache._cache) <= 64
    assert map_cache.get_map_cache("k69") == {"i": 69}
    assert map_cache.get_map_cache("k0") is None
    map_cache.invalidate_map_cache()


def test_review_success_commits_exactly_once():
    """审核成功：主表回写 + approved + 版本留痕合并为一次 commit、一个 DataVersion。"""
    from types import SimpleNamespace
    from unittest.mock import patch
    from app.services import feedback_service as fb

    c = SimpleNamespace(
        id=1, status="pending", target_type="bank", target_id=999,
        field="name", poi_name="某网点", new_value="", ai_suggestion="",
        reviewer="", reviewed_at=None,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = c
    with patch.object(fb, "_apply_correction", return_value=True), \
         patch("app.services.map_cache.invalidate_map_cache"):
        result = fb.review_correction(db, 1, True)
    assert result["status"] == "approved"
    assert db.commit.call_count == 1
    added = [call.args[0] for call in db.add.call_args_list]
    assert len(added) == 1
    assert added[0].status == "done"


def test_review_commit_failure_keeps_pending_and_writes_failed_version():
    """成功事务 commit 失败：保持 pending、写 failed 版本、不清缓存/不触发抓取。"""
    from types import SimpleNamespace
    from unittest.mock import patch
    from app.services import feedback_service as fb
    from app.services import map_cache
    from app.services import crawler as crawler_module

    c = SimpleNamespace(
        id=1, status="pending", target_type="new_bank", target_id=None,
        field="", poi_name="新增网点", new_value="科技园银行", ai_suggestion="",
        reviewer="", reviewed_at=None,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = c
    # 第一次（合并事务）提交失败，第二次（failed 版本留痕）提交成功
    db.commit.side_effect = [RuntimeError("db commit failed"), None]

    with patch.object(fb, "_apply_correction", return_value=True), \
         patch.object(map_cache, "invalidate_map_cache") as inv, \
         patch.object(crawler_module, "run_crawl") as run_crawl:
        result = fb.review_correction(db, 1, True)

    assert result["error"] == "apply failed"
    assert result["status"] == "pending"
    assert c.status == "pending"
    added = [call.args[0] for call in db.add.call_args_list]
    assert any(getattr(v, "status", None) == "failed" for v in added)
    inv.assert_not_called()
    run_crawl.assert_not_called()


def test_run_crawl_raises_crawlbusy_when_slots_full(monkeypatch):
    """抓取槽位满时非阻塞快速失败抛 CrawlBusy，不碰真实网络 / 数据库。"""
    import threading
    import pytest
    from app.services import crawler as crawler_module

    busy = threading.BoundedSemaphore(1)
    assert busy.acquire(blocking=False)  # 占满唯一槽位
    monkeypatch.setattr(crawler_module, "_crawl_slots", busy)
    with pytest.raises(crawler_module.CrawlBusy):
        crawler_module.run_crawl("bank", keyword="银行")


def test_require_admin_three_states_and_health_auth(monkeypatch):
    """未配置令牌且关闭匿名审核时 fail-closed；health 具备 token/demo/locked 三态。"""
    import pytest
    from fastapi import HTTPException
    from app.api import poi_routes as routes
    from app.core.config import settings

    # locked：未配置令牌 + 关闭匿名 => 拒绝（401/503）并说明未配置令牌
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "")
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", False)
    with pytest.raises(HTTPException) as ei:
        routes.require_admin(None)
    assert ei.value.status_code in (401, 503)
    assert "未配置" in str(ei.value.detail) or "令牌" in str(ei.value.detail)

    # demo（默认）：未配置令牌但允许匿名 => 放行，保留离线演示
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", True)
    assert routes.require_admin(None) is None

    # token：配置令牌后必须匹配，否则 401
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "s3cr3t")
    assert routes.require_admin("s3cr3t") is None
    with pytest.raises(HTTPException) as ei2:
        routes.require_admin("wrong")
    assert ei2.value.status_code == 401

    # health 三态：读源码断言，避免 import main 触发建表/连库
    main_path = os.path.join(os.path.dirname(__file__), "..", "app", "main.py")
    with open(main_path, encoding="utf-8") as f:
        src = f.read()
    assert 'auth_state = "token"' in src
    assert 'auth_state = "demo"' in src
    assert 'auth_state = "locked"' in src


# ============ 11-08 第二轮回归：纠错目标校验 / ETag 协商 / 管理端只读鉴权 ============
def _sqlite_session():
    """建一个内存 SQLite 会话（与 conftest 同口径），不依赖真实 PostgreSQL。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.core.database import Base
    import app.models.poi  # noqa: F401  确保模型已注册到 Base.metadata

    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)()


def test_submit_correction_rejects_missing_target():
    """target_id 不存在时必须 400，不能把垃圾数据塞进审核队列。

    早前只校验 target_id 非空，任意 id（如 999999999）都能入队；审核时
    _apply_correction 查不到行返回 applied=False，记录永久停在 pending，
    管理员反复点「通过」也无解。
    """
    import pytest
    from app.services import feedback_service

    db = _sqlite_session()
    with pytest.raises(ValueError) as ei:
        feedback_service.submit_correction(
            db, "bank", 999999999, "不存在的银行", "name", "旧名", "新名",
        )
    assert "不存在" in str(ei.value)


def test_submit_correction_accepts_existing_target():
    """目标存在时正常入队，返回 pending 与 AI 建议。"""
    from app.models.poi import Bank
    from app.services import feedback_service

    db = _sqlite_session()
    bank = Bank(poi_id="B0TEST0001", name="招商银行测试支行", city="深圳市",
                district="福田区", lng=114.05, lat=22.54, is_active=True)
    db.add(bank)
    db.commit()

    res = feedback_service.submit_correction(
        db, "bank", bank.id, bank.name, "name", "旧名", "新名",
    )
    assert res["status"] == "pending"
    assert res["id"] > 0


def test_etag_matches_handles_weak_list_and_wildcard():
    """If-None-Match 需支持弱验证器、多值列表与 * 通配（RFC 9110）。"""
    from app.api.poi_routes import _etag_matches

    etag = '"abc123"'
    assert _etag_matches(None, etag) is False
    assert _etag_matches("", etag) is False
    assert _etag_matches(etag, etag) is True
    # 弱验证器前缀
    assert _etag_matches('W/"abc123"', etag) is True
    # 多值列表：命中其一即可
    assert _etag_matches('"other", "abc123"', etag) is True
    assert _etag_matches('"other", W/"abc123"', etag) is True
    assert _etag_matches('"other", "third"', etag) is False
    # 通配
    assert _etag_matches("*", etag) is True
    # 空 token 不应误命中
    assert _etag_matches(" , ", etag) is False


def test_admin_read_endpoints_require_admin():
    """/crawl/tasks、/corrections GET、/data-versions 必须挂 require_admin。

    这三个是管理端只读数据（抓取错误、用户备注、变更明细），此前匿名可读，
    公网部署下等于把审核队列暴露给任何人。
    """
    from app.api import poi_routes as routes

    # dependencies=[Depends(...)] 不体现在函数签名里，直接查 FastAPI 路由表：
    # APIRoute.dependant.dependencies 会包含 require_admin。
    # router 自带 prefix="/poi"，在 main.py 里再挂 /api；这里查的是路由表原始 path
    targets = {"/poi/crawl/tasks", "/poi/corrections", "/poi/data-versions"}
    seen = {}
    for r in routes.router.routes:
        if getattr(r, "path", None) in targets:
            names = {
                getattr(d.call, "__name__", "") for d in r.dependant.dependencies
            }
            seen.setdefault(r.path, set()).update(names)
    assert targets <= set(seen), f"缺少路由：{targets - set(seen)}"
    for path, names in seen.items():
        assert "require_admin" in names, f"{path} 未挂 require_admin，实际依赖：{names}"


# ============ 周边列表 → 信息卡 ============
class TestNearbyCardDetail:
    """周边查询结果要能直接喂给地图弹窗：字段齐全，且距离不被详情覆盖。"""

    def _fake_db(self, rows):
        db = MagicMock()
        db.query.return_value.filter.return_value.all.return_value = rows
        return db

    def test_community_item_gets_full_popup_fields(self):
        from app.services import poi_service as svc

        community = SimpleNamespace(
            id=7, name="鹏益花园", lng=114.09, lat=22.56,
            avg_price=61000, built_year=1998,
            price_low=52000, price_high=70000, confidence=0.72,
            property_fee=2.5,
            facilities=[{"type": "地铁"}, {"type": "医院"}, {"type": "地铁"}],
            district="福田区", address="八卦一路", source="estimated",
        )
        db = self._fake_db([community])
        items = [{"id": 7, "name": "鹏益花园", "lng": 114.09, "lat": 22.56,
                  "avg_price": 61000, "built_year": 1998, "address": "八卦一路",
                  "distance": 130}]
        out = svc._enrich_nearby(db, Community, svc._map_community, items)

        assert out[0]["distance"] == 130
        assert out[0]["price_low"] == 52000 and out[0]["price_high"] == 70000
        assert out[0]["confidence"] == 0.72
        assert out[0]["property_fee"] == 2.5
        assert out[0]["facility_types"] == ["医院", "地铁"]
        assert out[0]["district"] == "福田区"
        assert out[0]["source"] == "estimated"

    def test_bank_item_gets_business_hours_and_district(self):
        from app.models.poi import Bank
        from app.services import poi_service as svc

        bank = SimpleNamespace(
            id=3, name="招商银行(八卦岭支行)", lng=114.09, lat=22.56,
            bank_type="支行", address="八卦一路", district="福田区",
            phone="0755-12345678", service_type="自助银行",
            business_hours="09:00-17:00",
        )
        db = self._fake_db([bank])
        items = [{"id": 3, "name": "招商银行(八卦岭支行)", "distance": 260}]
        out = svc._enrich_nearby(db, Bank, svc._map_bank, items)

        assert out[0]["distance"] == 260
        assert out[0]["business_hours"] == "09:00-17:00"
        assert out[0]["district"] == "福田区"

    def test_empty_list_skips_query(self):
        from app.services import poi_service as svc

        db = self._fake_db([])
        assert svc._enrich_nearby(db, Community, svc._map_community, []) == []
        db.query.assert_not_called()


# ============ 最新公开锚点校准（2024 相对结构 → 2026-10 整体水平） ============
class TestPriceCalibration:
    """双期同口径锚点比值：只刷新整体水平、保留相对结构、不编造实测值。"""

    def test_factor_is_double_anchor_ratio(self):
        from app.data import price_calibration as pc

        assert pc.calibration_factor() == round(5.64 / 6.30, 4)
        assert 0.89 < pc.CALIBRATION_FACTOR < 0.90
        assert pc.ANCHOR_BASE_PERIOD == "2024"
        assert pc.ANCHOR_LATEST_PERIOD == "2026-10"
        assert pc.STRUCTURE_AS_OF == "2024"

    def test_calibrate_scales_down_but_keeps_order(self):
        from app.data import price_calibration as pc

        lo, hi = pc.calibrate(8.0, 15.0)
        assert 0 < lo < hi < 15.0
        assert lo == round(8.0 * pc.CALIBRATION_FACTOR, 1)
        assert hi == round(15.0 * pc.CALIBRATION_FACTOR, 1)

    def test_narrow_band_does_not_collapse(self):
        from app.data import price_calibration as pc

        lo, hi = pc.calibrate(3.0, 3.0)
        assert hi > lo

    def test_all_price_tables_use_calibration_consistently(self):
        from app.data import price_calibration as pc

        # 2024 结构原值原文保留，便于复算 / 回退
        assert est.DISTRICT_RANGES_2024["南山区"] == (8.0, 15.0)
        tech = [p for p in plates.PLATES if p[0] == "科技园"][0]
        assert tech[4:] == (9.0, 14.0)
        # 实际使用值全部经同一系数校准
        assert est.DISTRICT_PRICE_RANGES["南山区"] == pc.calibrate(8.0, 15.0)
        assert est.DEFAULT_PRICE_RANGE == pc.calibrate(4.0, 8.0)
        assert len(est.DISTRICT_PRICE_RANGES) == 10
        assert all(lo < hi for lo, hi in est.DISTRICT_PRICE_RANGES.values())
        for name, district, _lng, _lat, lo, hi in plates.PLATES:
            got = next(p for p in plates._PLATES_BY_DISTRICT[district] if p[0] == name)
            assert got[3] < lo and got[4] < hi  # 2024 → 2026-10 整体下调

    def test_calibration_detail_is_json_safe_and_traceable(self):
        import json
        from app.data import price_calibration as pc

        d = pc.calibration_detail()
        assert d["method"].startswith("同口径双期锚点")
        assert d["base_anchor"]["value_wan_per_sqm"] == 6.30
        assert d["latest_anchor"]["value_wan_per_sqm"] == 5.64
        assert "不生成" in d["structure_note"]
        assert "不发布" in d["official_limitation"]
        assert len(d["cross_checks"]) >= 3
        assert any("不用于校准" in c["note"] for c in d["cross_checks"])
        json.dumps(d, ensure_ascii=False)  # data_versions.detail 是 JSONB

    def test_estimate_source_labels_both_periods(self):
        """估算值来源必须同时标出最新锚点期与结构期，不能只说「最新数据」。"""
        est.random.seed(42)
        r = est.estimate_one("南山区", "阳光花园", None)
        assert "2026-10" in r["source"]
        assert "2024" in r["source"]
        assert "置信区间" not in r["source"]


# ============ 房价基准来源登记与「无公开基准不估价」闸门 ============
class TestPriceBaselineGovernance:
    """口径：房价一律以住建部门公开月报 / 权威公开报道为准；无基准不估价。"""

    def test_registered_city_and_districts_are_priced(self):
        from app.data import price_baseline as pb

        assert pb.BASELINE_AS_OF == "2026-10"          # 最新公开锚点数据期
        assert pb.BASELINE_STRUCTURE_AS_OF == "2024"   # 相对结构仍来自 2024
        assert pb.BASELINE_REVIEW_STATUS == "refreshed"
        assert len(pb.SUPPORTED_DISTRICTS) == 10
        assert pb.has_price_baseline("深圳", "南山区") is True
        assert pb.has_price_baseline("深圳市", "南山") is True
        assert pb.has_price_baseline("", "大鹏新区") is True
        assert pb.has_price_baseline("深圳", "") is True  # 全市默认区间已登记

    def test_unregistered_city_or_district_is_not_priced(self):
        from app.data import price_baseline as pb

        # 多城市扩展后，未登记公开基准的城市绝不能静默套用深圳价
        assert pb.has_price_baseline("东莞", "南山区") is False
        assert pb.has_price_baseline("惠州", "") is False
        assert pb.has_price_baseline("深圳", "不存在的区") is False

    def test_baseline_metadata_is_traceable_and_json_safe(self):
        import json
        from app.data import price_baseline as pb
        from app.data.price_calibration import calibration_factor

        label = pb.baseline_label()
        assert pb.BASELINE_AS_OF in label and pb.BASELINE_ID in label
        assert "置信区间" not in label

        detail = pb.baseline_detail()
        assert detail["baseline_id"] == pb.BASELINE_ID
        assert detail["source_layer"].startswith("L2") and "L3" in detail["source_layer"]
        assert "不发布" in detail["official_limitation"]
        assert detail["source_count"] == len(pb.SOURCES) == 8
        assert len(detail["latest_public_anchors"]) == 3
        assert all(a["url"].startswith("https://") for a in detail["latest_public_anchors"])
        assert detail["as_of"] == "2026-10" and detail["structure_as_of"] == "2024"
        assert detail["review_status"] == "refreshed"
        # 校准块必须能追溯到双期锚点，且与价格表实际使用的系数一致
        cal = detail["calibration"]
        assert cal["calibration_factor"] == calibration_factor()
        assert cal["base_anchor"]["period"] == "2024"
        assert cal["latest_anchor"]["period"] == "2026-10"
        assert "不生成" in cal["structure_note"]
        json.dumps(detail, ensure_ascii=False)  # data_versions.detail 是 JSONB

    def test_estimate_source_carries_baseline_label(self):
        from app.data import price_baseline as pb

        est.random.seed(42)
        r = est.estimate_one("南山区", "阳光花园", None)
        assert pb.BASELINE_ID in r["source"]
        assert "置信区间" not in r["source"]

    def test_version_record_no_longer_claims_45_plates(self):
        import inspect
        from app.data import price_baseline as pb

        src = inspect.getsource(est.run_estimation)
        assert "approx. 45 plates" not in src
        assert "50 plates" in src
        assert "has_price_baseline" in src
        assert "skipped_no_baseline" in src
        assert "baseline_detail" in src
        assert pb.BASELINE_CITY == "深圳"

    def _fake_estimation_db(self, targets):
        """调用序：priced_candidates(all) -> total(count) -> targets(all)。"""
        db = MagicMock()
        q = MagicMock()
        q.filter.return_value = q
        q.limit.return_value = q
        # P-F4：同上，列裁剪的 with_entities 也接回同一条链。
        q.with_entities.return_value = q
        q.all.side_effect = [[], targets]
        q.count.return_value = len(targets)

        def fake_query(model, *a, **kw):
            if model is Community:
                return q
            other = MagicMock()
            other.filter.return_value = other
            other.all.return_value = []
            return other

        db.query.side_effect = fake_query
        db.execute.return_value = SimpleNamespace(rowcount=1)
        return db

    @staticmethod
    def _row(**kw):
        base = dict(
            id=1, city="深圳", district="南山区", name="某小区", facilities=[],
            lng=114.05, lat=22.54, built_year=None, property_fee=None,
            source="estimated", avg_price=None,
        )
        base.update(kw)
        return SimpleNamespace(**base)

    def test_shenzhen_row_still_gets_priced(self, monkeypatch):
        from app.services import map_cache
        monkeypatch.setattr(map_cache, "invalidate_map_cache", lambda: None)

        from app.data import price_baseline as pb

        report = est.run_estimation(self._fake_estimation_db([self._row()]))
        assert report["filled"] == 1
        assert report["skipped_no_baseline"] == 0
        assert report["baseline_id"] == pb.BASELINE_ID == "shenzhen-plates-2026-10-v2"

    def test_unregistered_city_row_is_skipped_not_priced(self, monkeypatch):
        from app.services import map_cache
        monkeypatch.setattr(map_cache, "invalidate_map_cache", lambda: None)

        db = self._fake_estimation_db([self._row(city="东莞", district="南山区")])
        report = est.run_estimation(db)
        assert report["filled"] == 0
        assert report["skipped_no_baseline"] == 1
        db.execute.assert_not_called()  # 绝不写 avg_price

    def test_unregistered_district_row_is_skipped_not_priced(self, monkeypatch):
        from app.services import map_cache
        monkeypatch.setattr(map_cache, "invalidate_map_cache", lambda: None)

        db = self._fake_estimation_db([self._row(district="不存在的区")])
        report = est.run_estimation(db)
        assert report["filled"] == 0
        assert report["skipped_no_baseline"] == 1
        db.execute.assert_not_called()


# ============ 价格来源徽章：公开只读溯源视图 ============
class TestPriceSourceView:
    """UI 上的「来源」必须能追到登记常量，且不得冒称官方板块级数据。"""

    def test_view_is_json_safe_and_carries_registration(self):
        import json
        from app.data import price_baseline as pb

        v = pb.price_source_view()
        json.dumps(v, ensure_ascii=False)  # 接口响应必须可直接序列化
        for key in ("badge", "period_label", "headline", "anchors", "sources",
                    "caveats", "baseline_id", "as_of", "structure_as_of",
                    "calibration_factor", "price_kind", "doc_path"):
            assert key in v, key
        assert v["baseline_id"] == pb.BASELINE_ID
        assert v["as_of"] == "2026-10" and v["structure_as_of"] == "2024"
        assert v["period_label"] == pb.BASELINE_AS_OF

    def test_badge_names_public_source_but_not_official_plate_data(self):
        from app.data import price_baseline as pb

        v = pb.price_source_view()
        assert pb.PUBLIC_SOURCE_ORG in v["badge"]
        assert "校准" in v["badge"], "必须保留「校准」，避免误读为直接抄录"
        # 住建部门月报不发布板块级均价，徽章不能署名住建局
        assert "住建" not in v["badge"]
        assert "官方" not in v["badge"]
        assert "测算" not in v["badge"], "本轮就是把含糊的「测算」换成可追溯来源"

    def test_anchors_and_factor_match_calibration_module(self):
        from app.data import price_baseline as pb
        from app.data import price_calibration as pc

        v = pb.price_source_view()
        assert len(v["anchors"]) == 2
        assert [a["period"] for a in v["anchors"]] == ["2024", "2026-10"]
        assert v["calibration_factor"] == pc.CALIBRATION_FACTOR
        assert f"{pc.ANCHOR_BASE_VALUE_WAN:.2f}" in v["anchors"][0]["value"]
        assert f"{pc.ANCHOR_LATEST_VALUE_WAN:.2f}" in v["anchors"][1]["value"]
        assert all(a["external"] and a["url"].startswith("https://") for a in v["anchors"])
        assert str(pc.CALIBRATION_FACTOR) in v["headline"]

    def test_sources_are_complete_and_local_path_is_not_external(self):
        from app.data import price_baseline as pb

        v = pb.price_source_view()
        assert len(v["sources"]) == len(pb.SOURCES) == 8
        assert {s["layer"] for s in v["sources"]} == {"L1", "L2", "L3"}
        for s in v["sources"]:
            assert s["name"] and s["provides"] and s["not_provides"]
            assert s["external"] == str(s["url"]).startswith("https://")
        # L3 是本项目源码文件，不能被前端当外链打开
        l3 = next(s for s in v["sources"] if s["layer"] == "L3")
        assert l3["external"] is False
        assert l3["url"].endswith("shenzhen_plates.py")

    def test_caveats_state_the_official_limitation_and_price_kind(self):
        from app.data import price_baseline as pb

        v = pb.price_source_view()
        text = " ".join(v["caveats"]) + v["official_limitation"] + v["price_kind"]
        assert "不发布" in text and ("逐板块" in text or "逐区县" in text)
        assert "非官方发布值" in text
        assert "非成交均价" in text
        assert "不生成" in text
        assert "纠错" in text
        assert v["doc_path"].endswith("房价数据口径与来源登记.md")

    def test_public_route_returns_same_view_without_db_or_token(self):
        from app.api.poi_routes import get_price_baseline
        from app.data import price_baseline as pb

        assert get_price_baseline() == pb.price_source_view()


# ============ 11-10 冲刺轮：鉴权加固 / 抓取频控 / 配额持久化 / 种子模式 ============
class TestAdminAuthHardening:
    """P0-2：require_admin 常量时间比较 + Authorization: Bearer 协议。"""

    def test_bearer_header_accepted(self, monkeypatch):
        from fastapi import HTTPException
        from app.api import poi_routes as routes
        from app.core.config import settings

        monkeypatch.setattr(settings, "ADMIN_TOKEN", "s3cr3t")
        # 标准 Authorization: Bearer 头
        assert routes.require_admin(None, "Bearer s3cr3t") is None
        # 旧 X-Admin-Token 头仍然兼容
        assert routes.require_admin("s3cr3t", None) is None
        # 两个头都没带 => 401（不是 500）
        with pytest.raises(HTTPException) as ei:
            routes.require_admin(None, None)
        assert ei.value.status_code == 401

    def test_bearer_wrong_token_rejected(self, monkeypatch):
        from fastapi import HTTPException
        from app.api import poi_routes as routes
        from app.core.config import settings

        monkeypatch.setattr(settings, "ADMIN_TOKEN", "s3cr3t")
        for bad in ("Bearer wrong", "Bearer", ""):
            with pytest.raises(HTTPException) as ei:
                routes.require_admin(None, bad)
            assert ei.value.status_code == 401
        # X-Admin-Token 与 Authorization 同时带时，以 X-Admin-Token 为准
        with pytest.raises(HTTPException):
            routes.require_admin("wrong", "Bearer s3cr3t")

    def test_compare_uses_constant_time_hmac(self):
        """源码级回归：必须用 hmac.compare_digest，禁止回到 != 比较。"""
        import app.api.poi_routes as routes
        import inspect
        src = inspect.getsource(routes.require_admin)
        assert "hmac.compare_digest" in src
        assert "!= settings.ADMIN_TOKEN" not in src


class TestCrawlRateLimit:
    """P0-3：触发抓取的 IP 频控（3 次/分钟，超出 429）。"""

    def _req(self, ip):
        return SimpleNamespace(client=SimpleNamespace(host=ip))

    def test_allows_three_then_429(self):
        from app.api import poi_routes as routes

        routes._reset_crawl_rate_limit()
        for _ in range(3):
            routes.crawl_rate_limit(self._req("10.0.0.1"))  # 前 3 次放行
        with pytest.raises(Exception) as ei:
            routes.crawl_rate_limit(self._req("10.0.0.1"))  # 第 4 次 429
        assert getattr(ei.value, "status_code", None) == 429
        # 其它 IP 不受连累
        routes.crawl_rate_limit(self._req("10.0.0.2"))
        routes._reset_crawl_rate_limit()

    def test_window_slides_after_expiry(self, monkeypatch):
        from app.api import poi_routes as routes
        import app.core.ratelimit as ratelimit

        routes._reset_crawl_rate_limit()
        fake_now = [1000.0]
        # 时钟在限流器内部（core.ratelimit.time.monotonic），不在路由模块上
        monkeypatch.setattr(ratelimit.time, "monotonic", lambda: fake_now[0])
        for _ in range(3):
            routes.crawl_rate_limit(self._req("10.0.0.3"))
        # 时间前进 61 秒（超过 60 秒窗口），同一 IP 应重新放行
        fake_now[0] += 61
        routes.crawl_rate_limit(self._req("10.0.0.3"))
        routes._reset_crawl_rate_limit()

    def test_429_carries_retry_after_header(self):
        """被限流时要有 Retry-After，前端才能提示「几秒后再试」。"""
        from app.api import poi_routes as routes

        routes._reset_crawl_rate_limit()
        for _ in range(3):
            routes.crawl_rate_limit(self._req("10.0.0.4"))
        with pytest.raises(Exception) as ei:
            routes.crawl_rate_limit(self._req("10.0.0.4"))
        headers = getattr(ei.value, "headers", None) or {}
        assert "Retry-After" in headers
        assert int(headers["Retry-After"]) >= 1
        routes._reset_crawl_rate_limit()

    def test_ask_route_has_rate_limit_dependency(self):
        """路由级回归：POST /poi/ask 必须挂 ask_rate_limit（防刷大模型额度）。"""
        from app.api import poi_routes as routes

        for r in routes.router.routes:
            if getattr(r, "path", None) == "/poi/ask" and "POST" in getattr(r, "methods", set()):
                names = {getattr(d.call, "__name__", "") for d in r.dependant.dependencies}
                assert "ask_rate_limit" in names, f"/poi/ask 未挂频控，实际依赖：{names}"
                return
        raise AssertionError("找不到 POST /poi/ask 路由")

    def test_ask_limit_is_looser_than_crawl(self):
        """一句话查 30 次/分钟：比抓取宽松（人工点击够用），但必须存在。"""
        from app.api import poi_routes as routes

        assert routes._ASK_LIMITER.limit == 30
        assert routes._ASK_LIMITER.limit > routes._CRAWL_LIMITER.limit

    def test_trigger_crawl_route_has_rate_limit_dependency(self):
        """路由级回归：POST /poi/crawl 必须挂 crawl_rate_limit。"""
        from app.api import poi_routes as routes

        for r in routes.router.routes:
            if getattr(r, "path", None) == "/poi/crawl" and "POST" in getattr(r, "methods", set()):
                names = {getattr(d.call, "__name__", "") for d in r.dependant.dependencies}
                assert "crawl_rate_limit" in names, f"/poi/crawl 未挂频控，实际依赖：{names}"
                return
        raise AssertionError("找不到 POST /poi/crawl 路由")


def _shared_sqlite_factory():
    """共享同一内存库的 Session 工厂（StaticPool），模拟跨会话持久化。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.core.database import Base
    import app.models.poi  # noqa: F401

    engine = create_engine(
        "sqlite+pysqlite:///:memory:", future=True,
        poolclass=StaticPool, connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)


class TestQuotaPersistence:
    """P0-4：配额冷却落到 system_state 表，重启（新会话）后可读回。"""

    def test_persist_and_restore_across_sessions(self, monkeypatch):
        factory = _shared_sqlite_factory()
        monkeypatch.setattr(crawler_mod, "SessionLocal", factory)
        monkeypatch.setattr(crawler_mod, "_quota_block_until", 0.0)

        # 命中 10044：写内存 + 落库
        crawler_mod._mark_quota_exhausted()
        until = crawler_mod._quota_block_until
        assert until > 0

        # 模拟重启：进程内状态清零，仅靠落库的值恢复
        monkeypatch.setattr(crawler_mod, "_quota_block_until", 0.0)
        assert crawler_mod.restore_quota_block() is True
        assert crawler_mod._quota_block_until == until
        assert crawler_mod._quota_block_remaining() > 0

    def test_expired_block_not_restored(self, monkeypatch):
        import time as _time
        factory = _shared_sqlite_factory()
        monkeypatch.setattr(crawler_mod, "SessionLocal", factory)

        db = factory()
        from app.models.poi import SystemState
        db.add(SystemState(key=crawler_mod.QUOTA_BLOCK_KEY, value=str(_time.time() - 10)))
        db.commit()
        db.close()

        monkeypatch.setattr(crawler_mod, "_quota_block_until", 0.0)
        # 已过期的冷却不恢复
        assert crawler_mod.restore_quota_block() is False
        assert crawler_mod._quota_block_remaining() == 0.0

    def test_missing_state_returns_false(self, monkeypatch):
        factory = _shared_sqlite_factory()
        monkeypatch.setattr(crawler_mod, "SessionLocal", factory)
        monkeypatch.setattr(crawler_mod, "_quota_block_until", 0.0)
        assert crawler_mod.restore_quota_block() is False

    def test_db_error_does_not_break_marking(self, monkeypatch):
        """落库失败（如表还没建好）时，内存冷却仍然生效，只损失跨重启能力。"""
        def broken_factory():
            raise RuntimeError("db unavailable")

        monkeypatch.setattr(crawler_mod, "SessionLocal", broken_factory)
        monkeypatch.setattr(crawler_mod, "_quota_block_until", 0.0)
        crawler_mod._mark_quota_exhausted()
        assert crawler_mod._quota_block_remaining() > 0


class TestSeedCrawlMode:
    """离线种子模式：fixture 与高德响应同构，来源显式标 seed。"""

    def test_seed_search_keyword_match_filters(self):
        data = crawler_mod._seed_search("招商银行", None, 1)
        assert data["status"] == "1"
        assert data["pois"], "招商银行关键词应命中种子数据"
        assert all("招商银行" in p["name"] for p in data["pois"])

    def test_seed_search_unknown_keyword_returns_all(self):
        """反馈触发的定向重抓（关键词=用户地址）无命中时返回全部：闭环必成功。"""
        data = crawler_mod._seed_search("深圳市福田区某条不存在的路99号", None, 1)
        assert data["status"] == "1"
        assert len(data["pois"]) > 0

    def test_seed_search_pagination(self):
        page1 = crawler_mod._seed_search("", None, 1)
        total = int(page1["count"])
        # 种子池小于单页上限：第 1 页装下全部、第 2 页为空（与高德翻页语义一致）
        assert 0 < len(page1["pois"]) <= crawler_mod.AMAP_PAGE_SIZE
        assert len(page1["pois"]) == total
        assert crawler_mod._seed_search("", None, 2)["pois"] == []

    def test_seed_pool_selects_by_poi_type(self):
        banks = crawler_mod._seed_search("", None, 1)["pois"]
        communities = crawler_mod._seed_search("", crawler_mod.COMMUNITY_POI_TYPE, 1)["pois"]
        assert banks and all(p["id"].startswith("B") for p in banks)
        assert communities and all(p["id"].startswith("C") for p in communities)

    def test_seed_file_has_unique_ids_and_required_fields(self):
        import json as _json
        data = _json.loads(crawler_mod.SEED_FILE.read_text(encoding="utf-8"))
        ids = [p["id"] for p in data["bank"]] + [p["id"] for p in data["community"]]
        assert len(ids) == len(set(ids)), "种子 poi_id 必须唯一（去重键）"
        for p in data["bank"] + data["community"]:
            assert p.get("name") and p.get("location") and p.get("adname")
            lng, lat = p["location"].split(",")
            assert 113.0 < float(lng) < 115.0, "经度应在深圳范围"
            assert 22.0 < float(lat) < 23.0, "纬度应在深圳范围"

    def test_current_source_switches_with_mode(self, monkeypatch):
        from app.core.config import settings
        monkeypatch.setattr(settings, "SEED_CRAWL_MODE", False)
        assert crawler_mod._current_source() == "amap"
        monkeypatch.setattr(settings, "SEED_CRAWL_MODE", True)
        assert crawler_mod._current_source() == "seed"

    def test_normalize_bank_marks_seed_source(self, monkeypatch):
        from app.core.config import settings
        monkeypatch.setattr(settings, "SEED_CRAWL_MODE", True)
        poi = {"id": "B0SEED0002", "name": "中国工商银行(深圳福华支行)",
               "address": "深圳市福田区福华路101号", "location": "114.058,22.539",
               "pname": "广东省", "cityname": "深圳市", "adname": "福田区",
               "type": "金融保险服务;银行;中国工商银行", "tel": "0755-82820001"}
        item = _normalize_bank(poi)
        assert item["source"] == "seed"

    def test_search_poi_seed_branch_skips_http(self, monkeypatch):
        """SEED_CRAWL_MODE=true 时 _search_poi 在 HTTP 边界直接返回种子结果。

        传 client=None：种子分支若误走真实请求路径会立刻 AttributeError，
        以此证明不发任何真实高德请求、不消耗配额。
        """
        from app.core.config import settings

        monkeypatch.setattr(settings, "SEED_CRAWL_MODE", True)
        result = asyncio.run(crawler_mod._search_poi(None, "银行", "440304", 1))
        assert result["status"] == "1"
        assert result["pois"] and result["pois"][0]["id"].startswith("B0SEED")

    def test_task_list_serializes_source_field(self):
        """管理端任务列表必须透出 source / progress / 抓取内容等数据来源字段。

        用行为断言而非「检查函数源码字符串」：序列化实现重构过（抽成
        ``_task_payload`` 供列表与详情共用），但接口契约不能变。
        """
        import app.api.poi_routes as routes
        from app.models.poi import CrawlTask

        task = CrawlTask(
            id=7, category="bank", city="深圳", district="", keyword="",
            trigger_type="manual", status="done", source="web",
            source_label="网页爬虫（合规）", progress=100,
            current_step="抓取完成", total_count=10, new_count=4,
            error="",
            items_json='["招商银行深圳科技园支行"]',
            log_json='["[10:00:00] 合规预检通过"]',
            config_json='{"source": "web", "max_pages": 20}',
        )
        payload = routes._task_payload(task, detail=True)
        assert payload["source"] == "web"
        assert payload["source_label"] == "网页爬虫（合规）"
        assert payload["progress"] == 100
        assert payload["current_step"] == "抓取完成"
        assert payload["items"] == ["招商银行深圳科技园支行"]
        assert payload["logs"] and "合规预检" in payload["logs"][0]
        assert payload["config"]["source"] == "web"
        # 列表接口用同一份序列化，但不应把逐页日志全量塞进列表响应
        listed = routes._task_payload(task)
        assert listed["source"] == "web"
        assert "logs" not in listed and "items" not in listed


class TestHealthExtensions:
    """/api/health 扩展：schema_ok + crawl.mode + 配额冷却剩余。"""

    def test_health_source_declares_extension_fields(self):
        main_path = os.path.join(os.path.dirname(__file__), "..", "app", "main.py")
        with open(main_path, encoding="utf-8") as f:
            src = f.read()
        assert "schema_ok" in src
        assert "quota_block_remaining" in src
        assert "SEED_CRAWL_MODE" in src
        # 迁移实现已抽到 app/core/schema.py：main 只负责「跑一遍 + 反映结果」，
        # 因此这里同时校验「main 确实调用了 ensure_columns」与「schema 里有告警」，
        # 保证迁移失败仍然显式暴露、不被静默吞掉。
        assert "ensure_columns" in src
        schema_path = os.path.join(os.path.dirname(__file__), "..", "app", "core", "schema.py")
        with open(schema_path, encoding="utf-8") as f:
            schema_src = f.read()
        ensure_src = schema_src.split("def ensure_columns")[1].split("def ensure_trgm_index")[0]
        assert "logger.warning" in ensure_src
        assert "return False" in ensure_src

    def test_crawl_task_model_has_source_column(self):
        from app.models.poi import CrawlTask
        assert hasattr(CrawlTask, "source")

    def test_system_state_model_shape(self):
        from app.models.poi import SystemState
        assert SystemState.__tablename__ == "system_state"
        assert hasattr(SystemState, "key") and hasattr(SystemState, "value")


# ============ 11-10 第三轮：离线种子数据隔离与清理 ============
class TestSeedIsolation:
    """种子模式关掉后，source=seed 的行必须从公共查询消失，且可被安全清理。

    这条防线防止「演示数据永久混进真实数据」：种子模式打开时允许种子点位出现在
    地图 / 列表 / 统计（演示需要），关闭后立即隐藏；purge 脚本负责真正删除。
    """

    @staticmethod
    def _db_with_seed_and_real():
        from app.models.poi import Bank
        db = _sqlite_session()
        db.add(Bank(poi_id="B0REAL0001", name="招商银行真实支行", city="深圳市",
                    district="福田区", lng=114.05, lat=22.54, source="amap",
                    is_active=True))
        db.add(Bank(poi_id="B0SEED0001", name="POI云图演示支行(种子数据)", city="深圳市",
                    district="福田区", lng=114.06, lat=22.55, source="seed",
                    is_active=True))
        db.commit()
        return db

    def test_list_hides_seed_when_mode_off(self, monkeypatch):
        from app.core.config import settings
        monkeypatch.setattr(settings, "SEED_CRAWL_MODE", False)
        db = self._db_with_seed_and_real()

        res = poi_svc.list_banks(db)
        assert res["total"] == 1
        assert [i["source"] for i in res["items"]] == ["amap"]

        # 打开种子模式（演示态）后，种子点位允许出现在列表里
        monkeypatch.setattr(settings, "SEED_CRAWL_MODE", True)
        res2 = poi_svc.list_banks(db)
        assert res2["total"] == 2

    def test_map_points_hides_seed_when_mode_off(self, monkeypatch):
        from app.core.config import settings
        from app.services import map_cache
        monkeypatch.setattr(settings, "SEED_CRAWL_MODE", False)
        db = self._db_with_seed_and_real()

        map_cache.invalidate_map_cache()
        off = poi_svc.map_points(db, city="深圳市", layers=["bank"])
        assert len(off["banks"]) == 1
        assert off["banks"][0]["name"] == "招商银行真实支行"

        monkeypatch.setattr(settings, "SEED_CRAWL_MODE", True)
        map_cache.invalidate_map_cache()
        on = poi_svc.map_points(db, city="深圳市", layers=["bank"])
        assert len(on["banks"]) == 2

    def test_search_hides_seed_when_mode_off(self, monkeypatch):
        from app.core.config import settings
        from app.services import search_service
        monkeypatch.setattr(settings, "SEED_CRAWL_MODE", False)
        db = self._db_with_seed_and_real()

        off = search_service.search_pois(db, "支行")
        assert [i["name"] for i in off["items"]] == ["招商银行真实支行"]

        monkeypatch.setattr(settings, "SEED_CRAWL_MODE", True)
        on = search_service.search_pois(db, "支行")
        assert len(on["items"]) == 2

    def test_stats_exclude_seed_when_mode_off(self, monkeypatch):
        from app.core.config import settings
        monkeypatch.setattr(settings, "SEED_CRAWL_MODE", False)
        db = self._db_with_seed_and_real()

        rows = poi_svc.bank_density_stats(db)
        assert sum(r["count"] for r in rows) == 1

    def test_purge_removes_only_seed_rows(self):
        from app.models.poi import Bank, DataVersion
        from app.services import seed_service

        db = self._db_with_seed_and_real()
        assert seed_service.count_seed_rows(db)["banks"] == 1

        result = seed_service.purge_seed_rows(db)
        assert result["banks"] == 1
        assert db.query(Bank).filter(Bank.source == "seed").count() == 0
        # 真实数据必须原样保留
        assert db.query(Bank).filter(Bank.poi_id == "B0REAL0001").count() == 1
        # 清理动作要留痕，便于追溯
        assert db.query(DataVersion).filter(DataVersion.source == "seed_purge").count() == 1

    def test_purge_is_idempotent(self):
        from app.services import seed_service
        db = self._db_with_seed_and_real()
        seed_service.purge_seed_rows(db)
        again = seed_service.purge_seed_rows(db)
        assert again == {"banks": 0, "communities": 0, "corrections": 0}
