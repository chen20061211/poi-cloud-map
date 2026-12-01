import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { buildCompareRadar, RADAR_AXES } from '../src/utils/compareRadar.js'

describe('候选社区五维雷达图（compareRadar）', () => {
  it('生成 4 层同心五边形网格与 5 条轴线', () => {
    const res = buildCompareRadar([], {}, 220)
    assert.equal(res.rings.length, 4)
    assert.equal(res.axes.length, RADAR_AXES.length)
    assert.deepEqual(res.series, [])
  })

  it('多社区对比时各维度归一化在 [15, 100] 且生成闭合多边形点串', () => {
    const items = [
      { id: 1, name: '海岸城', avg_price: 90000, built_year: 2016 },
      { id: 2, name: '桃源居', avg_price: 50000, built_year: 2005 },
    ]
    const scores = {
      1: { score: 88, bank_count: 12, brand_count: 8 },
      2: { score: 45, bank_count: 3, brand_count: 2 },
    }
    const res = buildCompareRadar(items, scores, 220)
    assert.equal(res.series.length, 2)
    assert.equal(res.series[0].dots.length, 5)
    assert.ok(res.series[0].values[0] > res.series[1].values[0])
    assert.ok(res.series[0].values[1] > res.series[1].values[1])
    assert.ok(res.series[0].values.every((v) => v >= 15 && v <= 100))
  })
})
