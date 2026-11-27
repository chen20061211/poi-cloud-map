"""多城市真实 POI 预采集落库脚本（幂等，可重复执行）。

背景：本地库只有深圳的 1787 银行 + 2115 小区（线上真实 CSV 回灌）。决赛现场切到
其它已登记城市（广州/北京/上海/杭州/成都/武汉/南京/苏州/重庆）时是空态，地图和
列表都无数据。现场多半无外网，不能依赖实时调用 Overpass API。

本脚本在**有网的准备阶段**把 9 个非深圳城市的真实 OSM POI 预采集落库：
  - 数据源 OpenStreetMap（ODbL 开源许可），零高德配额、零 API Key；
  - WGS-84 → GCJ-02 纠偏后入库，与高德底图对齐；
  - ``poi_id`` 使用 ``osm:{type}:{id}`` 前缀，天然唯一且幂等——重复执行不会重复建行；
  - ``source='osm'`` 如实标注来源，不冒充高德采集；
  - 银行 / 小区分别限制每城上限，控制总量，避免地图接口膨胀。

用法：
  # 预览规模（不写库、不联网伪造，真实请求但只统计）
  python scripts/seed_multicity_osm.py --dry-run --cities 广州 --limit 50

  # 正式落库（默认 9 个非深圳城市，每类每城 400 条）
  python scripts/seed_multicity_osm.py

  # Docker 容器内
  docker compose exec backend python scripts/seed_multicity_osm.py

注意：本脚本会真实访问公共 Overpass 镜像，请控制执行频率，不要短时间反复跑。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dotenv import load_dotenv

load_dotenv()

from sqlalchemy.orm import Session  # noqa: E402

from app.core.database import SessionLocal  # noqa: E402
from app.data.cities import DEFAULT_CITY, list_cities, normalize_city_name  # noqa: E402
from app.models.poi import Bank, Community, DataVersion  # noqa: E402
from app.services.search_service import pinyin_forms  # noqa: E402
from app.services.sources import osm_overpass  # noqa: E402


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _collect(db: Session, city: str, category: str, limit: int) -> tuple[int, list[dict]]:
    """真实采集一个城市的一类 POI，返回 (原始条数, 转换后的 POI 列表)。"""
    query = osm_overpass.build_overpass_query(category, normalize_city_name(city),
                                               element_limit=limit)
    # 公共镜像偶发 504 / 断连：重试 2 次，间隔递增，避免一次性失败就丢整个城市
    elements, endpoint, err = [], "", ""
    for attempt in range(3):
        elements, endpoint, err = osm_overpass._fetch_overpass(query, timeout=60.0)
        if not err:
            break
        if attempt < 2:
            wait = 3 * (attempt + 1)
            print(f"    [RETRY {attempt + 1}/2] {city}/{category} {err[:60]}，{wait}s 后重试")
            time.sleep(wait)
    if err:
        print(f"    [WARN] {city}/{category} 采集失败：{err}")
        return 0, []
    seen: set[str] = set()
    pois: list[dict] = []
    for elem in elements:
        poi = osm_overpass.element_to_poi(elem, category, city)
        if not poi or poi["id"] in seen:
            continue
        seen.add(poi["id"])
        pois.append(poi)
        if len(pois) >= limit:
            break
    print(f"    {endpoint.split('/')[2]}：原始 {len(elements)} → 有效 {len(pois)} 条")
    return len(elements), pois


def _version(db: Session, city: str, category: str, count: int) -> int:
    v = DataVersion(
        source="osm", category=category, city=city,
        keyword="赛前多城市预采集（WGS-84→GCJ-02 纠偏）",
        record_count=count, status="done", created_at=_now(),
    )
    db.add(v)
    db.flush()
    return v.id


def _seed_banks(db: Session, city: str, pois: list[dict], version_id: int) -> int:
    existing = set(x[0] for x in db.query(Bank.poi_id).filter(Bank.poi_id.in_([p["id"] for p in pois])).all())
    added = 0
    for p in pois:
        if p["id"] in existing:
            continue
        loc = p["location"].split(",")
        init, full = pinyin_forms(p["name"])
        db.add(Bank(
            poi_id=p["id"], name=p["name"], address=p.get("address") or "",
            province=p.get("pname") or "", city=city, district=p.get("adname") or "",
            lng=float(loc[0]), lat=float(loc[1]),
            bank_type=(p.get("type") or "").split(";")[-1] or "",
            service_type="营业厅", business_hours=p.get("business_hours") or "",
            phone=p.get("tel") or "", tags=[], pinyin_initials=init, pinyin_full=full,
            source="osm", version_id=version_id, is_active=True,
        ))
        added += 1
    db.flush()
    return added


def _seed_communities(db: Session, city: str, pois: list[dict], version_id: int) -> int:
    existing = set(x[0] for x in db.query(Community.poi_id).filter(Community.poi_id.in_([p["id"] for p in pois])).all())
    added = 0
    for p in pois:
        if p["id"] in existing:
            continue
        loc = p["location"].split(",")
        init, full = pinyin_forms(p["name"])
        # OSM 不提供房价 / 建成年代 / 物业费：留空，由估价服务按公开基准预估，
        # 并且 price_origin 不标 crawled/user_verified，绝不冒充真实采集价。
        db.add(Community(
            poi_id=p["id"], name=p["name"], address=p.get("address") or "",
            province=p.get("pname") or "", city=city, district=p.get("adname") or "",
            lng=float(loc[0]), lat=float(loc[1]),
            built_year=None, avg_price=None, price_low=None, price_high=None,
            confidence=None, property_fee=None, facilities=[],
            pinyin_initials=init, pinyin_full=full,
            source="osm", price_origin="", version_id=version_id, is_active=True,
        ))
        added += 1
    db.flush()
    return added


SEED_FILE = os.path.join(os.path.dirname(__file__), "..", "data", "osm_multicity_seed.json")


def _target_cities(cities: list[str] | None) -> list[str]:
    all_cities = [c["name"] for c in list_cities()]
    return cities or [c for c in all_cities if c != DEFAULT_CITY]


def collect_to_file(cities: list[str] | None = None, limit: int = 400,
                    out_file: str = SEED_FILE) -> dict:
    """联网采集真实 OSM POI 并缓存为 JSON（决赛现场无需联网，落库走 import）。"""
    targets = _target_cities(cities)
    all_cities = [c["name"] for c in list_cities()]
    snapshot: dict = {"_meta": {"source": "OpenStreetMap/ODbL", "note": "WGS-84→GCJ-02 已纠偏"}, "cities": {}}
    # 累加合并：逐城导出时保留此前已采集的城市，避免后一次覆盖前一次
    if os.path.exists(out_file):
        try:
            with open(out_file, encoding="utf-8") as f:
                prev = json.load(f)
            snapshot["cities"] = prev.get("cities", {})
        except (OSError, ValueError):
            pass
    result: dict = {"cities": {}}
    for ci, city in enumerate(targets):
        key = normalize_city_name(city)
        if key not in all_cities or key == DEFAULT_CITY:
            continue
        if ci > 0:
            time.sleep(2)
        print(f"\n=== 采集 {key}（每类上限 {limit}）===")
        _, banks = _collect(None, key, "bank", limit)
        time.sleep(2)
        _, comms = _collect(None, key, "community", limit)
        snapshot["cities"][key] = {"bank": banks, "community": comms}
        result["cities"][key] = {"bank_valid": len(banks), "community_valid": len(comms)}
    os.makedirs(os.path.dirname(out_file), exist_ok=True)
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, indent=1)
    result["seed_file"] = out_file
    print(f"\n种子文件已写入：{out_file}")
    return result


def import_from_file(seed_file: str = SEED_FILE) -> dict:
    """从离线种子 JSON 灌库（幂等、无需联网）。"""
    with open(seed_file, encoding="utf-8") as f:
        snapshot = json.load(f)
    result: dict = {"cities": {}, "bank_added": 0, "community_added": 0}
    db = SessionLocal()
    try:
        for city, groups in snapshot["cities"].items():
            banks = groups.get("bank", [])
            comms = groups.get("community", [])
            v_bank = _version(db, city, "bank", len(banks))
            v_com = _version(db, city, "community", len(comms))
            b_add = _seed_banks(db, city, banks, v_bank)
            c_add = _seed_communities(db, city, comms, v_com)
            db.commit()
            result["bank_added"] += b_add
            result["community_added"] += c_add
            result["cities"][city] = {"bank_added": b_add, "community_added": c_add,
                                      "bank_total": len(banks), "community_total": len(comms)}
            print(f"  {city}：银行 +{b_add}/{len(banks)}，小区 +{c_add}/{len(comms)}")
    finally:
        db.close()
    return result


def seed_multicity(cities: list[str] | None = None, limit: int = 400,
                   dry_run: bool = False) -> dict:
    """兼容旧入口：联网采集 + 直接落库（一步到位）。dry_run 只统计不写库。"""
    all_cities = [c["name"] for c in list_cities()]
    targets = cities or [c for c in all_cities if c != DEFAULT_CITY]
    result: dict = {"cities": {}, "bank_added": 0, "community_added": 0, "dry_run": dry_run}
    db = SessionLocal()
    try:
        for ci, city in enumerate(targets):
            key = normalize_city_name(city)
            if key not in all_cities or key == DEFAULT_CITY:
                continue
            if ci > 0:
                time.sleep(2)
            print(f"\n=== {key}（每类上限 {limit}）===")
            _, banks = _collect(db, key, "bank", limit)
            _, comms = _collect(db, key, "community", limit)
            result["cities"][key] = {"bank_valid": len(banks), "community_valid": len(comms)}
            if dry_run:
                continue
            v_bank = _version(db, key, "bank", len(banks))
            v_com = _version(db, key, "community", len(comms))
            b_add = _seed_banks(db, key, banks, v_bank)
            c_add = _seed_communities(db, key, comms, v_com)
            db.commit()
            result["bank_added"] += b_add
            result["community_added"] += c_add
            result["cities"][key]["bank_added"] = b_add
            result["cities"][key]["community_added"] = c_add
            print(f"    落库：银行 +{b_add}，小区 +{c_add}")
    finally:
        db.close()
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description="多城市 OSM 真实 POI 预采集落库（幂等）")
    ap.add_argument("--cities", nargs="*", help="指定城市，默认全部非深圳已登记城市")
    ap.add_argument("--limit", type=int, default=400, help="每城每类POI上限（默认400）")
    ap.add_argument("--dry-run", action="store_true", help="只采集统计，不写库")
    ap.add_argument("--export", action="store_true", help="联网采集并导出离线种子JSON（不写库）")
    ap.add_argument("--import", dest="do_import", action="store_true",
                    help="从离线种子JSON灌库（无需联网、幂等）")
    ap.add_argument("--seed-file", default=SEED_FILE, help="种子JSON路径")
    args = ap.parse_args()

    if args.do_import:
        print("=== 从离线种子灌库（无需联网）===")
        r = import_from_file(args.seed_file)
        print(f"\n总计新增：银行 {r['bank_added']}，小区 {r['community_added']}")
        return
    if args.export:
        print("=== 联网采集并导出离线种子 ===")
        r = collect_to_file(args.cities, args.limit, args.seed_file)
        for city, d in r["cities"].items():
            print(f"  {city}: 银行 {d['bank_valid']} / 小区 {d['community_valid']}")
        return

    r = seed_multicity(args.cities, args.limit, args.dry_run)
    print("\n=== 汇总 ===")
    print(f"模式：{'预览(dry-run)' if r['dry_run'] else '落库'}")
    for city, d in r["cities"].items():
        print(f"  {city}: 银行 {d.get('bank_valid', 0)} / 小区 {d.get('community_valid', 0)}"
              + (f"  [落库 +{d.get('bank_added', 0)}/+{d.get('community_added', 0)}]" if not r["dry_run"] else ""))
    if not r["dry_run"]:
        print(f"总计新增：银行 {r['bank_added']}，小区 {r['community_added']}")


if __name__ == "__main__":
    main()
