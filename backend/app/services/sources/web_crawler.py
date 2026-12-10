"""合规网页爬虫源（赛题四「爬虫策略」核心实现）。

老师宣讲明确「可以使用爬虫」，同时划定红线：**必须符合法律法规、禁止暴力抓取**。
本模块因此不是一个简单的 requests 循环，而是一台带完整护栏的采集器：

合规护栏（每一项都可在界面 / .env 里核对）
------------------------------------------------
1. **域名白名单**：``WEB_CRAWL_ALLOWED_DOMAINS`` 未显式列入的域名一律拒绝；
   默认只允许内置离线演示镜像，避免「拿别人站点练手」的合规争议。
2. **robots.txt**：按 RFC 9309 处理——2xx 解析并遵守 ``Disallow`` 与
   ``Crawl-delay``；4xx 视为无限制；5xx / 网络异常保守视为禁止抓取。
3. **限速与上限**：单线程串行、页间强制间隔（取配置值与 Crawl-delay 的较大者）、
   页数上限、单页字节上限、请求超时，杜绝高频轮询与无限翻页。
4. **显式身份**：携带含项目名与联系方式的 User-Agent，不伪装浏览器。
5. **不绕过任何限制**：不跟随重定向、不处理登录 / 验证码 / JS 渲染、
   不解析需要授权的页面，只读取公开静态 HTML。
6. **SSRF 防护**：拒绝私网 / 环回 / 链路本地地址，除非显式开启本地调试。
7. **只抓公开字段**：条目里不含个人信息，抓到的 POI 与其它数据源共用同一套
   清洗、去重、人工核实字段保护与版本留痕逻辑。

可运行性
--------
默认目标是随仓库分发的**离线演示镜像**（``db/seed/web_pages/``，含
robots.txt 与分页页面），走 ``file://`` 读取，因此无外网、无高德 Key 的评审
环境也能把「配置 → 触发 → 逐页抓取 → 进度与内容 → 入库 → 版本」完整跑一遍。
需要抓真实公开页面时，把 ``WEB_CRAWL_TARGETS`` 与 ``WEB_CRAWL_ALLOWED_DOMAINS``
同时配上即可，走的是同一套 ``httpx`` 真实 HTTP 路径，无需改一行代码。

零新增第三方依赖：HTML 解析用标准库 ``html.parser``，robots 用
``urllib.robotparser``，HTTP 用项目已有的 ``httpx``。
"""
from __future__ import annotations

import asyncio
import html
import ipaddress
import logging
import socket
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import url2pathname
from urllib.robotparser import RobotFileParser

import httpx

from app.core.config import settings
from app.services.sources.base import CrawlConfig, PageResult

logger = logging.getLogger("poi-web-crawler")

#: 随仓库分发的离线演示站点根目录
DEMO_ROOT = (Path(__file__).resolve().parents[3] / "db" / "seed" / "web_pages").resolve()
DEMO_ROBOTS = DEMO_ROOT / "robots.txt"

#: 允许被解析的页面类型——绝不下载 / 解析二进制或 JSON 接口数据
_HTML_TYPES = ("text/html", "application/xhtml+xml")


class ComplianceError(RuntimeError):
    """目标未通过合规预检；错误信息可直接展示在运营界面。"""


def _is_private_host(host: str) -> bool:
    """判断主机名是否指向内网 / 环回 / 链路本地地址（SSRF 防护）。

    先按点分 IP 字面量判；不行再用 ``socket.inet_aton`` 归一化十进制 /
    八进制 / 十六进制 / 短写（``2130706433``、``0x7f000001``、``127.1``）
    这类「非点分 IP 字面量」，避免攻击者用等价写法绕过字符串黑名单。
    """
    h = (host or "").strip().lower().rstrip(".")
    if h in ("localhost", "localhost.localdomain", "::1", "0.0.0.0", "0") \
            or h.startswith("localhost."):
        return True
    ip = None
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        try:
            ip = ipaddress.ip_address(socket.inet_aton(h))
        except (OSError, ValueError):
            return False
    return bool(ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast)


def _parse_allowed_ports() -> set[int]:
    """解析部署级端口白名单（``WEB_CRAWL_ALLOWED_PORTS``，默认 80/443）。"""
    raw = getattr(settings, "WEB_CRAWL_ALLOWED_PORTS", "80,443") or "80,443"
    ports = {int(p.strip()) for p in raw.split(",") if p.strip().isdigit()}
    return ports or {80, 443}


