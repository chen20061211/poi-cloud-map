import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { lodBudgetForZoom, selectRepresentativeClusters } from '../src/utils/mapLod.js'

function makePoint(id, lng, lat, rank, clusterCount = 0) {
  return {
    type: 'Feature',
    geometry: { type: 'Point', coordinates: [lng, lat] },
    properties: clusterCount > 0
      ? { cluster: true, cluster_id: id, point_count: clusterCount, rank }
      : { id, rank },
  }
}

describe('地图 LOD 分级抽稀（mapLod）', () => {
  it('按缩放级别返回逐级放宽的同屏预算，Z>=15 不设上限', () => {
    assert.equal(lodBudgetForZoom(11), 24)
    assert.equal(lodBudgetForZoom(12), 32)
    assert.equal(lodBudgetForZoom(13), 60)
    assert.equal(lodBudgetForZoom(14), 90)
    assert.equal(lodBudgetForZoom(15), Infinity)
    assert.equal(lodBudgetForZoom(18), Infinity)
  })

  it('全景 Z12 抽稀到 32 个以内，且保证偏远网格代表点不被市中心挤掉', () => {
    const bbox = [113.8, 22.4, 114.4, 22.8]
    const features = []
    // 市中心一个角落塞入 50 个高权重小区
    for (let i = 0; i < 50; i++) {
      features.push(makePoint(i + 1, 114.05 + i * 0.0001, 22.54, 100000 - i))
    }
    // 东西南北偏远区域各放 1 个权重较低的代表点
    const farWest = makePoint(901, 113.82, 22.55, 35000)
    const farEast = makePoint(902, 114.38, 22.60, 32000)
    const farNorth = makePoint(903, 114.10, 22.78, 30000)
    features.push(farWest, farEast, farNorth)

    const { items, thinned } = selectRepresentativeClusters(features, { zoom: 12, bbox, kind: 'community' })
    assert.equal(thinned, true)
    assert.equal(items.length, 32)
    assert.ok(items.includes(farWest), '西部网格代表点应保留')
    assert.ok(items.includes(farEast), '东部网格代表点应保留')
    assert.ok(items.includes(farNorth), '北部网格代表点应保留')
  })

  it('高亮命中点（框选/选点/搜索）在抽稀时绝不被丢弃', () => {
    const bbox = [113.8, 22.4, 114.4, 22.8]
    const features = []
    for (let i = 0; i < 45; i++) {
      features.push(makePoint(i + 1, 114.05, 22.54, 90000 - i))
    }
    const target = makePoint(999, 114.05, 22.54, 1) // 权重最低但在高亮集合中
    features.push(target)

    const { items } = selectRepresentativeClusters(features, {
      zoom: 12,
      bbox,
      kind: 'bank',
      highlightIds: new Set(['bank:999']),
    })
    assert.ok(items.includes(target))
  })

  it('街道近景 Z15 全量返回不抽稀', () => {
    const features = Array.from({ length: 120 }, (_, i) => makePoint(i + 1, 114.05, 22.54, i))
    const { items, thinned } = selectRepresentativeClusters(features, { zoom: 15 })
    assert.equal(thinned, false)
    assert.equal(items.length, 120)
  })
})
