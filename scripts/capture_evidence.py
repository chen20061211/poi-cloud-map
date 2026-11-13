"""初赛「初步验证证据」自动截图脚本（2026-11-09 新 UI 版）。

用 Playwright 打开线上 / 本地演示环境，按 `docs/evidence/README.md` 第三节「逐张索引」
生成首轮 22 张页面截图（**同名覆盖**）；第 23 张 `17_verify_log.png` 是服务器终端原屏，
需用 `scripts/verify_all.sh` 手动拍。覆盖后重跑 `make_submission.py` 让 PDF 内嵌图同步。

前置：
    pip install playwright
    playwright install chromium
    # 服务器先按 docs/服务器同步指南.md §0.7 部署到 6b8b2bc

用法（项目根目录）：
    python scripts/capture_evidence.py
    EVIDENCE_BASE=http://localhost python scripts/capture_evidence.py   # 本地三容器
    EVIDENCE_EXTRA=1 python scripts/capture_evidence.py                 # 额外拍 03b 反向链路

只做 GET / 页面点击，不触发抓取、审核、纠错、重估等写操作。
手动截图（无 Playwright 时）请照 docs/evidence/README.md 第三节逐张索引拍。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.getenv("EVIDENCE_BASE", "http://47.120.71.87").rstrip("/")
EXTRA = os.getenv("EVIDENCE_EXTRA", "") == "1"
OUT = Path(__file__).resolve().parent.parent / "docs" / "evidence"
OUT.mkdir(parents=True, exist_ok=True)
VIEWPORT = {"width": 1600, "height": 1000}


def shot(page, name: str, wait_ms: int = 1800, full_page: bool = False) -> None:
    time.sleep(wait_ms / 1000)
    page.screenshot(path=str(OUT / name), full_page=full_page)
    print(f"  ✓ {name}")


def click_layer(page, text: str) -> None:
    """图层 / 热力图按钮：文案带前导空格与色点，用 class + 子串定位更稳。"""
    page.locator(".layer-btn", has_text=text).first.click()
    page.wait_for_timeout(900)


def click_tab(page, text: str) -> None:
    page.get_by_role("tab", name=text, exact=True).click()
    page.wait_for_timeout(900)


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport=VIEWPORT, device_scale_factor=1)
        page.set_default_timeout(30000)

        # ---- C 组：接口契约与线上健康（旧图可沿用，建议重拍以对齐 20 个操作）----
        page.goto(f"{BASE}/api/docs", wait_until="networkidle", timeout=60000)
        shot(page, "08.1_swagger.png", 2500)
        page.mouse.wheel(0, 900)
        shot(page, "08.2_swagger.png", 1200)

        page.goto(f"{BASE}/api/health", wait_until="networkidle", timeout=60000)
        shot(page, "09_health.png", 1200)

        # ---- A 组：地图主界面 ----
        page.goto(BASE, wait_until="networkidle", timeout=60000)
        shot(page, "01b_default_view.png", 3500)          # 图层默认关闭的首屏

        click_layer(page, "小区")                           # 只开小区图层
        page.wait_for_timeout(2500)
        shot(page, "01c_zoom_limited.png", 1500)           # PDF 第 9 页内嵌

        click_layer(page, "银行")                           # 双图层全开
        page.wait_for_timeout(2500)
        shot(page, "01_map_overview.png", 1500)

        click_layer(page, "热力图")
        shot(page, "07_heatmap.png", 2200)
        click_layer(page, "热力图")                         # 关掉，后续截图保持点位清晰

        # ---- 详情卡 + 周边列表联动（本轮新增交互）----
        # 用页面上的点位图标点击；选择器随高德 DOM 变化，失败时降级为提示手动拍
        pins = page.locator(".amap-marker")
        if pins.count():
            pins.nth(min(2, pins.count() - 1)).click()
            page.wait_for_timeout(1200)
            shot(page, "02_community_popup.png", 1200)

            btn = page.get_by_role("button", name="查看周边银行")
            if btn.count():
                btn.first.click()
                page.wait_for_timeout(1800)
                names = page.locator(".nearby-item.is-link")
                if names.count():
                    names.first.click()                    # 点名称 → 弹出完整信息卡
                    page.wait_for_timeout(1000)
                shot(page, "03_nearby_banks.png", 1200)

                if EXTRA:
                    # 反向链路：从银行卡点「查看周边小区」→ 点小区名
                    btn2 = page.get_by_role("button", name="查看周边小区")
                    if btn2.count():
                        btn2.first.click()
                        page.wait_for_timeout(1800)
                        names2 = page.locator(".nearby-item.is-link")
                        if names2.count():
                            names2.first.click()
                            page.wait_for_timeout(1000)
                        shot(page, "03b_nearby_communities.png", 1200)
        else:
            print("  ! 未找到 .amap-marker，02 / 03 请照 README 第三节逐张索引手动拍")

        # ---- 零配额搜索 ----
        page.locator(".search-inp").fill("招行")
        page.wait_for_timeout(1600)
        shot(page, "04_search_alias.png", 1200)

        # ---- B 组：统计与运营 ----
        click_tab(page, "统计")
        shot(page, "05.1_stats.png", 2000)
        page.mouse.wheel(0, 800)
        shot(page, "05.2_stats.png", 1200)                 # PDF 第 9 页内嵌

        click_tab(page, "运营")
        shot(page, "06_admin_loop.png", 2200)

        browser.close()

    # 终端实测 10 / 11 / 12 必须在服务器网页终端执行，脚本无法代拍：
    # 命令见 docs/evidence/README.md 第三节，期望 116 passed / HTTP 304 / 0 bytes。
    print("\n浏览器截图完成：", OUT)
    print("待手动补拍：10_terminal_verify.png / 11_etag.png / 12_etag_304.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
