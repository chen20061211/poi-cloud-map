"""site-assess 的 PostGIS 加速分支回归测试。

SQLite 单测环境无法真正执行 ST_DWithin，这里用「捕获 SQL 文本 + mock execute」验证：
① 走的是 ST_DWithin + geography GiST + ST_Distance 排序（不是 Haversine 全表扫描）；
② 非种子模式注入 seed 过滤；③ 种子模式不过滤；④ 运行期异常自动降级 Haversine。
真实半径过滤/距离排序的正确性由 test_site_assess.py 的降级分支覆盖。
"""
import os
import sys

from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.config import settings  # noqa: E402
from app.services import poi_service  # noqa: E402


class _RecordingDb:
    """记录 execute 的 SQL 与参数，返回可 fetchall 的假结果。"""

    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), params))
        return SimpleNamespace(fetchall=lambda: self.rows)


@pytest.fixture(autouse=True)
def _reset_postgis(monkeypatch):
    monkeypatch.setattr(poi_service, "POSTGIS_READY", True)
    monkeypatch.setattr(settings, "SEED_CRAWL_MODE", False)


def test_postgis_sql_uses_dwithin_and_distance_sort(monkeypatch):
    monkeypatch.setattr(poi_service, "_enrich_nearby",
                        lambda db, model, serializer, items: items)
    db = _RecordingDb([SimpleNamespace(id=1, dist=321.5)])
    result = poi_service._site_assess_postgis(db, 114.05, 22.54, 1000, 500)
    assert result is not None
    banks_out, comms_out, truncated = result
    assert banks_out[0]["distance"] == 321.5
    assert truncated is False
    assert len(db.calls) == 2  # banks + communities 各一次空间查询
    for sql, params in db.calls:
        assert "ST_DWithin(location" in sql
        assert "ST_Distance(location" in sql
        assert "geography" in sql
        assert "ORDER BY dist" in sql
        assert "source IS NULL OR source <> 'seed'" in sql
        assert params["radius"] == 1000
        assert params["cap"] == 501


def test_postgis_seed_mode_keeps_seed_rows(monkeypatch):
    monkeypatch.setattr(settings, "SEED_CRAWL_MODE", True)
    monkeypatch.setattr(poi_service, "_enrich_nearby",
                        lambda db, model, serializer, items: items)
    db = _RecordingDb([])
    poi_service._site_assess_postgis(db, 114.05, 22.54, 1000, 500)
    for sql, _ in db.calls:
        assert "seed" not in sql.lower()


def test_postgis_truncated_when_over_cap(monkeypatch):
    monkeypatch.setattr(poi_service, "_enrich_nearby",
                        lambda db, model, serializer, items: items)
    rows = [SimpleNamespace(id=i, dist=float(i)) for i in range(501)]
    db = _RecordingDb(rows)
    result = poi_service._site_assess_postgis(db, 114.05, 22.54, 1000, 500)
    assert result[2] is True


def test_postgis_runtime_error_falls_back_to_haversine(monkeypatch):
    class _BrokenDb:
        def execute(self, stmt, params=None):
            raise RuntimeError("PostGIS 扩展不可用")

    db = _BrokenDb()
    # 返回 None 表示降级，由 assess_site_point 回退到 Haversine 分支
    assert poi_service._site_assess_postgis(db, 114.05, 22.54, 1000, 500) is None
