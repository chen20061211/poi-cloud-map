"""生成决赛设计文档（≤15 页）。内容全部取自仓库内已实测的事实，不编数字。

用法：仓库根执行 `python docs/决赛/构建/build_design_doc.py`，
再用 Word 更新目录并导出 PDF（步骤见同目录 README.md）。
路径按仓库根定位，换机器不用改。
"""

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[3]
OUT = ROOT / "docs" / "决赛" / "POI云图_决赛设计文档.docx"
IMG = ROOT / "docs" / "images"

SONG, HEI, KAI, MONO, WEST = "宋体", "黑体", "楷体", "Consolas", "Times New Roman"


def set_font(run, cn=SONG, size=12, bold=False, color=(0, 0, 0), west=WEST):
    run.font.name = west
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor(*color)
    run._element.rPr.rFonts.set(qn("w:eastAsia"), cn)


P_AFTER_SHD = (
    "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap", "w:overflowPunct",
    "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:adjustRightInd",
    "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing", "w:mirrorIndents",
    "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment",
    "w:textboxTightWrap", "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr",
    "w:sectPr", "w:pPrChange",
)
TC_AFTER_SHD = (
    "w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark",
    "w:headers", "w:cellIns", "w:cellDel", "w:cellMerge", "w:tcPrChange",
)


def _shd(color):
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), color)
    return shd


def shade(element, hexcolor):
    """白底/浅灰底。OOXML 对 pPr、tcPr 的子元素顺序有强制要求，
    直接 append 会写出 Word 打不开的文件（实测过），所以按 schema 顺序插入。"""
    successors = TC_AFTER_SHD if element.tag.endswith("tcPr") else P_AFTER_SHD
    element.insert_element_before(_shd(hexcolor), *successors)


doc = Document()

# ---------- 页面 ----------
sec = doc.sections[0]
sec.page_width, sec.page_height = Cm(21), Cm(29.7)
sec.top_margin = sec.bottom_margin = Cm(2.2)
sec.left_margin = sec.right_margin = Cm(2.3)

normal = doc.styles["Normal"]
normal.font.name = WEST
normal.font.size = Pt(12)
normal._element.rPr.rFonts.set(qn("w:eastAsia"), SONG)
normal.paragraph_format.line_spacing = 1.09
normal.paragraph_format.space_before = Pt(0)
normal.paragraph_format.space_after = Pt(0)

# 注意：TOC 样式在 Word 更新域时才生成，行距等设置放在 update_and_export.py 中，
# 否则 40 条目录占两页、正文被推到 16 页，触发「≤15 页」红线。

# 页脚居中页码；封面不显示页码（首页页眉页脚不同）
sec.different_first_page_header_footer = True
_footer = sec.footer.paragraphs[0]
_footer.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
for kind, instr, text in [("begin", None, None), (None, " PAGE ", None),
                          ("separate", None, None), (None, None, "2"), ("end", None, None)]:
    _run = _footer.add_run()
    if kind:
        _fc = OxmlElement("w:fldChar")
        _fc.set(qn("w:fldCharType"), kind)
        _run._r.append(_fc)
    elif instr:
        _it = OxmlElement("w:instrText")
        _it.set(qn("xml:space"), "preserve")
        _it.text = instr
        _run._r.append(_it)
    else:
        _run.text = text
    _run.font.size = Pt(10.5)


def body(text, indent=True, size=12, space_after=3.5, align=None):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.first_line_indent = Pt(size * 2) if indent else Pt(0)
    pf.space_after = Pt(space_after)
    pf.alignment = align if align is not None else WD_ALIGN_PARAGRAPH.JUSTIFY
    r = p.add_run(text)
    set_font(r, SONG, size)
    return p


def h1(text):
    p = doc.add_paragraph(style="Heading 1")
    p.paragraph_format.space_before = Pt(12)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.keep_with_next = True
    r = p.add_run(text)
    set_font(r, HEI, 16, bold=True)
    return p


def h2(text):
    p = doc.add_paragraph(style="Heading 2")
    p.paragraph_format.space_before = Pt(9)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.keep_with_next = True
    r = p.add_run(text)
    set_font(r, HEI, 13.5, bold=True)
    return p


def caption(text):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.first_line_indent = Pt(0)
    pf.line_spacing = 1.09
    pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pf.space_before = Pt(2)
    pf.space_after = Pt(6)
    pf.keep_with_next = True
    r = p.add_run(text)
    set_font(r, SONG, 10.5)
    return p


def table_caption(text):
    """表题在表上方、与表头同页（keep_with_next 保证不被拆开）。"""
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.first_line_indent = Pt(0)
    pf.line_spacing = 1.09
    pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pf.space_before = Pt(6)
    pf.space_after = Pt(2)
    pf.keep_with_next = True
    r = p.add_run(text)
    set_font(r, SONG, 10.5)
    return p


def code(lines, size=8.5):
    for i, line in enumerate(lines):
        p = doc.add_paragraph()
        pf = p.paragraph_format
        pf.left_indent = Pt(6)
        pf.line_spacing = 1.0
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
        r = p.add_run(line if line else " ")
        r.font.name = MONO
        r.font.size = Pt(size)
        r._element.rPr.rFonts.set(qn("w:eastAsia"), SONG)
        shade(p._p.get_or_add_pPr(), "F5F5F5")
    doc.paragraphs[-1].paragraph_format.space_after = Pt(8)


