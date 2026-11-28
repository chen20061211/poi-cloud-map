"""后端增强能力专项回归测试（覆盖 8 项新能力）：
1. 「一句话查」空间距离筛选与距离排序；
2. 小区周边金融便利度综合评分；
3. 纠错批量审核接口；
4. 统计聚合版本指纹短缓存与失效；
5. 拼音索引列生成与数据库下推检索；
6. CSV 流式导出；
7. 抓取任务实时进度 SSE 推送；
8. 数据质量异常自动巡检。
"""
import os
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.api import poi_routes, price_routes  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.models.poi import Bank, Community, Correction, CrawlTask, DataVersion  # noqa: E402
from app.services import (ask_service, crawl_normalizer, feedback_service,  # noqa: E402
                          map_cache, poi_service, quality_service,
                          search_service, stats_cache)


def _make_client_and_db(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)

    monkeypatch.setattr(settings, "ADMIN_TOKEN", "")
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_ADMIN", True)
    monkeypatch.setattr(settings, "LLM_API_KEY", "")

    app = FastAPI()
    app.include_router(poi_routes.router, prefix="/api")
    app.include_router(price_routes.router, prefix="/api")

    def _override_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app), Session


def test_ask_spatial_radius_and_distance_sort(monkeypatch):
    """一句话查支持「附近 N 公里 / 离我最近」，无坐标时友好忽略并说明。"""
    _, Session = _make_client_and_db(monkeypatch)
    db = Session()
    try:
        # 基准坐标：(113.9468, 22.5406) 深圳科技园
        db.add_all([
            Bank(poi_id="B-NEAR", name="招商银行科技园支行", city="深圳市", district="南山区",
                 bank_type="招商银行", lng=113.9475, lat=22.5410, is_active=True),
            Bank(poi_id="B-MID", name="招商银行高新南支行", city="深圳市", district="南山区",
                 bank_type="招商银行", lng=113.9530, lat=22.5410, is_active=True),
            Bank(poi_id="B-FAR", name="招商银行罗湖支行", city="深圳市", district="罗湖区",
                 bank_type="招商银行", lng=114.1200, lat=22.5500, is_active=True),
        ])
        db.commit()

        # 带坐标 + 附近 1 公里 + 离我最近
        res = ask_service.ask(db, "附近1公里离我最近的招商银行", lng=113.9468, lat=22.5406)
        assert res["fallback"] is False
        assert res["interpreted"]["filters"]["radius_m"] == 1000
        assert res["interpreted"]["filters"]["sort_by"] == "distance"
        names = [x["name"] for x in res["results"]["items"]]
        assert names == ["招商银行科技园支行", "招商银行高新南支行"]
        assert res["results"]["items"][0]["distance"] < res["results"]["items"][1]["distance"]

        # 不带坐标：不报错、自动忽略距离条件并写入 notes
        res_no_loc = ask_service.ask(db, "附近1公里离我最近的招商银行")
        assert "radius_m" not in res_no_loc["interpreted"]["filters"]
        assert any("坐标" in n for n in res_no_loc["interpreted"]["notes"])
    finally:
        db.close()


def test_community_finance_score_endpoint(monkeypatch):
    """小区周边金融便利度评分返回三项可解释分值、等级与最近网点。"""
    client, Session = _make_client_and_db(monkeypatch)
    db = Session()
    try:
        comm = Community(
            poi_id="C-FIN", name="金融花园", city="深圳市", district="福田区",
            lng=114.055, lat=22.543, avg_price=80000.0, is_active=True,
        )
        db.add(comm)
        db.add_all([
            Bank(poi_id="BF-1", name="招商银行福田支行", city="深圳市", district="福田区",
                 bank_type="招商银行", lng=114.0555, lat=22.5432, is_active=True),
            Bank(poi_id="BF-2", name="工商银行福田支行", city="深圳市", district="福田区",
                 bank_type="工商银行", lng=114.057, lat=22.544, is_active=True),
            Bank(poi_id="BF-3", name="建设银行福田支行", city="深圳市", district="福田区",
                 bank_type="建设银行", lng=114.058, lat=22.545, is_active=True),
        ])
        db.commit()
        cid = comm.id
    finally:
        db.close()

    resp = client.get(f"/api/poi/community/{cid}/finance-score?radius=1000")
    assert resp.status_code == 200
    data = resp.json()
    assert data["bank_count"] == 3
    assert data["brand_count"] == 3
    assert data["nearest_bank"] == "招商银行福田支行"
    assert data["score"] == 15 + 21 + 25  # 3*5 + 3*7 + (<=200m -> 25)
    assert data["grade"] == "良好"
    assert client.get("/api/poi/community/999999/finance-score").status_code == 404


