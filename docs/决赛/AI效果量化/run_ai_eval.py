"""AI 效果量化测评：同一套标注集，分别跑「规则引擎」与「大模型」两种解析。

为什么要单独做这件事
--------------------
答辩一定会被问「你这个 AI 到底有多准」。功能演示只能证明「它跑得起来」，
证明不了「它稳定」。这里用一份人工标注的句子集合做回归：
每条句子的人工标准答案（intent / 区县 / 银行 / 价格区间 / 建成年代 /
关键词 / 排序）写在 ``标注集_64条.jsonl`` 里，脚本逐条比对。

口径声明（数字对外说的时候必须带上）
----------------------------------
1. 标注集是**我们自己写的**，覆盖真实用户常见的 7 类句式；它是回归集，
   不是第三方权威测试集，结论只说「在我们这套句式上的表现」。
2. ``limit``（返回条数）不参与比对：规则引擎固定 10 条，比它没有意义。
   价格按元/㎡ 比对，容差 1 元；「6万左右」按 ±10% 落区间，与引擎同口径。
3. 规则引擎完全离线：只用词表 + 正则，不联网、不读库；
   ``--engine llm`` 才会真的调 ``LLM_BASE_URL``（需要 Key，按次计费）。
4. 没有 Key 时脚本**不会**给出任何大模型数字，也不会拿规则数字顶替——
   宁可空着，也不编。

用法
----
    cd docs/决赛/AI效果量化
    python run_ai_eval.py --engine rules                  # 离线，随时可跑
    python run_ai_eval.py --engine llm --api-key sk-xxx   # 真实调用大模型
    python run_ai_eval.py --engine both --api-key sk-xxx  # 两边一起，出对照表

产物：``评测结果_<engine>.json``（逐条命中情况 + 汇总指标，供复核）。
"""
import argparse
import json
import os
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]                     # docs/决赛/AI效果量化 → 仓库根
sys.path.insert(0, str(ROOT / "backend"))

from app.services import ask_service as ask  # noqa: E402

DATASET = HERE / "标注集_64条.jsonl"

# 参与比对的字段。limit 不比对（见文件头口径声明第 2 条）。
FIELDS = ("intent", "district", "bank_type", "keyword", "sort_by", "order",
          "price_min", "price_max", "year_min", "year_max")
# 「关键可执行条件」：决定查哪张表、查哪个区、哪个价格带、哪个年代带。
KEY_FIELDS = ("intent", "district", "price_min", "price_max", "year_min", "year_max")
FIELD_LABELS = {
    "intent": "意图(银行/小区)",
    "district": "区县",
    "bank_type": "银行",
    "keyword": "关键词",
    "sort_by": "排序字段",
    "order": "升降序",
    "price_min": "均价下限",
    "price_max": "均价上限",
    "year_min": "年代下限",
    "year_max": "年代上限",
}


def _eq(field: str, a, b) -> bool:
    """单个字段是否一致：数值容差 1，空值（None / 空串）互相等价。"""
    def norm(v):
        if v is None or v == "":
            return None
        return v

    a, b = norm(a), norm(b)
    if a is None and b is None:
        return True
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= 1.0
    return str(a) == str(b)


def compare(got: dict, expect: dict) -> list[str]:
    """返回不一致的字段列表。

    特例：``order``（升/降序）只在真的指定了 ``sort_by`` 时才有意义。
    两边都没指定排序字段时，一边 asc、一边空，只是默认值写不写的差别，
    不是解析错误，按「无意义」跳过——否则 62 条里 50 条都会被这一项冤枉。
    """
    miss = []
    for f in FIELDS:
        if f == "order" and not got.get("sort_by") and not expect.get("sort_by"):
            continue
        if not _eq(f, got.get(f), expect.get(f)):
            miss.append(f)
    return miss