def table(headers, rows, widths=None, size=10.5, align_right_cols=()):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.autofit = True
    hdr = t.rows[0]
    tr_pr = hdr._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    tr_pr.append(tbl_header)
    for i, text in enumerate(headers):
        cell = hdr.cells[i]
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = cell.paragraphs[0]
        p.paragraph_format.first_line_indent = Pt(0)
        p.paragraph_format.line_spacing = 1.05
        p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(1.5)
        p.paragraph_format.space_after = Pt(1.5)
        r = p.add_run(text)
        set_font(r, SONG, size, bold=True)
        shade(cell._tc.get_or_add_tcPr(), "F2F2F2")
        if widths:
            cell.width = Cm(widths[i])
    for row in rows:
        cells = t.add_row().cells
        # 同一行不允许跨页拆开
        tr = cells[0]._tc.getparent()
        tr_pr = tr.get_or_add_trPr()
        cant = OxmlElement("w:cantSplit")
        cant.set(qn("w:val"), "true")
        tr_pr.append(cant)
        for i, text in enumerate(row):
            cell = cells[i]
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            p = cell.paragraphs[0]
            p.paragraph_format.line_spacing = 1.05
            p.paragraph_format.space_before = Pt(1.5)
            p.paragraph_format.space_after = Pt(1.5)
            p.paragraph_format.first_line_indent = Pt(0)
            if i == 0:
                p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
            elif i in align_right_cols:
                p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            else:
                p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
            r = p.add_run(text)
            set_font(r, SONG, size)
            if widths:
                cell.width = Cm(widths[i])
    doc.paragraphs[-1] if False else None
    return t


def figure(path, width_cm, cap):
    doc.paragraphs[-1].paragraph_format.space_after = Pt(0) if doc.paragraphs else None
    p = doc.add_paragraph()
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.keep_with_next = True
    p.add_run().add_picture(str(path), width=Cm(width_cm))
    caption(cap)


def page_break():
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(0)
    p.add_run().add_break(WD_BREAK.PAGE)


# ============================================================
# 封面
# ============================================================
for _ in range(3):
    doc.add_paragraph()

p = doc.add_paragraph(style="Title")
p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
p.paragraph_format.space_after = Pt(18)
r = p.add_run("POI 云图")
set_font(r, HEI, 26, bold=True)

# Word 内置 Title 样式自带一条蓝色下边框，正式文档不要这条线：从样式定义里摘掉
title_style = doc.styles["Title"].element
for ppr in title_style.findall(qn("w:pPr")):
    for bdr in ppr.findall(qn("w:pBdr")):
        ppr.remove(bdr)

p = doc.add_paragraph()
p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
p.paragraph_format.space_after = Pt(14)
r = p.add_run("银行 / 小区空间情报与选址工作台")
set_font(r, KAI, 16)

p = doc.add_paragraph()
p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
p.paragraph_format.space_after = Pt(48)
r = p.add_run("智能应用创新开发大赛 · 决赛设计文档（赛题四）")
set_font(r, KAI, 12)

for label, value in [
    ("参赛院校", "深圳信息职业技术大学"),
    ("参赛赛题", "赛题四　银行 / 小区 POI 采集与查询"),
    ("代码版本", "final 分支（初赛版本 main 分支冻结于 2026-11-20）"),
    ("文档版本", "v1.0　2026 年 12 月"),
]:
    p = doc.add_paragraph()
    p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(8)
    r = p.add_run(f"{label}　")
    set_font(r, SONG, 11)
    r2 = p.add_run(value)
    set_font(r2, SONG, 11)

page_break()

# ============================================================
# 目录
# ============================================================
p = doc.add_paragraph()
p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
p.paragraph_format.space_after = Pt(12)
r = p.add_run("目　录")
set_font(r, HEI, 16, bold=True)

toc_p = doc.add_paragraph()
# 目录域必须用 fldChar 三段式（begin / instrText / separate / end）写在段落里。
# 之前试过在 body 层直接放 <w:fldSimple>，Word 会拒绝打开文件（实测），别再用那种写法。
for kind, instr, text in [("begin", None, None),
                          (None, ' TOC \\o "1-2" \\h \\z \\u ', None),
                          ("separate", None, None),
                          (None, None, "（目录将在此刷新）"),
                          ("end", None, None)]:
    run = toc_p.add_run()
    if kind:
        fc = OxmlElement("w:fldChar")
        fc.set(qn("w:fldCharType"), kind)
        run._r.append(fc)
    elif instr:
        it = OxmlElement("w:instrText")
        it.set(qn("xml:space"), "preserve")
        it.text = instr
        run._r.append(it)
    else:
        run.text = text
        set_font(run, SONG, 11)

page_break()

# ============================================================
# 1 项目概述
# ============================================================
h1("1　项目概述")

body("POI 云图是围绕赛题四做的银行网点与住宅小区空间情报与选址工作台。"
     "它把采集来的点位数据组织成「客户任务」而非并列的功能清单：一级菜单按任务命名为空间探索、"
     "台账检索、片区选址洞察，数据运营中心收进右上入口。系统内部让「抓取 → 清洗入库 → 多维查询 → "
     "用户纠错 → 审核回写 → 触发再抓取」连成一条能自己转起来的链路：查询行为本身会写出热点，"
     "热点又改变下一轮抓取的优先级。本文只描述决赛版本（final 分支）已经实现并有实测证据的部分；"
     "尚未在服务器上执行的项目会明确标注。")

