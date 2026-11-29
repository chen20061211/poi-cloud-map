# 决赛设计文档构建说明

`POI云图_决赛设计文档.docx` / `.pdf` 不是手工排版出来的，由本目录脚本生成，改动可复现。

## 重新生成

```powershell
# 1) 生成 DOCX（在仓库根执行，路径按脚本所在位置解析）
python docs/决赛/构建/build_design_doc.py

# 2) 刷新动态目录（Word TOC 域）
python "C:\Users\28559\AppData\Local\Doubao\User Data\Default\.doubao\agent_mode\workspace\.skills\word\scripts\catalogue.py" --file "docs/决赛/POI云图_决赛设计文档.docx"
```

若第 2 步提示「当前环境不支持更新目录域」，用 Word 打开文档后按 `Ctrl+A` → `F9`（更新整个目录）即可，效果一致。

## 导出 PDF 与页数核对

页数是硬指标（≤15 页，超页文档项封顶 5 分），必须用 Word 实测，不能估：

```powershell
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$d = $word.Documents.Open("<docx 的临时副本绝对路径>", $false, $true)
$d.Fields.Update() | Out-Null
$d.Repaginate()
$d.ComputeStatistics(2)            # 2 = 页数
$d.ExportAsFixedFormat("<pdf 绝对路径>", 17)   # 17 = PDF
$d.Close($false); $word.Quit()
```

先复制到 `%TEMP%` 再打开：直接打开仓库里的文件，遇到残留的 `~$` 锁文件会报错。

## 排版约定（改内容时别破坏）

- 页面 A4、页边距 2.3 cm、正文宋体 12pt、行距 1.12（为守住 15 页上限从 1.5 逐步收紧）。
- 编号只用一个体系：`1` → `1.1`，不混中文层级。
- 表题在表上方、图题在图下方，均 `keep_with_next`，不与表头/图片分页。
- 表格统一 `cantSplit`（行不跨页）+ 表头 `tblHeader`（跨页重复表头）；表头底纹只一种。
- 目录用 `fldChar` 三段式写在段落内；**不要**改成 body 层 `<w:fldSimple>`，也不要往 `pPr`/`tcPr` 末尾直接 `append` `w:shd`——这两种写法 Word 会拒绝打开文件（已踩过）。
- 代码块 8.5pt 等宽字体、单行不超过约 80 个半角字符，注释写短，避免折行溢出底纹。

## 事实来源

文内所有数字（632 单测 / 85% 覆盖率 / 30 项 HTTP 冒烟 / 192 前端 / 19 条 Playwright / 61 路径 67 操作 / 96.9%·98.4%·0.07ms）均可在仓库内复核：`scripts/ci-local.ps1`、`backend/scripts/smoke_http.py`、`docs/决赛/AI效果量化/评测结果_rules.json`。改数字前先重跑对应脚本，不要凭印象改。

## 数字的单一来源

文档正文的数字不再手改，统一写在 `metrics.json`：

```json
{ "backend_tests": 616, "coverage_pct": 85, "http_smoke": 30,
  "frontend_tests": 169, "e2e_tests": 15, "ci_steps": 10, "build_modules": 155 }
```

改数字的顺序是：先跑脚本拿到真实值 → 改 `metrics.json` → 改 `build_design_doc.py` 里引用到的表述
→ 重建 docx → 跑 `python scripts/check_docs_numbers.py` 校验六份文档是否都跟上了（CI 第 10 步就是它）。
这一步是二轮体检的教训：233 → 271、75% → 85% 曾散落在六份文档里靠手工 grep 补齐，漏一处就是两个互相矛盾的数字。
