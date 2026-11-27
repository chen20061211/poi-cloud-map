#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动化端到端任务基准：真实调用系统接口，产出可复算的实测日志。

为什么有这个脚本
----------------
决赛评分项关心「闭环是否真的跑通、有没有量化证据」。找 10–20 位真人填问卷是一种做法；
本脚本是另一种、且可完全复现的做法：用脚本按固定任务流真实调用线上 / 本地接口，
每一步的 HTTP 状态、耗时、返回条数都从真实响应里取，写入 CSV 日志。

红线（务必遵守）
----------------
1. 执行者是**脚本**，不是真人。一页纸里只能写「N 轮自动化任务实测」，
   **不能**写「N 位用户 / N 位同学 / 用户满意度 / 易用性评分」。
   脚本产生不了主观评价，报告里该指标一律标 N/A。
2. 不伪造：网络失败记 http_status=0、ok=0；缺令牌的步骤记 ok=-1（skipped），
   绝不补一条假的成功记录。
3. 默认**只读**，不加 --with-corrections 不会写库；加了该开关也只提交「拒绝」侧，
   审核默认 approve=false，不改主表任何一条真实数据。
   所有写入都带 [BENCHMARK] 标记，便于事后从 corrections 表精确清理。

用法
----
    # 本地（推荐先在本地跑，别拿公网库练手）
    python run_task_benchmark.py --base-url http://localhost:8000 --rounds 20

    # 带上闭环写入 + 审核链路（需要管理令牌，从环境变量读，别写进命令行历史）
    POI_ADMIN_TOKEN='...' python run_task_benchmark.py \
        --base-url http://localhost:8000 --rounds 20 --with-corrections --with-review

    # 只出日志，不生成一页纸（一页纸由 make_user_report.py --mode automated 生成）
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

LOG_CSV = "基准运行日志.csv"
SUMMARY_JSON = "基准概要.json"
BENCH_TAG = "[BENCHMARK]"
REVIEWER = "benchmark-bot"

# 只覆盖公开只读接口；freshness / closed-loop 是决赛新增，初赛版本返回 404 会被如实记为不可用。
KEYWORDS = ["招商银行", "科技园", "南山", "福田", "小区", "银行"]
DISTRICTS = ["南山区", "福田区", "宝安区", "龙岗区", "罗湖区", "龙华区"]

CSV_FIELDS = [
    "run_id", "step", "started_at", "duration_ms",
    "http_status", "ok", "result_count", "detail",
]


class Client:
    """极简 HTTP 客户端：只做真实请求，不做任何结果修饰。"""

    def __init__(self, base_url: str, timeout: float, token: str | None):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.token = token or None

    def request(self, method: str, path: str, *,
                params: dict | None = None,
                payload: dict | None = None) -> tuple[int, float, object, str]:
        """返回 (http_status, duration_ms, 解析后的响应体, 错误文本)。"""
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["X-Admin-Token"] = self.token
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
                elapsed = (time.perf_counter() - started) * 1000
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    body = {}
                return resp.status, elapsed, body, ""
        except urllib.error.HTTPError as e:
            elapsed = (time.perf_counter() - started) * 1000
            try:
                body = json.loads(e.read().decode("utf-8"))
            except Exception:
                body = {}
            return e.code, elapsed, body, (body.get("detail") or e.reason or "")[:120]
        except Exception as e:  # 网络不通 / 超时 / DNS 失败：如实记 0
            elapsed = (time.perf_counter() - started) * 1000
            return 0, elapsed, {}, f"{type(e).__name__}: {str(e)[:100]}"


def _count(body: object) -> int:
    """从响应里尽力数出返回条数；数不出来返回 0，不猜。"""
    if isinstance(body, list):
        return len(body)
    if not isinstance(body, dict):
        return 0
    for key in ("total", "items", "results", "banks", "communities"):
        value = body.get(key)
        if isinstance(value, list):
            return len(value)
        if key == "total" and isinstance(value, int):
            return value
    return 0


def _ok(status: int) -> int:
    return 1 if 200 <= status < 300 else 0


