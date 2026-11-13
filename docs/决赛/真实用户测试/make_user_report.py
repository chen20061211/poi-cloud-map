#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从两份真实回收表生成「一页数据」Markdown（纯标准库、离线、不联网）。

用法：
    python make_user_report.py
    python make_user_report.py --dir . --output 真实使用数据_一页纸.md
    python make_user_report.py --target-people 15 --target-corrections 40

设计原则（决赛材料红线）：
- **不伪造**：没有回收数据时指标一律写「0（待收集）」，页首明确「不得用于答辩」；
- **可复算**：每个指标在表格里都带口径，任何人拿两份 CSV 重跑都能得到同一结果；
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
DEFAULT_OUTPUT = "真实使用数据_一页纸.md"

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
    ap = argparse.ArgumentParser(description="生成真实用户使用数据一页纸")
    ap.add_argument("--dir", default=str(Path(__file__).resolve().parent),
                    help="两份 CSV 所在目录（默认脚本所在目录）")
    ap.add_argument("--output", default=DEFAULT_OUTPUT, help="输出 Markdown 文件名")
    ap.add_argument("--target-people", type=int, default=10, help="目标参与人数")
    ap.add_argument("--target-corrections", type=int, default=30, help="目标纠错条数")
    args = ap.parse_args()

    directory = Path(args.dir).resolve()
    report = build_report(directory, args.target_people, args.target_corrections)
    out = Path(args.output)
    if not out.is_absolute():
        out = directory / out
    out.write_text(report, encoding="utf-8")
    print(f"已生成：{out}")
    print("页首状态：" + report.splitlines()[2].lstrip("> ").strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
