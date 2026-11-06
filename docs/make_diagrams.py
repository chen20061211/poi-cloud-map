"""生成项目文档用的三张正式图（PNG + SVG，可复现）。

运行：
    py -3.11 docs/make_diagrams.py
输出：docs/images/{architecture,closed_loop,er_diagram}.{png,svg}

图件对应官方评分要求中的「系统架构与模块交互图」「关键表结构」「业务闭环流程图」。
配色沿用前端主题：主蓝 #3370ff、成功绿 #07c160、强调橙 #ff8800、紫 #a855f7。
"""
from __future__ import annotations

import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Circle

# 中文字体（Windows 自带；其它平台可改成 Noto Sans CJK SC）
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

OUT = Path(__file__).resolve().parent / "images"
OUT.mkdir(exist_ok=True)

BLUE, GREEN, ORANGE, PURPLE = "#3370ff", "#07c160", "#ff8800", "#a855f7"
INK, MUTED, LINE, BG = "#1d2433", "#6b7484", "#c9d2e3", "#ffffff"
LAYER = "#f5f8ff"


def new_canvas(w=12, h=8):
    fig, ax = plt.subplots(figsize=(w, h), dpi=160)
    fig.patch.set_facecolor(BG)
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")
    return fig, ax


def box(ax, x, y, w, h, title, sub="", fc="#ffffff", ec=LINE,
        tc=INK, fs=10.5, sub_fs=8.2, lw=1.2, rounding=1.2):
    """圆角框：标题 + 可选副标题。"""
    patch = FancyBboxPatch(
        (x, y), w, h,
        boxstyle=f"round,pad=0.25,rounding_size={rounding}",
        facecolor=fc, edgecolor=ec, linewidth=lw, zorder=2,
    )
    ax.add_patch(patch)
    if sub:
        ax.text(x + w / 2, y + h * 0.63, title, ha="center", va="center",
                fontsize=fs, color=tc, fontweight="bold", zorder=3)
        ax.text(x + w / 2, y + h * 0.28, sub, ha="center", va="center",
                fontsize=sub_fs, color=MUTED, zorder=3)
    else:
        ax.text(x + w / 2, y + h / 2, title, ha="center", va="center",
                fontsize=fs, color=tc, fontweight="bold", zorder=3)


def layer(ax, x, y, w, h, label, fc=LAYER, ec="#dbe5fb"):
    patch = FancyBboxPatch(
        (x, y), w, h, boxstyle="round,pad=0.3,rounding_size=1.5",
        facecolor=fc, edgecolor=ec, linewidth=1.0, linestyle="--", zorder=1,
    )
    ax.add_patch(patch)
    ax.text(x + 1.4, y + h - 2.2, label, ha="left", va="top",
            fontsize=9, color=MUTED, fontweight="bold", zorder=3)


def arrow(ax, p1, p2, color=BLUE, rad=0.0, dashed=False, text=None,
          text_pos=None, lw=1.6):
    a = FancyArrowPatch(
        p1, p2, arrowstyle="-|>", mutation_scale=13,
        color=color, linewidth=lw, zorder=4,
        linestyle="--" if dashed else "-",
        connectionstyle=f"arc3,rad={rad}",
    )
    ax.add_patch(a)
    if text:
        tx, ty = text_pos or ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2 + 1.6)
        ax.text(tx, ty, text, ha="center", va="center", fontsize=8,
                color=color, zorder=5,
                bbox=dict(boxstyle="round,pad=0.2", fc="#ffffff", ec="none", alpha=0.9))


def save(fig, name):
    for ext in ("png", "svg"):
        fig.savefig(OUT / f"{name}.{ext}", dpi=160, bbox_inches="tight",
                    pad_inches=0.15, facecolor=BG)
    plt.close(fig)
    print("生成", name)


