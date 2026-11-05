"""补齐小区「周边配套」字段（facilities）。

背景：高德 place/text 只返回 POI 点本身，不返回周边配套；赛题 1.1 要求小区
记录包含周边配套（地铁 / 公交 / 学校 / 医院 / 商业）。本脚本用官方
「周边搜索」接口 place/around，以小区坐标为中心做 1km 圆形检索，按类别归类后
写入 communities.facilities（JSONB 列表）。

合规：官方 Web 服务 API，非网页爬虫；带限流间隔，可断点续跑。

用法：
  # 全量补齐（约 2000 次调用，按 0.35s 间隔约 12 分钟）
  docker compose exec backend python scripts/fill_community_facilities.py

  # 先小批量试跑，确认配额与分类效果
  docker compose exec backend python scripts/fill_community_facilities.py --limit 50

  # 调整半径 / 间隔
  ... --radius 1500 --sleep 0.5

配额说明：高德 Web 服务 API 按接口独立计日配额，周边搜索超额后当日不再可用。
脚本遇到配额错误码会立即熔断，已完成的部分已提交；次日重跑即可续上
（只处理 facilities 为空的小区）。配额紧张时用 --district 按区县分批执行。
"""
import argparse
import os
import re
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dotenv import load_dotenv

load_dotenv()

import httpx  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.models.poi import Community, DataVersion  # noqa: E402

AMAP_AROUND_URL = "https://restapi.amap.com/v3/place/around"

# 高德周边搜索一次最多返回 25 条。若把交通和配套混在一个请求里，
# 最近 25 条会被地铁出入口占满，学校/医院/商场根本排不进来，
# 因此拆成两批请求：交通一批、生活配套一批。
REQUEST_GROUPS = [
    ("150500|150700", ("地铁站", "公交站")),          # 交通设施
    ("141200|090100|060101|060400", ("学校", "医院", "购物中心", "超市")),
]

# 归类规则：(展示名, 命中关键词)。按顺序匹配，先命中先归类，避免
# 「购物中心」被更宽泛的「商场」规则抢先。
CATEGORIES = [
    ("地铁站", ("地铁站", "轻轨站")),
    ("公交站", ("公交车站", "公交站")),
    ("学校", ("学校", "小学", "中学", "幼儿园", "高等院校")),
    ("医院", ("医院", "诊所", "卫生院", "急救")),
    ("购物中心", ("购物中心", "商场")),
    ("超市", ("超市", "超级市场", "便利店", "便民商店")),
]

# 高德会把医院电梯、停车场入口这类附属设施也当成 POI 返回，按名称过滤掉
NOISE_WORDS = ("电梯", "停车场", "停车库", "洗手间", "卫生间", "出入口", "大门", "侧门")

# 日配额耗尽类错误码：当日不可恢复，遇到立即停止
QUOTA_INFOCodes = {"10003", "10044", "10045"}
# 短时 QPS 超限：稍等即可恢复，退避重试而不是熔断
QPS_INFOCode = "10021"


def _classify(type_text: str) -> str | None:
    """按高德 type 文本归类到展示名。"""
    for label, keywords in CATEGORIES:
        if any(k in type_text for k in keywords):
            return label
    return None


def _normalize_name(name: str) -> str:
    """地铁站会返回「福田地铁站19号口」这类出入口，去掉末尾编号。"""
    return re.sub(r"\d+号口$", "", (name or "").strip())[:40]


def _request_page(client: httpx.Client, lng: float, lat: float, types: str,
                  radius: int, retries: int = 4) -> tuple[dict | None, str]:
    """发一次周边搜索请求，QPS 超限时指数退避重试。

    返回 (data, error)。error 为日配额类错误时上层应熔断，QPS 类已内部重试。
    """
    params = {
        "key": settings.AMAP_KEY,
        "location": f"{lng},{lat}",
        "types": types,
        "radius": radius,
        "offset": 25,
        "page": 1,
        "sortrule": "distance",
        "extensions": "base",
    }
    for attempt in range(retries + 1):
        try:
            resp = client.get(AMAP_AROUND_URL, params=params, timeout=15.0)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:  # noqa: BLE001
            if attempt < retries:
                time.sleep(1.0 * (2 ** attempt))
                continue
            return None, f"请求失败: {e}"

        if data.get("status") == "1":
            return data, ""

        infocode = str(data.get("infocode", ""))
        # 短时 QPS 超限：退避后重试，不当作致命错误
        if infocode == QPS_INFOCode and attempt < retries:
            wait = 1.0 * (2 ** attempt)
            print(f"    触发 QPS 限流，{wait:.0f}s 后重试", flush=True)
            time.sleep(wait)
            continue

        return None, f"{data.get('info')} (infocode={infocode})"
    return None, "重试次数已用尽"


