"""全市「空间网格空白微片区」挖掘算法（纯计算，无数据库依赖）。

设计目标：把选址从「人工在地图上拖、碰运气」升级为「算法主动推荐高潜空白点」。
所有输入均为活跃库表的真实 POI 坐标与均价，算法本身不编造任何数据。

算法：O(N) 空间哈希落桶 + 3×3 邻域统计。
1. 以固定边长（默认 1km）把经纬度划成网格，所有点线性扫一遍落桶；
2. 对每个「有小区」的网格，累加自身 + 8 邻域的小区数 / 银行数 / 有价均价；
3. 按客观指标筛出「社区密集 + 均价较高 + 银行极少」的 Top N 网格，
   给出网格中心坐标与可复算指标，供前端飞图并自动画圈测算。

真实性红线：
- 均价为 NULL 的小区（如 9 城 OSM 种子）不参与均价计算，也不虚构均价；
  该网格 price_confidence='none'，只在供需维度入选，排序靠后并明确标注。
- 网格中心是规则网格的几何中心，不是编造的 POI；展示时标注为「网格中心」。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

GRID_EDGE_M = 1000           # 网格边长（米）
METERS_PER_DEG_LAT = 111000  # 纬度 1 度 ≈ 111km
NEIGHBOR_RADIUS = 1          # 3×3 邻域（约 1.5km 半径）
DEFAULT_TOP_N = 5
DEFAULT_MIN_COMMUNITIES = 3  # 邻域内至少 3 个小区才算「社区密集」
DEFAULT_MAX_BANKS = 1        # 邻域内银行 <= 1 才算「网点极少」


@dataclass
class _Cell:
    gx: int
    gy: int
    communities: int = 0
    banks: int = 0
    priced: int = 0
    price_sum: float = 0.0
    district: str = ""
    comm_names: list = field(default_factory=list)


def _grid_index(lng: float, lat: float, edge_m: float, ref_lat: float) -> tuple[int, int]:
    """经纬度 → 网格坐标。经度步长按参考纬度换算，避免高纬网格被拉窄。"""
    lat_step = edge_m / METERS_PER_DEG_LAT
    cos_lat = max(math.cos(math.radians(ref_lat)), 0.05)
    lng_step = lat_step / cos_lat
    return int(math.floor(lng / lng_step)), int(math.floor(lat / lat_step))


def _cell_center(gx: int, gy: int, edge_m: float, ref_lat: float) -> tuple[float, float]:
    lat_step = edge_m / METERS_PER_DEG_LAT
    cos_lat = max(math.cos(math.radians(ref_lat)), 0.05)
    lng_step = lat_step / cos_lat
    return round((gx + 0.5) * lng_step, 6), round((gy + 0.5) * lat_step, 6)


def mine_blank_micro_areas(
    communities: list[dict],
    banks: list[dict],
    *,
    edge_m: float = GRID_EDGE_M,
    top_n: int = DEFAULT_TOP_N,
    min_communities: int = DEFAULT_MIN_COMMUNITIES,
    max_banks: int = DEFAULT_MAX_BANKS,
    city_avg_price: float | None = None,
) -> dict:
    """挖掘空白微片区。

    @param communities 每项含 lng/lat，可选 avg_price / name / district
    @param banks       每项含 lng/lat，可选 name / district
    @param city_avg_price 全市真实均价基准，仅用于「均价较高」加分，缺失则不加分（不编造）
    @returns {"grid_edge_m", "candidate_cells", "items":[{rank, center, metrics...}]}
    """
    points_c = [c for c in (communities or [])
                if isinstance(c.get("lng"), (int, float)) and isinstance(c.get("lat"), (int, float))]
    points_b = [b for b in (banks or [])
                if isinstance(b.get("lng"), (int, float)) and isinstance(b.get("lat"), (int, float))]
    if not points_c:
        return {"grid_edge_m": edge_m, "candidate_cells": 0, "items": []}

    ref_lat = sum(float(c["lat"]) for c in points_c) / len(points_c)

    cells: dict[tuple[int, int], _Cell] = {}
    for c in points_c:
        key = _grid_index(float(c["lng"]), float(c["lat"]), edge_m, ref_lat)
        cell = cells.setdefault(key, _Cell(gx=key[0], gy=key[1], district=c.get("district") or ""))
        cell.communities += 1
        cell.comm_names.append(c.get("name") or "")
        price = c.get("avg_price")
        if isinstance(price, (int, float)) and price > 0:
            cell.priced += 1
            cell.price_sum += float(price)
    for b in points_b:
        key = _grid_index(float(b["lng"]), float(b["lat"]), edge_m, ref_lat)
        cells.setdefault(key, _Cell(gx=key[0], gy=key[1], district=b.get("district") or "")).banks += 1

    # 3×3 邻域聚合：只从有小区的格子出发，避免为纯银行网格做无效统计。
    candidates: list[dict] = []
    seed_cells = [(k, v) for k, v in cells.items() if v.communities > 0]
    for key, cell in seed_cells:
        n_comm = n_bank = n_priced = 0
        price_sum = 0.0
        district_count: dict[str, int] = {}
        for dx in range(-NEIGHBOR_RADIUS, NEIGHBOR_RADIUS + 1):
            for dy in range(-NEIGHBOR_RADIUS, NEIGHBOR_RADIUS + 1):
                nb = cells.get((key[0] + dx, key[1] + dy))
                if not nb:
                    continue
                n_comm += nb.communities
                n_bank += nb.banks
                n_priced += nb.priced
                price_sum += nb.price_sum
                if nb.district:
                    district_count[nb.district] = district_count.get(nb.district, 0) + nb.communities
        if n_comm < min_communities or n_bank > max_banks:
            continue
        # 邻域小区主属区县（按小区数最多），用于前端展示与下钻。
        district = max(district_count.items(), key=lambda kv: kv[1])[0] if district_count else ""
        center_lng, center_lat = _cell_center(cell.gx, cell.gy, edge_m, ref_lat)
        avg_price = round(price_sum / n_priced) if n_priced > 0 else None
        ratio = round(n_comm / n_bank, 2) if n_bank > 0 else None
        # 评分：供需稀缺（无银行满分）+ 客群均价分位 + 社区密度；三项均来自实库。
        supply_score = 100 if n_bank == 0 else min(100, ratio / 3 * 100)
        price_score = 0
        if avg_price and city_avg_price and city_avg_price > 0:
            price_score = min(100, avg_price / city_avg_price / 1.5 * 100)
        density_score = min(100, n_comm / 10 * 100)
        total = round(supply_score * 0.55 + price_score * 0.25 + density_score * 0.20)
        candidates.append({
            "_gx": cell.gx,
            "_gy": cell.gy,
            "center": {"lng": center_lng, "lat": center_lat},
            "district": district,
            "neighborhood": {
                "communities": n_comm,
                "banks": n_bank,
                "priced_communities": n_priced,
                "avg_price": avg_price,
                "community_per_bank": ratio,
            },
            "price_confidence": "sampled" if n_priced > 0 else "none",
            "score": total,
            "score_breakdown": {
                "supply": round(supply_score), "price": round(price_score),
                "density": round(density_score),
            },
            "sample_communities": [n for n in cell.comm_names if n][:5],
        })

    # 排序：先按评分降序，均价缺失（种子区）的同分靠后，保证推荐质量。
    candidates.sort(key=lambda x: (x["score"], x["price_confidence"] == "sampled"), reverse=True)
    # 空间非极大值抑制（NMS）：3×3 邻域相邻格子共享重叠点位，
    # 抑制切比雪夫距离 <= 2（约 2km 内）的相邻候选，避免同一空白片区重复占榜。
    picked_coords: list[tuple[int, int]] = []
    items = []
    for item in candidates:
        if len(items) >= top_n:
            break
        gx, gy = item["_gx"], item["_gy"]
        if any(max(abs(gx - px), abs(gy - py)) <= 2 for px, py in picked_coords):
            continue
        picked_coords.append((gx, gy))
        clean = {k: v for k, v in item.items() if not k.startswith("_")}
        items.append({"rank": len(items) + 1, **clean})
    return {
        "grid_edge_m": edge_m,
        "candidate_cells": len(candidates),
        "items": items,
    }