def _ov_number(ov: dict, key: str, cast, fallback):
    """安全取热更新数值：缺键 / 类型坏一律回退部署值，绝不因坏数据放宽。"""
    try:
        return cast(ov[key])
    except (KeyError, TypeError, ValueError):
        return fallback


def _domain_allowed(host: str, allowed: set[str]) -> bool:
    """白名单精确匹配或子域匹配（``example.com`` 也放行 ``a.example.com``）。"""
    h = (host or "").strip().lower().rstrip(".")
    for item in allowed:
        item = item.strip().lower().rstrip(".")
        if not item:
            continue
        if h == item or h.endswith("." + item.lstrip(".")):
            return True
    return False


def _safe_url(url: str) -> str:
    """日志 / 界面里展示的 URL：去掉查询串，绝不带 Key / Token。"""
    parts = urlsplit(url)
    if parts.scheme == "file":
        try:
            rel = Path(url2pathname(parts.path)).resolve().relative_to(DEMO_ROOT)
            return "file://" + rel.as_posix()
        except Exception:  # noqa: BLE001
            return "file://<local>"
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


class PoiHtmlParser(HTMLParser):
    """从公开列表页抽取 POI 条目与「下一页」链接。

    约定条目用 ``data-*`` 属性标注（离线镜像与可配置真实站点共用这一约定）：

    ``<tr class="poi-row" data-poi-id="..." data-name="..." data-address="..."
         data-lng="..." data-lat="..." data-district="..." data-type="..."
         data-phone="..." data-hours="...">``

    用 data-* 而不是依赖 DOM 层级，是为了让页面改版时只需调整属性名，
    不至于让整个爬虫失效；不执行 JS、不解析脚本内容。
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pois: list[dict] = []
        self.next_url: str | None = None

    def handle_starttag(self, tag, attrs):  # noqa: D102
        data = {str(k).lower(): (v or "") for k, v in attrs}
        if "data-poi-id" in data:
            self.pois.append({
                "id": html.unescape(data.get("data-poi-id", "").strip()),
                "name": html.unescape(data.get("data-name", "").strip()),
                "address": html.unescape(data.get("data-address", "").strip()),
                "location": (f'{data.get("data-lng", "").strip()},'
                             f'{data.get("data-lat", "").strip()}'),
                "pname": html.unescape(data.get("data-province", "").strip()),
                "cityname": html.unescape(data.get("data-city", "").strip()),
                "adname": html.unescape(data.get("data-district", "").strip()),
                "type": html.unescape(data.get("data-type", "").strip()),
                "tel": html.unescape(data.get("data-phone", "").strip()),
                "biz_ext": {"opentime2": html.unescape(data.get("data-hours", "").strip())},
            })
        if tag == "a" and "next" in data.get("rel", "").lower().split() and data.get("href"):
            self.next_url = html.unescape(data["href"].strip())


class ComplianceGuard:
    """一次抓取任务的合规上下文：白名单、robots、限速、页数与体积上限。"""

    def __init__(self, cfg: CrawlConfig):
        self.cfg = cfg
        # 热更新覆盖：服务层内部不抛异常，失败返回 {}；每个护栏都取「部署
        # settings 值」与「库内覆盖值」中更保守者，绝不因界面配置放宽护栏。
        # 再包一层 try，确保任何异常都不影响 file:// 离线镜像照常运行。
        try:
            from app.services.crawl_config_service import effective_guard_overrides
            ov = effective_guard_overrides() or {}
        except Exception:  # noqa: BLE001
            ov = {}

        # --- 域名白名单：部署白名单非空时只能收窄（子集），为空时可自由设置 ---
        deploy_domains = {
            d.strip().lower().rstrip(".")
            for d in (settings.WEB_CRAWL_ALLOWED_DOMAINS or "").split(",") if d.strip()
        }
        ov_domains = ov.get("web_allowed_domains")
        if isinstance(ov_domains, str) and ov_domains.strip():
            candidate = {d.strip().lower().rstrip(".")
                         for d in ov_domains.split(",") if d.strip()}
        else:
            candidate = set(deploy_domains)
        if deploy_domains:
            # 部署级白名单非空：只保留部署允许的子集（更保守），空集时回退部署值
            self.allowed_domains = {
                d for d in candidate if _domain_allowed(d, deploy_domains)
            } or set(deploy_domains)
        else:
            # 部署为空：离线镜像演示允许运营页自由设置白名单
            self.allowed_domains = candidate

        # --- 端口白名单：部署级锁定，仅从 settings 读（接口不开放）---
        self.allowed_ports = _parse_allowed_ports()

        # --- UA：库内覆盖合法（非空）才用，否则保持部署 UA ---
        deploy_ua = settings.WEB_CRAWL_USER_AGENT or "POIYuntuCrawler/1.0"
        ov_ua = ov.get("user_agent")
        self.user_agent = ov_ua if isinstance(ov_ua, str) and ov_ua.strip() else deploy_ua

        # --- 数值护栏：与 settings 取更保守者 + 绝对 clamp ---
        dep_min = int(settings.WEB_CRAWL_MIN_INTERVAL_MS)
        dep_pages = int(settings.WEB_CRAWL_MAX_PAGES)
        dep_bytes = int(settings.WEB_CRAWL_MAX_BYTES)
        dep_timeout = float(settings.WEB_CRAWL_TIMEOUT)
        ov_min = _ov_number(ov, "min_interval_ms", int, dep_min)
        ov_pages = _ov_number(ov, "max_pages", int, dep_pages)
        ov_bytes = _ov_number(ov, "max_bytes", int, dep_bytes)
        ov_timeout = _ov_number(ov, "timeout", float, dep_timeout)

        # 间隔越大越保守（限速更慢）
        self.min_interval_ms = max(int(cfg.interval_ms), dep_min, ov_min, 500)
        # 页数越小越保守，夹到 [1,100]
        self.max_pages = max(1, min(int(cfg.max_pages), dep_pages, ov_pages, 100))
        # 字节上限越小越保守，clamp 到 1KiB~10MiB（防配 0 / 负数全站拒绝）
        self.max_bytes = max(1024, min(dep_bytes, ov_bytes, 10 * 1024 * 1024))
        # 超时越短越保守，clamp 到 0.5~60s（防 httpx 收到 0 / 负数报错）
        self.timeout = max(0.5, min(dep_timeout, ov_timeout, 60.0))
        self.allow_local = bool(settings.WEB_CRAWL_ALLOW_LOCAL)
        self._robots_cache: dict[str, tuple[RobotFileParser | None, str]] = {}
        # SSRF DNS 钉选：check() 里解析到的全部 IP（见 _resolve_ips）。
        # fetch()/robots() 发请求前会重新解析并与该集合比对，不一致直接
        # 拒绝——挡住「预检时是白名单公网 IP、发请求时被重绑到内网」的
        # DNS TOCTOU。残余窗口：httpx 连接时仍会自己再做一次 DNS 解析，
        # 本模块只能把两次解析都约束在同一白名单判定内，做不到把 socket
        # 钉死到某个 IP（那需要自定义 transport + Host/SNI，改动面过大）。
        self._pinned: dict[tuple[str, int], tuple[str, ...]] = {}

    def _resolve_ips(self, host: str, port: int) -> tuple[str, ...]:
        """解析全部 A/AAAA 记录；解析失败一律 fail-closed（抛 ComplianceError）。"""
        try:
            infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
        except OSError as e:
            raise ComplianceError(
                f"DNS 解析失败（{type(e).__name__}），按 fail-closed 拒绝") from e
        ips: list[str] = []
        for info in infos:
            try:
                ips.append(str(ipaddress.ip_address(info[4][0])))
            except ValueError as e:
                raise ComplianceError("DNS 返回非法地址，已拒绝") from e
        if not ips:
            raise ComplianceError("DNS 未返回任何地址，已拒绝")
        return tuple(sorted(set(ips)))

    def _revalidate(self, url: str) -> None:
        """发请求前的二次解析校验：与 check() 钉选的 IP 集合比对。

        无钉选记录时（fetch/robots 被直接调用、没走 check）先跑完整
        check()；有记录时只比对 IP 集合——不一致说明 DNS 在预检后被改写，
        fail-closed 拒绝。``allow_local`` 打开的本地调试同样要比对，
        防止白名单域名被重绑到另一个内网地址。
        """
        parts = urlsplit(url)
        if parts.scheme.lower() == "file":
            return
        host = parts.hostname or ""
        try:
            port = parts.port
        except ValueError as e:
            raise ComplianceError("URL 端口非法，已拒绝") from e
        effective_port = port or (443 if parts.scheme.lower() == "https" else 80)
        key = (host.lower(), effective_port)
        pinned = self._pinned.get(key)
        if pinned is None:
            self.check(url)
            return
        current = self._resolve_ips(host, effective_port)
        if current != pinned:
            raise ComplianceError(
                f"目标 {host} 二次解析地址 {list(current)} 与预检时 "
                f"{list(pinned)} 不一致（疑似 DNS 重绑），已按 SSRF 防护拒绝")

    def check(self, url: str) -> str:
        """预检 URL，返回 ``file`` 或 ``http``；不合规直接抛 ComplianceError。"""
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme == "file":
            path = Path(url2pathname(parts.path)).resolve()
            try:
                path.relative_to(DEMO_ROOT)
            except ValueError as e:
                raise ComplianceError(
                    "离线镜像路径越界：只允许读取随仓库分发的 web_pages 目录") from e
            if not path.is_file():
                raise ComplianceError(f"离线镜像页面不存在：{path.name}")
            return "file"
        if scheme not in ("http", "https"):
            raise ComplianceError(f"不支持的协议：{scheme or '(空)'}（仅 http/https/file）")
        # 拒绝含 userinfo 的 URL：user:pass@host 会迷惑 host 解析，是常见 SSRF 手法
        if "@" in parts.netloc:
            raise ComplianceError("URL 含 userinfo（user@host），已拒绝")
        host = parts.hostname or ""
        try:
            port = parts.port
        except ValueError as e:
            raise ComplianceError("URL 端口非法，已拒绝") from e
        effective_port = port or (443 if scheme == "https" else 80)
        if effective_port not in self.allowed_ports:
            raise ComplianceError(
                f"端口 {effective_port} 不在 WEB_CRAWL_ALLOWED_PORTS 白名单 "
                f"{sorted(self.allowed_ports)} 内，已拒绝")
        if not _domain_allowed(host, self.allowed_domains):
            raise ComplianceError(
                f"域名 {host or '(空)'} 不在 WEB_CRAWL_ALLOWED_DOMAINS 白名单内，已拒绝抓取")
        # 字面量内网地址快速拒绝（含十进制 / 八进制 / 十六进制 / 短写等价写法）
        if _is_private_host(host) and not self.allow_local:
            raise ComplianceError(f"目标 {host} 为内网/环回地址，已按 SSRF 防护拒绝")
        # 解析全部 A/AAAA 记录逐个判内网：挡住「白名单域名被 DNS 重绑到
        # 127.0.0.1 / 169.254.169.254」的 SSRF。解析失败一律 fail-closed 拒绝。
        # 通过的地址集合钉选在 self._pinned 里，供 fetch()/robots() 二次比对。
        ips = self._resolve_ips(host, effective_port)
        for ip_text in ips:
            ip = ipaddress.ip_address(ip_text)
            if (ip.is_private or ip.is_loopback or ip.is_link_local
                    or ip.is_reserved or ip.is_multicast) and not self.allow_local:
                raise ComplianceError(
                    f"目标 {host} 解析到内网地址 {ip_text}，已按 SSRF 防护拒绝")
        self._pinned[(host.lower(), effective_port)] = ips
        return "http"

    async def robots(self, url: str, client: httpx.AsyncClient) -> tuple[bool, float, str]:
        """读取并解析 robots.txt，返回 (是否允许, Crawl-delay 毫秒, 说明)。"""
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme == "file":
            key = "file-demo"
            if key not in self._robots_cache:
                rp = RobotFileParser()
                if DEMO_ROBOTS.is_file():
                    rp.parse(DEMO_ROBOTS.read_text(encoding="utf-8").splitlines())
                    note = "已读取离线镜像 robots.txt"
                else:
                    rp.parse([])
                    note = "离线镜像无 robots.txt，按无限制处理"
                self._robots_cache[key] = (rp, note)
            rp, note = self._robots_cache[key]
            rel = "/" + str(Path(url2pathname(parts.path)).resolve()
                            .relative_to(DEMO_ROOT)).replace("\\", "/")
            path = rel
        else:
            key = f"{scheme}://{parts.netloc}"
            if key not in self._robots_cache:
                robots_url = f"{key}/robots.txt"
                rp: RobotFileParser | None = None
                try:
                    # robots.txt 同样走真实 HTTP：先二次解析比对，防 DNS TOCTOU。
                    self._revalidate(robots_url)
                    resp = await client.get(
                        robots_url, headers={"User-Agent": self.user_agent},
                        timeout=min(self.timeout, 5.0),
                    )
                    if 200 <= resp.status_code < 300:
                        rp = RobotFileParser()
                        # 字节上限：超大 robots.txt 只解析前 max_bytes 字节，
                        # 避免一次性 splitlines 出海量字符串打爆内存。
                        content = resp.content
                        if isinstance(content, str):
                            content = content.encode("utf-8")
                        truncated = len(content) > self.max_bytes
                        body = content[: self.max_bytes].decode("utf-8", errors="replace")
                        rp.parse(body.splitlines())
                        note = f"robots.txt HTTP {resp.status_code}，按 RFC 9309 解析"
                        if truncated:
                            note += f"（超过 {self.max_bytes} 字节的内容已截断）"
                    elif 400 <= resp.status_code < 500:
                        rp = RobotFileParser()
                        rp.parse([])
                        note = f"robots.txt HTTP {resp.status_code}，按标准视为无限制"
                    else:
                        note = f"robots.txt HTTP {resp.status_code}，保守视为禁止抓取"
                except Exception as e:  # noqa: BLE001
                    note = f"robots.txt 读取失败（{type(e).__name__}），保守视为禁止抓取"
                self._robots_cache[key] = (rp, note)
            rp, note = self._robots_cache[key]
            if rp is None:
                return False, 0.0, note
            path = parts.path or "/"

        allowed = bool(rp.can_fetch(self.user_agent, path))
        delay = rp.crawl_delay(self.user_agent) or rp.crawl_delay("*") or 0.0
        return allowed, float(delay) * 1000.0, note

    async def fetch(self, url: str, client: httpx.AsyncClient) -> str:
        """取回一页 HTML；file:// 读本地镜像，http(s) 走真实 HTTP。"""
        parts = urlsplit(url)
        if parts.scheme.lower() == "file":
            path = Path(url2pathname(parts.path)).resolve()
            raw = await asyncio.to_thread(path.read_bytes)
            if len(raw) > self.max_bytes:
                raise ComplianceError(f"页面超过 {self.max_bytes} 字节上限，已跳过")
            return raw.decode("utf-8", errors="replace")
        # 二次解析比对（DNS TOCTOU）：check() 与 fetch() 之间 DNS 若被改写，
        # 这里直接拒绝，不发请求。httpx 连接时仍会自行解析一次，见 _pinned 注释。
        self._revalidate(url)
        resp = await client.get(
            url, headers={"User-Agent": self.user_agent, "Accept": "text/html"},
            timeout=self.timeout,
        )
        # 不跟随重定向：跳到白名单外的域名必须重新经过预检，这里直接拒绝更安全
        if resp.is_redirect:
            raise ComplianceError("目标返回重定向，已拒绝自动跟随（需人工确认后加入白名单）")
        if resp.status_code >= 400:
            raise ComplianceError(f"目标返回 HTTP {resp.status_code}")
        ctype = resp.headers.get("content-type", "").lower()
        if ctype and not any(t in ctype for t in _HTML_TYPES):
            raise ComplianceError(f"目标不是 HTML 页面（content-type={ctype.split(';')[0]}）")
        if len(resp.content) > self.max_bytes:
            raise ComplianceError(f"页面超过 {self.max_bytes} 字节上限，已跳过")
        return resp.text


