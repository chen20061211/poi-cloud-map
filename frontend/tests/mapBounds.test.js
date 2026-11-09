import test from 'node:test'
import assert from 'node:assert/strict'
import { boundsToBbox } from '../src/utils/mapBounds.js'

// 模拟高德 LngLat / Bounds 的最小接口
const corner = (lng, lat) => ({ getLng: () => lng, getLat: () => lat })
const bounds = (sw, ne) => ({ getSouthWest: () => sw, getNorthEast: () => ne })

test('正常视野返回 [west, south, east, north] 四个有限坐标', () => {
  assert.deepEqual(
    boundsToBbox(bounds(corner(113.9, 22.5), corner(114.3, 22.8))),
    [113.9, 22.5, 114.3, 22.8],
  )
})

test('getBounds() 返回 null（缩放动画中）时返回 null，调用方保留旧点位', () => {
  assert.equal(boundsToBbox(null), null)
  assert.equal(boundsToBbox(undefined), null)
})

test('缺西南 / 东北角时返回 null', () => {
  assert.equal(boundsToBbox(bounds(null, corner(114.3, 22.8))), null)
  assert.equal(boundsToBbox(bounds(corner(113.9, 22.5), null)), null)
})

test('坐标为 NaN / Infinity / 非数字时返回 null，绝不把坏 bbox 交给 supercluster', () => {
  assert.equal(boundsToBbox(bounds(corner(NaN, 22.5), corner(114.3, 22.8))), null)
  assert.equal(boundsToBbox(bounds(corner(113.9, 22.5), corner(Infinity, 22.8))), null)
  assert.equal(boundsToBbox(bounds(corner('113.9', 22.5), corner(114.3, 22.8))), null)
})

test('角点方法缺失或抛异常时返回 null，不向外抛错', () => {
  assert.equal(boundsToBbox({ getSouthWest: () => ({}), getNorthEast: () => corner(1, 2) }), null)
  assert.equal(boundsToBbox({ getSouthWest: () => { throw new Error('map destroyed') } }), null)
})
