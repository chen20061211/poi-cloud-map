import test from 'node:test'
import assert from 'node:assert/strict'
import { computeRowScroll, findItemIndex, resolveListLink } from '../src/views/map/mapLink.js'

const items = [
  { id: 11, name: '首行' },
  { id: 12, name: '中间' },
  { id: 13, name: '末行' },
]

test('按 id 命中列表行：数字与字符串 id 视为同一条', () => {
  assert.equal(findItemIndex(items, 12), 1)
  assert.equal(findItemIndex(items, '12'), 1, '数据集 / URL 里的字符串 id 也要能命中')
  assert.equal(findItemIndex(items, 11), 0)
  assert.equal(findItemIndex(items, 13), 2)
})

test('按 id 未命中返回 -1，不误伤第一条', () => {
  assert.equal(findItemIndex(items, 99), -1)
  assert.equal(findItemIndex(items, null), -1)
  assert.equal(findItemIndex(items, ''), -1)
})

test('空列表 / 非数组输入返回 -1', () => {
  assert.equal(findItemIndex([], 1), -1)
  assert.equal(findItemIndex(null, 1), -1)
  assert.equal(findItemIndex(undefined, 1), -1)
})

test('图钉与列表类型不一致时不联动（银行列表里不会拿小区同 id 顶替）', () => {
  const listKind = 'community'
  assert.deepEqual(resolveListLink(listKind, 'bank', items, 12), { index: -1, key: '' })
  const hit = resolveListLink(listKind, 'community', items, 12)
  assert.equal(hit.index, 1)
  assert.equal(hit.key, 'community:12')
  assert.deepEqual(resolveListLink('', 'community', items, 12), { index: -1, key: '' })
})

test('首行在视口顶部时不产生滚动（边界：不需要动画）', () => {
  assert.equal(computeRowScroll({
    rowTop: 0, rowHeight: 40, viewHeight: 300, scrollTop: 0,
  }), null)
})

test('末行正好贴底时也不产生滚动（边界：scrollTop 已在最大值）', () => {
  assert.equal(computeRowScroll({
    rowTop: 360, rowHeight: 40, viewHeight: 300, scrollTop: 100,
  }), null)
})

test('行在视口上方：向上滚并留出 padding', () => {
  assert.equal(computeRowScroll({
    rowTop: 40, rowHeight: 40, viewHeight: 300, scrollTop: 100,
  }), 32)
})

test('行在视口下方：向下滚到刚好完整可见 + padding', () => {
  assert.equal(computeRowScroll({
    rowTop: 350, rowHeight: 40, viewHeight: 300, scrollTop: 0,
  }), 98)
})

test('结果 clamp 在 0 与 maxScroll 之间', () => {
  assert.equal(computeRowScroll({
    rowTop: 2, rowHeight: 40, viewHeight: 300, scrollTop: 5,
  }), 0, '向上滚不得出现负 scrollTop')
  assert.equal(computeRowScroll({
    rowTop: 350, rowHeight: 40, viewHeight: 300, scrollTop: 0, maxScroll: 50,
  }), 50, '向下滚不得超过最大可滚动距离')
})

test('非法尺寸返回 null，调用方不写 scrollTop', () => {
  assert.equal(computeRowScroll({
    rowTop: NaN, rowHeight: 40, viewHeight: 300, scrollTop: 0,
  }), null)
  assert.equal(computeRowScroll({
    rowTop: 0, rowHeight: 40, viewHeight: 0, scrollTop: 0,
  }), null)
})