def parse_page(html_text: str, base_url: str) -> PageResult:
    """解析一页 HTML 为 PageResult（纯函数，便于单测）。"""
    parser = PoiHtmlParser()
    parser.feed(html_text)
    parser.close()
    next_url = urljoin(base_url, parser.next_url) if parser.next_url else None
    return PageResult(
        pois=[p for p in parser.pois if p.get("id")],
        label=_safe_url(base_url),
        url=_safe_url(base_url),
        next_url=next_url,
    )


def demo_targets(category: str, district: str = "", keyword: str = "") -> list[str]:
    """内置离线演示镜像的入口页（按类别选目录，区县/关键词用于过滤展示）。"""
    folder = "banks" if category == "bank" else "communities"
    index = DEMO_ROOT / folder / "index.html"
    return [index.as_uri()] if index.is_file() else []


def resolve_targets(cfg: CrawlConfig) -> tuple[list[str], bool]:
    """返回 (目标 URL 列表, 是否为离线演示镜像)。

    显式配置的真实目标优先；未配置时回退内置离线镜像，保证任何环境都能演示。
    """
    configured = [t.strip() for t in (settings.WEB_CRAWL_TARGETS or "").split(";") if t.strip()]
    if cfg.targets:
        return list(cfg.targets), False
    if configured:
        return configured, False
    return demo_targets(cfg.category, cfg.district, cfg.keyword), True


