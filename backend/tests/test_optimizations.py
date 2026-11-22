"""本次稳定性与性能微优化专项回归：
- 列表查询 NULLS LAST 空值置底 + 稳定次级排序键 id；
- 首屏短页免多余 COUNT(*) 查询；
- 定时调度循环经 asyncio.to_thread 卸载同步 DB I/O；
- 拆分后的路由模块与爬虫子模块向后兼容重导出校验。
"""
import inspect
import os
import sys

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.database import Base  # noqa: E402
from app.models.poi import Bank, Community  # noqa: E402
from app.services import poi_service  # noqa: E402


def _make_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    return engine, Session()


def test_community_sort_desc_and_asc_keep_nulls_last():
    """按均价降序/升序排序时，无均价小区都应排在末尾，而不是霸占第一页。"""
    _, db = _make_db()
    try:
        db.add_all([
            Community(poi_id="C1", name="无价A", city="深圳市", district="南山区",
                      lng=114.0, lat=22.5, avg_price=None, is_active=True),
            Community(poi_id="C2", name="中价B", city="深圳市", district="南山区",
                      lng=114.0, lat=22.5, avg_price=60000.0, is_active=True),
            Community(poi_id="C3", name="高价C", city="深圳市", district="南山区",
                      lng=114.0, lat=22.5, avg_price=95000.0, is_active=True),
            Community(poi_id="C4", name="低价D", city="深圳市", district="南山区",
                      lng=114.0, lat=22.5, avg_price=35000.0, is_active=True),
        ])
        db.commit()

        desc_res = poi_service.list_communities(
            db, sort_by="avg_price", order="desc", page=1, page_size=10, log_query=False
        )
        assert [x["name"] for x in desc_res["items"]] == ["高价C", "中价B", "低价D", "无价A"]

        asc_res = poi_service.list_communities(
            db, sort_by="avg_price", order="asc", page=1, page_size=10, log_query=False
        )
        assert [x["name"] for x in asc_res["items"]] == ["低价D", "中价B", "高价C", "无价A"]
    finally:
        db.close()


def test_list_pagination_is_deterministic_on_tied_sort_values():
    """相同排序键值的行通过次级键 id.asc() 稳定分页，跨页不重不漏。"""
    _, db = _make_db()
    try:
        for i in range(1, 6):
            db.add(Community(
                poi_id=f"CT-{i}", name=f"同价小区{i}", city="深圳市", district="福田区",
                lng=114.05, lat=22.54, avg_price=50000.0, is_active=True,
            ))
        db.commit()

        p1 = poi_service.list_communities(
            db, sort_by="avg_price", order="desc", page=1, page_size=2, log_query=False
        )
        p2 = poi_service.list_communities(
            db, sort_by="avg_price", order="desc", page=2, page_size=2, log_query=False
        )
        p3 = poi_service.list_communities(
            db, sort_by="avg_price", order="desc", page=3, page_size=2, log_query=False
        )
        ids = [x["id"] for x in (p1["items"] + p2["items"] + p3["items"])]
        assert len(ids) == 5
        assert len(set(ids)) == 5
        assert ids == sorted(ids)
        assert p1["total"] == 5 and p2["total"] == 5 and p3["total"] == 5
    finally:
        db.close()


def test_first_page_short_result_skips_redundant_count_query():
    """第 1 页返回条数小于 page_size 时直接得出 total，不发多余 COUNT(*)。"""
    engine, db = _make_db()
    try:
        for i in range(3):
            db.add(Bank(
                poi_id=f"BK-{i}", name=f"银行{i}", city="深圳市", district="罗湖区",
                lng=114.1, lat=22.55, is_active=True,
            ))
        db.commit()

        sqls: list[str] = []

        @event.listens_for(engine, "before_cursor_execute")
        def _capture(conn, cursor, statement, parameters, context, executemany):
            sqls.append(statement.lower())

        short_res = poi_service.list_banks(db, page=1, page_size=10, log_query=False)
        assert short_res["total"] == 3
        assert len(short_res["items"]) == 3
        assert not any("count(" in s for s in sqls), f"短页不应发 COUNT(*)：{sqls}"

        sqls.clear()
        full_res = poi_service.list_banks(db, page=1, page_size=2, log_query=False)
        assert full_res["total"] == 3
        assert len(full_res["items"]) == 2
        assert any("count(" in s for s in sqls), "满页时应查询真实总数"
    finally:
        db.close()


def test_scheduled_loops_offload_sync_io_to_thread():
    """定时抓取与房价调度协程必须经 asyncio.to_thread 调用同步数据库/爬虫逻辑。"""
    main_py = os.path.join(os.path.dirname(__file__), "..", "app", "main.py")
    with open(main_py, encoding="utf-8") as f:
        src = f.read()
    assert "await asyncio.to_thread(crawler.get_schedule_enabled)" in src
    assert "await asyncio.to_thread(_run_scheduled_crawl_once)" in src
    assert "await asyncio.to_thread(price_service.get_price_schedule_enabled)" in src
    assert "await asyncio.to_thread(price_service.run_price_crawl" in src


def test_split_modules_preserve_reexports():
    """拆出的路由与爬虫子模块仍通过原入口完整暴露全部对外符号。"""
    from app.api import crawl_routes, deps, poi_routes, stats_feedback_routes
    from app.services import crawl_cancel, crawl_merge, crawl_normalizer, crawler

    assert poi_routes.require_admin is deps.require_admin
    assert poi_routes.trigger_crawl is crawl_routes.trigger_crawl
    assert poi_routes.review_correction is stats_feedback_routes.review_correction

    assert crawler.register_cancel is crawl_cancel.register_cancel
    assert crawler._cancel_events is crawl_cancel._cancel_events
    assert crawler._clean_text is crawl_normalizer._clean_text
    assert crawler.PROTECTION_UNAVAILABLE is crawl_merge.PROTECTION_UNAVAILABLE
    assert inspect.isfunction(crawler._merge_item)