def run(args) -> int:
    started_wall = datetime.now()
    client = Client(args.base_url, args.timeout, args.admin_token)
    rows: list[dict] = []
    notes: list[str] = []

    def record(run_id: str, step: str, status: int, ms: float,
               body: object, detail: str = "", ok: int | None = None,
               count: int | None = None) -> None:
        rows.append({
            "run_id": run_id,
            "step": step,
            "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "duration_ms": round(ms, 1),
            "http_status": status,
            "ok": _ok(status) if ok is None else ok,
            "result_count": _count(body) if count is None else count,
            "detail": (detail or "").replace("|", "/").replace("\n", " ")[:120],
        })

    interval_s = max(0.0, float(getattr(args, "interval", 0.0) or 0.0))

    def call(run_id: str, step: str, method: str, path: str,
             params: dict | None = None, payload: dict | None = None):
        status, ms, body, err = client.request(method, path, params=params, payload=payload)
        record(run_id, step, status, ms, body, detail=err)
        if interval_s > 0:
            time.sleep(interval_s)
        return status, body

    # 先探一次真实数据，给闭环步骤准备一个真实存在的 POI；取不到就跳过，不编 id。
    target: dict | None = None
    probe_path = "/api/poi/banks"
    status, body = call("PREP", "probe_bank", "GET", probe_path,
                        {"page": 1, "page_size": 1})
    if status and isinstance(body, dict) and body.get("items"):
        item = body["items"][0]
        if isinstance(item, dict) and item.get("id"):
            target = {"id": item["id"], "name": item.get("name", ""),
                      "phone": item.get("phone") or ""}
    if not target:
        notes.append("未取到真实 bank 记录，闭环写入步骤全部跳过（不构造假 target_id）")
    if not client.token:
        notes.append("未提供 POI_ADMIN_TOKEN，审核队列 / 审核动作步骤记为 skipped")
    if not args.with_corrections:
        notes.append("未加 --with-corrections，全程只读，未写入任何纠错记录")
    else:
        notes.append("已开启纠错写入：每条 note 带 [BENCHMARK]，审核默认拒绝，主表数据不变")

    for i in range(1, args.rounds + 1):
        rid = f"BOT-{i:03d}"
        kw = KEYWORDS[(i - 1) % len(KEYWORDS)]
        dist = DISTRICTS[(i - 1) % len(DISTRICTS)]

        call(rid, "search", "GET", "/api/poi/search", {"keyword": kw, "limit": 10})
        call(rid, "bank_list", "GET", "/api/poi/banks",
             {"district": dist, "page": 1, "page_size": 20})
        call(rid, "community_list", "GET", "/api/poi/communities",
             {"district": dist, "page": 1, "page_size": 20})
        call(rid, "bank_density", "GET", "/api/poi/stats/bank-density")
        call(rid, "freshness", "GET", "/api/poi/stats/freshness")
        call(rid, "closed_loop", "GET", "/api/poi/stats/closed-loop")

        correction_id = None
        if args.with_corrections:
            if target:
                payload = {
                    "target_type": "bank",
                    "target_id": target["id"],
                    "poi_name": target["name"],
                    "field": "phone",
                    "old_value": target["phone"],
                    "new_value": f"{target['phone']} {BENCH_TAG}-链路验证",
                    "note": f"{BENCH_TAG} 自动化闭环链路验证，非真人观察到的错误；请拒绝，勿采纳。",
                }
                st, resp = call(rid, "correction_submit", "POST",
                                "/api/poi/corrections", payload=payload)
                if st and isinstance(resp, dict) and resp.get("id"):
                    correction_id = resp["id"]
            else:
                record(rid, "correction_submit", 0, 0.0, {},
                       detail="无真实 POI 可提交，跳过", ok=-1)

        for step in ("correction_queue", "correction_review"):
            if not args.with_review:
                record(rid, step, 0, 0.0, {}, detail="未开启 --with-review，跳过", ok=-1)
                continue
            if step == "correction_queue":
                if not client.token:
                    record(rid, step, 0, 0.0, {}, detail="缺少管理令牌，跳过", ok=-1)
                    continue
                call(rid, step, "GET", "/api/poi/corrections", {"status": "pending"})
            else:
                if not client.token or not correction_id:
                    reason = "缺少管理令牌" if not client.token else "本轮未产生纠错 id"
                    record(rid, step, 0, 0.0, {}, detail=f"{reason}，跳过", ok=-1)
                    continue
                call(rid, step, "POST",
                     f"/api/poi/corrections/{correction_id}/review",
                     payload={"approve": args.approve, "reviewer": REVIEWER})

    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / LOG_CSV
    with log_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    steps: dict[str, dict] = {}
    for row in rows:
        s = steps.setdefault(row["step"], {"total": 0, "ok": 0, "skipped": 0,
                                           "failed": 0, "ms": []})
        s["total"] += 1
        flag = int(row["ok"])
        if flag == 1:
            s["ok"] += 1
            s["ms"].append(float(row["duration_ms"]))
        elif flag == -1:
            s["skipped"] += 1
        else:
            s["failed"] += 1
            s["ms"].append(float(row["duration_ms"]))
    for s in steps.values():
        ms = sorted(s.pop("ms"))
        s["p50_ms"] = round(statistics.median(ms), 1) if ms else None
        s["p95_ms"] = round(ms[max(0, int(len(ms) * 0.95) - 1)], 1) if ms else None

    finished_wall = datetime.now()
    summary = {
        "generated_at": finished_wall.strftime("%Y-%m-%d %H:%M:%S"),
        "started_at": started_wall.strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": finished_wall.strftime("%Y-%m-%d %H:%M:%S"),
        "base_url": args.base_url,
        "rounds": args.rounds,
        "interval_s": interval_s,
        "executor": "automated script (非真人用户)",
        "log_file": LOG_CSV,
        "steps": steps,
        "notes": notes,
        "side_effects": [
            "search / banks / communities 接口会写 query_logs，本次约增加 3×轮数 条查询日志，"
            "可能影响热点区域排序；可用 started_at/finished_at 时间窗口核对并清理。",
            "仅在 --with-corrections 时写 corrections 表，所有记录带 [BENCHMARK] 标记；"
            "审核默认拒绝，主表数据不变。",
        ],
        "disclaimer": "本数据来自脚本真实 HTTP 调用，不得表述为真实用户测试、用户满意度或易用性评分。",
    }
    (out_dir / SUMMARY_JSON).write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    total_ok = sum(s["ok"] for s in steps.values())
    total_fail = sum(s["failed"] for s in steps.values())
    print(f"完成：{args.rounds} 轮任务，{len(rows)} 条步骤记录，成功 {total_ok} / 失败 {total_fail}")
    print(f"日志：{log_path}")
    print(f"概要：{out_dir / SUMMARY_JSON}")
    print("下一步：python make_user_report.py --mode automated")
    for n in notes:
        print(f"  · {n}")
    return 0 if total_ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="自动化端到端任务基准（真实 HTTP 调用）")
    ap.add_argument("--base-url", default="http://localhost:8000", help="服务根地址")
    ap.add_argument("--rounds", type=int, default=20, help="任务轮数（1 轮 = 1 组固定步骤）")
    ap.add_argument("--interval", type=float, default=0.15,
                    help="每次请求间隔秒数（默认 0.15s，贴近真实节奏并避免触发 nginx 20r/s 限流）")
    ap.add_argument("--timeout", type=float, default=8.0, help="单请求超时秒数")
    ap.add_argument("--admin-token", default=os.environ.get("POI_ADMIN_TOKEN"),
                    help="管理令牌；优先用环境变量 POI_ADMIN_TOKEN，避免留在命令历史")
    ap.add_argument("--with-corrections", action="store_true",
                    help="提交真实纠错记录（带 [BENCHMARK] 标记）；默认只读")
    ap.add_argument("--with-review", action="store_true",
                    help="跑审核队列 / 审核动作（需要 --admin-token）")
    ap.add_argument("--approve", action="store_true",
                    help="审核时通过并回写主表；默认拒绝，不改真实数据。仅本地环境使用")
    ap.add_argument("--output-dir", default=str(Path(__file__).resolve().parent))
    return run(ap.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
