#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成决赛「一页量化数据」Markdown（纯标准库、离线、不联网）。

三种模式，对应三种**不能混用**的证据来源：

    # A 真人回收表（默认；没回收到数据就明确写「不得用于答辩」）
    python make_user_report.py

    # B 自动化任务基准（脚本真实打接口，不找人也能交；执行者是脚本，不是用户）
    python make_user_report.py --mode automated --target-rounds 20

    # C 排版演练样例（数字是编的，通篇水印，只能看版式，禁止进答辩材料）
    python make_user_report.py --mode demo

设计原则（决赛材料红线）：
- **不伪造**：没有数据时指标一律写「0（待收集）」，页首明确「不得用于答辩」；
  只有 demo 模式会写示例数字，且强制水印 + 独立输出文件，绝不覆盖正式一页纸；
- **不混口径**：automated 模式绝不输出「参与人数 / 易用性评分」，因为脚本产生不了主观评价；
- **可复算**：每个指标带口径，任何人拿 CSV 重跑都能得到同一结果；
- **可核对**：示例行（participant_id 以 EXAMPLE 开头）自动忽略并注明忽略了几行。
"""
from __future__ import annotations

import argparse
import csv
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path

CORRECTIONS_CSV = "回收表_纠错.csv"
EXPERIENCE_CSV = "回收表_体验.csv"
BENCHMARK_CSV = "基准运行日志.csv"
DEFAULT_OUTPUT = "真实使用数据_一页纸.md"
AUTOMATED_OUTPUT = "自动化任务基准_一页纸.md"
DEMO_OUTPUT = "样例_一页纸.md"
PROTECTED_OUTPUTS = {DEFAULT_OUTPUT, AUTOMATED_OUTPUT}

YES = {"是", "yes", "y", "true", "1"}
APPROVED = {"approved", "通过", "yes"}
REJECTED = {"rejected", "拒绝", "no"}
EMPTY_STUCK = {"", "无", "无卡点", "没有", "无。", "否", "none", "-"}
DT_FORMATS = (
    "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d",
)


def read_csv(path: Path) -> tuple[list[dict], int]:
    """读回收表；返回有效行与忽略行数（空行 / 注释行 / EXAMPLE 示例行）。"""
    if not path.exists():
        return [], 0
    # utf-8-sig 同时兼容 Excel 另存的带 BOM 文件与普通 UTF-8
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        raw = list(csv.DictReader(f))
    rows, skipped = [], 0
    for item in raw:
        clean = {k: (v or "").strip() for k, v in item.items() if k}
        pid = clean.get("participant_id", "")
        if not pid or pid.startswith("#") or pid.upper().startswith("EXAMPLE"):
            skipped += 1
            continue
        rows.append(clean)
    return rows, skipped


def parse_dt(text: str) -> datetime | None:
    for fmt in DT_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except (ValueError, TypeError):
            continue
    return None


def pct(n: int, d: int) -> str:
    return "—" if not d else f"{n / d * 100:.1f}%"


def num(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def cell(text: str) -> str:
    """防止回收文本里的竖线破坏 Markdown 表格。"""
    return str(text or "").replace("|", "\\|").replace("\n", " ")[:60]


def build_report(directory: Path, target_people: int, target_corrections: int) -> str:
    corr, skipped_c = read_csv(directory / CORRECTIONS_CSV)
    exp, skipped_e = read_csv(directory / EXPERIENCE_CSV)

    people = {r["participant_id"] for r in corr if r.get("participant_id")}
    people |= {r["participant_id"] for r in exp if r.get("participant_id")}
    n_people, n_corr, n_exp = len(people), len(corr), len(exp)

    real_rows = [r for r in corr if r.get("is_real_observation", "").lower() in YES]
    approved = [r for r in corr if r.get("status", "").lower() in APPROVED]
    rejected = [r for r in corr if r.get("status", "").lower() in REJECTED]
    reviewed = approved + rejected
    pending = n_corr - len(reviewed)

    durations: list[float] = []
    for r in reviewed:
        start, end = parse_dt(r.get("submitted_at", "")), parse_dt(r.get("reviewed_at", ""))
        if start and end and end >= start:
            durations.append((end - start).total_seconds() / 60)
    avg_min = statistics.mean(durations) if durations else None
    median_min = statistics.median(durations) if durations else None

    fields = Counter(r.get("field", "") or "未填写" for r in corr)
    targets = Counter(r.get("target_type", "") or "未填写" for r in corr)

    seconds = [float(r["seconds_spent"]) for r in exp
               if _is_number(r.get("seconds_spent", ""))]
    scores = [float(r["ease_score"]) for r in exp
              if _is_number(r.get("ease_score", ""))]
    success = sum(1 for r in exp if r.get("query_success", "").lower() in YES)
    stuck = Counter(cell(r.get("stuck_step", "")) for r in exp
                    if r.get("stuck_step", "").strip().lower() not in EMPTY_STUCK)

    ready = n_people >= target_people and n_corr >= target_corrections and n_corr > 0
    if n_corr == 0:
        banner = ("> ⚠️ **尚未回收任何纠错数据，本页不得用于答辩。** "
                  "请先按 `README.md` 完成真实用户测试，再重跑本脚本。")
    elif not ready:
        banner = (f"> ⚠️ **样本未达目标**（还差 {max(0, target_people - n_people)} 人 / "
                  f"{max(0, target_corrections - n_corr)} 条），本页仅作过程记录，"
                  "答辩请勿当作最终结论引用。")
    else:
        banner = ("> ✅ 样本达到预设目标（"
                  f"{n_people} 人 / {n_corr} 条）。数字由两份回收表实时算出，可用于答辩与文档。")

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        "# POI 云图 · 真实用户使用数据（一页纸）",
        "",
        banner,
        "",
        f"> 生成时间：{now}　|　数据来源：`{CORRECTIONS_CSV}` + `{EXPERIENCE_CSV}`　|　"
        f"生成方式：`python make_user_report.py`（离线，不联网、不读数据库）",
        f"> 已忽略示例/空行：纠错表 {skipped_c} 行、体验表 {skipped_e} 行。",
        "> **数据来源声明**：本页只统计真人回收表。若未组织真人测试，请改用 "
        "`--mode automated` 产出「自动化任务基准」一页纸，两套口径不得混用，"
        "也不得用演示样例数字填写本表。",
        "",
        "## 1. 三句话结论",
        "",
        f"1. 本次共 **{n_people} 位**真实参与者，提交了 **{n_corr} 条**纠错，"
        f"其中 **{len(real_rows)} 条**标注为基于真实观察，其余为演示/自测样本，单独计数不混入。",
        f"2. 审核完成 **{len(reviewed)} 条**（通过 {len(approved)} / 拒绝 {len(rejected)} / 待审 {pending}），"
        f"审核通过率 **{pct(len(approved), len(reviewed))}**，整体采纳率 **{pct(len(approved), n_corr)}**；"
        f"有时间戳的 {len(durations)} 条平均处理时长 **{num(avg_min)} 分钟**（中位数 {num(median_min)} 分钟）。",
        f"3. 收到 **{n_exp} 份**可用性反馈，查询成功 {success} 人，"
        f"平均耗时 **{num(statistics.mean(seconds) if seconds else None, 0)} 秒**，"
        f"易用性均分 **{num(statistics.mean(scores) if scores else None, 2)}/5**；"
        + (f"反馈最多的卡点是「{stuck.most_common(1)[0][0]}」。" if stuck else "未收到明确的卡点反馈。"),
        "",
        "## 2. 核心指标",
        "",
        "| 指标 | 数值 | 计算口径 |",
        "|---|---|---|",
        f"| 参与人数 | {n_people} | 两份表 `participant_id` 去重 |",
        f"| 纠错提交数 | {n_corr} | 纠错表有效行数 |",
        f"| 真实观察条数 | {len(real_rows)} | `is_real_observation=是` 的行数 |",
        f"| 审核完成数 | {len(reviewed)} | `status` 为 approved / rejected |",
        f"| 审核通过率 | {pct(len(approved), len(reviewed))} | 通过 / 审核完成 |",
        f"| 采纳率 | {pct(len(approved), n_corr)} | 通过 / 全部提交（含待审） |",
        f"| 平均处理时长 | {num(avg_min)} 分钟 | `reviewed_at - submitted_at`，仅统计时间完整且为正的行 |",
        f"| 真实价格标注占比 | 由系统接口给出 | 见 `/api/poi/stats/closed-loop` 的 `verified_price_ratio`，不从本表推算 |",
        "",
        "## 3. 样本构成",
        "",
        "| 维度 | 分布 |",
        "|---|---|",
        "| 纠错对象 | " + ("、".join(f"{k} {v}" for k, v in targets.most_common()) or "—") + " |",
        "| 纠错字段 | " + ("、".join(f"{k} {v}" for k, v in fields.most_common()) or "—") + " |",
        f"| 状态分布 | 通过 {len(approved)}、拒绝 {len(rejected)}、待审/其它 {pending} |",
        "",
        "## 4. 可用性反馈",
        "",
        "| 指标 | 数值 |",
        "|---|---|",
        f"| 回收份数 | {n_exp} |",
        f"| 查询成功 | {success} / {n_exp}（{pct(success, n_exp)}） |",
        f"| 平均任务耗时 | {num(statistics.mean(seconds) if seconds else None, 0)} 秒 |",
        f"| 易用性均分 | {num(statistics.mean(scores) if scores else None, 2)} / 5 |",
        "| 卡住环节 | " + ("、".join(f"{k}（{v} 人）" for k, v in stuck.most_common(5)) or "—") + " |",
        "",
        "## 5. 答辩可直接说的一句",
        "",
        "> 「闭环不是只在设计图里：我们请了 "
        f"{n_people} 位同学真实使用，收到 {n_corr} 条纠错，"
        f"审核通过率 {pct(len(approved), len(reviewed))}，"
        f"平均 {num(avg_min)} 分钟完成回写；系统同时把纠错采纳率、真实值占比、"
        "各区县新鲜度做成在线指标，可以现场打开统计页核对。」",
        "",
        "> ⚠️ 上面这句只有在页首为 ✅ 时才可照读；若为 ⚠️，请如实说「测试仍在进行，当前样本 N」。",
        "",
        "## 6. 边界（被追问时主动交代，不要夸大）",
        "",
        "1. 样本是便利抽样（同学/朋友），不是随机抽样，结论只说明「有人真实用过、闭环跑通」，不代表全体用户满意度。",
        "2. 演示/自测提交在「真实观察条数」里单独剔除，不与真实纠错混合计算。",
        "3. 审核由项目负责人单人完成，处理时长按回收表自填时间戳计算，未做多人审核一致性检验。",
        "4. 数字只覆盖本次测试区间；线上 `corrections` 表总数可能更大（含其它演示数据），答辩前用管理接口核对一次。",
        "5. 演示视频里走的是一条自测闭环，本页证明的是「另有 N 位真人用过」，两者不要说成同一批数据。",
        "6. 若本次未组织真人测试，本页保持「待收集」状态；请改用 `--mode automated` 的自动化任务基准，"
        "其结论只能表述为「N 轮脚本实测」，不能换算成「N 位用户」。",
        "",
    ]
    return "\n".join(lines)


# ============ 模式 B：自动化端到端任务基准 ============

def read_benchmark(path: Path) -> list[dict]:
    """读基准日志；空行 / 表头 / 非数字行都跳过，不做任何补全。"""
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        raw = list(csv.DictReader(f))
    rows = []
    for item in raw:
        clean = {k: (v or "").strip() for k, v in item.items() if k}
        if not clean.get("run_id") or clean["run_id"].upper().startswith("EXAMPLE"):
            continue
        try:
            clean["ok_i"] = int(clean.get("ok", ""))
            clean["ms"] = float(clean.get("duration_ms", "") or 0)
            clean["status_i"] = int(clean.get("http_status", "") or 0)
            clean["count_i"] = int(clean.get("result_count", "") or 0)
        except (ValueError, TypeError):
            continue
        rows.append(clean)
    return rows


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, int(len(ordered) * q + 0.5) - 1))]


def build_automated_report(directory: Path, target_rounds: int) -> str:
    """从真实 HTTP 日志出一页纸；绝不出现「用户 / 满意度 / 易用性评分」结论。"""
    rows = read_benchmark(directory / BENCHMARK_CSV)
    rounds = sorted({r["run_id"] for r in rows if r["run_id"] != "PREP"})
    body = [r for r in rows if r["run_id"] != "PREP"]
    ok = [r for r in body if r["ok_i"] == 1]
    skipped = [r for r in body if r["ok_i"] == -1]
    failed = [r for r in body if r["ok_i"] == 0]
    attempted = len(ok) + len(failed)
    rate = pct(len(ok), attempted)
    latencies = [r["ms"] for r in body if r["ok_i"] in (1, 0)]
    p50, p95 = _percentile(latencies, 0.5), _percentile(latencies, 0.95)

    by_step: dict[str, list[dict]] = {}
    for r in body:
        by_step.setdefault(r["step"], []).append(r)
    steps_order = ["search", "bank_list", "community_list", "bank_density",
                   "freshness", "closed_loop", "correction_submit",
                   "correction_queue", "correction_review"]
    ordered_steps = [s for s in steps_order if s in by_step]
    ordered_steps += sorted(s for s in by_step if s not in steps_order)

    unavailable = sorted({r["step"] for r in body if r["status_i"] == 404})
    submits = [r for r in by_step.get("correction_submit", []) if r["ok_i"] == 1]
    reviews = [r for r in by_step.get("correction_review", []) if r["ok_i"] == 1]

    if not rows:
        banner = ("> ⚠️ **尚未运行任何自动化任务，本页不得用于答辩。** "
                  "请先执行 `python run_task_benchmark.py --base-url <地址> --rounds 20`。")
    elif len(rounds) < target_rounds or not ok:
        banner = (f"> ⚠️ **任务轮数不足或全部失败**（已完成 {len(rounds)}/{target_rounds} 轮），"
                  "本页仅作过程记录，答辩请勿当作最终结论引用。")
    else:
        banner = (f"> ✅ 完成 {len(rounds)} 轮自动化端到端任务，"
                  f"步骤成功率 {rate}。数字由真实 HTTP 日志实时算出，可用于答辩与文档。")

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        "# POI 云图 · 自动化端到端任务基准（一页纸）",
        "",
        banner,
        "",
        f"> 生成时间：{now}　|　数据来源：`{BENCHMARK_CSV}`（由 `run_task_benchmark.py` "
        "真实调用系统接口产生）　|　生成方式：`python make_user_report.py --mode automated`",
        "> ⚠️ **数据来源声明**：执行者是自动化脚本，**不是真人用户**。本页只能表述为 "
        "「N 轮自动化任务实测」，不得表述为真实用户测试、用户满意度、参与人数或易用性评分。",
        "> 主观易用性评分：**N/A（脚本无法产生，本次未采集，不编造）**。"
        "如另做真人小样本测试，请用 `--mode human` 单独出一页，两套数字不得合并。",
        "",
        "## 1. 三句话结论",
        "",
        f"1. 共执行 **{len(rounds)} 轮**固定任务流（搜索 → 银行列表 → 小区列表 → 统计接口 → 闭环），"
        f"累计 **{len(body)} 条**真实步骤记录，成功 {len(ok)}、失败 {len(failed)}、条件不具备跳过 {len(skipped)}。",
        f"2. 已尝试步骤成功率 **{rate}**（{len(ok)}/{attempted}，跳过不计入分母），"
        f"单步耗时 P50 **{num(p50, 0)} ms**、P95 **{num(p95, 0)} ms**。",
        f"3. 闭环写入侧：纠错提交成功 **{len(submits)} 次**、审核动作成功 **{len(reviews)} 次**；"
        + ("本轮为纯只读基准，未写库。" if not submits else
           "提交均带 `[BENCHMARK]` 标记且默认审核拒绝，主表真实数据未被改写。"),
        "",
        "## 2. 核心指标",
        "",
        "| 指标 | 数值 | 计算口径 |",
        "|---|---|---|",
        f"| 任务轮数 | {len(rounds)} | 日志中 `run_id` 去重（排除 PREP 探测） |",
        f"| 步骤记录数 | {len(body)} | 日志有效行数 |",
        f"| 成功 / 失败 / 跳过 | {len(ok)} / {len(failed)} / {len(skipped)} | `ok` = 1 / 0 / -1 |",
        f"| 步骤成功率 | {rate} | 成功 /（成功 + 失败），跳过不计入 |",
        f"| 单步耗时 P50 | {num(p50, 0)} ms | 所有已尝试步骤的 `duration_ms` 中位数 |",
        f"| 单步耗时 P95 | {num(p95, 0)} ms | 同上取 95 分位（最近秩法，不做插值） |",
        "| 参与人数 | **N/A** | 脚本执行，无真人参与者 |",
        "| 易用性评分 | **N/A** | 主观指标，脚本无法产生，未采集 |",
        "",
        "## 3. 分步结果",
        "",
        "| 步骤 | 成功 / 尝试 | 跳过 | 失败 | P50 (ms) | P95 (ms) |",
        "|---|---|---|---|---|---|",
    ]
    for step in ordered_steps:
        group = by_step[step]
        g_ok = sum(1 for r in group if r["ok_i"] == 1)
        g_skip = sum(1 for r in group if r["ok_i"] == -1)
        g_fail = sum(1 for r in group if r["ok_i"] == 0)
        g_ms = [r["ms"] for r in group if r["ok_i"] in (1, 0)]
        lines.append(
            f"| `{step}` | {g_ok} / {g_ok + g_fail} | {g_skip} | {g_fail} | "
            f"{num(_percentile(g_ms, 0.5), 0)} | {num(_percentile(g_ms, 0.95), 0)} |")
    if unavailable:
        lines += [
            "",
            f"> 本轮返回 404 的接口：{', '.join(f'`{s}`' for s in unavailable)}。"
            "这些是决赛新增接口，在初赛版本上不存在；日志如实记为失败，未做补全。"
            "**决赛部署后请重跑本基准**，否则不要把旧日志当决赛证据。",
        ]

    lines += [
        "",
        "## 4. 闭环链路说明",
        "",
        f"- 纠错提交：`{len(submits)}` 次成功；提交内容取自系统真实存在的 POI，"
        "`note` 带 `[BENCHMARK]`，明确标注「非真人观察到的错误」。",
        f"- 审核动作：`{len(reviews)}` 次成功；默认 `approve=false`，"
        "只验证队列与回写链路，不改变主表数据。",
        "- 跳过（skipped）不是失败：缺管理令牌、未开写入开关、无真实 POI 时脚本如实记 -1，"
        "不会补一条假成功。想覆盖完整链路，请补 `--with-corrections --with-review` 与令牌后重跑。",
        "",
        "## 5. 答辩可直接说的一句",
        "",
        "> 「闭环我们没有只停留在设计上：用自动化任务脚本跑了 "
        f"{len(rounds)} 轮真实端到端流程，覆盖搜索、列表、统计与纠错审核，"
        f"步骤成功率 {rate}，单步 P95 {num(p95, 0)} ms；"
        "每一步的 HTTP 状态与耗时都留在日志 CSV 里，现场可以复跑核对。"
        "新鲜度、纠错采纳率、真实值占比另有在线指标页，也不从这份日志推算。」",
        "",
        "> ⚠️ 上面这句只有在页首为 ✅ 时才可照读；**不要**把它改成「我们请了 N 位用户」。",
        "",
        "## 6. 复算方式与边界",
        "",
        "```bash",
        "python run_task_benchmark.py --base-url <服务地址> --rounds 20",
        "python make_user_report.py --mode automated --target-rounds 20",
        "```",
        "",
        "1. 日志是真实 HTTP 响应记录：网络失败写 `http_status=0`，超时 / 404 原样保留，不做插值或补全。",
        "2. 这是**机器侧性能与链路可用性**证据，不是用户研究；它不能证明界面易用，"
        "也不能替代「有人真实用过」。评审若追问主观体验，如实说本次未做真人调研。",
        "3. 耗时受网络与服务器负载影响，只代表本次运行区间，不是 SLA 承诺。",
        "4. 基准日志与线上 `corrections` 表是两套证据；如开启写入，答辩前按 `[BENCHMARK]` 标记核对条数。",
        "5. 演示视频里走的那条闭环与本页是不同批次，不要把视频里的 1 条说成本页的 N 轮。",
        "",
    ]
    return "\n".join(lines)


# ============ 模式 C：仅用于排版演练的样例 ============

def build_demo_report() -> str:
    """编造的样例数字，只用来预览版式；通篇水印且只能写进独立文件。"""
    watermark = "> 🧪 **样例数据 · 全部数字为编造，仅用于预览排版，禁止用于答辩或任何正式材料。**"
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        "# 演示排版样例 · 禁止用于答辩",
        "",
        watermark,
        "",
        f"> 生成时间：{now}　|　生成方式：`python make_user_report.py --mode demo`",
        "> 本文件不读取任何 CSV、不访问数据库、不联网；下列数字与真实系统无任何关系。",
        "",
        "## 1. 三句话结论",
        "",
        watermark,
        "",
        "1. 样例：20 轮任务、120 条步骤记录、成功率 98.3%（以上均为占位数字）。",
        "2. 样例：P50 42 ms、P95 130 ms（以上均为占位数字）。",
        "3. 样例：纠错提交 20 次、审核动作 0 次（以上均为占位数字）。",
        "",
        "## 2. 核心指标（全部为占位）",
        "",
        "| 指标 | 数值 | 计算口径 |",
        "|---|---|---|",
        "| 任务轮数 | 20 | 占位 |",
        "| 步骤成功率 | 98.3% | 占位 |",
        "| 参与人数 | N/A | 脚本执行，无真人参与者 |",
        "| 易用性评分 | N/A | 不编造主观指标 |",
        "",
        "## 3. 使用限制",
        "",
        "1. 正式材料请删掉本文件，或只保留在过程目录里供内部看版式。",
        "2. 不要把本页任何数字抄进设计文档、PPT、答辩稿或演示视频字幕。",
        "3. 想要能进答辩的数字，请跑 `--mode automated` 产出真实日志一页纸；"
        "想做真人调研，用默认 `--mode human` 并如实收集回收表。",
        "",
        watermark,
        "",
    ]
    return "\n".join(lines)


def _is_number(text: str) -> bool:
    try:
        float(str(text).strip())
        return True
    except (ValueError, TypeError):
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description="生成决赛一页量化数据（三种证据来源，不可混用）")
    ap.add_argument("--mode", choices=("human", "automated", "demo"), default="human",
                    help="human=真人回收表（默认）；automated=自动化任务基准；demo=排版演练样例")
    ap.add_argument("--dir", default=str(Path(__file__).resolve().parent),
                    help="CSV 所在目录（默认脚本所在目录）")
    ap.add_argument("--output", default=None, help="输出 Markdown 文件名（默认按模式给）")
    ap.add_argument("--target-people", type=int, default=10, help="human：目标参与人数")
    ap.add_argument("--target-corrections", type=int, default=30, help="human：目标纠错条数")
    ap.add_argument("--target-rounds", type=int, default=20, help="automated：目标任务轮数")
    args = ap.parse_args()

    directory = Path(args.dir).resolve()
    defaults = {"human": DEFAULT_OUTPUT, "automated": AUTOMATED_OUTPUT, "demo": DEMO_OUTPUT}
    out_name = args.output or defaults[args.mode]

    # 防呆：样例绝不能覆盖正式一页纸，正式报告也不能写进样例文件。
    if args.mode == "demo" and out_name in PROTECTED_OUTPUTS:
        ap.error(f"demo 模式禁止写入正式输出文件（{out_name}），请改用 {DEMO_OUTPUT}")
    if args.mode != "demo" and out_name == DEMO_OUTPUT:
        ap.error(f"{args.mode} 模式禁止写入样例文件（{DEMO_OUTPUT}）")

    if args.mode == "human":
        report = build_report(directory, args.target_people, args.target_corrections)
    elif args.mode == "automated":
        report = build_automated_report(directory, args.target_rounds)
    else:
        report = build_demo_report()

    out = Path(out_name)
    if not out.is_absolute():
        out = directory / out
    out.write_text(report, encoding="utf-8")
    print(f"已生成：{out}（模式 {args.mode}）")
    print("页首状态：" + report.splitlines()[2].lstrip("> ").strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
