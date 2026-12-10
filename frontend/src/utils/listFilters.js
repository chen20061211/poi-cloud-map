// 台账页筛选的纯逻辑（与 Vue 解耦，便于 node:test 直接回归）。
// G8：价格 / 年份是纯文本输入，非法文本或 min > max 以前直传后端；
// G7：收藏模式以前完全忽略筛选条件。

/**
 * 校验价格 / 年份区间输入。
 * @param {{priceMin, priceMax, yearMin, yearMax}} raw 文本输入（空串表示未填）
 * @returns {string} 首个校验错误文案，无错误返回 ''
 * 约定：只校验「是数字」与「min <= max」，不限制合理区间（避免把真实极值判错）；
 * 年份要求整数，价格允许小数。
 */
export function validateNumberFilters(raw = {}) {
  const num = (v) => {
    const s = String(v ?? '').trim()
    if (!s) return { empty: true, value: null }
    const n = Number(s)
    return Number.isFinite(n) ? { empty: false, value: n } : { empty: false, value: null, invalid: true }
  }
  const pMin = num(raw.priceMin)
  const pMax = num(raw.priceMax)
  const yMin = num(raw.yearMin)
  const yMax = num(raw.yearMax)
  if (pMin.invalid) return '最低价不是有效数字，请重新输入'
  if (pMax.invalid) return '最高价不是有效数字，请重新输入'
  if (yMin.invalid || (yMin.value != null && !Number.isInteger(yMin.value))) return '最早建成年不是有效年份，请重新输入'
  if (yMax.invalid || (yMax.value != null && !Number.isInteger(yMax.value))) return '最晚建成年不是有效年份，请重新输入'
  if (pMin.value != null && pMax.value != null && pMin.value > pMax.value) return '最低价不能大于最高价，请调整价格区间'
  if (yMin.value != null && yMax.value != null && yMin.value > yMax.value) return '最早建成年不能晚于最晚建成年，请调整年份区间'
  return ''
}

/**
 * 收藏模式下的本地过滤（G7）：关键词 / 区县 / 银行类型 / 价格 / 年份
 * 与服务端列表同一口径过滤本地收藏快照。
 * @param {Array} items 收藏条目（useFavorites 快照，含 name/address/district/bank_type/avg_price/built_year）
 * @param {{type, keyword, district, bankType, priceMin, priceMax, yearMin, yearMax}} f 筛选条件（文本）
 * @returns {Array} 过滤后的条目（无条件时原样返回）
 */
export function filterFavoriteItems(items = [], f = {}) {
  const kw = String(f.keyword || '').trim().toLowerCase()
  const district = String(f.district || '').trim()
  const bankType = String(f.bankType || '').trim()
  const pMin = Number(String(f.priceMin ?? '').trim())
  const pMax = Number(String(f.priceMax ?? '').trim())
  const yMin = Number(String(f.yearMin ?? '').trim())
  const yMax = Number(String(f.yearMax ?? '').trim())
  const hasPMin = String(f.priceMin ?? '').trim() !== '' && Number.isFinite(pMin)
  const hasPMax = String(f.priceMax ?? '').trim() !== '' && Number.isFinite(pMax)
  const hasYMin = String(f.yearMin ?? '').trim() !== '' && Number.isFinite(yMin)
  const hasYMax = String(f.yearMax ?? '').trim() !== '' && Number.isFinite(yMax)
  return (items || []).filter((it) => {
    if (!it) return false
    if (kw) {
      const hay = `${it.name || ''} ${it.address || ''}`.toLowerCase()
      if (!hay.includes(kw)) return false
    }
    if (district && it.district !== district) return false
    if (f.type === 'bank' && bankType) {
      const hay = `${it.bank_type || ''} ${it.name || ''}`
      if (!hay.includes(bankType)) return false
    }
    if (f.type === 'community') {
      const price = it.avg_price == null ? null : Number(it.avg_price)
      if (hasPMin && (price == null || price < pMin)) return false
      if (hasPMax && (price == null || price > pMax)) return false
      const year = it.built_year == null ? null : Number(it.built_year)
      if (hasYMin && (year == null || year < yMin)) return false
      if (hasYMax && (year == null || year > yMax)) return false
    }
    return true
  })
}