async def crawl_web_pages(cfg: CrawlConfig, on_page, progress=None) -> tuple[int, str]:
    """执行一次合规网页抓取，返回 (抓取到的原始条目总数, 错误摘要)。

    ``on_page(page, meta)`` 由调用方（crawler.py）实现，负责清洗 / 去重 /
    入库 / 写实时日志；``progress(payload)`` 可选，用于逐页刷新任务进度。
    本函数只负责「合规预检 → 取页 → 解析 → 翻页」，不碰数据库。
    """
    guard = ComplianceGuard(cfg)
    targets, is_demo = resolve_targets(cfg)
    if not targets:
        return 0, "未配置网页采集目标，且离线演示镜像缺失"

    total = 0
    errors: list[str] = []
    # 总步数按「目标数 × 每目标页数上限」估算，用于给进度条一个稳定分母
    planned = len(targets) * guard.max_pages

    async with httpx.AsyncClient(follow_redirects=False) as client:
        for ti, target in enumerate(targets, start=1):
            url: str | None = target
            pages = 0
            while url and pages < guard.max_pages:
                pages += 1
                step_no = (ti - 1) * guard.max_pages + pages
                safe = _safe_url(url)
                try:
                    guard.check(url)
                    allowed, delay_ms, robots_note = await guard.robots(url, client)
                    if not allowed:
                        raise ComplianceError(f"robots.txt 禁止抓取该路径（{robots_note}）")
                    effective_interval = max(guard.min_interval_ms, delay_ms)
                    html_text = await guard.fetch(url, client)
                    page = parse_page(html_text, url)
                    page.page_no = pages
                    meta = {
                        "target_index": ti, "target_total": len(targets),
                        "page_no": pages, "max_pages": guard.max_pages,
                        "planned": planned, "step_no": step_no,
                        "interval_ms": int(effective_interval),
                        "robots_note": robots_note,
                        "is_demo": is_demo,
                        "user_agent": guard.user_agent,
                        "url": safe,
                    }
                    new_count, samples = on_page(page, meta)
                    total += len(page.pois)
                    if progress:
                        progress({
                            "progress": min(99, int(step_no * 100 / max(planned, 1))),
                            "step": (f"[{ti}/{len(targets)}] 第 {pages} 页 · {safe}"),
                            "items": samples,
                            "log": (f"合规预检通过（{robots_note}）；间隔 {int(effective_interval)}ms；"
                                    f"解析 {len(page.pois)} 条，新增 {new_count} 条"),
                            "total": total, "new": new_count,
                        })
                    if page.error:
                        errors.append(f"{safe}: {page.error}")
                    if not page.next_url:
                        break
                    url = page.next_url
                    # 页间强制间隔：取界面配置与 robots Crawl-delay 的较大者
                    await asyncio.sleep(effective_interval / 1000.0)
                except ComplianceError as e:
                    errors.append(f"{safe}: {e}")
                    if progress:
                        progress({"log": f"合规拦截：{e}", "step": safe})
                    break
                except Exception as e:  # noqa: BLE001
                    safe_err = f"{type(e).__name__}: {str(e)[:120]}"
                    errors.append(f"{safe}: {safe_err}")
                    if progress:
                        progress({"log": f"抓取失败：{safe_err}", "step": safe})
                    break

    # 去重保序，避免多个目标重复报同一错误
    return total, " | ".join(dict.fromkeys(errors))


__all__ = [
    "ComplianceError", "ComplianceGuard", "PoiHtmlParser", "crawl_web_pages",
    "parse_page", "demo_targets", "resolve_targets", "DEMO_ROOT", "_is_private_host",
    "_domain_allowed", "_safe_url",
]
