"""AI 选址研报生成服务（DeepSeek SSE 流式输出 + 深度思考链 + 版本缓存 + 本地规则降级）。

设计目标
--------
1. **基于真实空间事实（Grounded）**：只依据 PostGIS / 前端框选与选点算出的真实指标
   （小区数、银行数、品牌数、均价、三因子潜力评分）进行研判，严禁编造不存在的网点或数据。
2. **双轨发挥 DeepSeek 特性**：
   - 常规模式：关闭 thinking，秒级首字响应；
   - 深度思考模式（``enable_thinking=True``）：开启 DeepSeek 推理链，以独立 SSE 事件
     ``thinking`` 实时流式推送思考过程，前端可折叠展示。
3. **版本指纹缓存**：以 ``(data_version, mode, city, enable_thinking, plans)`` 的 SHA-256
   做有界 LRU 缓存（最多 128 条，TTL 600s），重复演示同一片区秒出且零 Token 消耗。
4. **纯净服务器零依赖降级**：未配置 ``LLM_API_KEY``、超时或上游异常时，自动切换为
   本地结构化规则研报并流式输出，标记 ``source="rules"`` / ``degraded=True``。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

# ============ 有界 LRU 缓存（按数据版本 + 入参指纹） ============
_cache: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
_lock = threading.Lock()
_CACHE_TTL_SECONDS = 600  # 10 分钟
_CACHE_MAX_ENTRIES = 128


def _purge_expired(now: float) -> None:
    expired = [k for k, (ts, _) in _cache.items() if now - ts > _CACHE_TTL_SECONDS]
    for k in expired:
        _cache.pop(k, None)


def get_report_cache(key: str) -> dict[str, Any] | None:
    with _lock:
        item = _cache.get(key)
        if item is None:
            return None
        ts, payload = item
        if time.time() - ts > _CACHE_TTL_SECONDS:
            _cache.pop(key, None)
            return None
        _cache.move_to_end(key)
        return dict(payload)


def set_report_cache(key: str, payload: dict[str, Any]) -> None:
    with _lock:
        now = time.time()
        _cache.pop(key, None)
        _cache[key] = (now, dict(payload))
        _purge_expired(now)
        while len(_cache) > _CACHE_MAX_ENTRIES:
            _cache.popitem(last=False)


def invalidate_report_cache() -> None:
    with _lock:
        _cache.clear()


def build_cache_key(
    version_id: int,
    mode: str,
    city: str,
    enable_thinking: bool,
    plans: list[dict[str, Any]],
) -> str:
    canonical = json.dumps(
        {
            "v": int(version_id or 0),
            "mode": mode,
            "city": city or "",
            "thinking": bool(enable_thinking),
            "plans": plans,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def recompute_plan_facts(db, plans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """服务端复核研报事实（P1-5）。

    有坐标的方案按坐标重算 ``bank_count / brand_count / community_count /
    avg_price``（复用 ``poi_service.assess_site_point`` / ``points_in_bounds``，
    与地图选点测算同一口径），覆盖客户端上报的数字，并置
    ``facts_verified=True``；无坐标的方案保留客户端上报值，置
    ``facts_verified=False``，提示词与缓存键都会如实标注该状态。

    潜力综合分服务端没有计算公式，始终保留客户端上报值，提示词明确
    标注“未复核”，不冒充系统测算。单方案复核失败（异常坐标、库异常）
    时只记日志、保留上报值继续，不让一次研报整体 500。
    复核结果进 ``plans``，因此 ``build_cache_key`` 的缓存键天然包含
    服务端事实——伪造研报无法复用已复核方案的缓存。
    """
    from app.services import poi_service

    out: list[dict[str, Any]] = []
    for p in plans:
        p = dict(p)
        verified = False
        try:
            if p.get("kind") == "point" and p.get("lng") is not None and p.get("lat") is not None:
                res = poi_service.assess_site_point(
                    db, float(p["lng"]), float(p["lat"]),
                    int(p.get("radius") or 1000))
                banks, comms = res.get("banks", []), res.get("communities", [])
                _apply_recomputed(p, banks, comms)
                verified = True
            elif (p.get("kind") == "box"
                    and all(p.get(k) is not None for k in
                            ("min_lng", "min_lat", "max_lng", "max_lat"))):
                res = poi_service.points_in_bounds(
                    db, float(p["min_lng"]), float(p["min_lat"]),
                    float(p["max_lng"]), float(p["max_lat"]))
                _apply_recomputed(p, res.get("banks", []), res.get("communities", []))
                verified = True
        except Exception as e:  # noqa: BLE001
            logger.warning("选址研报事实复核失败（保留客户端上报值）: %s", e)
        p["facts_verified"] = verified
        out.append(p)
    return out


def _apply_recomputed(p: dict[str, Any], banks: list[dict], comms: list[dict]) -> None:
    """把重算出的银行 / 小区 / 均价写回方案（brand 以 bank_type 去重近似）。"""
    p["bank_count"] = len(banks)
    p["brand_count"] = len({(b.get("bank_type") or "").strip()
                            for b in banks if (b.get("bank_type") or "").strip()})
    p["community_count"] = len(comms)
    prices = [float(c["avg_price"]) for c in comms if c.get("avg_price")]
    p["avg_price"] = round(sum(prices) / len(prices), 2) if prices else None


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _fmt_price(avg_price: float | int | None) -> str:
    if not avg_price or avg_price <= 0:
        return "暂无均价数据"
    return f"{avg_price / 10000:.2f} 万/㎡"


def _format_facts_prompt(mode: str, city: str, plans: list[dict[str, Any]]) -> str:
    lines = [
        f"分析模式：{'多方案横向对比' if mode == 'compare' or len(plans) > 1 else '单点位/片区深度快评'}",
        f"所在城市：{city or '未指定'}",
        f"候选方案数：{len(plans)}",
        "",
    ]
    # P1-5：复核状态必须进提示词——未复核的数字是客户端上报的，LLM 不得
    # 把它表述为服务端实测数据；潜力分服务端无计算公式，始终是客户端上报。
    if any(not p.get("facts_verified") for p in plans):
        lines.append(
            "注意：以下标记“未经服务端复核”的数字由客户端上报、未经服务端"
            "核对，研报中不得将其表述为服务端实测数据，只能写“客户端上报”；"
            "潜力综合分服务端无计算公式，始终为客户端上报分，不得表述为系统测算分。"
        )
        lines.append("")
    for idx, p in enumerate(plans, 1):
        kind_text = (
            f"选点测算（半径 {p.get('radius') or 1000}m）"
            if p.get("kind") == "point"
            else "地图框选片区"
        )
        factors = p.get("factors") or {}
        verified_text = ("服务端已按坐标重算" if p.get("facts_verified")
                         else "未经服务端复核（客户端上报）")
        lines.extend([
            f"【方案 {idx}】{p.get('label') or f'候选区域 {idx}'}",
            f"- 评估方式：{kind_text}",
            f"- 事实来源：{verified_text}",
            f"- 系统诊断：{p.get('diagnosis_label') or '常规片区'}",
            f"- 潜力综合分：{p.get('potential_score') if p.get('potential_score') is not None else '暂无'}/100（客户端上报，未复核）",
            f"- 三因子拆解：供给={factors.get('supply', '—')} / 消费力={factors.get('price', '权重重分配')} / 竞对={factors.get('competition', '—')}",
            f"- 银行网点：{p.get('bank_count', 0)} 家（覆盖 {p.get('brand_count', 0)} 个品牌）",
            f"- 住宅小区：{p.get('community_count', 0)} 个",
            f"- 区域均价：{_fmt_price(p.get('avg_price'))}",
            "",
        ])
    return "\n".join(lines).strip()


_SYSTEM_PROMPT = (
    "你是「POI 云图」银行网点选址与片区商业洞察首席分析师。"
    "你会收到系统基于真实空间数据库（PostGIS）计算出的候选片区指标。"
    "请严格遵守以下规则：\n"
    "1. 只依据给定数据推理，严禁编造未提供的具体银行名称、楼盘名称、人口数字或虚假政策。\n"
    "2. 输出精炼、专业、适合商业汇报的中文研报（260~450 字），严格使用以下 4 个小节标题（纯文本，不要使用 Markdown 表格或多余装饰符）：\n"
    "【核心结论】一句话给出明确优先级判断或首选方案。\n"
    "【优势与客群】结合小区密度、均价带与消费力因子分析客群潜力。\n"
    "【竞对与风险】结合银行数、品牌集中度与数据完备度提示风险。\n"
    "【落地建议】给出 2 条可直接执行的网点形态或下一步勘察建议（如轻量社区支行、优先补采房价等）。"
)


def build_rule_report(mode: str, city: str, plans: list[dict[str, Any]]) -> str:
    """无 LLM_API_KEY 或上游异常时的本地规则研报，保证离线可演示。"""
    if not plans:
        return "【核心结论】当前暂无可分析的候选方案，请先在地图进行选点测算或框选评估。"

    city_prefix = f"{city} " if city else ""
    if len(plans) == 1:
        p = plans[0]
        label = p.get("label") or "当前片区"
        score = p.get("potential_score")
        diag = p.get("diagnosis_label") or "常规片区"
        banks = int(p.get("bank_count") or 0)
        brands = int(p.get("brand_count") or 0)
        comms = int(p.get("community_count") or 0)
        price_str = _fmt_price(p.get("avg_price"))
        ratio = round(comms / banks, 1) if banks > 0 else float(comms)

        if score is not None and score >= 75:
            verdict = f"{city_prefix}「{label}」综合潜力分 {score}/100（{diag}），具备较高设点优先级。"
        elif score is not None and score >= 55:
            verdict = f"{city_prefix}「{label}」综合潜力分 {score}/100（{diag}），建议结合租金与客流进一步复核。"
        else:
            verdict = f"{city_prefix}「{label}」综合潜力分 {score if score is not None else '—'}/100（{diag}），建议谨慎评估或优先考察周边空白微片区。"

        advantage = (
            f"片区内覆盖 {comms} 个住宅小区，区域均价为 {price_str}。"
            + (
                f"当前小区/网点比约为 {ratio}:1，社区金融服务存在明显承载空间。"
                if ratio >= 3 or banks == 0
                else f"当前小区/网点比约为 {ratio}:1，客群基础相对稳定。"
            )
        )
        risk = (
            f"片区内已有 {banks} 家银行网点（涉及 {brands} 个品牌）。"
            + (
                "目前暂无竞品进驻，需重点核查物业可达性与实际入住率。"
                if banks == 0
                else "网点密度偏高，新设常规综合支行面临同质化分流风险。"
                if banks >= comms and comms > 0
                else "竞对分布尚属温和，但仍需关注头部品牌在核心出入口的卡位。"
            )
        )
        if not p.get("avg_price"):
            risk += " 此外当前样本缺少真实挂牌均价，建议先触发合规房价采集以提升消费力评估精度。"

        advice = (
            "1）若以社区零售与财富客群为主，优先考虑轻资产社区支行或智慧微网点切入；\n"
            "2）在地图切换「房价热力」与周边 1km 联动复核核心大盘入口，并保存 2~3 个相邻备选点横向对比。"
        )
        return (
            f"【核心结论】\n{verdict}\n\n"
            f"【优势与客群】\n{advantage}\n\n"
            f"【竞对与风险】\n{risk}\n\n"
            f"【落地建议】\n{advice}"
        )

    # 多方案横向对比
    scored = sorted(
        plans,
        key=lambda x: (x.get("potential_score") is not None, x.get("potential_score") or -1),
        reverse=True,
    )
    best = scored[0]
    runner_up = scored[1]
    best_label = best.get("label") or "方案 1"
    best_score = best.get("potential_score")
    gap = (
        round((best_score or 0) - (runner_up.get("potential_score") or 0), 1)
        if best_score is not None and runner_up.get("potential_score") is not None
        else None
    )
    gap_text = f"，领先次优方案「{runner_up.get('label') or '备选方案'}」{gap} 分" if gap is not None and gap > 0 else ""

    summary_parts = [
        f"「{p.get('label') or f'方案{i}'}」({p.get('potential_score') if p.get('potential_score') is not None else '—'}分 / "
        f"{p.get('community_count', 0)}小区 / {p.get('bank_count', 0)}网点 / {_fmt_price(p.get('avg_price'))})"
        for i, p in enumerate(scored, 1)
    ]
    missing_price = [p.get("label") or "未命名方案" for p in plans if not p.get("avg_price")]
    risk_tail = (
        f" 注意「{'、'.join(missing_price)}」缺少均价样本，消费力权重已按规则重分配。"
        if missing_price
        else " 各方案均具备均价参考，横向可比性较好。"
    )

    return (
        f"【核心结论】\n在 {city_prefix}{len(plans)} 个候选方案中，优先推荐「{best_label}」"
        f"（综合分 {best_score if best_score is not None else '—'}/100，{best.get('diagnosis_label') or '高潜片区'}{gap_text}）。\n\n"
        f"【优势与客群】\n各方案核心指标排序：{' ＞ '.join(summary_parts)}。"
        f"首选方案在供给缺口与客群覆盖上综合表现更优，适合作为首批现场踏勘标的。\n\n"
        f"【竞对与风险】\n多方案对比需同时兼顾竞对密度与品牌集中度（HHI），避免只看小区绝对数量而误入红海商圈。{risk_tail}\n\n"
        f"【落地建议】\n1）点击「地图重现」对前两名方案做 500m/1km 半径敏感度复核，确认临街主干道与地铁口动线；\n"
        f"2）导出结构化调研简报并结合运营页最新合规采集数据，形成最终选址评审材料。"
    )


async def stream_site_report(
    *,
    version_id: int,
    mode: str,
    city: str,
    plans: list[dict[str, Any]],
    enable_thinking: bool = False,
    force_refresh: bool = False,
) -> AsyncIterator[str]:
    """异步 SSE 生成器：优先命中缓存，其次流式调用 DeepSeek，异常或无 Key 时优雅降级。"""
    t0 = time.monotonic()
    cache_key = build_cache_key(version_id, mode, city, enable_thinking, plans)

    # 1. 命中版本指纹缓存：零延迟秒出，不消耗 Token
    if not force_refresh:
        cached = get_report_cache(cache_key)
        if cached:
            yield _sse("meta", {
                "source": cached["source"],
                "model": cached.get("model", ""),
                "cached": True,
                "thinking_enabled": bool(enable_thinking and cached.get("thinking")),
            })
            if cached.get("thinking"):
                yield _sse("thinking", {"delta": cached["thinking"]})
            yield _sse("delta", {"delta": cached["content"]})
            yield _sse("done", {
                "source": cached["source"],
                "model": cached.get("model", ""),
                "degraded": bool(cached.get("degraded", False)),
                "cached": True,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
            })
            return

    # 2. 未配置 LLM_API_KEY：直接走本地规则引擎流式输出
    if not settings.LLM_API_KEY:
        rule_text = build_rule_report(mode, city, plans)
        yield _sse("meta", {
            "source": "rules",
            "model": "local-rules",
            "cached": False,
            "thinking_enabled": False,
        })
        # 按段落平滑推送，让前端有自然的流式阅读体验
        chunk_size = 24
        for i in range(0, len(rule_text), chunk_size):
            yield _sse("delta", {"delta": rule_text[i:i + chunk_size]})
            await asyncio.sleep(0.012)
        set_report_cache(cache_key, {
            "content": rule_text,
            "thinking": "",
            "source": "rules",
            "model": "local-rules",
            "degraded": False,
        })
        yield _sse("done", {
            "source": "rules",
            "model": "local-rules",
            "degraded": False,
            "cached": False,
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
        })
        return

    # 3. 已配置 LLM_API_KEY：流式调用 DeepSeek（支持可选深度思考链）
    base = settings.LLM_BASE_URL.rstrip("/")
    model = settings.LLM_MODEL
    is_local = any(h in base for h in ("127.0.0.1", "localhost"))
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": _format_facts_prompt(mode, city, plans)},
        ],
        "temperature": 0.25,
        "max_tokens": 1800 if enable_thinking else 900,
        "stream": True,
    }
    if enable_thinking:
        payload["thinking"] = {"type": "enabled"}
    elif settings.LLM_DISABLE_THINKING:
        payload["thinking"] = {"type": "disabled"}

    content_parts: list[str] = []
    thinking_parts: list[str] = []
    meta_sent = False

    try:
        timeout = httpx.Timeout(
            connect=min(10.0, settings.LLM_TIMEOUT),
            read=max(45.0, settings.LLM_TIMEOUT * 3) if enable_thinking else max(25.0, settings.LLM_TIMEOUT * 2),
            write=10.0,
            pool=10.0,
        )
        async with httpx.AsyncClient(timeout=timeout, trust_env=not is_local) as client:
            async with client.stream(
                "POST",
                f"{base}/chat/completions",
                headers={
                    "Authorization": f"Bearer {settings.LLM_API_KEY}",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                },
                json=payload,
            ) as resp:
                resp.raise_for_status()
                yield _sse("meta", {
                    "source": "llm",
                    "model": model,
                    "cached": False,
                    "thinking_enabled": bool(enable_thinking),
                })
                meta_sent = True

                # P-F6 心跳：上游思考链 / 首 token 慢时，两次 chunk 之间可能
                # 超过 HA nginx 的 proxy_read_timeout（15s），连接会被静默掐断。
                # 每行最多等 10s，超时就先发一条 SSE 注释帧（`: ping`，按 SSE
                # 规范属注释，前端解析器会忽略），让反代看到持续流量；真正的
                # 超时仍由 httpx.Timeout 兜底（read 25s/45s），不会无限等下去。
                line_iter = resp.aiter_lines()
                while True:
                    try:
                        raw_line = await asyncio.wait_for(
                            line_iter.__anext__(), timeout=10.0)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
                        continue
                    except StopAsyncIteration:
                        break
                    line = raw_line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    r_chunk = delta.get("reasoning_content")
                    if r_chunk:
                        thinking_parts.append(r_chunk)
                        yield _sse("thinking", {"delta": r_chunk})
                    c_chunk = delta.get("content")
                    if c_chunk:
                        content_parts.append(c_chunk)
                        yield _sse("delta", {"delta": c_chunk})

        full_content = "".join(content_parts).strip()
        full_thinking = "".join(thinking_parts).strip()
        if full_content:
            set_report_cache(cache_key, {
                "content": full_content,
                "thinking": full_thinking,
                "source": "llm",
                "model": model,
                "degraded": False,
            })
            yield _sse("done", {
                "source": "llm",
                "model": model,
                "degraded": False,
                "cached": False,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
            })
            return

        logger.warning("DeepSeek 流式研报返回空内容，自动降级为本地规则研报")
    except Exception as e:  # noqa: BLE001
        logger.warning("DeepSeek 流式研报调用失败，自动降级为本地规则研报：%s", e)

    # 4. 优雅降级：若上游未输出有效正文，无缝回退到本地规则研报
    if content_parts:
        # 上游中途断流但已有部分正文：保留已流出的内容并如实标记「截断降级」，
        # 不能混入规则研报（会与上文重复、且正文来源自相矛盾——前端会把它当成本地规则研报）。
        yield _sse("done", {
            "source": "llm",
            "model": model,
            "degraded": True,
            "truncated": True,
            "cached": False,
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
        })
        return

    rule_text = build_rule_report(mode, city, plans)
    if not meta_sent:
        yield _sse("meta", {
            "source": "rules",
            "model": "local-rules",
            "cached": False,
            "thinking_enabled": False,
        })
    yield _sse("delta", {"delta": rule_text})
    yield _sse("done", {
        "source": "rules",
        "model": "local-rules",
        "degraded": True,
        "cached": False,
        "elapsed_ms": int((time.monotonic() - t0) * 1000),
    })
