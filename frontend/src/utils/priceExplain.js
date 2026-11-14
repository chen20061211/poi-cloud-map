// 价格构成的纯计算：把「基准带 / 波动带 / 可信度」的几何与结论从组件里抽出来，
// 组件只负责渲染。抽出来的原因很实际——这些数字会被答辩追问「为什么是这个位置」，
// 有纯函数就能用 node:test 逐条锁住边界（越界钳制、缺字段兜底），不必起浏览器。

/** 元/㎡ → 万元/㎡，一位小数，避免 48000 显示成 4.800000000000001 */
export function wan(v) {
  return (Number(v || 0) / 10000).toFixed(1)
}

/** 波动带在基准带轨道上的位置：两端都钳到 0–100%，宽度至少 2% 否则看不见 */
export function bandGeometry(base, band) {
  const lo = Number(base?.[0] || 0)
  const hi = Number(base?.[1] || 0)
  const low = Number(band?.[0] || 0)
  const high = Number(band?.[1] || 0)
  if (!hi || hi <= lo) return { left: 0, width: 0 }
  const pct = (v) => Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100))
  const left = pct(low)
  const right = pct(high)
  return { left, width: Math.max(2, right - left) }
}

/** 点估计在基准带上的落点百分比，钳到 2–98% 以免圆点被裁掉半颗 */
export function dotPercent(base, price) {
  const lo = Number(base?.[0] || 0)
  const hi = Number(base?.[1] || 0)
  // null / undefined / '' 是「没有价」，不是 0——Number(null) 会安静地变成 0，
  // 那会把圆点钉在轨道最左端，看起来像「远低于基准」。
  if (price === null || price === undefined || price === '') return 50
  const p = Number(price)
  if (!hi || hi <= lo || !Number.isFinite(p)) return 50
  return Math.max(2, Math.min(98, ((p - lo) / (hi - lo)) * 100))
}

/**
 * 结论先行：点估计相对「基准带中位」偏高还是偏低。
 * 中位取基准带两端平均，price 取库值——两者都来自解释接口，不做二次推断。
 */
export function priceSummary(base, price) {
  const lo = Number(base?.[0] || 0)
  const hi = Number(base?.[1] || 0)
  if (price === null || price === undefined || price === '') return null
  const p = Number(price)
  if (!hi || hi <= lo || !Number.isFinite(p)) return null
  const mid = (lo + hi) / 2
  const delta = Math.round(((p - mid) / mid) * 1000) / 10
  return { mid: (mid / 10000).toFixed(1), delta, abs: Math.abs(delta).toFixed(1) }
}

/**
 * 可信度百分比：优先用接口给的 confidence；缺失时用分项之和兜底。
 * 不能显示 0%——那会被读成「一点不可信」，与「分项没给」是两件事。
 */
export function confidencePercent(confidence, parts = []) {
  if (typeof confidence === 'number' && Number.isFinite(confidence)) {
    return Math.round(confidence * 100)
  }
  const sum = parts.reduce((acc, p) => acc + (Number(p?.weight) || 0), 0)
  return Math.round(sum * 100)
}

/** 取 steps 里某一段的值，找不到返回 undefined（组件里到处用它取 baseline / spread） */
export function stepOf(steps, key) {
  return (steps || []).find((s) => s.key === key)
}
