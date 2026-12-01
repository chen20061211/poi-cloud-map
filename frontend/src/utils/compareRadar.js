// 候选社区横向评估 SVG 五维雷达图纯计算模块（零外部图表库依赖）。
// 五个维度：均价水平 / 金融饱和度 / 1km 网点数 / 品牌多样性 / 社区房龄。

export const RADAR_AXES = [
  { key: 'price', label: '均价水平' },
  { key: 'score', label: '金融饱和度' },
  { key: 'banks', label: '1km网点数' },
  { key: 'brands', label: '品牌多样性' },
  { key: 'year', label: '社区房龄' },
]

export const RADAR_PALETTE = [
  { stroke: '#2563eb', fill: 'rgba(37, 99, 235, 0.18)' },
  { stroke: '#0d9488', fill: 'rgba(13, 148, 136, 0.18)' },
  { stroke: '#d97706', fill: 'rgba(217, 119, 6, 0.18)' },
]

function norm(val, min, max, fallback = 20) {
  const n = Number(val)
  if (!Number.isFinite(n) || n <= 0) return fallback
  if (max <= min) return 75
  return Math.max(15, Math.min(100, Math.round(20 + ((n - min) / (max - min)) * 80)))
}

/**
 * 计算 SVG 五维雷达图的网格、轴线与各候选社区多边形路径。
 */
export function buildCompareRadar(items = [], scores = {}, size = 220) {
  const list = Array.isArray(items) ? items : []
  const cx = size / 2
  const cy = size / 2
  const r = size * 0.33
  const count = RADAR_AXES.length

  const angleAt = (idx) => (-Math.PI / 2) + (idx * 2 * Math.PI) / count
  const pointAt = (idx, ratio) => {
    const a = angleAt(idx)
    return [
      Number((cx + Math.cos(a) * r * ratio).toFixed(1)),
      Number((cy + Math.sin(a) * r * ratio).toFixed(1)),
    ]
  }

  const rings = [0.25, 0.5, 0.75, 1].map((ratio) =>
    RADAR_AXES.map((_, i) => pointAt(i, ratio).join(',')).join(' '),
  )

  const axes = RADAR_AXES.map((ax, i) => {
    const [x2, y2] = pointAt(i, 1)
    const [lx, ly] = pointAt(i, 1.24)
    return { ...ax, x1: cx, y1: cy, x2, y2, lx, ly }
  })

  if (!list.length) return { size, rings, axes, series: [] }

  const prices = list.map((c) => Number(c.avg_price)).filter((v) => v > 0)
  const years = list.map((c) => Number(c.built_year)).filter((v) => v > 1950)
  const bankCounts = list.map((c) => Number(scores[c.id]?.bank_count || 0))
  const brandCounts = list.map((c) => Number(scores[c.id]?.brand_count || 0))

  const pMin = prices.length ? Math.min(...prices) : 0
  const pMax = prices.length ? Math.max(...prices) : 0
  const yMin = years.length ? Math.min(...years) : 0
  const yMax = years.length ? Math.max(...years) : 0
  const bMax = Math.max(1, ...bankCounts)
  const brMax = Math.max(1, ...brandCounts)

  const series = list.map((c, idx) => {
    const sc = scores[c.id] || {}
    const vals = [
      norm(c.avg_price, pMin, pMax, 20),
      Math.max(15, Math.min(100, Math.round(Number(sc.score) || 20))),
      norm(sc.bank_count, 0, bMax, 15),
      norm(sc.brand_count, 0, brMax, 15),
      norm(c.built_year, yMin, yMax, 20),
    ]
    const pts = vals.map((v, i) => pointAt(i, v / 100))
    const color = RADAR_PALETTE[idx % RADAR_PALETTE.length]
    return {
      id: c.id,
      name: c.name,
      color: color.stroke,
      fill: color.fill,
      points: pts.map((p) => p.join(',')).join(' '),
      dots: pts.map(([x, y]) => ({ x, y })),
      values: vals,
    }
  })

  return { size, rings, axes, series }
}