h2("1.1　赛题定位与目标用户")
body("赛题四要求「采集 + 查询」两类能力。系统以商业选址与调研决策为主要场景，兼顾日常便民查询，"
     "服务四类真实任务："
     "① 银行网点规划、商业选址与市场调研人员，关注「片区竞对是否饱和、哪里是服务空白、新点开在哪」；"
     "② 外勤与财务人员，关注「有电话、有营业时间的有效网点，避免跑空」；"
     "③ 普通居民与购房者，关注「附近网点距离、营业状态与可解释房价」；"
     "④ 数据运营人员，关注「错误字段能快速纠错、审核回写有版本留痕」。"
     "四类用户共享同一套合规底层数据，按任务组织入口而非各自为政的数据孤岛。")
body("数据来源严格限定为高德地图官方「搜索 POI」Web 服务与 JS API，返回 GCJ-02 坐标，"
     "全链路不混坐标系；房产三个字段（均价、建成年代、物业费）高德不提供，深圳采用公开板块基准的"
     "合规预估并标注来源，绝不爬取房产网站；其余 9 城没有可溯源的区县级基准，小区价一律留空，"
     "界面只给城市级参考均价（中指院百城二手住宅样本均价，2026-10）并标注数据期，"
     "不拿城市均价冒充小区价。这条边界写在 9.2 节，也是答辩时最容易被追问的一点。")

h2("1.2　交付形态与运行方式")
body("三个容器：PostgreSQL 15 + PostGIS 3 数据库、FastAPI 后端、Nginx 托管的前端静态站点，"
     "由 docker compose 编排，前端容器反向代理 /api/* 到后端，数据库端口不映射到宿主机。"
     "纯净服务器上只需要 Docker、代码和三个高德 Key，一条 deploy.sh 命令即可从零起服务；"
     "AI 能力是可选增强，不填任何大模型配置也能完整运行（见 7.2 节）。")

h2("1.3　技术栈与选型依据")
table_caption('表 1　技术栈与选型依据')
table(
    ["层次", "技术", "选择理由（针对本赛题）"],
    [
        ["后端", "FastAPI + Pydantic v2 + SQLAlchemy 2 + Python 3.11",
         "接口与校验模型同一份定义，Swagger 直接就是接口文档；Pydantic 白名单天然挡住越权字段"],
        ["数据", "PostgreSQL 15 + PostGIS 3",
         "「附近查询」用 geography 生成列 + GiST 索引下推到数据库，替代全表拉内存算距离"],
        ["前端", "Vue 3 + Vite + 高德 JS API + supercluster",
         "点位全量一次载入后本地聚类，拖动缩放零网络请求，避免每次移动都重建上千 Marker"],
        ["交付", "Docker Compose + Nginx",
         "三容器一条命令起停，纯净服务器零依赖；Nginx 同时承担静态托管与反代"],
        ["AI", "OpenAI 兼容 Chat Completions（DeepSeek）",
         "协议通用不锁厂商，没有 Key 时自动降级为规则引擎"],
    ],
    widths=[2.0, 5.4, 8.8],
)

# ============================================================
# 2 业务闭环
# ============================================================
h1("2　业务闭环设计")

h2("2.1　六环主闭环")
body("闭环的判定标准不是「功能多」，而是「任何一环断开，后面的环都会失去数据」。"
     "本系统的六环从抓取开始，到触发再抓取结束，首尾相接：")
table_caption('表 2　业务闭环六环：每环产出的数据与断链后果')
table(
    ["环节", "做什么", "产生什么数据", "断了会怎样"],
    [
        ["① 数据抓取", "高德 Web 服务按行政区 / 关键词分页抓银行、小区", "crawl_tasks 任务与原始记录",
         "没有数据源，后面五环全部空转"],
        ["② 清洗入库", "字段归一、坐标校验、poi_id 增量去重、写版本记录", "banks / communities / data_versions",
         "重复与脏坐标会污染所有查询与估价"],
        ["③ 多维查询", "地图 / 列表 / 组合关联 / 统计 / 一句话查", "query_logs 查询行为",
         "用户不知道数据存在，数据资产没有价值"],
        ["④ 用户纠错", "对具体字段提交新值，进入待审队列，AI 给建议", "corrections（pending）",
         "错误数据无人可改，只能等下一次抓取覆盖"],
        ["⑤ 审核回写", "令牌审核，字段白名单校验后回写主表并留痕", "corrections（approved）+ data_versions",
         "纠错只是留言，不改变任何查询结果"],
        ["⑥ 触发更新", "按热点区县与数据陈旧度重排抓取优先级", "调度记录 + 新一轮抓取",
         "闭环退回单向流水线，用得越多数据反而越旧"],
    ],
    widths=[2.0, 5.4, 4.4, 4.4],
)
figure(IMG / "closed_loop.png", 12.6, "图 1　业务闭环流程图")

h2("2.2　两条被刻意做实的回路")
body("第一类回路是「查询 → 热点 → 抓取优先级」。每次列表、搜索、一句话查都写一条 query_logs，区县热点直接"
     "参与调度排序，并叠上「数据陈旧度」：越久没更新的记录越先抓。「用得越多、数据越新」不是口号，"
     "而是可被 hot-regions 计数验证的排序变化。")
body("第二类回路是「纠错 → 审核 → 版本」。审核通过不是覆盖了事：写主表的同一条事务里写 data_versions，"
     "记录改了哪个字段、改前改后是什么；地图缓存以版本 id 作指纹，主表一变缓存自动失效，刷新即可见，"
     "不用等 TTL 过期。这让「数据可追溯」落到具体实现，也给「怎么证明纠错生效」一个可演示的答案。")

