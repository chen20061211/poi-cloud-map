#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从「初赛设计文档精简版.md」生成正式提交件 docx / pdf。

设计原则：Markdown 是唯一内容源，docx 与 pdf 由同一份解析结果渲染，
避免「改了 md 忘了改 Word」导致提交材料与代码/文档口径不一致。

用法（项目根目录）：
    python docs/make_submission.py

依赖：python-docx、reportlab（都已随项目环境安装）。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MD = ROOT / "docs" / "初赛设计文档精简版.md"
DOCX_OUT = ROOT / "docs" / "POI云图_初赛设计文档.docx"
PDF_OUT = ROOT / "docs" / "POI云图_初赛设计文档.pdf"
# 文档名与页脚，供 make_feasibility.py 复用时覆盖
DOC_TITLE = "POI 云图 · 初赛设计文档精简版"
DOC_FOOTER = "POI 云图 · 初赛设计文档精简版（2026-11-09）"
IMG_FLOW = ROOT / "docs" / "images" / "closed_loop.png"
IMG_ARCH = ROOT / "docs" / "images" / "architecture.png"
IMG_ER = ROOT / "docs" / "images" / "er_diagram.png"

CN_FONT = "微软雅黑"


# ---------------------------------------------------------------- 解析
# 正式提交件（PDF/DOCX）中的相对路径按交付包目录标注；仓库 md 源稿仍用 docs/。
SUBMISSION_PATH_MAP = {
    "docs/evidence/README.md": "03_初步验证证据/00_证据索引.md",
    "docs/evidence/": "03_初步验证证据/",
    "docs/可行性分析.md": "02_可行性分析/",
    "docs/项目文档.md": "仓库 docs/项目文档.md",
}


def submission_paths(text: str) -> str:
    out = []
    for line in text.splitlines(keepends=True):
        # 图片行里的 docs/evidence/xxx.png 是真实文件路径，必须原样保留
        if line.lstrip().startswith("!["):
            out.append(line)
            continue
        for src, dst in SUBMISSION_PATH_MAP.items():
            line = line.replace(src, dst)
        out.append(line)
    return "".join(out)


def parse_md(text: str) -> list[dict]:
    """把精简版 Markdown 解析成与渲染无关的块序列。"""
    lines = text.splitlines()
    blocks: list[dict] = []
    i = 0
    current_page = 0

    while i < len(lines):
        raw = lines[i].rstrip()
        line = raw.strip()
        if not line:
            i += 1
            continue

        # 页标题：强制分页的锚点
        m = re.match(r"^##\s+第\s*(\d+)\s*页\s*[·・:：-]?\s*(.*)$", line)
        if m:
            current_page = int(m.group(1))
            blocks.append({"type": "page", "no": current_page, "text": line.lstrip("# ").strip()})
            i += 1
            continue

        # 实测截图：![图注](docs/evidence/x.png | h=4.2)，h 为 PDF 内最大高度(cm)
        m = re.match(r"^!\[(.*?)\]\((.+?)\)$", line)
        if m:
            caption = m.group(1).strip()
            spec = m.group(2).strip()
            rel, _, opt = spec.partition("|")
            mo = re.search(r"h=([\d.]+)", opt)
            max_h = float(mo.group(1)) if mo else 8.2
            path = (ROOT / rel.strip()).resolve()
            if path.exists():
                blocks.append({"type": "image", "path": path, "caption": caption,
                               "show_caption": True, "max_h": max_h})
            else:
                blocks.append({"type": "para", "text": f"[图件缺失：{rel.strip()}]"})
            i += 1
            continue

        if line.startswith("# "):
            blocks.append({"type": "title", "text": line[2:].strip()})
            i += 1
            continue
        if line.startswith("### "):
            blocks.append({"type": "h3", "text": line[4:].strip()})
            i += 1
            continue
        if line.startswith("## "):
            blocks.append({"type": "h2", "text": line[3:].strip()})
            i += 1
            continue
        if line == "---":
            i += 1
            continue

        # 引用（合并连续 > 行）
        if line.startswith(">"):
            buf = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip().lstrip(">").strip())
                i += 1
            blocks.append({"type": "quote", "text": " ".join(x for x in buf if x)})
            continue

        # 代码块（mermaid 转图件，其余按等宽代码渲染）
        if line.startswith("```"):
            lang = line[3:].strip().lower()
            i += 1
            buf = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1  # 跳过收尾 ```
            if lang == "mermaid":
                if current_page == 2 and IMG_FLOW.exists():
                    img = IMG_FLOW
                elif current_page == 3 and IMG_ARCH.exists():
                    img = IMG_ARCH
                elif IMG_ER.exists():
                    img = IMG_ER
                else:
                    img = None
                if img:
                    blocks.append({"type": "image", "path": img, "caption": "业务闭环流程图" if current_page == 2 else "系统架构图"})
                else:
                    blocks.append({"type": "code", "text": "\n".join(buf)})
            else:
                blocks.append({"type": "code", "text": "\n".join(buf)})
            continue

        # 表格（连续 | 行，第二行为分隔行）
        if line.startswith("|"):
            buf = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                buf.append(lines[i].strip())
                i += 1
            rows = []
            for r in buf:
                cells = [c.strip() for c in r.strip().strip("|").split("|")]
                if all(re.fullmatch(r":?-{2,}:?", c or "") for c in cells):
                    continue
                rows.append(cells)
            if rows:
                blocks.append({"type": "table", "rows": rows})
            continue

        # 列表
        if re.match(r"^[-*]\s+", line):
            items = []
            while i < len(lines) and re.match(r"^[-*]\s+", lines[i].strip()):
                items.append(re.sub(r"^[-*]\s+", "", lines[i].strip()))
                i += 1
            blocks.append({"type": "list", "items": items})
            continue

        # 普通段落（合并到下一个空行 / 特殊块前）
        buf = [line]
        i += 1
        while i < len(lines):
            nxt = lines[i].strip()
            if (not nxt or nxt.startswith(("#", ">", "```", "|", "---"))
                    or re.match(r"^[-*]\s+", nxt)):
                break
            buf.append(nxt)
            i += 1
        blocks.append({"type": "para", "text": " ".join(buf)})

    # 相邻的两张实测截图并排成一组，避免各占一行把证据页顶成孤儿页
    merged: list[dict] = []
    k = 0
    while k < len(blocks):
        cur = blocks[k]
        nxt = blocks[k + 1] if k + 1 < len(blocks) else None
        if (cur["type"] == "image" and cur.get("show_caption")
                and nxt and nxt["type"] == "image" and nxt.get("show_caption")):
            merged.append({"type": "image_row", "items": [cur, nxt]})
            k += 2
        else:
            merged.append(cur)
            k += 1
    return merged


