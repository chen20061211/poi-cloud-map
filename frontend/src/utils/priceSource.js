/**
 * 价格来源徽章的纯逻辑层。
 *
 * 设计原则：机构名、锚点数值、校准系数、来源清单**一律来自后端登记**
 * （GET /api/poi/price-baseline → price_baseline.price_source_view()），
 * 前端不硬编码任何来源，换锚点时只改后端一处，界面自动跟着变。
 * 接口不可用时给出如实兜底文案，绝不编造一个看起来像官方的来源。
 */

export const FALLBACK_BADGE = '来源 · 公开数据校准'
export const FALLBACK_HINT = '来源登记暂不可用；完整口径见仓库 docs/房价数据口径与来源登记.md'
export const DEFAULT_DOC_PATH = 'docs/房价数据口径与来源登记.md'

/** 只放行 https 外链：L3 是本地源码路径，javascript: 等协议一律不当链接。 */
export function isExternal(url) {
  return typeof url === 'string' && /^https:\/\//i.test(url.trim())
}

/**
 * 把后端登记视图整理成 UI 结构；view 为 null / 残缺 / 异常类型时都不抛错。
 * @param {object|null} view GET /api/poi/price-baseline 的响应
 */
export function formatPriceSource(view) {
  const v = view && typeof view === 'object' && !Array.isArray(view) ? view : {}
  const loaded = Boolean(v.baseline_id)

  const anchors = (Array.isArray(v.anchors) ? v.anchors : [])
    .filter((a) => a && a.period)
    .map((a) => ({
      period: String(a.period),
      value: String(a.value || ''),
      source: String(a.source || ''),
      url: isExternal(a.url) ? a.url : '',
      role: String(a.role || ''),
    }))

  const sources = (Array.isArray(v.sources) ? v.sources : [])
    .filter((s) => s && s.name)
    .map((s) => ({
      layer: String(s.layer || ''),
      name: String(s.name),
      url: isExternal(s.url) ? s.url : '',
      provides: String(s.provides || ''),
      notProvides: String(s.not_provides || ''),
    }))

  const caveats = (Array.isArray(v.caveats) ? v.caveats : [])
    .map((c) => String(c || '').trim())
    .filter(Boolean)

  // P2：锚点新鲜度（后端 price_baseline.anchor_staleness）：stale 时出过期警告。
  const st = v.staleness && typeof v.staleness === 'object' ? v.staleness : {}
  const staleness = {
    asOf: String(st.as_of || ''),
    ageDays: typeof st.age_days === 'number' ? st.age_days : null,
    stale: st.stale === true,
    nextRefreshDue: String(st.next_refresh_due || ''),
    warning: String(st.warning || ''),
    schedule: String(st.refresh_schedule || ''),
  }

  return {
    loaded,
    badge: loaded ? String(v.badge || FALLBACK_BADGE) : FALLBACK_BADGE,
    period: loaded ? String(v.period_label || v.as_of || '') : '',
    headline: loaded ? String(v.headline || '') : FALLBACK_HINT,
    baselineId: String(v.baseline_id || ''),
    factor: v.calibration_factor == null ? '' : String(v.calibration_factor),
    priceKind: String(v.price_kind || ''),
    anchors,
    sources,
    caveats,
    staleness,
    docPath: String(v.doc_path || DEFAULT_DOC_PATH),
  }
}
