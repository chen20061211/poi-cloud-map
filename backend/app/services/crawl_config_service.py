"""爬虫内容配置：运营页可配、落库、热更新（合规护栏「只能更保守」）。

背景
----
此前所有合规旋钮（域名白名单、UA、限速、页数 / 体积 / 超时上限、调度周期）
只能改 ``.env`` 并重启容器，评审现场无法演示「界面改配置 → 立即生效」。
本模块把这些「内容配置」升级为**落库 + 热更新**：复用跨重启的
``system_state`` 键值表（key 前缀 ``cfg:``，绝不新建表），运营页 PUT 后
下一次调度轮 / 下一次抓取构造 ComplianceGuard 时即读到新值，无需重启。

安全铁律：接口只能把护栏调得**更保守**，永远不能放宽部署级护栏
----------------------------------------------------------------
- 域名白名单：部署级 ``.env`` 白名单非空时，接口值必须是其子集（不能新增
  部署未允许的域名）；部署为空时允许自由设置（离线镜像演示需要）。无论哪种
  情况都拒绝把 ``localhost`` / 内网字面量写进白名单。
- ``min_interval_ms`` 只能 >= 部署下限（且 >=500）；``max_pages`` / ``max_bytes``
  / ``timeout`` 只能 <= 各自部署上限；``user_agent`` 必须含可识别的项目标识，
  不能为空、不能伪装成常见浏览器 UA。
- ``allow_local`` / 各类 ``*_ENABLED`` / 端口白名单属于部署级 SSRF / HA 硬闸门，
  **不通过接口开放**，只在返回值里用 ``deploy_locks`` 说明「需改 .env 重启」。
- 所有输入先做类型 / 范围校验，非法项逐条进 ``rejected``，绝不整体 400，
  也不让一条非法配置污染其它合法项。

构造函数放服务层、读取函数内部自带异常兜底：数据库不可用时一律回退
``settings`` 部署默认值，绝不把异常抛给调度循环 / 抓取任务（离线演示必须能跑）。
"""
from __future__ import annotations

import ipaddress
import logging
import socket
import time as _time
from datetime import datetime, timezone

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.poi import SystemState

logger = logging.getLogger("poi-crawl-config")

#: ``system_state`` 里配置键的前缀；``cfg:`` 之外的键（如自动抓取开关）互不干扰
_PREFIX = "cfg:"
#: 记录最后一次成功更新的时间戳（ISO 字符串），供 GET 的 updated_at 字段
_UPDATED_AT_KEY = _PREFIX + "updated_at"

#: 可配置键 -> 元信息。前端 / 其它模块按此契约对接，键名不可随意改动。
#: min/max 是静态绝对边界；部署级「更保守」护栏在 ``_validate`` 里按 settings
#: 动态判定（部署值会随 .env 变，写死在表里反而不准）。
CONFIG_KEYS: dict = {
    "web_allowed_domains": {
        "type": "str", "min": None, "max": None,
        "label": "POI 网页爬虫域名白名单", "unit": "逗号分隔",
        "description": "http(s) 目标必须命中白名单；部署级白名单非空时只能收窄为其子集，"
                       "禁止写入 localhost/内网字面量。",
    },
    "price_allowed_domains": {
        "type": "str", "min": None, "max": None,
        "label": "房价爬虫域名白名单", "unit": "逗号分隔",
        "description": "留空沿用 POI 白名单；同样受部署级白名单子集约束。",
    },
    "user_agent": {
        "type": "str", "min": None, "max": None,
        "label": "爬虫 User-Agent", "unit": "",
        "description": "必须含可识别的项目标识，不能为空、不能伪装成常见浏览器 UA。",
    },
    "min_interval_ms": {
        "type": "int", "min": 500, "max": None,
        "label": "页间最小间隔", "unit": "毫秒",
        "description": "只能 >= 部署级 WEB_CRAWL_MIN_INTERVAL_MS（且 >=500），即只能调得更慢。",
    },
    "max_pages": {
        "type": "int", "min": 1, "max": None,
        "label": "最大翻页数", "unit": "页",
        "description": "只能 <= 部署级 WEB_CRAWL_MAX_PAGES，即只能更少。",
    },
    "max_bytes": {
        "type": "int", "min": 1024, "max": None,
        "label": "单页字节上限", "unit": "字节",
        "description": "只能 <= 部署级 WEB_CRAWL_MAX_BYTES；运行期再 clamp 到 1KiB~10MiB。",
    },
    "timeout": {
        "type": "float", "min": 0.5, "max": 60.0,
        "label": "单请求超时", "unit": "秒",
        "description": "只能 <= 部署级 WEB_CRAWL_TIMEOUT；运行期再 clamp 到 0.5~60s。",
    },
    "schedule_interval_hours": {
        "type": "float", "min": 1.0, "max": 168.0,
        "label": "POI 定时抓取周期", "unit": "小时",
        "description": "定时 POI 抓取每轮间隔，1~168 小时，界面改后下一轮生效。",
    },
    "price_schedule_interval_hours": {
        "type": "float", "min": 1.0, "max": 168.0,
        "label": "房价定时采集周期", "unit": "小时",
        "description": "定时房价采集每轮间隔，1~168 小时，界面改后下一轮生效。",
    },
}