def _fetch_facilities(client: httpx.Client, lng: float, lat: float,
                     radius: int) -> tuple[list[dict], str]:
    """抓取单个小区周边配套，返回 (facilities, error)。

    分成交通 / 配套两批请求，每类只保留最近的一个，最多 6 条。
    """
    picked: dict[str, dict] = {}
    for types, labels in REQUEST_GROUPS:
        data, err = _request_page(client, lng, lat, types, radius)
        if err:
            return [], err

        for poi in data.get("pois") or []:
            label = _classify(poi.get("type", "") or "")
            # 只收本批次负责的类别，且每类只留最近的（结果按距离升序）
            if not label or label not in labels or label in picked:
                continue
            name = _normalize_name(poi.get("name") or "")
            if not name or any(w in name for w in NOISE_WORDS):
                continue
            picked[label] = {
                "type": label,
                "name": name,
                "distance": int(float(poi.get("distance") or 0)),
            }
        time.sleep(0.3)  # 同小区两批请求间的间隔
    return list(picked.values()), ""


def main():
    parser = argparse.ArgumentParser(description="补齐小区周边配套")
    parser.add_argument("--limit", type=int, default=0, help="最多处理多少个小区，0 表示全部")
    parser.add_argument("--district", default="", help="只处理指定区县，如「南山区」，便于按配额分批跑")
    parser.add_argument("--radius", type=int, default=1000, help="检索半径（米），默认 1000")
    parser.add_argument("--sleep", type=float, default=0.6, help="每次请求间隔（秒），默认 0.6")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        # 只处理还没有配套数据的小区，天然支持断点续跑
        q = db.query(Community).filter(
            (Community.facilities.is_(None)) | (Community.facilities == [])
        )
        if args.district:
            q = q.filter(Community.district == args.district)
        if args.limit > 0:
            q = q.limit(args.limit)
        targets = q.all()

        if not targets:
            scope = f"{args.district} " if args.district else ""
            print(f"没有需要补齐的小区（{scope}facilities 均已有值，或配额已跑完）")
            return

        print(f"待补齐 {len(targets)} 个小区，半径 {args.radius}m，间隔 {args.sleep}s")
        done = 0
        failed = 0
        quota_hit = ""
        start = time.time()

        with httpx.Client() as client:
            for idx, c in enumerate(targets, 1):
                if not c.lng or not c.lat:
                    failed += 1
                    continue

                facilities, err = _fetch_facilities(client, c.lng, c.lat, args.radius)
                if err:
                    failed += 1
                    # 配额类错误直接中断，已完成的部分已提交
                    code = err.rsplit("infocode=", 1)[-1].rstrip(")") if "infocode=" in err else ""
                    if code in QUOTA_INFOCodes:
                        quota_hit = err
                        print(f"\n⚠️ 触发配额/频次限制，已停止：{err}")
                        break
                else:
                    c.facilities = facilities
                    c.updated_at = datetime.utcnow()
                    done += 1

                if idx % 20 == 0:
                    db.commit()
                    elapsed = time.time() - start
                    eta = elapsed / idx * (len(targets) - idx)
                    print(f"  进度 {idx}/{len(targets)} 成功 {done} 失败 {failed} "
                          f"预计剩余 {int(eta)}s", flush=True)

                time.sleep(args.sleep)

        db.commit()

        version = DataVersion(
            source="amap",
            category="community",
            city="深圳",
            keyword=f"周边配套 place/around r={args.radius}",
            record_count=done,
            status="done" if not quota_hit else "partial",
            detail={
                "method": "amap place/around",
                "radius": args.radius,
                "failed": failed,
                "quota_hit": quota_hit,
            },
        )
        db.add(version)
        db.commit()

        print(f"\n✅ 完成：成功 {done} 个，失败/跳过 {failed} 个")
        if quota_hit:
            print(f"  因配额中断，剩余小区次日重跑即可续上（已跳过已有数据的小区）")
        avg_cnt = (
            sum(len(c.facilities or []) for c in targets if c.facilities) / done
            if done else 0
        )
        print(f"  平均每小区配套 {avg_cnt:.1f} 类，版本记录 data_versions.id={version.id}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
