# -*- coding: utf-8 -*-
"""更新决赛设计文档的目录域与页码，实测页数，并导出同名 PDF。"""
import os
import time
import win32com.client as win32

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
DOCX = os.path.join(ROOT, "docs", "决赛", "POI云图_决赛设计文档.docx")
PDF = os.path.join(ROOT, "docs", "决赛", "POI云图_决赛设计文档.pdf")

app = win32.DispatchEx("Word.Application")
app.Visible = False
app.DisplayAlerts = 0
try:
    doc = app.Documents.Open(DOCX, ReadOnly=False, AddToRecentFiles=False)
    try:
        doc.Fields.Update()
        if doc.TablesOfContents.Count > 0:
            for i in range(1, doc.TablesOfContents.Count + 1):
                doc.TablesOfContents(i).Update()
        doc.Fields.Update()
        doc.Repaginate()
        if doc.TablesOfContents.Count > 0:
            for i in range(1, doc.TablesOfContents.Count + 1):
                doc.TablesOfContents(i).UpdatePageNumbers()
        # 目录条目强制单倍行距：40 条若按默认行距会占两页，把正文推到 16 页，
        # 触发「≤15 页」红线。Word 更新域会重建 TOC 样式，故必须在更新后设置。
        try:
            for style_name in ("toc 1", "toc 2", "TOC 1", "TOC 2"):
                try:
                    st = doc.Styles(style_name)
                except Exception:
                    continue
                st.ParagraphFormat.SpaceBefore = 0
                st.ParagraphFormat.SpaceAfter = 0
                st.ParagraphFormat.LineSpacingRule = 0  # wdLineSpaceSingle
        except Exception as e:
            print("TOC 样式设置跳过:", e)
        doc.Repaginate()
        doc.Save()
        pages = doc.ComputeStatistics(2)  # wdStatisticPages
        words = doc.ComputeStatistics(0)  # wdStatisticWords
        print(f"页数: {pages}, 字数: {words}, 表格: {doc.Tables.Count}, 目录: {doc.TablesOfContents.Count}")
        if pages > 15:
            print(f"警告: 超出15页红线 {pages} 页")
        # 导出 PDF (wdExportFormatPDF=17)
        doc.ExportAsFixedFormat(PDF, 17)
        print("PDF 已导出:", PDF)
    finally:
        doc.Close(SaveChanges=False)
finally:
    app.Quit()
    time.sleep(1)
print("DONE")