# ============================================================ 1. 架构图
def architecture():
    fig, ax = new_canvas(12.6, 8.4)
    ax.text(50, 98, "POI 云图 · 系统架构与模块交互图", ha="center",
            fontsize=15, fontweight="bold", color=INK)

    # 用户层
    box(ax, 36, 88, 28, 7, "用户 / 评委演示（浏览器）", "地图 · 列表 · 统计 · 数据运营",
        fc="#eef4ff", ec=BLUE, tc=BLUE, fs=11)

    # 前端层
    layer(ax, 3, 67, 74, 18, "前端层  Vue 3 + Vite（视图懒加载 + vendor 分包）")
    fe = [("地图查询", "supercluster 本地聚类"), ("列表查询", "筛选 / 排序 / 分页"),
          ("统计图表", "密度 / 价格 / 热点"), ("数据运营", "抓取 / 审核 / 反馈")]
    for i, (t, s) in enumerate(fe):
        box(ax, 5 + i * 18, 70.5, 16.5, 10, t, s, fc="#ffffff", ec=BLUE, fs=9.6)
    box(ax, 80, 70.5, 17, 10, "高德 JS API", "GCJ-02 底图 / 图标",
        fc="#fff7ec", ec=ORANGE, tc="#b96a00", fs=9.6)

    # 网关层
    layer(ax, 3, 55.5, 94, 9, "接入层  Nginx", fc="#f3fbf6", ec="#cdeed8")
    box(ax, 30, 57.5, 40, 5.6, "静态资源托管  +  /api/* 反向代理  +  健康检查",
        fc="#ffffff", ec=GREEN, tc="#0a8f4d", fs=9.6)

    # 后端层
    layer(ax, 3, 27, 74, 25, "后端层  FastAPI（Python 3.11）")
    be = [
        ("API 路由", "17 接口 · Pydantic"),
        ("gzip 压缩", "195KB → 27KB"),
        ("抓取引擎", "限频 · 去重"),
        ("查询服务", "PostGIS 空间关联"),
        ("搜索服务", "pg_trgm + 拼音"),
        ("地图缓存 + ETag", "维度隔离 · 回源校验"),
        ("房产预估", "可解释 · 真实标注"),
        ("反馈服务", "白名单回写"),
        ("AI 服务", "LLM / 规则降级"),
        ("定时调度", "6h · 热点优先"),
    ]
    for i, (t, s) in enumerate(be):
        col, row = i % 5, i // 5
        ec = PURPLE if i == 8 else BLUE
        box(ax, 5 + col * 14.4, 39.5 - row * 10, 13.4, 8.2, t, s,
            fc="#ffffff", ec=ec, fs=8.6, sub_fs=7.0)

    # 外部服务
    layer(ax, 80, 27, 17, 25, "外部服务", fc="#fff7ec", ec="#f7d9ad")
    box(ax, 82, 39, 13, 9, "高德 Web 服务", "place/text\n官方合规数据源",
        fc="#ffffff", ec=ORANGE, tc="#b96a00", fs=9.2, sub_fs=7.4)
    box(ax, 82, 29.5, 13, 8, "可选 LLM", "无 Key 自动降级",
        fc="#ffffff", ec=PURPLE, tc="#7c3aed", fs=9.2, sub_fs=7.4)

    # 数据层
    layer(ax, 3, 5, 94, 19, "数据层  PostgreSQL 15 + PostGIS 3（pgdata 卷持久化）",
          fc="#f7f5ff", ec="#e3d9fb")
    tables = ["banks", "communities", "data_versions",
              "crawl_tasks", "corrections", "query_logs"]
    for i, t in enumerate(tables):
        box(ax, 5 + i * 15.3, 9, 14, 6.2, t, fc="#ffffff", ec=PURPLE,
            tc="#6d28d9", fs=8.6)
    ax.text(50, 18.2,
            "poi_id 去重 · JSONB 标签 · 幂等迁移 · geography 生成列 + GiST 空间索引 · 无 PostGIS 自动降级 Haversine",
            ha="center", fontsize=7.8, color=MUTED)

    # 交互箭头
    arrow(ax, (50, 88), (50, 85.2), text="HTTPS", text_pos=(58, 86.7))
    arrow(ax, (28, 67), (28, 64.6), color=GREEN)
    arrow(ax, (72, 67), (72, 64.6), color=GREEN)
    arrow(ax, (50, 55.5), (50, 52.2), color=GREEN, text="REST /api/poi/*")
    arrow(ax, (30, 27), (30, 24.2), color=PURPLE, text="ORM", text_pos=(22, 26.3))
    arrow(ax, (77, 44), (80, 44), color=ORANGE)
    arrow(ax, (77, 33), (80, 33), color=PURPLE)
    arrow(ax, (80, 76), (77, 76), color=ORANGE, rad=0.0)
    ax.text(50, 2.4,
            "性能链路：全量点位经 gzip 一次载入 → supercluster 本地聚类（拖动 / 缩放零网络请求）；map_cache 按数据版本指纹缓存；附近查询下推 PostGIS 空间索引",
            ha="center", fontsize=7.8, color=MUTED)
    save(fig, "architecture")