def test_batch_review_corrections_endpoint(monkeypatch):
    """批量审核支持混合有效/无效 ID，逐条容错并回写主表。"""
    client, Session = _make_client_and_db(monkeypatch)
    db = Session()
    try:
        b = Bank(poi_id="B-REV", name="平安银行旧名", city="深圳市", district="福田区",
                 lng=114.05, lat=22.54, phone="111", is_active=True)
        db.add(b)
        db.commit()
        c1 = Correction(target_type="bank", target_id=b.id, poi_name=b.name,
                        field="phone", old_value="111", new_value="0755-88886666", status="pending")
        c2 = Correction(target_type="bank", target_id=b.id, poi_name=b.name,
                        field="address", old_value="", new_value="深南大道 100 号", status="pending")
        db.add_all([c1, c2])
        db.commit()
        ids = [c1.id, c2.id, 99999]
        bid = b.id
    finally:
        db.close()

    resp = client.post("/api/poi/corrections/batch-review",
                       json={"ids": ids, "approve": True, "reviewer": "tester"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    assert body["succeeded"] == 2
    assert body["failed"] == 1
    assert body["ok"] is False

    db = Session()
    try:
        updated = db.get(Bank, bid)
        assert updated.phone == "0755-88886666"
        assert updated.address == "深南大道 100 号"
    finally:
        db.close()


def test_stats_cache_hit_and_invalidation(monkeypatch):
    """统计短缓存在同版本号命中，写入新版本或失效地图缓存后自动刷新。"""
    client, Session = _make_client_and_db(monkeypatch)
    stats_cache.invalidate_stats_cache()
    calls = {"n": 0}
    orig = poi_service.bank_density_stats

    def _spy(db, city=None):
        calls["n"] += 1
        return orig(db, city)

    monkeypatch.setattr(poi_service, "bank_density_stats", _spy)
    r1 = client.get("/api/poi/stats/bank-density")
    r2 = client.get("/api/poi/stats/bank-density")
    assert r1.status_code == 200 and r2.status_code == 200
    assert calls["n"] == 1  # 第二次命中缓存

    # 写入新版本后自动失效
    db = Session()
    try:
        db.add(DataVersion(source="manual", category="bank", record_count=1))
        db.commit()
    finally:
        db.close()
    client.get("/api/poi/stats/bank-density")
    assert calls["n"] == 2

    # map_cache.invalidate_map_cache 同步清空统计缓存
    map_cache.invalidate_map_cache()
    client.get("/api/poi/stats/bank-density")
    assert calls["n"] == 3


def test_pinyin_index_columns_populated_and_searchable(monkeypatch):
    """归一化自动填充拼音索引列，纯字母搜索可经索引列命中。"""
    _, Session = _make_client_and_db(monkeypatch)
    item = crawl_normalizer.normalize_bank({
        "id": "B-PY1", "name": "招商银行科技园支行", "address": "科苑路",
        "adname": "南山区", "cityname": "深圳市", "location": "113.95,22.54",
    }, source="amap")
    assert item["pinyin_initials"].startswith("zsyh")
    assert item["pinyin_full"].startswith("zhaoshangyinhang")

    db = Session()
    try:
        db.add(Bank(**item, is_active=True))
        db.commit()
        res = search_service.search_pois(db, "zsyh", log_query=False)
        assert res["total"] == 1
        assert res["items"][0]["name"] == "招商银行科技园支行"
    finally:
        db.close()


def test_streaming_csv_export(monkeypatch):
    """CSV 导出走 StreamingResponse，首字节含 UTF-8 BOM 且数据完整。"""
    client, Session = _make_client_and_db(monkeypatch)
    db = Session()
    try:
        db.add(Bank(poi_id="B-CSV", name="=测试银行", city="深圳市", district="南山区",
                    lng=113.95, lat=22.54, is_active=True))
        db.commit()
    finally:
        db.close()

    resp = client.get("/api/poi/export/banks.csv")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    raw = resp.content
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
    text = raw.decode("utf-8-sig")
    assert "'=测试银行" in text  # 公式注入防护仍在


def test_crawl_task_sse_stream_terminal_and_404(monkeypatch):
    """SSE 推送端点对终态任务立即推送 event: done 并关闭，不存在返回 404。"""
    client, Session = _make_client_and_db(monkeypatch)
    db = Session()
    try:
        t = CrawlTask(
            category="bank", city="深圳", district="", keyword="",
            trigger_type="manual", status="done", source="web",
            progress=100, current_step="抓取完成", total_count=5, new_count=2,
        )
        db.add(t)
        db.commit()
        tid = t.id
    finally:
        db.close()

    assert client.get("/api/poi/crawl/tasks/999999/stream").status_code == 404
    resp = client.get(f"/api/poi/crawl/tasks/{tid}/stream")
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]
    assert "event: done" in resp.text
    assert '"progress": 100' in resp.text


def test_data_anomalies_detection(monkeypatch):
    """数据异常巡检：检出 4 类真异常，且不把不同支行 / 不同期数 / 相距较远点误报为重复。"""
    client, Session = _make_client_and_db(monkeypatch)
    db = Session()
    try:
        db.add_all([
            # 1) 坐标无效 + 缺地址电话
            Bank(poi_id="BA-1", name="空坐标银行", city="深圳市", district="南山区",
                 address="", phone="", lng=0.0, lat=0.0, is_active=True),
            # 2) 真重复：同区县 + 严格归一化同名（仅全半角括号差异）+ 坐标相距 < 50m
            Bank(poi_id="BA-2", name="中国银行(西乡支行)", city="深圳市", district="宝安区",
                 address="西乡大道1号", phone="123", lng=113.8800, lat=22.5700, is_active=True),
            Bank(poi_id="BA-3", name="中国银行（西乡支行）", city="深圳市", district="宝安区",
                 address="西乡大道1号", phone="123", lng=113.8801, lat=22.5700, is_active=True),
            # 3) 负例：同区县不同支行（括号内容不同），绝不能判重复
            Bank(poi_id="BA-4", name="中国银行(松岗支行)", city="深圳市", district="宝安区",
                 address="松岗大道2号", phone="456", lng=113.8800, lat=22.5700, is_active=True),
            # 4) 负例：严格同名但坐标相距 > 50m（约 500m），不算重复
            Bank(poi_id="BA-5", name="中国银行(西乡支行)", city="深圳市", district="宝安区",
                 address="西乡大道99号", phone="789", lng=113.8850, lat=22.5700, is_active=True),
            # 5) 负例：一期 vs 二期不是重复，且含异常均价 + 缺地址
            Community(poi_id="CA-1", name="万科城（一期）", city="深圳市", district="福田区",
                      address="", lng=114.05, lat=22.54, avg_price=999999.0, is_active=True),
            Community(poi_id="CA-2", name="万科城(二期)", city="深圳市", district="福田区",
                      address="梅林路2号", lng=114.05, lat=22.54, avg_price=65000.0, is_active=True),
        ])
        db.commit()
    finally:
        db.close()

    resp = client.get("/api/poi/stats/anomalies")
    assert resp.status_code == 200
    data = resp.json()
    assert data["summary"]["invalid_coord"] == 1
    assert data["summary"]["missing_fields"] == 2
    assert data["summary"]["abnormal_price"] == 1
    # 只有 BA-3 与 BA-2 命中真重复；松岗支行、相距 500m 的同名点、一期/二期均不误报
    assert data["summary"]["suspected_duplicate"] == 1
    dup_items = [x for x in data["items"] if x["kind"] == "suspected_duplicate"]
    assert len(dup_items) == 1 and dup_items[0]["name"] == "中国银行（西乡支行）"
    assert data["total"] == sum(data["summary"].values())
    assert feedback_service is not None and quality_service is not None


def test_seed_closed_loop_demo_idempotent(monkeypatch):
    """闭环演示预热脚本：写入非零闭环三数 + 凭证 + 编辑留痕 + 热点日志，重复执行幂等。"""
    from app.models.poi import DataEdit, PriceQuote
    from scripts.seed_closed_loop_demo import seed_closed_loop_demo

    client, Session = _make_client_and_db(monkeypatch)
    db = Session()
    try:
        db.add_all([
            Bank(poi_id=f"SB-{i}", name=f"演示银行{i}", city="深圳市", district="南山区",
                 address=f"科技园{i}号", phone=f"0755-100000{i}", lng=113.94, lat=22.54, is_active=True)
            for i in range(3)
        ])
        db.add_all([
            Community(poi_id=f"SC-{i}", name=f"演示小区{i}", city="深圳市", district="南山区",
                      address=f"科苑路{i}号", avg_price=65000.0 + i * 1000,
                      source="amap", price_origin="estimated",
                      lng=113.94, lat=22.54, is_active=True)
            for i in range(10)
        ])
        db.commit()

        first = seed_closed_loop_demo(db)
        cl = first["closed_loop"]
        assert first["seeded"]["crawled_prices_added"] == 5
        assert first["seeded"]["corrections_added"] == 5
        assert first["seeded"]["data_edits_added"] == 2
        assert first["seeded"]["query_logs_added"] == 20

        # 闭环三数全部非零，且估算占比 < 1.0
        assert cl["corrections"]["total"] == 5
        assert cl["corrections"]["approved"] == 3
        assert cl["corrections"]["rejected"] == 1
        assert cl["corrections"]["pending"] == 1
        assert cl["corrections"]["review_acceptance_rate"] == 0.75
        assert cl["corrections"]["adoption_rate"] == 0.6
        assert cl["corrections"]["avg_review_minutes"] is not None
        assert cl["corrections"]["avg_review_minutes"] > 0

        assert cl["data"]["crawled_count"] == 5
        assert cl["data"]["verified_count"] == 2
        assert cl["data"]["real_price_count"] == 7
        assert cl["data"]["estimated_price_ratio"] < 1.0
        assert cl["feedback_loop"]["query_log_count"] >= 20
        assert cl["feedback_loop"]["hot_district_count"] == 5
        assert db.query(PriceQuote).count() == 5
        assert db.query(DataEdit).count() == 2

        # 再次执行严格幂等，不重复写入
        second = seed_closed_loop_demo(db)
        assert second["seeded"] == {
            "crawled_prices_added": 0,
            "demo_quotes_remarked": 0,
            "corrections_added": 0,
            "data_edits_added": 0,
            "query_logs_added": 0,
        }
        assert second["closed_loop"]["corrections"]["total"] == 5
        assert db.query(PriceQuote).count() == 5
        assert db.query(DataEdit).count() == 2
    finally:
        db.close()

    # 校验 HTTP 接口返回的闭环三数也全部非零
    resp = client.get("/api/poi/stats/closed-loop")
    assert resp.status_code == 200
    body = resp.json()
    assert body["corrections"]["total"] == 5
    assert body["corrections"]["review_acceptance_rate"] == 0.75
    assert body["data"]["crawled_count"] == 5
    assert body["data"]["real_price_count"] == 7
    assert body["data"]["estimated_price_ratio"] < 1.0


def test_correction_dedup_cache_invalidation_and_price_origin_sync(monkeypatch):
    """回归：重复待审纠错去重、提交/驳回即时失效统计缓存、实采价核实同步 price_origin 不双计。"""
    client, Session = _make_client_and_db(monkeypatch)
    db = Session()
    try:
        com = Community(
            poi_id="CR-1", name="华润城润府", city="深圳市", district="南山区",
            address="大冲一路1号", avg_price=120000.0,
            source="crawled", price_origin="crawled",
            lng=113.95, lat=22.54, is_active=True,
        )
        db.add(com)
        db.commit()
        cid_com = com.id
    finally:
        db.close()

    # 1) 预热 closed-loop 缓存
    r0 = client.get("/api/poi/stats/closed-loop")
    assert r0.status_code == 200
    assert r0.json()["corrections"]["total"] == 0
    assert r0.json()["data"]["crawled_count"] == 1
    assert r0.json()["data"]["verified_count"] == 0

    # 2) 提交纠错 + 重复提交同一条 → 去重不产生双条，且 closed-loop 立刻反映 pending=1
    payload = {
        "target_type": "community", "target_id": cid_com,
        "poi_name": "华润城润府", "field": "avg_price",
        "old_value": "120000", "new_value": "125000", "note": "成交价核实",
    }
    s1 = client.post("/api/poi/corrections", json=payload)
    assert s1.status_code == 200
    s2 = client.post("/api/poi/corrections", json=payload)
    assert s2.status_code == 200
    assert s2.json()["id"] == s1.json()["id"]
    assert s2.json().get("deduplicated") is True

    r1 = client.get("/api/poi/stats/closed-loop")
    assert r1.json()["corrections"]["total"] == 1
    assert r1.json()["corrections"]["pending"] == 1

    # 2b) 公开回执状态查询（无需管理令牌）
    st1 = client.get(f"/api/poi/corrections/{s1.json()['id']}/status")
    assert st1.status_code == 200
    assert st1.json()["status"] == "pending"
    assert st1.json()["poi_name"] == "华润城润府"
    assert client.get("/api/poi/corrections/999999/status").status_code == 404

    # 3) 审核通过 → source 与 price_origin 同步变为 user_verified，不再同时计入 crawled 导致双计
    rev = client.post(
        f"/api/poi/corrections/{s1.json()['id']}/review",
        json={"approve": True, "reviewer": "admin"},
    )
    assert rev.status_code == 200
    r2 = client.get("/api/poi/stats/closed-loop")
    data = r2.json()["data"]
    assert data["verified_count"] == 1
    assert data["crawled_count"] == 0
    assert data["real_price_count"] == 1
    assert data["real_price_ratio"] <= 1.0

    # 4) 再提交一条并驳回 → 统计缓存立刻失效，rejected 立即为 1
    s3 = client.post("/api/poi/corrections", json={
        "target_type": "community", "target_id": cid_com,
        "poi_name": "华润城润府", "field": "property_fee",
        "old_value": "", "new_value": "9.9", "note": "待驳回",
    })
    assert s3.status_code == 200
    rej = client.post(
        f"/api/poi/corrections/{s3.json()['id']}/review",
        json={"approve": False, "reviewer": "admin"},
    )
    assert rej.status_code == 200
    r3 = client.get("/api/poi/stats/closed-loop")
    assert r3.json()["corrections"]["rejected"] == 1


def test_manual_edit_refreshes_pinyin(monkeypatch):
    """回归：人工录入与改名自动刷新拼音索引列，确保立刻支持拼音搜索。"""
    from app.services import edit_service

    _, Session = _make_client_and_db(monkeypatch)
    db = Session()
    try:
        created = edit_service.create_poi(
            db, "bank",
            {"name": "平安银行科技园支行", "district": "南山区", "lng": 113.94, "lat": 22.54},
            reason="测试拼音生成",
        )
        row = db.get(Bank, created["item"]["id"])
        assert row.pinyin_initials.startswith("payh")
        assert "pinganyinhang" in row.pinyin_full

        edit_service.update_poi(
            db, "bank", row.id,
            {"name": "招商银行后海支行"},
            reason="测试改名刷新拼音",
        )
        db.refresh(row)
        assert row.pinyin_initials.startswith("zsyh")
        assert "zhaoshangyinhang" in row.pinyin_full
    finally:
        db.close()


def test_demo_price_never_impersonates_real_crawl(monkeypatch):
    """演示预热的均价/凭证必须在溯源与解释里如实标注为非真实采集，不能冒充合规实采价。"""
    from app.models.poi import PriceQuote

    client, Session = _make_client_and_db(monkeypatch)
    db = Session()
    try:
        com = Community(poi_id="DC-1", name="演示样本小区", city="深圳市", district="南山区",
                        address="演示路1号", avg_price=66000.0, source="crawled",
                        price_origin="crawled", lng=113.94, lat=22.54, is_active=True)
        db.add(com)
        db.commit()
        db.add(PriceQuote(
            community_id=com.id, poi_id=com.poi_id, name=com.name, city="深圳市",
            district="南山区", avg_price=66000.0, price_kind="listing", as_of="2026-11",
            source_url="demo://seed/closed-loop-demo-sample",
            source_site="演示预热样本（非真实公开采集）",
            signature="demo-seed-price-1", matched=True, applied=True,
        ))
        db.commit()
        cid = com.id
    finally:
        db.close()

    trace = client.get(f"/api/poi/community/{cid}/price-trace").json()
    assert trace["is_demo_seed"] is True
    assert "演示" in trace["origin_label"]
    assert any("演示" in c for c in trace["caveats"])
    assert all(q["is_demo_seed"] for q in trace["quotes"])

    explain = client.get(f"/api/poi/community/{cid}/price-explain").json()
    assert explain["is_demo_seed"] is True
    assert "演示" in explain["origin_label"]
    assert any("演示" in c for c in explain["caveats"])
