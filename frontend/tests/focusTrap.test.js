import test from 'node:test'
import assert from 'node:assert/strict'
import { focusableSelector, nextFocusIndex } from '../src/utils/focusTrap.js'

test('正向 Tab 依次前进，末尾回到第一个', () => {
  assert.equal(nextFocusIndex(0, 3), 1)
  assert.equal(nextFocusIndex(1, 4), 2)
  assert.equal(nextFocusIndex(2, 3), 0, '最后一个再 Tab 回到第一个')
})

test('反向 Shift+Tab 依次后退，第一个回到最后一个', () => {
  assert.equal(nextFocusIndex(2, 3, true), 1)
  assert.equal(nextFocusIndex(0, 3, true), 2, '第一个 Shift+Tab 回到最后一个')
})

test('只有 1 个元素时永远停在它身上，焦点不逃出抽屉', () => {
  assert.equal(nextFocusIndex(0, 1), 0)
  assert.equal(nextFocusIndex(0, 1, true), 0)
  assert.equal(nextFocusIndex(-1, 1), 0)
})

test('空列表返回 -1，调用方据此放弃移动焦点', () => {
  assert.equal(nextFocusIndex(0, 0), -1)
  assert.equal(nextFocusIndex(-1, 0, true), -1)
  assert.equal(nextFocusIndex(0, -2), -1)
  assert.equal(nextFocusIndex(0, NaN), -1)
})

test('越界下标视为从外部进入：正向落第一个，反向落最后一个', () => {
  assert.equal(nextFocusIndex(9, 3), 0)
  assert.equal(nextFocusIndex(-1, 3), 0, '焦点不在抽屉内时 Tab 进入第一个')
  assert.equal(nextFocusIndex(-1, 3, true), 2)
  assert.equal(nextFocusIndex(9, 3, true), 2)
})

test('可聚焦选择器排除禁用项 / 隐藏 input / tabindex=-1，包含 contenteditable', () => {
  assert.match(focusableSelector, /button:not\(\[disabled\]\)/)
  assert.match(focusableSelector, /\[type="hidden"\]/)
  // tabindex=-1 只能出现在排除子句里：可脚本聚焦，但不进 Tab 顺序
  assert.match(focusableSelector, /\[tabindex\]:not\(\[tabindex="-1"\]\)/)
  assert.match(focusableSelector, /contenteditable="true"/)
})