#: 运营页可编辑键清单（GET /config 的 editable 字段）
EDITABLE_KEYS = list(CONFIG_KEYS)

#: 部署级锁定项 -> 说明。只读展示，接口不开放修改，需改 .env 并重启。
DEPLOY_LOCKS: dict[str, str] = {
    "web_crawl_enabled": "部署级锁定（WEB_CRAWL_ENABLED），需改 .env 并重启",
    "price_crawl_enabled": "部署级锁定（PRICE_CRAWL_ENABLED），需改 .env 并重启",
    "price_schedule_enabled": "部署级锁定（PRICE_SCHEDULE_ENABLED，HA 硬闸门），需改 .env 并重启",
    "allow_local": "部署级锁定（WEB_CRAWL_ALLOW_LOCAL，SSRF 防护），需改 .env 并重启",
    "allowed_ports": "部署级锁定（WEB_CRAWL_ALLOWED_PORTS，SSRF 端口白名单），需改 .env 并重启",
}

#: 常见浏览器 / 通用工具 UA 特征：命中即视为「伪装」，一律拒绝
_BROWSER_UA_MARKS = (
    "mozilla/", "applewebkit", "chrome/", "safari/", "firefox/", "msie",
    "trident/", "edge/", "opera/", "curl/", "python-requests/", "wget/",
)
_LOCAL_NAMES = {"localhost", "localhost.localdomain", "::1", "0.0.0.0", "0"}


# ============================================================
# 部署默认值 / 只读部署值
# ============================================================
def deploy_defaults() -> dict:
    """来自 ``settings`` 的部署级默认值（未经库内覆盖）。

    POI 调度默认 6 小时沿用 main.py 历史写死值；房价调度默认取
    ``PRICE_SCHEDULE_INTERVAL_HOURS``。价格白名单留空时沿用 POI 白名单，
    与 ``PriceComplianceGuard`` 的回落口径一致。
    """
    return {
        "web_allowed_domains": settings.WEB_CRAWL_ALLOWED_DOMAINS or "",
        "price_allowed_domains": (
            settings.PRICE_CRAWL_ALLOWED_DOMAINS
            or settings.WEB_CRAWL_ALLOWED_DOMAINS or ""
        ),
        "user_agent": settings.WEB_CRAWL_USER_AGENT or "",
        "min_interval_ms": int(settings.WEB_CRAWL_MIN_INTERVAL_MS),
        "max_pages": int(settings.WEB_CRAWL_MAX_PAGES),
        "max_bytes": int(settings.WEB_CRAWL_MAX_BYTES),
        "timeout": float(settings.WEB_CRAWL_TIMEOUT),
        "schedule_interval_hours": 6.0,
        "price_schedule_interval_hours": float(
            getattr(settings, "PRICE_SCHEDULE_INTERVAL_HOURS", 24) or 24),
    }


def deploy_readonly() -> dict:
    """只读部署值：供界面展示，接口不可改（见 ``DEPLOY_LOCKS``）。"""
    return {
        "web_crawl_enabled": bool(settings.WEB_CRAWL_ENABLED),
        "price_crawl_enabled": bool(getattr(settings, "PRICE_CRAWL_ENABLED", True)),
        "price_schedule_enabled": bool(getattr(settings, "PRICE_SCHEDULE_ENABLED", False)),
        "allow_local": bool(settings.WEB_CRAWL_ALLOW_LOCAL),
        "allowed_ports": str(getattr(settings, "WEB_CRAWL_ALLOWED_PORTS", "80,443") or "80,443"),
    }