h2("2.3　闭环怎么量化")
body("系统提供三个只读统计接口把闭环讲成数字：新鲜度（按区县的四维指标与 14 天趋势）、"
     "热点区域（累计查询计数）、闭环指标（纠错采纳率、平均审核时长、真实值占比）。"
     "三者全部由真实表聚合，趋势不做插值、不预生成假数据；没有数据时接口返回空集合而不是编一个曲线。")

# ============================================================
# 3 架构
# ============================================================
h1("3　系统架构与模块交互")

h2("3.1　分层结构")
body("系统分五层：浏览器层、前端层、接入层、后端层、数据层，外部依赖只有高德（Web 服务与 JS API）"
     "和可选的大模型服务。层与层之间只有两种关系——同步 REST 调用和数据库读写，没有隐藏的旁路，"
     "所以任何一个模块都可以被单独替换或降级（图 2）。")
figure(IMG / "architecture.png", 15.2, "图 2　系统架构与模块交互图")

h2("3.2　模块职责")
table_caption('表 3　后端模块职责与关键设计')
table(
    ["模块", "职责", "关键设计"],
    [
        ["api/poi_routes.py", "21 条路由、入参校验、鉴权三态", "高频查询接口挂具名 response_model，字段级契约进 Swagger"],
        ["api/schemas.py", "响应模型（10 类）", "字段可空 + extra=allow：宁可透传新字段，也不静默裁掉"],
        ["services/crawler.py", "抓取、限频、去重、失败可观测", "分页去重按 poi_id；失败原因落库，配额耗尽可解释"],
        ["services/poi_service.py", "列表 / 地图 / 框选 / 附近关联", "排序字段白名单；附近查询下推 PostGIS，缺扩展时降级 Haversine"],
        ["services/search_service.py", "中文子串 + pg_trgm + 拼音", "零高德配额的本地搜索，别名展开（招行→招商银行）"],
        ["services/map_cache.py", "点位缓存 / 统计缓存 / 拼音索引", "版本 id 作 ETag 指纹，写入即失效；统计 LRU 短缓存，pinyin 列下推 SQL"],
        ["services/estate_service.py", "房产三字段合规预估", "公开锚点校准 + 固定随机种子可复现；核实后标 user_verified"],
        ["services/feedback_service.py", "纠错审核 / 闭环指标 / 异常巡检", "白名单 + 版本留痕，支持批量审核；指标由真实表聚合，异常自动扫描"],
        ["services/ask_service.py", "一句话查解析与执行", "模型只输出白名单条件、无 SQL 权限；支持半径与球面距离排序"],
        ["services/ai_service.py", "审核建议、NL、SSE 进度", "降级不抛异常；抓取进度状态变化实时推、终态断开且反代禁缓冲"],
    ],
    widths=[4.6, 5.4, 6.2],
)

body("前端同构地分成三层：视图（src/views/*.vue，只留模板与装配）、逻辑（如 "
     "src/views/map/useMapView.js，地图生命周期、图层与聚类渲染、搜索与一句话查、定位、"
     "信息卡与周边、框选、热力图，共 132 个绑定）、样式（src/styles/*.css，由 "
     "<style scoped src> 引用）。地图视图因此从 1861 行降到 483 行，而模板与样式一字未改——"
     "拆分只搬逻辑，避免把裸通用选择器（.close / .mini-btn）暴露成全局样式。")

h2("3.3　三条关键数据流")
body("抓取入库：定时或手动触发 → 抓取队列（同一时刻只允许一个任务，重复触发返回 409）→ 分页拉取 → "
     "字段归一与坐标校验 → 按 poi_id 增量写入 → 写 data_versions → 主动失效地图缓存。"
     "整条链路里唯一会失败的地方是外部 API，因此失败被拆成三类落库：配额耗尽、网络错误、返回格式异常，"
     "运营面板能直接看到「为什么这批没抓成」。")
body("查询与缓存：前端打开图层 → GET /api/poi/map 全量拉一次（gzip 后可压到原体积的 14.2%）→ "
     "浏览器内按图层建索引、按视野聚类；再次进入该图层走 If-None-Match 协商，服务端未变返回 304，"
     "前端保留内存数据、不重建 Marker。拖动与缩放只在本机做聚类查询，配合按缩放级别 LOD 网格抽稀与 "
     "Medoid 质心吸附（按 cluster_id 缓存 + 每帧预算护栏），远景清爽且不发请求。")
body("反馈回写：用户提交纠错 → AI 或规则给出建议 → 令牌审核 → 白名单校验后写主表 → 写版本 → "
     "失效缓存。一次纠错从提交到在地图上可见，最多一次刷新。")

# ============================================================
# 4 接口
# ============================================================
h1("4　核心接口定义")

h2("4.1　接口面与字段级契约")
body("决赛版本在初赛接口面之上新增空间查询、金融便利度、批量审核、SSE 进度与质量巡检等能力，"
     "完整路由以运行期 /api/docs 的 OpenAPI 为准。高频读接口全部挂了具名响应模型，"
     "Swagger 上是字段级契约而不是自由 dict；其余写接口的入参用 Pydantic 模型约束。下表是团队与前端对接时"
     "真正在用的六个接口。")