def load_dataset() -> list[dict]:
    rows = []
    with DATASET.open(encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise SystemExit(f"标注集第 {lineno} 行不是合法 JSON：{e}")
    if not rows:
        raise SystemExit("标注集为空")
    return rows


def plan_of(result: dict, notes: list[str]) -> dict:
    """把解析结果摊平成仅含比对字段的 dict（None 值保留，便于逐字段核对）。"""
    out = {}
    for f in FIELDS:
        out[f] = getattr(result, f, None)
    return out


def parse_rules(query: str) -> tuple[dict, bool, float, str]:
    """规则引擎：纯本地，返回 (条件, 是否兜底, 耗时ms, 备注)。"""
    t0 = time.perf_counter()
    notes: list[str] = []
    text = ask._norm_text(query)
    plan = ask._normalize(ask._rules_plan(text, notes), notes)
    fallback = not ask._has_condition(plan)
    return plan_of(plan, notes), fallback, (time.perf_counter() - t0) * 1000, "；".join(notes)


def parse_llm(query: str) -> tuple[dict, bool, float, str]:
    """大模型：一次真实 HTTP 调用；校验不过就用规则结果顶上并记备注。"""
    t0 = time.perf_counter()
    notes: list[str] = []
    text = ask._norm_text(query)
    used = "llm"
    try:
        raw = ask._llm_parse(text)
        if not raw:
            raise ValueError("模型返回空内容或非 JSON")
        plan = ask._normalize(ask.AskPlan.model_validate(raw), notes)
    except Exception as e:  # noqa: BLE001 - 单条失败不能中断整轮评测
        used = "rules(降级)"
        notes.append(f"模型解析失败：{e}")
        plan = ask._normalize(ask._rules_plan(text, notes), notes)
    fallback = not ask._has_condition(plan)
    return plan_of(plan, notes), fallback, (time.perf_counter() - t0) * 1000, f"[{used}]" + "；".join(notes)


def evaluate(rows: list[dict], engine: str) -> dict:
    """逐条比对并汇总。返回可直接写入 JSON 的结构。"""
    parser = parse_rules if engine == "rules" else parse_llm
    details = []
    field_hits = {f: 0 for f in FIELDS}
    exact = key = fb_hit = 0
    latencies = []

    for row in rows:
        expect = {f: row.get("expect", {}).get(f) for f in FIELDS}
        got, fallback, ms, note = parser(row["query"])
        latencies.append(ms)

        miss = compare(got, expect)
        hit_all = not miss
        hit_key = all(_eq(f, got.get(f), expect.get(f)) for f in KEY_FIELDS)
        expect_fb = bool(row.get("fallback"))
        fb_ok = fallback == expect_fb
        for f in FIELDS:
            if f not in miss:
                field_hits[f] += 1
        exact += hit_all
        key += hit_key
        fb_hit += fb_ok
        details.append({
            "id": row["id"], "tag": row.get("tag", ""), "query": row["query"],
            "got": got, "expect": expect,
            "miss_fields": miss, "exact": hit_all, "key_ok": hit_key,
            "fallback": fallback, "fallback_ok": fb_ok,
            "latency_ms": round(ms, 2), "note": note,
        })

    n = len(rows)
    ordered = sorted(latencies)
    # P95 用最近秩法取样本点：样本量只有几十条，插值出来的「P95」没有意义
    p95_pos = int(round(0.95 * (n - 1)))
    p95_index = min(n - 1, max(0, p95_pos))
    return {
        "engine": engine,
        "dataset": f"{DATASET.name}",
        "sample_count": n,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "metrics": {
            "exact_match_rate": round(exact / n, 4),
            "key_condition_rate": round(key / n, 4),
            "fallback_accuracy": round(fb_hit / n, 4),
            "field_accuracy": {f: round(field_hits[f] / n, 4) for f in FIELDS},
            "latency_ms": {
                "avg": round(statistics.fmean(latencies), 2),
                "p50": round(statistics.median(latencies), 2),
                "p95": round(ordered[p95_index], 2),
                "max": round(max(latencies), 2),
            },
            "degraded_count": sum(1 for d in details if "降级" in d["note"]),
            "fallback_count": sum(1 for d in details if d["fallback"]),
        },
        "details": details,
    }


def render_table(results: list[dict]) -> str:
    """把结果渲染成 Markdown 表，直接可粘进一页纸。"""
    lines = []
    heads = " | ".join(["指标"] + [r["engine"] for r in results])
    lines.append(f"| {heads} |")
    lines.append("|" + "---|" * (len(results) + 1))

    def row(name, fn):
        lines.append(f"| {name} | " + " | ".join(fn(r) for r in results) + " |")

    row("样本数", lambda r: str(r["sample_count"]))
    row("完全一致率（10 字段全对）", lambda r: f"{r['metrics']['exact_match_rate']:.1%}")
    row("关键条件一致率（意图+区县+价格+年代）",
        lambda r: f"{r['metrics']['key_condition_rate']:.1%}")
    row("兜底判定一致率", lambda r: f"{r['metrics']['fallback_accuracy']:.1%}")
    row("平均解析耗时", lambda r: f"{r['metrics']['latency_ms']['avg']} ms")
    row("P95 解析耗时", lambda r: f"{r['metrics']['latency_ms']['p95']} ms")
    row("失败/降级条数", lambda r: str(r["metrics"]["degraded_count"]))
    row("触发关键词兜底条数", lambda r: str(r["metrics"]["fallback_count"]))
    for f in FIELDS:
        row(f"　{FIELD_LABELS[f]}", lambda r, f=f: f"{r['metrics']['field_accuracy'][f]:.1%}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="一句话查效果量化测评")
    ap.add_argument("--engine", choices=("rules", "llm", "both"), default="rules")
    ap.add_argument("--api-key", default=os.environ.get("LLM_API_KEY", ""),
                    help="大模型 Key；不传则只跑 rules，绝不伪造 llm 数字")
    ap.add_argument("--base-url", default="", help="覆盖 LLM_BASE_URL，便于换网关")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条，便于快速冒烟")
    args = ap.parse_args()

    rows = load_dataset()
    if args.limit > 0:
        rows = rows[: args.limit]

    engines = ["rules"] if args.engine == "rules" else [args.engine]
    if args.engine == "both":
        engines = ["rules", "llm"]

    if "llm" in engines:
        if not args.api_key:
            print("✗ 请求了 llm 评测但没有提供 Key：\n"
                  "  加 --api-key sk-xxx，或先 export LLM_API_KEY=sk-xxx\n"
                  "  没有 Key 就不该出现任何大模型数字，本脚本不会用规则结果顶替。",
                  file=sys.stderr)
            return 2
        from app.core.config import settings
        settings.LLM_API_KEY = args.api_key
        if args.base_url:
            settings.LLM_BASE_URL = args.base_url

    results = []
    for engine in engines:
        print(f"→ 正在评测：{engine}（{len(rows)} 条）…", file=sys.stderr)
        res = evaluate(rows, engine)
        results.append(res)
        out = HERE / f"评测结果_{engine}.json"
        out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  已写入 {out.name}", file=sys.stderr)

    print()
    print(render_table(results))
    print()
    for r in results:
        m = r["metrics"]
        print(f"[{r['engine']}] 完全一致 {m['exact_match_rate']:.1%} · "
              f"关键条件 {m['key_condition_rate']:.1%} · "
              f"兜底判定 {m['fallback_accuracy']:.1%} · "
              f"平均 {m['latency_ms']['avg']}ms")
    print()
    print("错例（前 10 条，供人工复核）：")
    shown = 0
    for r in results:
        for d in r["details"]:
            if not d["exact"] and shown < 10:
                print(f"  [{r['engine']}] {d['id']} {d['query']} → 偏差字段 "
                      f"{d['miss_fields']}；got={ {k: v for k, v in d['got'].items() if v} }")
                shown += 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