# ============================================================
# 读取：合并部署默认值 + 库内覆盖
# ============================================================
def _coerce(key: str, raw, fallback):
    """把库里的字符串还原成 CONFIG_KEYS 声明的类型；坏了就回退默认值。"""
    t = CONFIG_KEYS[key]["type"]
    try:
        s = str(raw).strip()
        if t == "int":
            return int(s)
        if t == "float":
            return float(s)
        return str(raw)
    except (TypeError, ValueError):
        return fallback


#: TCP 可达性拨测的短缓存：key=数据库 URL -> (有效期截止 monotonic, 是否可达)
_probe_state: dict[str, tuple[float, bool]] = {}


def _db_reachable() -> bool:
    """短超时判断当前 ``SessionLocal`` 绑定的库是否可连，避免离线环境挂死。

    默认 ``DATABASE_URL`` 指向本机 PostgreSQL，纯净 / 测试环境没有实例时
    SQLAlchemy 的连接会长时间挂起（实测 >20s），会拖垮每次 guard 构造与
    ``get_config()`` 热读取。因此：
    - sqlite（测试内存库 / 本地文件）：直接视为可达，不做网络拨测；
    - postgresql 等：解析 host/port 做一次 0.4s TCP 拨测，失败结果缓存 5 秒，
      避免每轮调度 / 每个 guard 都重复等待；生产环境 PG 可达则照常读库。
    解析不出或拨测异常一律按「可达」处理，交给 ``_read_overrides`` 的 try 兜底。
    """
    try:
        bind = SessionLocal.kw.get("bind")
        url = getattr(bind, "url", None)
    except Exception:  # noqa: BLE001
        url = None
    if url is None:
        return True
    try:
        drv = url.get_backend_name()
    except Exception:  # noqa: BLE001
        return True
    if drv.startswith("sqlite"):
        return True
    key = str(url)
    now = _time.monotonic()
    cached = _probe_state.get(key)
    if cached and cached[0] > now:
        return cached[1]
    try:
        host = url.host or "localhost"
        port = url.port or (3306 if drv.startswith("mysql") else 5432)
        with socket.create_connection((host, port), timeout=0.4):
            reachable = True
    except OSError:
        reachable = False
    _probe_state[key] = (now + (5.0 if not reachable else 2.0), reachable)
    return reachable


def _read_overrides(db) -> dict[str, str]:
    """读库内 ``cfg:`` 覆盖项；任何异常回退空 dict（数据库不可用不阻断）。"""
    overrides: dict[str, str] = {}
    try:
        rows = (db.query(SystemState)
                .filter(SystemState.key.like(_PREFIX + "%"))
                .all())
        for row in rows:
            key = row.key[len(_PREFIX):]
            if key in CONFIG_KEYS:
                overrides[key] = row.value or ""
    except Exception as exc:  # noqa: BLE001
        logger.debug("读取爬虫配置覆盖失败，回退部署默认值: %s", exc)
    return overrides


def get_config(db=None) -> dict:
    """返回当前生效的完整配置：部署默认值 + 库内覆盖 + 只读部署值。

    ``db=None`` 时内部开 ``SessionLocal``（服务层调度 / 抓取构造调用），
    异常一律回退 ``settings`` 部署默认值，绝不向外抛异常。
    传入 ``db``（路由层 / 单测）时直接复用该会话，不负责关闭。
    """
    own_session = False
    if db is None:
        # 离线环境默认 PG 不可达时连接会挂起，先快速拨测；不可达就直接
        # 回退 settings（不尝试连接），可达（生产）或 sqlite（测试）才开会话。
        if _db_reachable():
            try:
                db = SessionLocal()
                own_session = True
            except Exception:  # noqa: BLE001
                db = None
    overrides = _read_overrides(db) if db is not None else {}
    if own_session and db is not None:
        try:
            db.close()
        except Exception:  # noqa: BLE001
            pass
    config = deploy_defaults()
    for key, raw in overrides.items():
        config[key] = _coerce(key, raw, config.get(key))
    config.update(deploy_readonly())
    return config