def strip_inline(s: str) -> str:
    """纯文本化内联标记（用于表格纯文本 / 文件名等）。"""
    return s.replace("**", "").replace("`", "")


# ---------------------------------------------------------------- DOCX
def build_docx(blocks: list[dict]) -> int:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.top_margin = sec.bottom_margin = Cm(1.5)
    sec.left_margin = sec.right_margin = Cm(1.6)

    normal = doc.styles["Normal"]
    normal.font.name = CN_FONT
    normal.font.size = Pt(9.5)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), CN_FONT)
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.18

    def styled(run, size=9.5, bold=False, color=None, mono=False):
        # 含中文时不要用等宽西文字体，Word 里可能回退成方块
        run.font.name = (CN_FONT if mono and any("\u4e00" <= c <= "\u9fff" for c in run.text or "")
                         else ("Consolas" if mono else CN_FONT))
        run._element.rPr.rFonts.set(qn("w:eastAsia"), CN_FONT)
        run.font.size = Pt(size)
        run.bold = bold
        if color:
            run.font.color.rgb = RGBColor(*color)
        return run

    def add_inline(p, text, size=9.5, base_bold=False, color=None):
        for part in re.split(r"(\*\*.+?\*\*|`.+?`)", text):
            if not part:
                continue
            if part.startswith("**") and part.endswith("**"):
                styled(p.add_run(part[2:-2]), size, True, color)
            elif part.startswith("`") and part.endswith("`"):
                styled(p.add_run(part[1:-1]), size - 0.5, base_bold, color, mono=True)
            else:
                styled(p.add_run(part), size, base_bold, color)

    def shade(cell, hex_color):
        tcPr = cell._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:fill"), hex_color)
        tcPr.append(shd)

    pages = 0
    prev_type = None
    for b in blocks:
        t = b["type"]
        if t == "title":
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_after = Pt(2)
            styled(p.add_run(strip_inline(b["text"])), 17, True, (15, 23, 42))
        elif t == "page":
            pages += 1
            if pages > 1:
                doc.add_page_break()
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(7)
            styled(p.add_run(strip_inline(b["text"])), 13, True, (30, 64, 110))
        elif t in ("h2", "h3"):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(3)
            styled(p.add_run(strip_inline(b["text"])), 11 if t == "h2" else 10, True, (30, 64, 110))
        elif t == "para":
            p = doc.add_paragraph()
            add_inline(p, b["text"])
        elif t == "quote":
            p = doc.add_paragraph()
            if prev_type == "title":  # 封面副标题居中
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.space_after = Pt(9)
            else:
                p.paragraph_format.left_indent = Cm(0.4)
                p.paragraph_format.space_before = Pt(3)
                p.paragraph_format.space_after = Pt(5)
            add_inline(p, b["text"], 8.8, color=(71, 85, 105))
        elif t == "list":
            for item in b["items"]:
                p = doc.add_paragraph(style="List Bullet")
                p.paragraph_format.space_after = Pt(2)
                add_inline(p, item, 9)
        elif t == "code":
            for ln in b["text"].splitlines():
                if not ln.strip():
                    continue
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Cm(0.35)
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.line_spacing = 1.0
                styled(p.add_run(ln), 8, color=(30, 41, 59), mono=True)
        elif t == "image_row":
            grid = doc.add_table(rows=2, cols=2)
            grid.alignment = WD_TABLE_ALIGNMENT.CENTER
            grid.autofit = False
            for ci, it in enumerate(b["items"]):
                ip = grid.cell(0, ci).paragraphs[0]
                ip.alignment = WD_ALIGN_PARAGRAPH.CENTER
                ip.paragraph_format.space_after = Pt(0)
                try:
                    ip.add_run().add_picture(str(it["path"]), width=Cm(8.0))
                except Exception as e:  # noqa: BLE001
                    styled(ip.add_run(f"[图件缺失：{it['path'].name} — {e}]"), 8)
                cp = grid.cell(1, ci).paragraphs[0]
                cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                cp.paragraph_format.space_after = Pt(0)
                add_inline(cp, it["caption"], 7.5, color=(71, 85, 105))
            gap = doc.add_paragraph()
            gap.paragraph_format.space_after = Pt(2)
        elif t == "image":
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(3)
            p.paragraph_format.space_after = Pt(2)
            try:
                p.add_run().add_picture(str(b["path"]),
                                        width=Cm(9.0 if b.get("show_caption") else 15.5))
            except Exception as e:  # noqa: BLE001
                styled(p.add_run(f"[图件缺失：{b['path'].name} — {e}]"), 8.5)
            if b.get("show_caption") and b.get("caption"):
                cp = doc.add_paragraph()
                cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                cp.paragraph_format.space_after = Pt(5)
                add_inline(cp, b["caption"], 8, color=(71, 85, 105))
        elif t == "table":
            rows = b["rows"]
            ncol = max(len(r) for r in rows)
            table = doc.add_table(rows=len(rows), cols=ncol)
            table.style = "Table Grid"
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            table.autofit = True
            for ri, row in enumerate(rows):
                for ci in range(ncol):
                    cell = table.cell(ri, ci)
                    cell.text = ""
                    p = cell.paragraphs[0]
                    p.paragraph_format.space_after = Pt(0)
                    p.paragraph_format.line_spacing = 1.05
                    txt = row[ci] if ci < len(row) else ""
                    add_inline(p, txt, 8.2, base_bold=(ri == 0))
                    if ri == 0:
                        shade(cell, "E8EEF7")
            doc.add_paragraph().paragraph_format.space_after = Pt(1)
        prev_type = t

    doc.save(DOCX_OUT)
    return pages