table_caption('表 4　六个高频查询接口')
table(
    ["接口", "关键参数", "响应模型与要点"],
    [
        ["GET /api/poi/banks", "city、district、bank_type、keyword、has_phone/has_hours、page≥1、page_size≤100、sort_by、order",
         "BankPageOut：total / page / page_size / items[]；排序只接受白名单字段"],
        ["GET /api/poi/communities", "同上 + price_min/max、year_min/max（交叉校验）",
         "CommunityPageOut：含 price_low/high、confidence、property_fee 等弹窗字段"],
        ["GET /api/poi/map", "city、district、layers、视野裁剪四参数（需成对）、per_district、limit",
         "MapPointsOut：banks[] + communities[]；自带 ETag，命中返回 304"],
        ["GET /api/poi/bounds", "min_lng / min_lat / max_lng / max_lat + layers",
         "BoundsOut：矩形范围内点位与计数；边界非法直接 400"],
        ["GET /api/poi/search", "keyword、lng/lat（成对）、layers、limit≤50",
         "SearchOut：items[] 带 distance（传了坐标才有），零高德配额"],
        ["POST /api/poi/ask", "body：q（1–120 字）、lng/lat 可选、radius_m（100–50000）",
         "AskOut：interpreted + results（带 distance）+ source/degraded/fallback"],
    ],
    widths=[4.2, 6.4, 5.6],
)
body("本轮另增六个接口：GET /community/{id}/finance-score 给三项可解释分与等级、"
     "POST /corrections/batch-review（≤50 条逐条容错）、"
     "GET /crawl/tasks/{id}/stream 以 SSE 实时推进度（终态推 done 并断开、反代禁缓冲）、"
     "GET /stats/anomalies 自动扫坐标 / 字段 / 均价异常与跨源重复；"
     "以及面向选址调研的 GET /poi/site-assess（任意坐标 + 半径，PostGIS ST_DWithin+GiST 优先、异常降级 Haversine）、"
     "GET /poi/stats/district-supply-demand（各区县银行数 / 品牌数 / 小区数 / 加权均价与五档供需信号）与 "
     "GET /poi/stats/blank-micro-areas（O(N) 空间哈希网格 + 3×3 邻域 + 切比雪夫 NMS 抑制，自动挖掘 Top N 空白微片区）。")

h2("4.2　接口层的三条硬规矩")
body("第一，字段全部可空。数据库里存在大量历史 NULL（老抓取没有营业时间、估价只有区间没有单值），"
     "把字段设成必填会让存量脏数据把 200 打成 500。可空是「承认数据现状」，配合前端空值占位，"
     "而不是把问题藏起来。")
body("第二，extra=allow。响应模型允许透传未声明的字段。原因是服务层在演进，"
     "新加的字段如果被模型静默裁掉，前端会「看起来没数据、其实后端有」——这类 bug 最难查。"
     "宁可让 Swagger 少列一个字段，也不要在序列化层偷偷丢数据。")
body("第三，契约靠测试守，不靠自觉。test_api_contract.py 用轻量应用断言六个接口的响应模型名、"
     "operationId 唯一性、每个接口必有 summary 与文档字符串。这类退化成「自由 dict」不会报错、"
     "只有专门测试能拦住。")

h2("4.3　错误码与降级语义")
table_caption('表 5　错误码与降级语义')
table(
    ["场景", "返回", "语义"],
    [
        ["参数越界 / 白名单字段非法", "400", "明确告知哪个参数、允许范围"],
        ["写接口无令牌或令牌不匹配", "401", "常量时间比较，不泄漏令牌长度"],
        ["重复触发抓取（已有任务在跑）", "409", "有界队列，避免抓取风暴"],
        ["Pydantic 校验失败（如只给经度）", "422", "字段级错误信息，成对参数必须成对给"],
        ["服务端未配置令牌且匿名写被禁止", "503", "fail-closed：宁可不可用，不可越权"],
        ["AI 不可用", "200 + degraded=true", "降级不是错误：结果照常返回，来源如实标注"],
        ["一句话查抓不到任何条件", "200 + fallback=true", "改走整句关键词检索，并在 notes 说明原因"],
    ],
    widths=[6.0, 3.4, 6.8],
)

h2("4.4　一次「一句话查」的响应")
body("响应里同时给出机器可读的条件（filters）、人看的标签（chips）、被忽略条件的说明（notes），"
     "以及这次解析是谁做的。前端把 chips 直接铺在结果上方，用户能立刻看出系统理解对了没有。")
code([
    "POST /api/poi/ask",
    '{"q": "南山区均价5万以下、2000年以后、最便宜的10个小区"}',
    "200 OK → source=rules, degraded=true,",
    'interpreted.filters={"district":"南山区","price_max":5.0,"year_min":2000,"sort_by":"price","order":"asc","limit":10}',
    'interpreted.chips=["南山区","均价≤5万","2000年以后","价格从低到高","10条"]',
    "results={total:1,items:[{name,price_low:4.2,...}]}, result_count=1, latency_ms=12",
])

h2("4.5　房价为什么是这个数：可逐项核对的构成解释")
body("均价是模型算出来的，只给一个数字不够。决赛新增只读接口 GET /api/poi/community/{id}/price-explain，"
     "把一次估价拆成四段可核对的结构：公开基准带（板块或区县区间 + 数据期）、特征调整（逐条列出名称与配套的加成百分比，"
     "如「命中高端关键词 +18%」「含地铁 +8%」）、经验波动带（带宽与来源）、参考可信度（基础分 + 各加分项，"
     "超过 100% 时单列「上限截断」，使各项之和恰等于最终得分）。点估计直接取库值而不重算，权重只有 feature_factors() "
     "一处定义、入库与解释共用，所以解释里的数字与卡片逐元一致；小区不存在 404、尚无均价 409。")