def last_updated_at(db) -> str | None:
    """最后一次成功更新的 ISO 时间；无记录 / 旧库缺表时返回 None。"""
    try:
        row = db.get(SystemState, _UPDATED_AT_KEY)
        return (row.value or None) if row is not None else None
    except Exception:  # noqa: BLE001
        return None


# ============================================================
# 校验：类型 / 范围 / 「只能更保守」 / 语义
# ============================================================
def _domain_in(domain: str, allowed: set[str]) -> bool:
    """精确匹配或子域匹配（与 web_crawler._domain_allowed 同口径）。"""
    for item in allowed:
        if not item:
            continue
        if domain == item or domain.endswith("." + item.lstrip(".")):
            return True
    return False


def _looks_local(host: str) -> bool:
    """主机名是否为 localhost / 内网 IP 字面量（含非点分写法）。

    先用 ``ipaddress`` 判点分 IP；失败再用 ``socket.inet_aton`` 归一化
    十进制 / 八进制 / 十六进制 / 短写（如 ``2130706433``、``127.1``），
    命中 private/loopback/link_local/reserved/multicast 即视为内网。
    """
    h = (host or "").strip().lower().rstrip(".")
    if h in _LOCAL_NAMES or h.startswith("localhost."):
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


def _validate_domains(key: str, value: str) -> str | None:
    """白名单：拒绝内网字面量；部署白名单非空时接口值必须是其子集。"""
    dep_raw = deploy_defaults().get(key, "") or ""
    dep = {d.strip().lower().rstrip(".") for d in dep_raw.split(",") if d.strip()}
    requested = [d.strip().lower().rstrip(".") for d in value.split(",") if d.strip()]
    for domain in requested:
        if _looks_local(domain):
            return f"不允许把 localhost/内网字面量「{domain}」写进白名单"
        if dep and not _domain_in(domain, dep):
            return (f"域名「{domain}」不在部署级白名单内；接口只能收窄，"
                    "不能新增部署未允许的域名")
    return None


def _validate_user_agent(ua: str) -> str | None:
    """UA：非空、不伪装浏览器、必须含可识别的项目标识。"""
    s = (ua or "").strip()
    if not s:
        return "User-Agent 不能为空"
    low = s.lower()
    if any(mark in low for mark in _BROWSER_UA_MARKS):
        return "不能伪装成常见浏览器 / 通用工具的 User-Agent"
    has_project = "poiyuntu" in low
    has_identity = (("crawler" in low or "bot" in low or "spider" in low)
                    and ("contact" in low or "+http" in low or "@" in low
                         or "educational" in low))
    if not (has_project or has_identity):
        return ("User-Agent 必须含可识别的项目标识"
                "（如 POIYuntuCrawler/1.0，或 bot/crawler + 联系方式）")
    return None


def _validate(key: str, value) -> str | None:
    """返回拒绝原因字符串；None 表示该项合法可落库。"""
    meta = CONFIG_KEYS[key]
    t = meta["type"]
    # 1) 类型校验（bool 是 int 子类，必须显式排除，避免 true 被当成 1）
    if t == "str":
        if not isinstance(value, str):
            return "须为字符串"
    elif t == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            return "须为整数"
    elif t == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return "须为数字"
    # 2) 静态绝对范围（str 键 min/max 为 None，不做数值边界）
    lo, hi = meta.get("min"), meta.get("max")
    if t in ("int", "float"):
        if lo is not None and value < lo:
            return f"不能小于 {lo}（{meta['unit']}）"
        if hi is not None and value > hi:
            return f"不能大于 {hi}（{meta['unit']}）"
    # 3) 分键的部署级「只能更保守」护栏与语义校验
    if key in ("web_allowed_domains", "price_allowed_domains"):
        return _validate_domains(key, value)
    if key == "user_agent":
        return _validate_user_agent(value)
    if key == "min_interval_ms":
        floor = max(int(settings.WEB_CRAWL_MIN_INTERVAL_MS), 500)
        if value < floor:
            return f"不能低于部署级下限 {floor}ms（间隔只能调得更慢）"
    elif key == "max_pages":
        cap = int(settings.WEB_CRAWL_MAX_PAGES)
        if value > cap:
            return f"不能超过部署级上限 {cap} 页（页数只能更少）"
    elif key == "max_bytes":
        cap = int(settings.WEB_CRAWL_MAX_BYTES)
        if value > cap:
            return f"不能超过部署级上限 {cap} 字节（体积只能更小）"
    elif key == "timeout":
        cap = float(settings.WEB_CRAWL_TIMEOUT)
        if value > cap:
            return f"不能超过部署级上限 {cap}s（超时只能更短）"
    # schedule_interval_hours / price_schedule_interval_hours 只有 1~168 范围约束
    return None


