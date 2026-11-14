import test from 'node:test'
import assert from 'node:assert/strict'
import {
  wan, bandGeometry, dotPercent, priceSummary, confidencePercent, stepOf,
} from '../src/utils/priceExplain.js'

// 基准带 5.0–7.4 万（元/㎡ 口径统一用元，避免小数误差）
const BASE = [50000, 74000]

test('wan：元/㎡ → 万元/㎡，一位小数，不出现浮点尾巴', () => {
  assert.equal(wan(48000), '4.8')
  assert.equal(wan(43000), '4.3')
  assert.equal(wan(130000), '13.0')
  assert.equal(wan(0), '0.0')
  assert.equal(wan(null), '0.0')
})

test('bandGeometry：带在基准内 → 按比例定位；两端越界 → 钳到轨道', () => {
  const g = bandGeometry(BASE, [52000, 60000])
  // (52000-50000)/24000 = 8.33%；(60000-50000)/24000 = 41.67%
  assert.ok(Math.abs(g.left - 8.33) < 0.05)
  assert.ok(Math.abs(g.width - 33.33) < 0.05)

  const below = bandGeometry(BASE, [43000, 53000])
  assert.equal(below.left, 0) // 43000 < 50000，左端被钳成 0
  assert.ok(below.width > 2)

  const above = bandGeometry(BASE, [70000, 90000])
  assert.ok(above.left > 50)
  assert.ok(Math.abs(above.width - (100 - above.left)) < 0.05)
})

test('bandGeometry：基准带退化（相等 / 缺失）时返回零宽，不抛异常、不出 NaN', () => {
  assert.deepEqual(bandGeometry([50000, 50000], [40000, 60000]), { left: 0, width: 0 })
  assert.deepEqual(bandGeometry(undefined, [40000, 60000]), { left: 0, width: 0 })
  assert.deepEqual(bandGeometry(BASE, undefined), { left: 0, width: 2 })
})

test('bandGeometry：极窄带宽度不小于 2%，否则用户看不见这一条', () => {
  const g = bandGeometry(BASE, [50000, 50010])
  assert.ok(g.width >= 2)
})

test('dotPercent：点估计落在带内按比例，越界钳到 2–98%，缺值居中 50', () => {
  assert.equal(dotPercent(BASE, 50000), 2) // 带起点：钳到 2，圆心不被裁
  assert.equal(dotPercent(BASE, 74000), 98)
  assert.equal(dotPercent(BASE, 40000), 2)
  assert.equal(dotPercent(BASE, 90000), 98)
  assert.equal(dotPercent(BASE, null), 50)
  assert.equal(dotPercent([50000, 50000], 60000), 50) // 基准退化 → 居中
  const mid = dotPercent(BASE, 62000)
  assert.ok(Math.abs(mid - 50) < 0.05)
})

test('priceSummary：结论先行——比基准带中位高/低多少（一位小数）', () => {
  // 中位 62000：48000 低于中位 22.6%
  const s = priceSummary(BASE, 48000)
  assert.equal(s.mid, '6.2')
  assert.equal(s.delta, -22.6)
  assert.equal(s.abs, '22.6')

  const up = priceSummary(BASE, 70000)
  assert.ok(up.delta > 0)
  assert.equal(up.abs, Math.abs(up.delta).toFixed(1)) // 文案取 abs，符号只用来选颜色/词
})

test('priceSummary：缺价或基准退化时返回 null，前端因此不渲染结论条', () => {
  assert.equal(priceSummary(BASE, null), null)
  assert.equal(priceSummary(BASE, undefined), null)
  assert.equal(priceSummary([0, 0], 50000), null)
})

test('confidencePercent：优先接口值；缺失时用分项之和，绝不显示 0%', () => {
  assert.equal(confidencePercent(0.75, []), 75)
  const parts = [{ weight: 0.5 }, { weight: 0.15 }, { weight: 0.1 }, { weight: 0.1 }]
  assert.equal(confidencePercent(undefined, parts), 85) // 分项之和兜底（0.85）
  assert.equal(confidencePercent(null, parts), 85)
  // 截断项为负权重时，和仍等于最终得分
  assert.equal(confidencePercent(undefined, [{ weight: 0.5 }, { weight: 0.65 }, { weight: -0.15 }]), 100)
  assert.equal(confidencePercent(undefined, []), 0) // 真的什么都没有才是 0
})

test('stepOf：按 key 取段，找不到返回 undefined（不抛错）', () => {
  const steps = [{ key: 'baseline', value: BASE }, { key: 'spread', value: [43000, 53000] }]
  assert.deepEqual(stepOf(steps, 'baseline').value, BASE)
  assert.equal(stepOf(steps, 'missing'), undefined)
  assert.equal(stepOf(undefined, 'baseline'), undefined)
})

test('四项组合：点估计、带宽、可信度在同一份解释里自洽', () => {
  const steps = [
    { key: 'baseline', value: BASE },
    { key: 'spread', value: [50000, 56000] },
  ]
  const price = 52000 // 同时落在基准带与波动带内
  const conf = [{ weight: 0.5 }, { weight: 0.15 }, { weight: 0.1 }, { weight: 0.1 }, { weight: -0.05 }]
  assert.equal(stepOf(steps, 'baseline').value[0] < price, true)
  assert.equal(stepOf(steps, 'spread').value[0] <= price, true)
  assert.equal(stepOf(steps, 'spread').value[1] >= price, true)
  assert.equal(confidencePercent(undefined, conf), 80)
})
