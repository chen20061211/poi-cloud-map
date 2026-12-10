import test from 'node:test'
import assert from 'node:assert/strict'
import {
  VIEWPORT_DETAIL_ZOOM,
  THINNED_PER_DISTRICT,
  bboxContains,
  shouldFetchDetail,
  mergeViewportRows,
} from '../src/utils/mapViewportFetch.js'

test('抽稀密度与后端 per_district 上限一致（50）', () => {
  assert.equal(THINNED_PER_DISTRICT, 50)
  assert.equal(VIEWPORT_DETAIL_ZOOM, 15)
})

test('bboxContains：包住 / 不包住 / 坏输入', () => {
  assert.equal(bboxContains([113, 22, 115, 23], [113.5, 22.2, 114, 22.8]), true)
  assert.equal(bboxContains([113, 22, 115, 23], [112.9, 22.2, 114, 22.8]), false)
  assert.equal(bboxContains([113, 22, 115, 23], [113.5, 22.2, 114, 23.1]), false)
  assert.equal(bboxContains(null, [113.5, 22.2, 114, 22.8]), false)
  assert.equal(bboxContains([113, 22, 115, 23], null), false)
  assert.equal(bboxContains([113, 22, 115, NaN], [113.5, 22.2, 114, 22.8]), false)
})

test('shouldFetchDetail：只在「已抽稀 + 街道级缩放 + 视野未补过」时发请求', () => {
  const base = { zoom: 16, thinned: true, bbox: [113.9, 22.5, 114.1, 22.6], detailBboxes: [] }
  assert.equal(shouldFetchDetail(base), true)
  // 全量已在内存：不补
  assert.equal(shouldFetchDetail({ ...base, thinned: false }), false)
  // 全城视野：代表点足够，不补
  assert.equal(shouldFetchDetail({ ...base, zoom: 12 }), false)
  assert.equal(shouldFetchDetail({ ...base, zoom: 14 }), false)
  assert.equal(shouldFetchDetail({ ...base, zoom: 15 }), true)
  // 视野已被更大的已补 bbox 包住：不重复请求
  assert.equal(
    shouldFetchDetail({ ...base, detailBboxes: [[113.8, 22.4, 114.2, 22.7]] }),
    false,
  )
  // 视野只被部分包住：仍要补
  assert.equal(
    shouldFetchDetail({ ...base, detailBboxes: [[113.8, 22.4, 114.0, 22.7]] }),
    true,
  )
  // 视野读不到：不发请求，保留旧点位
  assert.equal(shouldFetchDetail({ ...base, bbox: null }), false)
  assert.equal(shouldFetchDetail({ ...base, zoom: NaN }), false)
})

test('mergeViewportRows：按 id 去重，已有行顺序与对象不变，新行追加', () => {
  const a = { id: 1, name: 'A' }
  const b = { id: 2, name: 'B' }
  const merged = mergeViewportRows([a, b], [{ id: 2, name: 'B2' }, { id: 3, name: 'C' }])
  assert.equal(merged.length, 3)
  assert.equal(merged[0], a)
  assert.equal(merged[1], b)
  assert.equal(merged[2].name, 'C')
  // 空返回：原数组原样返回（同一引用，不多建对象）
  const existing = [a]
  assert.equal(mergeViewportRows(existing, []), existing)
  assert.equal(mergeViewportRows(existing, null), existing)
  assert.deepEqual(mergeViewportRows(null, [{ id: 1 }]), [{ id: 1 }])
  assert.deepEqual(mergeViewportRows([a], null), [a])
})
