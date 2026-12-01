"""POI 智能搜索：地址/名称模糊匹配 + 拼音 + 银行简称 + 距离排序。

为什么不用高德输入提示：高德「基础搜索服务」5000 次/月，且
API / JS / Android / iOS / 微信小程序共用同一个配额池，输入提示也计入。
因此搜索全部在本地 PostgreSQL 完成（pg_trgm 兜住错别字），
高德只负责地图渲染与定位（定位服务 150 万次/月，成本可忽略）。
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from functools import lru_cache

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.poi import Bank, Community
from app.services.poi_service import (
    _city_names, _haversine, _like_contains, _log_query, _map_bank, _map_community, _visible,
)

# 常见银行简称：用户输入「招行」时扩成「招商银行」再召回
BANK_ALIASES = {
    "招行": "招商银行", "建行": "建设银行", "工行": "工商银行",
    "农行": "农业银行", "中行": "中国银行", "交行": "交通银行",
    "邮储": "邮储银行", "浦发": "浦发银行", "中信": "中信银行",
    "光大": "光大银行", "民生": "民生银行", "兴业": "兴业银行",
    "广发": "广发银行", "华夏": "华夏银行", "平安": "平安银行",
}

_ASCII_WORD = re.compile(r"^[a-z]+$")

# 启动迁移成功创建 pg_trgm 扩展与索引后置 True；
# 未安装扩展（权限不足 / 非 PostgreSQL）时保持 False，搜索只用 ILIKE，避免 % 运算符报错。
TRGM_READY = False


@lru_cache(maxsize=8192)
def pinyin_forms(text: str) -> tuple[str, str]:
    """返回（拼音首字母, 全拼），如 招商银行 → ("zsyh", "zhaoshangyinhang")。

    pypinyin 未安装时返回空串，搜索自动退化为纯中文子串匹配，不影响可用性。
    """
    try:
        from pypinyin import Style, lazy_pinyin
    except ImportError:
        return "", ""
    raw = text or ""
    initials = "".join(lazy_pinyin(raw, style=Style.FIRST_LETTER, errors="ignore"))
    full = "".join(lazy_pinyin(raw, style=Style.NORMAL, errors="ignore"))
    return initials.lower(), full.lower()


def _relevance(kw: str, name: str, address: str) -> float:
    """0~1 相关度：子串/前缀命中最高，否则按字符序列相似度。"""
    best = 0.0
    for field in ((name or "").lower(), (address or "").lower()):
        if not field:
            continue
        if kw in field:
            best = max(best, 1.0 if field.startswith(kw) else 0.9)
        else:
            best = max(best, SequenceMatcher(None, kw, field).ratio())
    return best


def _pinyin_relevance(kw: str, name: str,
                      initials: str = "", full: str = "") -> float:
    """纯字母输入按拼音匹配：优先读已存索引列，缺失时现场计算；首字母/全拼前缀 1.0，包含 0.8。"""
    if not _ASCII_WORD.match(kw):
        return 0.0
    if not initials and not full:
        initials, full = pinyin_forms(name or "")
    if initials.startswith(kw) or full.startswith(kw):
        return 1.0
    if kw in initials or kw in full:
        return 0.8
    return 0.0


def _aliases(kw: str) -> list[str]:
    """展开银行简称；2 字以上才做前缀展开，避免「招」这类单字误伤。"""
    terms = [kw]
    for short, full in BANK_ALIASES.items():
        if kw == short or (len(kw) >= 2 and short.startswith(kw)):
            terms.append(full)
    return terms


def _is_postgres(db: Session) -> bool:
    """pg_trgm 是否可用：需启动迁移已成功创建扩展，且当前连接是 PostgreSQL。"""
    if not TRGM_READY:
        return False
    try:
        bind = db.get_bind()
        return getattr(getattr(bind, "dialect", None), "name", "") == "postgresql"
    except Exception:  # noqa: BLE001
        return False


def search_pois(db: Session, keyword: str, layers: list[str] | None = None,
                lng: float | None = None, lat: float | None = None,
                limit: int = 10, *, log_query: bool = True,
                city: str | None = None) -> dict:
    """本地库搜索，返回按相关度（以及距离）排序的银行 / 小区候选。

    - 中文输入：名称或地址子串命中，PostgreSQL 下追加 pg_trgm 相似召回；
    - 字母输入：按拼音首字母或全拼匹配（zs / zhaos 都能命中「招商银行」）；
    - 传入 lng/lat 时每条结果附带 distance（米），用于「最近网点」体验。

    ``log_query=False`` 供「一句话查」的关键词兜底复用：它自己写一条
    query_type='ask_fallback' 的日志，同一次请求不留两条记录。
    """
    kw = (keyword or "").strip().lower()
    if not kw:
        return {"total": 0, "items": []}
    want_bank = layers is None or "bank" in layers
    want_community = layers is None or "community" in layers
    terms = _aliases(kw)
    ascii_query = bool(_ASCII_WORD.match(kw))
    rows: list[tuple[str, object]] = []

    city_names = _city_names(city) if city else ()
    for type_, model, enabled in (
        ("bank", Bank, want_bank),
        ("community", Community, want_community),
    ):
        if not enabled:
            continue
        q = _visible(db.query(model).filter(model.is_active.is_(True)), model)
        if city_names:
            q = q.filter(model.city.in_(city_names))
        if ascii_query:
            # 优先走数据库拼音索引列下推过滤，同时对尚未回填拼音列的存量行保留兜底
            py_conds = [
                _like_contains(model.pinyin_initials, kw),
                _like_contains(model.pinyin_full, kw),
                model.pinyin_initials.is_(None),
                model.pinyin_initials == "",
            ]
            candidates = q.filter(or_(*py_conds)).limit(5000).all()
        else:
            # 转义 % / _：用户搜「100%」或「A_B」时应按字面匹配，
            # 否则一个 % 就会召回全表（既是逻辑错误也是可被利用的慢查询）。
            conds = [_like_contains(model.name, t) for t in terms]
            conds += [_like_contains(model.address, t) for t in terms]
            if _is_postgres(db):
                # pg_trgm：兜住错别字 / 漏字 / 语序差异（如「招商很行」）
                conds += [model.name.op("%")(t) for t in terms]
                conds += [model.address.op("%")(t) for t in terms]
            candidates = q.filter(or_(*conds)).limit(200).all()
        rows.extend((type_, r) for r in candidates)

    items = []
    for type_, row in rows:
        name = row.name or ""
        # 关键修复：用户输入「招行」时 SQL 阶段已用别名「招商银行」召回，
        # 但评分若仍拿原始词「招行」去比字符相似度，会得到 0.28 被 0.3 阈值误杀。
        # 因此评分也用「别名展开后的完整词」取最高分，命中全称时相关度天然为 1.0。
        score = max(_relevance(t, name, row.address or "") for t in terms)
        if ascii_query:
            # 纯字母查询叠加拼音匹配，且只保留拼音命中，避免混入无关项
            score = max(
                score,
                _pinyin_relevance(
                    kw, name,
                    getattr(row, "pinyin_initials", "") or "",
                    getattr(row, "pinyin_full", "") or "",
                ),
            )
            if score < 0.8:
                continue
        if score < 0.3:
            continue
        distance = None
        if lng is not None and lat is not None and row.lng and row.lat:
            distance = round(_haversine(lng, lat, row.lng, row.lat))
        data = _map_bank(row) if type_ == "bank" else _map_community(row)
        data.update({"type": type_, "score": round(score, 3), "distance": distance})
        items.append(data)

    # 相关度优先，同分时近的排前面
    items.sort(key=lambda it: (
        -it["score"],
        it["distance"] if it["distance"] is not None else 10**9,
    ))
    items = items[:limit]

    if log_query:
        _log_query(db, "search", kw, city or "", "",
                   {"layers": layers, "has_location": lng is not None}, len(items))
    return {"total": len(items), "items": items}
