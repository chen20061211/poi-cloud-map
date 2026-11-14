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

test('恰好等于上限（10 条，与后端 limit 一致）时全部展示', () => {
  const r = visibleSearchItems(rows(SEARCH_DROP_LIMIT))
  assert.equal(r.items.length, 10)
  assert.equal(r.hiddenCount, 0)
  assert.equal(searchDropHint(r.hiddenCount), '')
})

test('只有超过上限才折叠并给出提示，且不修改原数组', () => {
  const src = rows(13)
  const r = visibleSearchItems(src)
  assert.deepEqual(r.items, src.slice(0, 10))
  assert.equal(r.hiddenCount, 3)
  assert.match(searchDropHint(r.hiddenCount), /还有 3 条结果/)
  assert.equal(src.length, 13)
})

test('自定义上限；非法上限回退到默认 10', () => {
  assert.equal(visibleSearchItems(rows(12), 4).items.length, 4)
  assert.equal(visibleSearchItems(rows(12), 4).hiddenCount, 8)
  for (const bad of [0, -1, NaN, Infinity, '3', null]) {
    assert.equal(visibleSearchItems(rows(12), bad).items.length, SEARCH_DROP_LIMIT)
  }
})

test('回归护栏：地图浮层统一保持非不透明，候选可保留滚动', () => {
  // 根因是 Chromium 把「不透明浮层」当遮挡物、跳过其下方高德 canvas 的绘制。
  // 统一护栏必须存在，否则删掉滚动 / 削减条数之类的单点补丁会再次失效。
  const css = readFileSync(new URL('../src/styles/global.css', import.meta.url), 'utf8')
  assert.match(css, /\.app > \.topbar,[\s\S]{0,200}opacity:\s*0\.9999/)
  // 批次 3 把 MapView 的 scoped 样式整块搬到了 styles/mapview.css
  // （<style scoped src> 引用，作用域不变），所以这里改读样式表。
  const mapCss = readFileSync(new URL('../src/styles/mapview.css', import.meta.url), 'utf8')
  const start = mapCss.indexOf('.search-drop {')
  const end = mapCss.indexOf('.search-item {', start)
  assert.ok(start > -1 && end > start)
  const block = mapCss.slice(start, end).replace(/\/\*[\s\S]*?\*\//g, '')
  assert.match(block, /overflow-y:\s*auto/)
  assert.match(block, /max-height:\s*260px/)
})
