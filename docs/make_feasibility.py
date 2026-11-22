#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从「可行性分析.md」生成正式提交件 docx / pdf。

复用 make_submission.py 的解析与渲染器（同一套字体、表格、页脚样式），
只覆盖文档名与输出路径，避免两份文档排版风格不一致。

用法（项目根目录）：
    python docs/make_feasibility.py
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "docs" / "可行性分析.md"
PDF_OUT = ROOT / "docs" / "POI云图_可行性分析.pdf"
DOCX_OUT = ROOT / "docs" / "POI云图_可行性分析.docx"


def load_renderer():
    """按文件路径加载 make_submission，避免依赖包结构。"""
    path = ROOT / "docs" / "make_submission.py"
    spec = importlib.util.spec_from_file_location("make_submission", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载渲染器：{path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    if not SRC.exists():
        print(f"源文件不存在：{SRC}", file=sys.stderr)
        return 1

    mk = load_renderer()
    mk.PDF_OUT = PDF_OUT
    mk.DOCX_OUT = DOCX_OUT
    mk.DOC_TITLE = "POI 云图 · 可行性分析"
    mk.DOC_FOOTER = "POI 云图 · 可行性分析（2026-11-16）"

    blocks = mk.parse_md(mk.submission_paths(SRC.read_text(encoding="utf-8")))
    kinds: dict[str, int] = {}
    for b in blocks:
        kinds[b["type"]] = kinds.get(b["type"], 0) + 1
    print("解析块统计：", kinds)

    pages_docx = mk.build_docx(blocks)
    print(f"已生成 {DOCX_OUT.name}（分页锚点 {pages_docx} 处，连续排版）")

    pages_pdf = mk.build_pdf(blocks)
    print(f"已生成 {PDF_OUT.name}（实际 {pages_pdf} 页）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
