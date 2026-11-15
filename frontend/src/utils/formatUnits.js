// 列表页的数值与单位格式化（纯函数）。
//
// 为什么要单独一份：改造前同一屏里出现了三种写法——价格写「9.8万/㎡」、
// 周边距离写「500米」、导出的表头又写「元/㎡」。评委看到的数字对不上单位，
// 就会怀疑数据本身。这里统一口径：
//   - 价格：¥ + 千分位 + /㎡（¥98,000/㎡）
//   - 距离：<1000m 用整数米，≥1000m 自动切一位小数公里（1.5 km）
//   - 面积：㎡（不使用「平米 / 平方米」等混用写法）
// 所有函数对 null / 非法值返回占位符，绝不产生 NaN 或 "undefined"。

export const AREA_UNIT = '㎡'

/**
 * 整数千分位：1234567 → "1,234,567"。
 * @param {unknown} value
 * @param {number} [digits] 保留小数位（默认 0）
 * @returns {string} 非法值返回 ''
 */
export function formatThousands(value, digits = 0) {
  // null / '' 是「没有数据」，不是数字 0——Number(null) 会静默变 0，必须先挡掉
  if (value === null || value === undefined || value === '') return ''
  const n = Number(value)
  if (!Number.isFinite(n)) return ''
  const d = Math.max(0, Math.min(6, Math.floor(Number(digits) || 0)))
  const fixed = n.toFixed(d)
  const [intPart, decPart] = fixed.split('.')
  const negative = intPart.startsWith('-')
  const body = negative ? intPart.slice(1) : intPart
  const grouped = body.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return `${negative ? '-' : ''}${grouped}${decPart ? `.${decPart}` : ''}`
}

/**
 * 金额：98000 → "¥98,000"。空值写「—」，让「没有价格」和「价格为 0」能区分。
 * @param {unknown} value
 * @returns {string}
 */
export function formatMoney(value) {
  if (value === null || value === undefined || value === '') return '—'
  const text = formatThousands(value, 0)
  return text ? `¥${text}` : '—'
}

/**
 * 单价：98000 → "¥98,000/㎡"。
 * @param {unknown} value
 * @returns {string}
 */
export function formatPrice(value) {
  const money = formatMoney(value)
  return money === '—' ? money : `${money}/${AREA_UNIT}`
}

/**
 * 元 → 万元（列表显示用）：98000 → "9.8"。
 *
 * 为什么列表不像导出那样直接写「¥98,000/㎡」：地图弹窗、统计的价格分档
 * （2-3万 / 3-5万）、来源解释卡全部用「万/㎡」，列表若单独改成元，同一屏里
 * 就会出现两种量级，用户要自己换算。元/㎡ 只留给导出文件（要能直接求和）
 * 与悬停提示（看精确值）。
 * @param {unknown} value
 * @param {number} [digits] 默认 1 位（9.8 万）
 * @returns {string} 非法值或 0 返回空串，由调用方的 v-if 处理
 */
export function formatWan(value, digits = 1) {
  if (value === null || value === undefined || value === '') return ''
  const n = Number(value)
  if (!Number.isFinite(n) || n <= 0) return ''
  return (n / 10000).toFixed(Math.max(0, Math.min(4, Math.floor(Number(digits) || 0))))
}

/**
 * 面积：12000 → "12,000 ㎡"。
 * @param {unknown} value
 * @param {number} [digits]
 * @returns {string}
 */
export function formatArea(value, digits = 0) {
  if (value === null || value === undefined || value === '') return '—'
  const text = formatThousands(value, digits)
  return text ? `${text} ${AREA_UNIT}` : '—'
}

/**
 * 距离：999 → "999 m"；1000 → "1.0 km"；1500 → "1.5 km"。
 * 先四舍五入再判断阈值，避免 999.6m 显示成 "1000 m" 这种既不是米也不是公里的写法。
 * @param {unknown} meters
 * @returns {string}
 */
export function formatDistance(meters) {
  if (meters === null || meters === undefined || meters === '') return ''
  const n = Number(meters)
  if (!Number.isFinite(n) || n < 0) return ''
  const rounded = Math.round(n)
  if (rounded < 1000) return `${rounded} m`
  return `${(rounded / 1000).toFixed(1)} km`
}
