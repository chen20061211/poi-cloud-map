import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { pickMedoid, createMedoidResolver, DEFAULT_MAX_PER_FRAME } from '../src/utils/medoid.js'

function leaf(lng, lat, rank, name = '') {
  return {
    geometry: { coordinates: [lng, lat] },
    properties: { rank, raw: { name } },
  }
}

describe('聚合簇质心吸附（Medoid）', () => {
  it('质心吸附到簇内权重最高的真实点，不是几何平均', () => {
    // 几何中心约 114.05,22.54；权重最高点在 114.049,22.541（真实 POI）
    const leaves = [
      leaf(114.050, 22.540, 1, '普通点'),
      leaf(114.049, 22.541, 4, '总行'),
      leaf(114.051, 22.539, 2, '支行'),
    ]
    const m = pickMedoid(leaves)
    assert.equal(m.lng, 114.049)
    assert.equal(m.lat, 22.541)
    assert.equal(m.raw.name, '总行')
  })

  it('同权重取先出现者，质心不随输入顺序跳变', () => {
    const m = pickMedoid([leaf(114.01, 22.01, 3, '先'), leaf(114.02, 22.02, 3, '后')])
    assert.equal(m.raw.name, '先')
  })

  it('空簇或非法坐标返回 null', () => {
    assert.equal(pickMedoid([]), null)
    assert.equal(pickMedoid([{ geometry: { coordinates: [NaN, 22] }, properties: { rank: 1 } }]), null)
  })

  it('缓存命中：同一 cluster_id 只调用一次 getLeaves，跨拖动复用', () => {
    const resolver = createMedoidResolver()
    let calls = 0
    const leaves = [leaf(114.07, 22.55, 2, '真实点')]
    const getLeaves = () => { calls++; return leaves }
    // 第一次：计算并缓存
    const r1 = resolver.resolve('bank', 42, [114.0, 22.5], getLeaves, DEFAULT_MAX_PER_FRAME)
    assert.equal(r1.computed, true)
    assert.deepEqual(r1.point, [114.07, 22.55])
    // 第二次：命中缓存，不再调 getLeaves
    const r2 = resolver.resolve('bank', 42, [114.0, 22.5], getLeaves, DEFAULT_MAX_PER_FRAME)
    assert.equal(r2.computed, false)
    assert.deepEqual(r2.point, [114.07, 22.55])
    assert.equal(calls, 1)
    assert.equal(resolver.size(), 1)
  })

  it('每帧预算用尽时退回几何质心，不增加拖动开销', () => {
    const resolver = createMedoidResolver()
    const leaves = [leaf(114.07, 22.55, 2)]
    const getLeaves = () => leaves
    const r = resolver.resolve('community', 9, [114.0, 22.5], getLeaves, 0)
    assert.equal(r.computed, false)
    assert.deepEqual(r.point, [114.0, 22.5])
    assert.equal(resolver.size(), 0)
  })

  it('getLeaves 抛错时降级到几何质心，不中断渲染', () => {
    const resolver = createMedoidResolver()
    const r = resolver.resolve('bank', 7, [114.0, 22.5], () => { throw new Error('boom') }, 10)
    assert.deepEqual(r.point, [114.0, 22.5])
    assert.equal(r.computed, false)
  })

  it('clear 后重新计算（索引重建场景）', () => {
    const resolver = createMedoidResolver()
    resolver.resolve('bank', 1, [0, 0], () => [leaf(114.1, 22.1, 1)], 10)
    assert.equal(resolver.size(), 1)
    resolver.clear()
    assert.equal(resolver.size(), 0)
  })
})
