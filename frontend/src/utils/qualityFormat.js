/** 数据质量 / 闭环卡片的纯展示逻辑（不依赖 Vue，可直接用 node:test 回归）。
 *
 * 约定：所有指标都来自后端聚合值，这里只做格式化与绘图坐标计算，
 * 不在前端补算、插值或编造任何数字；没有数据的日子折线保持 0 值。
 */
export const TREND_W = 300
export const TREND_H = 70
export const TREND_PAD = 4

export function trendGeometry(rows) {
  const list = Array.isArray(rows) ? rows : []
  const peak = list.map((d) => Math.max(
    Number(d?.success_crawls) || 0, Number(d?.approved_corrections) || 0,
  ))
  const max = Math.max(1, ...peak)
  const x = (i) => TREND_PAD + (i * (TREND_W - 2 * TREND_PAD)) / Math.max(1, list.length - 1)
  const y = (v) => TREND_H - TREND_PAD - (v / max) * (TREND_H - 2 * TREND_PAD)
  return { x, y, max }
}

export function trendPaths(rows) {
  const list = Array.isArray(rows) ? rows : []
  const { x, y } = trendGeometry(list)
  const line = (key) => list.map((d, i) =>
    `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(Number(d?.[key]) || 0).toFixed(1)}`).join(' ')
  return { crawls: line('success_crawls'), fixes: line('approved_corrections') }
}

/** 只在「当天确有成功抓取」的位置打点，避免把 0 值日画成有事件。 */
export function trendDots(rows) {
  const list = Array.isArray(rows) ? rows : []
  const { x, y } = trendGeometry(list)
  return list
    .map((d, i) => ({ i, v: Number(d?.success_crawls) || 0 }))
    .filter((p) => p.v > 0)
    .map((p) => ({ x: x(p.i).toFixed(1), y: y(p.v).toFixed(1) }))
}

export function pctRatio(v) {
  const n = Number(v)
  return `${Math.round(Number.isFinite(n) ? n * 100 : 0)}%`
}

export function fmtTime(s) {
  if (!s) return '从未'
  const d = new Date(s)
  if (Number.isNaN(d.getTime())) return '—'
  const p = (n) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

export function freshLabel(d) {
  if (!d?.stale) return '新鲜'
  return d.stale_days == null ? '从未抓取' : `${d.stale_days} 天`
}

export function priorityText(summary) {
  const list = Array.isArray(summary?.next_crawl_priority) ? summary.next_crawl_priority : []
  return list.length
    ? list.map((p) => p.district).join('、')
    : '暂无（各区县均新鲜且无查询热点）'
}

/** 明细表只展示有真实 POI 记录的区县，空白待覆盖区由 hint 里的优先级说明。 */
export function topDistricts(snapshot, limit = 6) {
  const list = Array.isArray(snapshot?.districts) ? snapshot.districts : []
  return list.filter((d) => Number(d?.record_count) > 0).slice(0, Math.max(0, limit))
}

/**
 * 将小区价格区间标签（如「3万以下」「3-5万」「5~8万/㎡」「10万以上」）
 * 解析成列表页筛选所需的 `{ priceMin, priceMax }`（单位：元/㎡，字符串便于直接绑定输入框）。
 */
export function parsePriceRange(label) {
  const s = String(label || '').replace(/\s+/g, '')
  if (!s) return { priceMin: '', priceMax: '' }
  const range = s.match(/(\d+(?:\.\d+)?)[-~–—](\d+(?:\.\d+)?)万/)
  if (range) {
    return {
      priceMin: String(Math.round(Number(range[1]) * 10000)),
      priceMax: String(Math.round(Number(range[2]) * 10000)),
    }
  }
  const below = s.match(/(\d+(?:\.\d+)?)万以下/)
  if (below) {
    return { priceMin: '', priceMax: String(Math.round(Number(below[1]) * 10000)) }
  }
  const above = s.match(/(\d+(?:\.\d+)?)万以上/)
  if (above) {
    return { priceMin: String(Math.round(Number(above[1]) * 10000)), priceMax: '' }
  }
  return { priceMin: '', priceMax: '' }
}