body("前端做成「点开才请求」的内联折叠，信息卡与列表卡片都能就地展开，同一张卡 60 秒内重复开合不再请求；"
     "口径边界写明「基准不是住建部门板块级均价」「区间不是统计置信区间」「估价不是成交价」「只有审核通过的真实标注才参与插值」。"
     "同一轮把首屏流畅度写成预算：首屏只请求当前图层，空闲时预热另一层并建好索引，切层变纯本地渲染；"
     "e2e 3 条锁住「首屏出点 < 3 s」「预热后地图请求恰 2 次」「切层 < 400 ms 且请求数不增」，界面同步升级到统一设计令牌。")

# ============================================================
# 5 表结构
# ============================================================
h1("5　关键表结构")

h2("5.1　六张表与职责")
table_caption('表 6　六张表与职责划分')
table(
    ["表", "职责", "关键点"],
    [
        ["banks", "银行网点主表", "poi_id 唯一键；bank_type/地址/电话/营业时间/经纬度"],
        ["communities", "住宅小区主表", "均价区间与可信度、建成年代、物业费、配套标签"],
        ["data_versions", "数据变更留痕", "每次抓取 / 审核 / 估价一条，地图缓存以最新 id 为指纹"],
        ["crawl_tasks", "抓取任务与结果", "状态、新增数、失败原因（配额 / 网络 / 格式）"],
        ["corrections", "纠错工单", "pending/approved/rejected + AI 建议与来源"],
        ["query_logs", "查询行为流水", "驱动热点统计、漏斗与闭环指标的唯一事实来源"],
    ],
    widths=[3.6, 5.2, 7.4],
)

h2("5.2　字段级结构与索引")
body("两张主表共用同一套骨架：id 主键、poi_id 唯一键、名称、地址、区县、GCJ-02 经纬度；差异在业务字段上——"
     "banks 记银行类型、营业时间、电话，communities 记均价区间、可信度、建成年代、物业费与配套标签。"
     "四张运营表分别承担版本留痕、任务可观测、纠错流转与查询流水，彼此只通过主键与 version_id 关联，"
     "不做跨表冗余（图 3）。")
figure(IMG / "er_diagram.png", 15.0, "图 3　核心数据表结构与关联")
body("索引上有两处关键设计。第一处是 banks / communities 的 poi_id 唯一索引：增量抓取按它判重，"
     "重复抓取不产生重复行，也让「抓十次和抓一次结果一样」。第二处是 location 生成列——"
     "由经纬度算出 geography 类型并建 GiST 索引，「附近银行 / 周边小区」因此能下推成一条带索引的 SQL，"
     "而不是把全表拉进内存逐条算球面距离；缺少 PostGIS 时自动退回应用层 Haversine，返回结构与排序不变。")
body("价格存区间（price_low / price_high）而不是单值，是为了不把「估算」伪装成「实测」：区间宽度本身就是"
     "不确定性的表达，配上 confidence 分级与 price_source（estimated / user_verified），"
     "用户能一眼看出这个数字是公开基准推的、还是被核实过的。")

h2("5.3　四条设计约定")
body("一是 poi_id 唯一键 + 逐页提交：抓取中断可续，重复抓不产生重复行。"
     "二是自由文本一律 TEXT，避免长度超限把整批写入打回。"
     "三是时间统一 UTC 存储、接口以 ISO 8601 返回，前端按本地时区显示。"
     "四是启动时幂等迁移（information_schema 判定 + ADD COLUMN IF NOT EXISTS），"
     "存量库直接升级不用重建——这条是为了「纯净服务器能起来」而不是为了好看。")

# ============================================================
# 6 部署
# ============================================================
h1("6　从零到一的精确部署步骤")

h2("6.1　前置条件与拓扑")
body("一台干净的 Linux 服务器（建议 2 核 4G，Ubuntu 22.04），只需要 Docker、Git 和三个高德 Key"
     "（后端 AMAP_KEY、前端 VITE_AMAP_KEY、安全密钥 VITE_AMAP_SECURITY_CODE）。"
     "系统不依赖任何外部数据库、消息队列或对象存储，数据库随容器起在同一个 compose 网络里。")

h2("6.2　部署命令")
code([
    "# 1) 安装 Docker 与 Compose v2",
    "curl -fsSL https://get.docker.com | sh",
    "docker -v && docker compose version",
    "",
    "# 2) 取代码（决赛版本）",
    "cd /opt && git clone <仓库地址> poi-yuntu && cd poi-yuntu",
    "",
    "# 3) 三个 Key 通过环境变量交给 deploy.sh，脚本会写进正确的 .env",
    "export AMAP_KEY=<后端 Key>",
    "export VITE_AMAP_KEY=<前端 Key>",
    "export VITE_AMAP_SECURITY_CODE=<安全密钥>",
    "export AMAP_CITY=深圳",
    "",
    "# 4) 部署（--clean 先清旧容器与镜像，从零构建）",
    "./deploy.sh --clean",
])
body("deploy.sh 做了四件容易漏的事：自动生成高强度的 ADMIN_TOKEN 与 SECRET_KEY（写进不入库的 .env）；"
     "把 ALLOW_ANONYMOUS_ADMIN 置为 false，让写接口默认 fail-closed；构建前检查前端 Key 是否进入构建上下文"
     "（前端 Key 是构建期注入的，缺了会「页面能开、地图全白」）；启动后轮询 /api/health 直到通过才退出。")

h2("6.3　验收自检")
body("部署脚本自己会轮询 /api/health，但人工复核仍要按下面四条走一遍，"
     "四条都过才算真的起来：三个容器状态正常、健康检查返回 db 正常、首页返回 200、Swagger 返回 200。", indent=True)