# ============================================================ 2. 闭环图
def closed_loop():
    fig, ax = new_canvas(11, 8.6)
    ax.text(50, 98, "POI 云图 · 业务闭环流程图", ha="center",
            fontsize=15, fontweight="bold", color=INK)
    ax.text(50, 93.5, "评分主线：端到端业务场景 + 数据反馈 / 状态流转 + 持续优化",
            ha="center", fontsize=9, color=MUTED)

    cx, cy, r = 50, 50, 33
    steps = [
        ("① 数据抓取", "高德官方 API\n定时 / 手动 / 反馈触发", BLUE),
        ("② 清洗存储", "poi_id 增量去重\n数据版本可追溯", BLUE),
        ("③ 多维查询", "地图 / 列表 / 关联 / 统计\n写入 query_logs", GREEN),
        ("④ 用户纠错", "提交纠错 / 补充\nAI 或规则引擎给建议", ORANGE),
        ("⑤ 审核回写", "字段白名单校验\n主表更新 + 版本留痕", ORANGE),
        ("⑥ 触发更新", "新增 POI 区域重抓\n热点区域优先抓取", PURPLE),
    ]
    centers = []
    for i, (title, sub, color) in enumerate(steps):
        ang = math.radians(90 - i * 60)
        x, y = cx + r * math.cos(ang), cy + r * math.sin(ang)
        centers.append((x, y))
        w, h = 25, 15
        box(ax, x - w / 2, y - h / 2, w, h, title, sub,
            fc="#ffffff", ec=color, tc=color, fs=10.2, sub_fs=7.8, lw=1.6)

    # 顺时针弧形箭头
    for i in range(6):
        a1 = math.radians(90 - i * 60 - 17)
        a2 = math.radians(90 - (i + 1) * 60 + 17)
        p1 = (cx + r * math.cos(a1), cy + r * math.sin(a1))
        p2 = (cx + r * math.cos(a2), cy + r * math.sin(a2))
        arrow(ax, p1, p2, color="#8ea3c8", rad=-0.12, lw=1.5)

    # 中心数据资产
    ax.add_patch(Circle((cx, cy), 15.5, fc="#eef4ff", ec=BLUE, linewidth=1.8, zorder=2))
    ax.text(cx, cy + 4.5, "POI 数据资产", ha="center", fontsize=12,
            fontweight="bold", color=BLUE, zorder=3)
    ax.text(cx, cy - 1, "六张表 · 统一坐标 · 可追溯", ha="center",
            fontsize=8.4, color=INK, zorder=3)
    ax.text(cx, cy - 6, "每次变更都有来源与版本", ha="center",
            fontsize=8, color=MUTED, zorder=3)

    # 查询热点反馈回路（虚线）；说明放底部注释，避免压住节点内文字
    arrow(ax, centers[2], centers[5], color=GREEN, rad=-0.42, dashed=True, lw=1.4)
    ax.text(50, 3.2,
            "实线：主闭环（抓取 → 查询 → 反馈 → 回写 → 再抓取）　"
            "虚线：③ 查询行为写入 query_logs，反哺 ⑥ 抓取优先级（持续优化）",
            ha="center", fontsize=8.2, color=MUTED)
    save(fig, "closed_loop")


