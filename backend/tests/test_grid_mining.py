"""空间网格空白微片区挖掘算法回归测试（纯函数，无数据库）。

锁定三件事：① O(N) 落桶与 3×3 邻域统计口径；② 均价 NULL 不编造、标注 price_confidence；
③ Top N 排序与可复算指标。防止「算法推荐」变成拍脑袋造点。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.grid_mining import (  # noqa: E402
    mine_blank_micro_areas, GRID_EDGE_M,
)


def _comm(lng, lat, price=None, name="小区", district="福田区"):
    return {"lng": lng, "lat": lat, "avg_price": price, "name": name, "district": district}


def _bank(lng, lat, name="银行", district="福田区"):
    return {"lng": lng, "lat": lat, "name": name, "district": district}


def test_dense_community_no_bank_is_recommended():
    # 同一网格内 5 个高价小区，无银行 → 应被推荐为空白片区
    comms = [_comm(114.050 + i * 0.0005, 22.540 + i * 0.0005, 80000) for i in range(5)]
    res = mine_blank_micro_areas(comms, [], top_n=5)
    assert res["grid_edge_m"] == GRID_EDGE_M
    assert res["items"]
    top = res["items"][0]
    assert top["neighborhood"]["banks"] == 0
    assert top["neighborhood"]["communities"] == 5
    assert top["neighborhood"]["avg_price"] == 80000
    assert top["price_confidence"] == "sampled"
    assert top["center"]["lng"] > 0 and top["center"]["lat"] > 0
    assert top["score_breakdown"]["supply"] == 100


def test_3x3_neighbor_banks_counted():
    # 小区在中心网格，银行在相邻网格（经纬度各差约 0.0008°≈90m）→ 邻域银行应计入
    comms = [_comm(114.050, 22.540, 70000) for _ in range(4)]
    banks = [_bank(114.0508, 22.5408)]
    res = mine_blank_micro_areas(comms, banks, top_n=5)
    assert res["items"][0]["neighborhood"]["banks"] == 1
    assert res["items"][0]["neighborhood"]["community_per_bank"] == 4


def test_null_price_not_fabricated_and_ranked_lower():
    # 两组：一组有价、一组全 NULL 但同样空白；有价组应排在前面且 NULL 组明确标注
    # 经度差 0.04°（≈4km）确保两组不在同一 3×3 邻域内
    priced = [_comm(114.050 + i * 0.0004, 22.540, 90000) for i in range(4)]
    nulls = [_comm(114.090 + i * 0.0004, 22.540, None) for i in range(4)]
    res = mine_blank_micro_areas(priced + nulls, [], top_n=5, city_avg_price=60000)
    confs = [it["price_confidence"] for it in res["items"]]
    assert "sampled" in confs and "none" in confs
    assert confs.index("sampled") < confs.index("none")
    null_item = next(it for it in res["items"] if it["price_confidence"] == "none")
    assert null_item["neighborhood"]["avg_price"] is None
    assert null_item["score_breakdown"]["price"] == 0


def test_dense_bank_area_excluded():
    # 每个小区网格邻域都有 2 家银行 → 超过 max_banks=1，应被排除
    comms = [_comm(114.050, 22.540, 70000) for _ in range(5)]
    banks = [_bank(114.0501, 22.5401), _bank(114.0502, 22.5402)]
    res = mine_blank_micro_areas(comms, banks, top_n=5, max_banks=1)
    assert res["items"] == []


def test_top_n_and_min_communities():
    # 5 个互不重叠的独立片区（每片区间距 ~4km，各含 3 个小区）→ NMS 后仍可完整取足 top_n=3
    comms = [
        _comm(114.050 + g * 0.04, 22.540, 70000)
        for g in range(5)
        for _ in range(3)
    ]
    res = mine_blank_micro_areas(comms, [], top_n=3)
    assert len(res["items"]) == 3
    assert [it["rank"] for it in res["items"]] == [1, 2, 3]
    assert all(it["neighborhood"]["communities"] >= 3 for it in res["items"])
    # min_communities 提高到超过落桶数 → 全被过滤
    res2 = mine_blank_micro_areas(comms, [], top_n=3, min_communities=99)
    assert res2["items"] == []


def test_empty_input():
    assert mine_blank_micro_areas([], [])["items"] == []


def test_spatial_nms_suppresses_adjacent_overlapping_cells():
    # 两片相距约 6km 的独立空白区，其中第一片区在相邻两个 1km 格子各放 4 个小区：
    # 无 NMS 时第一片区的两个相邻格会同时上榜；有 NMS 后每片区只保留得分最高的 1 个代表格。
    area1_cell_a = [_comm(114.050, 22.540, 90000, district="宝安区") for _ in range(4)]
    area1_cell_b = [_comm(114.060, 22.540, 88000, district="宝安区") for _ in range(4)]
    area2 = [_comm(114.120, 22.540, 75000, district="龙华区") for _ in range(4)]
    res = mine_blank_micro_areas(area1_cell_a + area1_cell_b + area2, [], top_n=5, city_avg_price=60000)
    districts = [it["district"] for it in res["items"]]
    assert districts.count("宝安区") == 1, f"相邻重叠格应被 NMS 抑制，实际={districts}"
    assert "龙华区" in districts