code([
    "docker compose ps",
    "curl -s http://localhost/api/health",
    "curl -s -o /dev/null -w '%{http_code}' http://localhost/",
    "curl -s -o /dev/null -w '%{http_code}' http://localhost/api/docs",
])
body("/api/health 里的 db、schema_ok、crawl.mode、ai 四个字段是刻意暴露的：任何一个异常都能从这一个"
     "接口看出来，不必翻容器日志。这也是现场演示时最先展示的一张画面。")

h2("6.4　升级与回滚")
body("升级用同一个命令：git pull 后重新 deploy.sh。回滚有明确判定标准，不是把容器停掉："
     "记下当前可用提交（git rev-parse --short HEAD）→ 切到新提交重建 → 若 /api/health 不通过，"
     "切回原提交并用 --clean 重建 → 再次用健康检查证明它回来了。"
     "代码与镜像同时退回，才算回滚完成。")

h2("6.5　双副本高可用（附加项）")
body("另提供 docker-compose.ha.yml：两个 backend 副本 + 边缘 Nginx 按 upstream 轮询，"
     "被动健康检查 max_fails=3 / fail_timeout=5s，配合 proxy_next_upstream 让「连不上的那一次请求」"
     "改派给幸存副本；响应头 X-Replica 标明本次由哪个副本作答，kill 演练时它就是证据。"
     "两个取舍需要说明：只有前端容器暴露 80 端口，后端副本不映射宿主机，暴露面与单副本版一致；"
     "备副本关掉定时抓取（单机无选主，两个副本同时抓会互相覆盖写库），代价是主副本故障期间定时抓取暂停，"
     "读写接口不受影响。演练脚本 scripts/ha-drill.sh 按「基线 → 边杀边打 → 拉回」三段判定，"
     "2026-11-29 已在服务器实跑：kill 期间 30 个请求 0 失败（其中 6 次当场改派），"
     "pg_dump 恢复进临时库后三张表行数逐表一致，两份日志均已留存。")

# ============================================================
# 7 AI
# ============================================================
h1("7　AI 服务集成说明")

h2("7.1　两处用法与一条边界")
body("系统用了两处 AI，都是「辅助决策」而不是「替人决策」：一是用户提交纠错后，生成一条 25–60 字的"
     "中文审核建议（建议通过 / 人工复核 / 建议拒绝），管理员最终拍板；二是「一句话查」，把口语需求解析成"
     "结构化筛选条件。两处共用同一套调用封装，也共用同一套降级策略。")
body("边界只有一句：模型只输出结构化条件，没有 SQL 权限。解析结果必须映射到已有查询接口的"
     "参数白名单上，因此模型不可能查出不存在的字段、也不能绕过排序白名单。这既是安全考虑，"
     "也是可解释性考虑——出现怪结果时，能一眼看出是「条件抽错了」还是「数据里没有」。")

h2("7.2　三层降级")
table_caption('表 7　一句话查的三层降级')
table(
    ["层", "触发条件", "行为", "用户看到什么"],
    [
        ["① 大模型解析", "配置了 Key 且调用正常", "输出条件 JSON，再过 Pydantic 白名单校验",
         "结果 + chips + source=llm"],
        ["② 规则引擎", "无 Key / 超时 15s / 非 2xx / JSON 解析失败", "正则与同义词表解析同一套条件，结构完全一致",
         "结果 + chips + source=rules、degraded=true"],
        ["③ 整句关键词兜底", "一条条件都没抓到（乱码、无实义词）", "不猜不空转，改走本地关键词检索并说明原因",
         "fallback=true + 少量或 0 条结果"],
    ],
    widths=[3.2, 5.0, 4.6, 3.4],
)
body("降级不是「出错」，是一种正常状态：响应照返回、来源如实标注，前端把「本地规则解析」或「大模型」"
     "直接写在结果上方。演示现场拔掉 Key 也能完整跑完闭环，这一点在 7.4 的量化里同样成立。")

h2("7.3　调用参数与提示词约束")
body("调用走 OpenAI 兼容的 /chat/completions，temperature=0.1、max_tokens=400、超时 15s、stream=false。"
     "DeepSeek 的推理模型默认开启思考链，思考内容会先吃光 token 预算导致正式回答为空，"
     "因此 payload 显式带 thinking 关闭标记。提示词把输出格式钉死为一句建议或一段 JSON，"
     "并明确「不确定就说明不确定」，避免模型编造字段。发送内容只含数据类型、字段名、新旧值与用户说明，"
     "不含经纬度、密钥或身份信息。")

h2("7.4　量化与口径")
body("AI 效果用 64 条中文标注集在本地评测：规则引擎一列的意图与字段完全一致率 96.9%、字段级一致率 98.4%、"
     "单句解析耗时 0.07 毫秒；大模型一列需要 Key 才能跑，脚本在没有 Key 时直接退出（exit 2），"
     "不出假数字。答辩时这两列分开报，不合并成一个「准确率」——规则列是确定性结果，"
     "模型列依赖当时的服务状态，混在一起就失去可比性。")

h2("7.5　开发期分工与过程可核验性")

body("运行期只接一家（DeepSeek，见 7.1–7.4），因为运行期要的是可替换、可降级、可复现；"
     "开发期反过来，刻意用不同模型交叉验证：初步框架由 DeepSeek V4.1 Flash 完成，"
     "算法优化与客户视角分析交给 Gemini 4 Neon，整稿审查由 Gemini 4 Carbon 做，"
     "部署与收尾回到 DeepSeek；更早的模块化升级阶段，后端由 Kimi、前端由 GLM 分别承担。"
     "换模型的代价是上下文要重述、口径要人工对齐，收益是同一份代码被不同视角挑错——"
     "「谁在哪个阶段改了什么」全部落在 git 提交里，可逐条对回。")