# ============================================================ 3. ER 图
def er_diagram():
    fig, ax = new_canvas(12, 7.6)
    ax.text(50, 98, "POI 云图 · 关键表结构与关联", ha="center",
            fontsize=15, fontweight="bold", color=INK)
    ax.text(50, 93.5, "六张表：两张 POI 主表 + 版本 / 任务 / 纠错 / 查询日志四张运营表",
            ha="center", fontsize=9, color=MUTED)

    cards = [
        (6, 60, "banks  银行网点", [
            "id PK · poi_id UNIQUE", "name / address / district",
            "lng / lat (GCJ-02)", "bank_type / service_type",
            "business_hours / phone", "tags JSONB · version_id",
        ], BLUE),
        (38, 60, "communities  小区", [
            "id PK · poi_id UNIQUE", "name / address / district",
            "lng / lat (GCJ-02)", "built_year / avg_price",
            "property_fee · facilities JSONB", "version_id · is_active",
        ], BLUE),
        (70, 60, "data_versions  数据版本", [
            "id PK · source / category", "city / keyword / record_count",
            "status · detail JSONB", "created_at",
            "记录每次抓取与回写", "",
        ], PURPLE),
        (6, 20, "crawl_tasks  抓取任务", [
            "id PK · category / city", "district / keyword",
            "trigger_type · status", "total_count / new_count",
            "error（失败可观测）", "finished_at",
        ], GREEN),
        (38, 20, "corrections  纠错队列", [
            "id PK · target_type", "target_id → 主表 id",
            "field（白名单）/ old_value", "new_value / note",
            "ai_suggestion · status", "reviewer / reviewed_at",
        ], ORANGE),
        (70, 20, "query_logs  查询日志", [
            "id PK · query_type", "keyword / city / district",
            "filters JSONB", "result_count · created_at",
            "→ 统计热点区域", "",
        ], GREEN),
    ]
    for x, y, title, fields, color in cards:
        w, h = 26, 31
        box(ax, x, y + h - 5, w, 5, title, fc=color, ec=color, tc="#ffffff", fs=9.6)
        patch = FancyBboxPatch(
            (x, y), w, h - 5, boxstyle="round,pad=0.2,rounding_size=0.8",
            facecolor="#ffffff", edgecolor=color, linewidth=1.1, zorder=2,
        )
        ax.add_patch(patch)
        for i, f in enumerate(fields):
            if f:
                ax.text(x + 1.6, y + h - 8.5 - i * 4.3, f, ha="left", va="center",
                        fontsize=8.0, color=INK if i < 5 else MUTED, zorder=3)

    arrow(ax, (58, 70), (70, 70), color=PURPLE, text="version_id", text_pos=(64, 72))
    arrow(ax, (38, 70), (32, 70), color=PURPLE, text="version_id", text_pos=(35, 72))
    arrow(ax, (51, 60), (51, 51), color=MUTED, dashed=True)
    arrow(ax, (51, 20), (51, 12), color=GREEN, dashed=True)
    ax.text(50, 9.5, "corrections.target_id → banks/communities.id（审核通过后按白名单回写）",
            ha="center", fontsize=8.2, color=ORANGE)
    ax.text(50, 4.6,
            "统一约定：自由文本列用 TEXT（防高德长文本溢出）；poi_id 为唯一键实现增量去重；所有变更写 data_versions 留痕",
            ha="center", fontsize=8.0, color=MUTED)
    fig.subplots_adjust(bottom=0.06)
    save(fig, "er_diagram")


if __name__ == "__main__":
    architecture()
    closed_loop()
    er_diagram()
    print("全部图件输出到", OUT)
