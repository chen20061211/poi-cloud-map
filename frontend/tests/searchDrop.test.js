import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  SEARCH_DROP_LIMIT, visibleSearchItems, searchDropHint,
} from '../src/utils/searchDrop.js'

const rows = (n) => Array.from({ length: n }, (_, i) => ({ id: i, name: `点位${i}` }))

test('空结果 / 非数组输入都返回空候选、零折叠', () => {
  for (const bad of [undefined, null, {}, 'x', 0]) {
    assert.deepEqual(visibleSearchItems(bad), { items: [], hiddenCount: 0 })
  }
})

test('少于上限时全部展示，折叠数为 0', () => {
  assert.deepEqual(visibleSearchItems(rows(3)), { items: rows(3), hiddenCount: 0 })
  assert.equal(searchDropHint(0), '')
})

test('恰好等于上限时全部展示，不出现「还有 N 条」提示', () => {
  const r = visibleSearchItems(rows(SEARCH_DROP_LIMIT))
  assert.equal(r.items.length, SEARCH_DROP_LIMIT)
  assert.equal(r.hiddenCount, 0)
  assert.equal(searchDropHint(r.hiddenCount), '')
})

test('10 条结果裁成前 6 条，折叠 4 条并给出提示', () => {
  const src = rows(10)
  const r = visibleSearchItems(src)
  assert.deepEqual(r.items, src.slice(0, 6))
  assert.equal(r.hiddenCount, 4)
  assert.match(searchDropHint(r.hiddenCount), /还有 4 条结果/)
  assert.equal(src.length, 10, '不得就地修改原结果数组')
})

test('自定义上限；非法上限回退到默认 6', () => {
  assert.equal(visibleSearchItems(rows(9), 3).items.length, 3)
  assert.equal(visibleSearchItems(rows(9), 3).hiddenCount, 6)
  for (const bad of [0, -1, NaN, Infinity, '3', null]) {
    assert.equal(visibleSearchItems(rows(9), bad).items.length, SEARCH_DROP_LIMIT)
  }
})

test('回归护栏：候选下拉不得再生成滚动合成层', () => {
  // 滚动层会让 Chromium 跳过其下方高德地图 canvas 的绘制，
  // 表现为「一搜索，下拉下方地图空了一块」。见 utils/searchDrop.js 注释。
  const src = readFileSync(new URL('../src/views/MapView.vue', import.meta.url), 'utf8')
  const start = src.indexOf('.search-drop {')
  const end = src.indexOf('.search-item {', start)
  assert.ok(start > -1 && end > start)
  const css = src.slice(start, end).replace(/\/\*[\s\S]*?\*\//g, '') // 去掉说明性注释
  assert.match(css, /overflow:\s*visible/)
  assert.doesNotMatch(css, /overflow-y:\s*(auto|scroll)/)
  assert.doesNotMatch(css, /max-height/)
})