# ---------------------------------------------------------------- PDF
def build_pdf(blocks: list[dict]) -> int:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (Image, PageBreak, Paragraph, SimpleDocTemplate,
                                    Spacer, Table, TableStyle, KeepTogether)

    pdfmetrics.registerFont(TTFont("MSYH", "C:/Windows/Fonts/msyh.ttc", subfontIndex=0))
    pdfmetrics.registerFont(TTFont("MSYHBD", "C:/Windows/Fonts/msyhbd.ttc", subfontIndex=0))
    pdfmetrics.registerFontFamily("MSYH", normal="MSYH", bold="MSYHBD",
                                  italic="MSYH", boldItalic="MSYHBD")

    PW, PH = A4
    MARGIN = 1.35 * cm
    AVAIL = PW - 2 * MARGIN
    ink = colors.HexColor("#0F172A")
    navy = colors.HexColor("#1E406E")
    slate = colors.HexColor("#475569")

    S = {
        "title": ParagraphStyle("title", fontName="MSYHBD", fontSize=16, leading=21,
                                alignment=TA_CENTER, textColor=ink, spaceAfter=4),
        "page": ParagraphStyle("page", fontName="MSYHBD", fontSize=12.5, leading=17,
                               textColor=navy, spaceBefore=2, spaceAfter=6),
        "h2": ParagraphStyle("h2", fontName="MSYHBD", fontSize=10.5, leading=14,
                             textColor=navy, spaceBefore=5, spaceAfter=3),
        "h3": ParagraphStyle("h3", fontName="MSYHBD", fontSize=9.8, leading=13,
                             textColor=navy, spaceBefore=4, spaceAfter=2),
        "body": ParagraphStyle("body", fontName="MSYH", fontSize=8.7, leading=12.2,
                               textColor=ink, spaceAfter=3, alignment=TA_LEFT),
        "quote": ParagraphStyle("quote", fontName="MSYH", fontSize=8.1, leading=11.2,
                                textColor=slate, leftIndent=10, spaceBefore=2, spaceAfter=4),
        "subtitle": ParagraphStyle("subtitle", fontName="MSYH", fontSize=8.6, leading=12,
                                   alignment=TA_CENTER, textColor=slate, spaceAfter=9),
        "code": ParagraphStyle("code", fontName="Courier", fontSize=7.4, leading=9.4,
                               textColor=colors.HexColor("#1E293B"), leftIndent=8,
                               spaceAfter=0),
        "code_cn": ParagraphStyle("code_cn", fontName="MSYH", fontSize=7.4, leading=9.8,
                                  textColor=colors.HexColor("#1E293B"), leftIndent=8,
                                  spaceAfter=0),
        "cell": ParagraphStyle("cell", fontName="MSYH", fontSize=7.5, leading=9.6,
                               textColor=ink),
        "cellh": ParagraphStyle("cellh", fontName="MSYHBD", fontSize=7.6, leading=9.8,
                                textColor=ink),
        "cap": ParagraphStyle("cap", fontName="MSYH", fontSize=7.8, leading=10,
                              alignment=TA_CENTER, textColor=slate, spaceAfter=3),
    }

    def has_cn(s: str) -> bool:
        return any("\u4e00" <= c <= "\u9fff" for c in s)

    def code_font(m) -> str:
        s = m.group(1)
        # Courier 无中文字形，含中文的内联代码改用中文字体，避免渲染成方块
        face = "MSYH" if has_cn(s) else "Courier"
        return f'<font face="{face}" size="7.4" color="#334155">{s}</font>'

    def xml(s: str) -> str:
        s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"`(.+?)`", code_font, s)
        return s

    story = []
    logical_pages = 0
    prev_type = None
    for b in blocks:
        t = b["type"]
        if t == "title":
            story.append(Paragraph(xml(strip_inline(b["text"])), S["title"]))
        elif t == "page":
            logical_pages += 1
            if logical_pages > 1:
                story.append(PageBreak())
            story.append(Paragraph(xml(strip_inline(b["text"])), S["page"]))
        elif t in ("h2", "h3"):
            story.append(Paragraph(xml(strip_inline(b["text"])), S[t]))
        elif t == "para":
            story.append(Paragraph(xml(b["text"]), S["body"]))
        elif t == "quote":
            story.append(Paragraph(xml(b["text"]), S["subtitle"] if prev_type == "title" else S["quote"]))
        elif t == "list":
            for item in b["items"]:
                story.append(Paragraph("• " + xml(item), S["body"]))
        elif t == "code":
            rows = []
            for ln in b["text"].splitlines():
                if not ln.strip():
                    continue
                if has_cn(ln):
                    rows.append([Paragraph(xml(ln), S["code_cn"])])
                else:
                    esc = ln.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                    rows.append([Paragraph(esc, S["code"])])
            if rows:
                tb = Table(rows, colWidths=[AVAIL])
                tb.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F1F5F9")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 1),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                ]))
                story.append(tb)
                story.append(Spacer(1, 3))
        elif t == "image_row":
            try:
                from reportlab.lib.utils import ImageReader
                pics, caps = [], []
                for it in b["items"]:
                    iw, ih = ImageReader(str(it["path"])).getSize()
                    w = min(AVAIL * 0.47, 8.6 * cm)
                    h = w * ih / iw
                    lim = it.get("max_h", 4.5) * cm
                    if h > lim:
                        h = lim
                        w = h * iw / ih
                    pic = Image(str(it["path"]), width=w, height=h)
                    pic.hAlign = "CENTER"
                    pics.append(pic)
                    caps.append(Paragraph(xml(it["caption"]), S["cap"]))
                grid = Table([pics, caps], colWidths=[AVAIL / 2, AVAIL / 2], hAlign="CENTER")
                grid.setStyle(TableStyle([
                    ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
                    ("VALIGN", (0, 1), (-1, 1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 3),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ]))
                story.append(grid)
                story.append(Spacer(1, 4))
            except Exception:  # noqa: BLE001
                story.append(Paragraph("[图件缺失]", S["quote"]))
        elif t == "image":
            try:
                from reportlab.lib.utils import ImageReader
                iw, ih = ImageReader(str(b["path"])).getSize()
                w = min(AVAIL * 0.92, 16.2 * cm)
                h = w * ih / iw
                cap_h = b.get("max_h", 8.2) * cm
                if h > cap_h:
                    h = cap_h
                    w = h * iw / ih
                img = Image(str(b["path"]), width=w, height=h)
                img.hAlign = "CENTER"
                # 架构图 / 流程图 PNG 自带标题；实测截图需要单独图注
                story.append(img)
                if b.get("show_caption") and b.get("caption"):
                    story.append(Paragraph(xml(b["caption"]), S["cap"]))
                story.append(Spacer(1, 4))
            except Exception:  # noqa: BLE001
                story.append(Paragraph("[图件缺失]", S["quote"]))
        elif t == "table":
            rows = b["rows"]
            ncol = max(len(r) for r in rows)
            data = []
            for ri, row in enumerate(rows):
                cells = []
                for ci in range(ncol):
                    txt = row[ci] if ci < len(row) else ""
                    cells.append(Paragraph(xml(txt), S["cellh"] if ri == 0 else S["cell"]))
                data.append(cells)
            # 列宽：首列较窄，其余按内容长度加权
            weights = []
            for ci in range(ncol):
                avg = sum(len(strip_inline(r[ci])) if ci < len(r) else 0 for r in rows) / max(1, len(rows))
                weights.append(max(1.0, min(avg, 34)))
            total = sum(weights)
            widths = [AVAIL * w / total for w in weights]
            # 纯按内容长度加权会把「序号 / 方法」这类枚举短列压到连 "10"、
            # "POST" 都放不下，ReportLab 会按字符竖排拆词（第 6 页接口表曾出现
            # 「1 / 0」「POS / T」）。给窄列一个物理下限，差额从最宽的列扣除，
            # 保证短列单行可容，同时不改变总宽、不影响页数。
            min_col_w = 1.0 * cm
            for ci in range(ncol):
                if widths[ci] < min_col_w:
                    gap = min_col_w - widths[ci]
                    widths[ci] = min_col_w
                    widest = max(range(ncol), key=lambda k: widths[k])
                    widths[widest] = max(min_col_w, widths[widest] - gap)
            tb = Table(data, colWidths=widths, repeatRows=1, hAlign="CENTER")
            tb.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EEF7")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]))
            story.append(tb)
            story.append(Spacer(1, 4))
        prev_type = t

    counter = {"n": 0}

    def on_page(canvas, doc):
        counter["n"] += 1
        canvas.saveState()
        canvas.setFont("MSYH", 7.5)
        canvas.setFillColor(colors.HexColor("#94A3B8"))
        canvas.drawString(MARGIN, 0.75 * cm, DOC_FOOTER)
        canvas.drawRightString(PW - MARGIN, 0.75 * cm, str(counter["n"]))
        canvas.restoreState()

    doc = SimpleDocTemplate(
        str(PDF_OUT), pagesize=A4,
        leftMargin=MARGIN, rightMargin=MARGIN,
        topMargin=MARGIN, bottomMargin=1.25 * cm,
        title=DOC_TITLE, author="POI 云图参赛队",
    )
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return counter["n"]


def main() -> int:
    if not MD.exists():
        print(f"源文件不存在：{MD}", file=sys.stderr)
        return 1
    blocks = parse_md(submission_paths(MD.read_text(encoding="utf-8")))
    kinds = {}
    for b in blocks:
        kinds[b["type"]] = kinds.get(b["type"], 0) + 1
    print("解析块统计：", kinds)

    pages_docx = build_docx(blocks)
    print(f"已生成 {DOCX_OUT.name}（逻辑页 {pages_docx} 页）")

    pages_pdf = build_pdf(blocks)
    print(f"已生成 {PDF_OUT.name}（实际 {pages_pdf} 页）")
    if pages_pdf > 10:
        print(f"⚠️ 超过初赛 ≤10 页要求（{pages_pdf} 页），请精简内容或缩小排版", file=sys.stderr)
        return 2
    print("✅ 页数符合初赛要求（≤10 页）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
