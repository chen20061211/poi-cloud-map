"""校验决赛文档里的关键数字与 metrics.json 一致。

起因：二轮体检时后端单测从 217 → 234、覆盖率 75% → 79%，六份文档里散落着旧值，
靠人手 grep 才补齐。这个脚本把「文档数字」变成一条可执行的检查：数字只在
docs/决赛/构建/metrics.json 里写一次，文档必须包含对应表述，缺一个就红。

用法（仓库根）：
    python scripts/check_docs_numbers.py
退出码：0 全部一致；1 有不一致（打印哪个文件缺哪句）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
METRICS = ROOT / "docs" / "决赛" / "构建" / "metrics.json"

# 每个文档必须出现的表述（f-string 模板，用 metrics 里的值填充）
REQUIRED = {
    "docs/决赛/CI说明.md": [
        "{backend_tests} passed",
        "{coverage_pct}%",
        "{http_smoke} 项",
        "{frontend_tests} pass",
        "{e2e_tests} passed",
        "{ci_steps_cn}项检查",
    ],
    "docs/答辩问答手册.md": [
        "{backend_tests} passed",
        "{coverage_pct}%",
        "{frontend_tests} passed",
        "{e2e_tests} passed",
    ],
    "docs/决赛/决赛目标与进度总览.md": [
        "{backend_tests} passed",
        "{coverage_pct}%",
        "{e2e_tests} 条",
    ],
    "docs/项目文档.md": [
        "{backend_tests} passed",
        "{coverage_pct}%",
        "{frontend_tests} / # pass {frontend_tests}",
    ],
    "docs/演示脚本.md": [
        "{backend_tests} passed",
        "{coverage_pct}%",
    ],
    "docs/决赛/README.md": [
        "{backend_tests} 单测",
        "{coverage_pct}% 覆盖",
        "{e2e_tests} 条 e2e",
    ],
}


def cn_number(value: int) -> str:
    """1–20 的阿拉伯数字转中文数字（文档里「九项检查」这类表述用中文）。"""
    digits = "零一二三四五六七八九"
    if 0 <= value < 10:
        return digits[value]
    if value == 10:
        return "十"
    if 10 < value < 20:
        return "十" + digits[value - 10]
    return str(value)


def main() -> int:
    if not METRICS.is_file():
        print(f"缺少 {METRICS.relative_to(ROOT)}", file=sys.stderr)
        return 1
    metrics = json.loads(METRICS.read_text(encoding="utf-8"))
    metrics["ci_steps_cn"] = cn_number(int(metrics["ci_steps"]))

    problems: list[str] = []
    for rel, templates in REQUIRED.items():
        path = ROOT / rel
        if not path.is_file():
            problems.append(f"{rel}: 文件不存在")
            continue
        text = path.read_text(encoding="utf-8")
        for template in templates:
            needle = template.format(**metrics)
            if needle not in text:
                problems.append(f"{rel}: 缺少「{needle}」")

    if problems:
        print("文档数字与 metrics.json 不一致：", file=sys.stderr)
        for line in problems:
            print(f"  - {line}", file=sys.stderr)
        print(
            "\n先改 docs/决赛/构建/metrics.json，再把对应文档改成同一组数字；"
            "不要只改一边。",
            file=sys.stderr,
        )
        return 1

    print(
        "文档数字一致："
        + " / ".join(
            f"{k}={metrics[k]}"
            for k in (
                "backend_tests",
                "coverage_pct",
                "http_smoke",
                "frontend_tests",
                "e2e_tests",
                "build_modules",
            )
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