body("过程本身也可核验，两条公开会话均无需登录：")
body("workbuddy.link/p/zODurovUV3pAAX8fX2wxvE　主开发会话，记录从读比赛文档、"
     "接赛题 D 到设计、实现、测试、部署的全过程。")
body("workbuddy.link/p/hw3H12tlSbLDfkGzoZgMHt　换题分析，记录原报 A 题、"
     "因赛制调整被分到 D 时「骨架复用、业务重写」的判断依据。")

# ============================================================
# 8 质量验证
# ============================================================
h1("8　质量验证与工程规范")

h2("8.1　自动化检查矩阵")
table_caption('表 8　自动化检查矩阵与实测结果')
table(
    ["检查", "覆盖什么", "实测结果"],
    [
        ["静态检查", "后端 ruff（E9+F）、前端 ESLint（no-undef / no-unreachable 等）", "双端 0 问题"],
        ["后端单测 + 覆盖率", "清洗 / 归一 / 估价 / 缓存 / 安全 / 契约 / 空间查询 / 批量审核 / SSE / 异常巡检 / 网格挖掘 / 路由级 HTTP；--cov=app", "633 passed，总覆盖 85%"],
        ["HTTP 冒烟", "临时 SQLite 真起应用，7 组 30 项断言（含 ETag 304、fail-closed 503）", "30 项全通过"],
        ["前端单测", "请求门闩、周边卡片、选址快评与 HHI 评分、LOD/Medoid、五维雷达归一化、鉴权与缓存、模板绑定完整性", "194 passed"],
        ["浏览器级 e2e", "Playwright 19 条：主流程 / 样式表 / 错误文案 3 / 地图 4 / 价格与性能 3 / 新功能 4 / 布局体检等", "19 passed"],
        ["依赖扫描", "pip-audit / npm audit", "两端零已知漏洞"],
        ["部署制品检查", "两份 compose 解析 + 高可用配置断言 + 演练脚本语法", "通过"],
    ],
    widths=[3.4, 10.0, 3.4],
)
body("同一组检查有两个入口：GitHub Actions 工作流与本地 scripts/ci-local.ps1（一条命令复现）。CI 平台侧尚未开通，"
     "故本文只声称「本地等价脚本跑通」，不声称「已上线 CI」。")

h2("8.2　覆盖率口径")
body("85% 是「本机 SQLite + 假外部服务」下的加权总覆盖率。main.py 为 0% 是刻意的：单测不导入它（会建表、"
     "跑迁移与调度器），改由 HTTP 冒烟真起应用覆盖；PostGIS 专属分支与真实抓取本地跑不到，故不称「全链路 85%」。")

h2("8.3　已知未验证项")
body("以下一项尚未执行、交付前须补齐：纯净服务器从零部署录屏（分镜已写好、未实拍）。"
     "写在正文而不是等被问到，因为「知道哪里没验证」也是能力。")

# ============================================================
# 9 取舍
# ============================================================
h1("9　关键取舍与创新点")

h2("9.1　五个取舍")
table_caption('表 9　五个关键取舍')
table(
    ["取舍", "选择", "放弃的选项与原因"],
    [
        ["房产字段", "公开板块基准预估 + 用户核实标注", "不爬房产网站：反爬与法律风险不可控，且数据来源无法自证"],
        ["地图渲染", "全量拉一次 + 前端聚类 + ETag", "不做后端视野裁剪：每拖动一次都要请求，卡顿来自重建 DOM 而非带宽"],
        ["AI 定位", "结构化条件白名单 + 三层降级", "不让模型直接生成 SQL：不可审计、不可复现，出错也无法解释"],
        ["估价来源", "区间 + 可信度分级", "不输出单值：单值会让人误以为精确，区间宽度本身是信息"],
        ["数据源与缓存", "唯一官方 API + 版本 id 作指纹", "不解析网页（配额与合规不可控）；不只靠 TTL，否则「刚纠错完刷新还是旧值」"],
    ],
    widths=[3.0, 6.0, 7.8],
)

body("本轮增强围绕「查得准、看得见、能决策」：一句话查补 radius_m（100–50000 米）与球面距离排序；"
     "选址潜力分拆成供给稀缺度 45% / 客群消费力 35% / 竞对格局 20%（拥挤衰减 × HHI 非垄断系数，缺项权重重分配）；"
     "性能与治理同轮落地：统计 LRU 短缓存（TTL 120 秒）、拼音下推 SQL、CSV 流式导出保留 BOM、"
     "SSE 抓取进度、异常巡检自动扫坐标 / 字段 / 均价，均带专项回归用例。")

h2("9.2　合规边界与已知限制")
body("合规三条：只用高德官方接口并守配额；房产三字段不碰房产网站——实测链家 robots "
     "全站 Disallow、安居客留「Allow: /」却点名关掉 9 个机器人 UA，态度同为拒绝自动采集，"
     "故小区级真实价不采、也不换 UA 绕过名单，"
     "深圳只做公开基准区间预估并标 estimated，其余 9 城仅展示可溯源的城市级样本均价；"
     "纠错须人工审核才写主表。限制：估价是区间非成交价，不能作交易依据；城市级参考均价是"
     "城市口径、不代表单个小区；新鲜度取决于抓取频率；无 Key 时一句话查仅覆盖常见句式。")

doc.save(str(OUT))
print("saved:", OUT)
print("paragraphs:", len(doc.paragraphs), "tables:", len(doc.tables))