def _normalize_for_store(key: str, value) -> str:
    """落库前规范化：白名单去空白 / 小写 / 去尾点 / 去重保序，数值转字符串。"""
    if key in ("web_allowed_domains", "price_allowed_domains"):
        parts: list[str] = []
        for d in str(value).split(","):
            d = d.strip().lower().rstrip(".")
            if d and d not in parts:
                parts.append(d)
        return ",".join(parts)
    t = CONFIG_KEYS[key]["type"]
    if t == "float":
        return str(float(value))
    if t == "int":
        return str(int(value))
    return str(value).strip()


# ============================================================
# 写入：逐条校验 + 落库 + 热更新
# ============================================================
def update_config(db, payload: dict) -> tuple[dict, list[dict]]:
    """更新配置，返回 ``(最新 config, rejected:[{key, reason}])``。

    逐项校验：合法项写入 ``system_state``（``cfg:`` 前缀）、非法项进
    ``rejected``；一条非法不影响其它合法项落库。``db`` 由调用方管理生命周期。
    """
    rejected: list[dict] = []
    accepted: dict[str, str] = {}
    if not isinstance(payload, dict):
        rejected.append({"key": "(payload)", "reason": "请求体须为对象"})
        return get_config(db), rejected
    for key, value in payload.items():
        if key not in CONFIG_KEYS:
            if key in DEPLOY_LOCKS:
                reason = f"部署级锁定项，接口不可修改（{DEPLOY_LOCKS[key]}）"
            else:
                reason = "未知配置项，已忽略"
            rejected.append({"key": key, "reason": reason})
            continue
        reason = _validate(key, value)
        if reason:
            rejected.append({"key": key, "reason": reason})
            continue
        accepted[key] = _normalize_for_store(key, value)
    if accepted:
        for key, stored in accepted.items():
            row = db.get(SystemState, _PREFIX + key)
            if row is None:
                db.add(SystemState(key=_PREFIX + key, value=stored))
            else:
                row.value = stored
        stamp = datetime.now(timezone.utc).isoformat()
        row = db.get(SystemState, _UPDATED_AT_KEY)
        if row is None:
            db.add(SystemState(key=_UPDATED_AT_KEY, value=stamp))
        else:
            row.value = stamp
        db.commit()
    return get_config(db), rejected


# ============================================================
# 供 main.py 调度 / ComplianceGuard 构造热读取
# ============================================================
def get_schedule_interval_hours() -> float:
    """POI 定时抓取每轮调用的间隔（小时）；异常回退 6 小时并夹在 1~168。"""
    try:
        value = float(get_config()["schedule_interval_hours"])
        return max(1.0, min(value, 168.0))
    except Exception:  # noqa: BLE001
        return 6.0


def get_price_schedule_interval_hours() -> float:
    """房价定时采集每轮调用的间隔（小时）；异常回退部署值并夹在 1~168。"""
    try:
        value = float(get_config()["price_schedule_interval_hours"])
        return max(1.0, min(value, 168.0))
    except Exception:  # noqa: BLE001
        return float(getattr(settings, "PRICE_SCHEDULE_INTERVAL_HOURS", 24) or 24)


def effective_guard_overrides() -> dict:
    """ComplianceGuard 构造时读取的热更新值；内部不抛异常，失败返回 ``{}``。

    返回当前生效的可配置键（含部署默认值）；guard 会再与 ``settings`` 取
    「更保守者」，因此即便库里被写入异常值也不会放宽护栏。
    """
    try:
        cfg = get_config()
        return {k: cfg[k] for k in CONFIG_KEYS if k in cfg}
    except Exception as exc:  # noqa: BLE001
        logger.debug("读取热更新护栏失败，回退部署默认值: %s", exc)
        return {}


__all__ = [
    "CONFIG_KEYS", "EDITABLE_KEYS", "DEPLOY_LOCKS",
    "get_config", "update_config", "deploy_defaults", "deploy_readonly",
    "last_updated_at", "get_schedule_interval_hours",
    "get_price_schedule_interval_hours", "effective_guard_overrides",
]
