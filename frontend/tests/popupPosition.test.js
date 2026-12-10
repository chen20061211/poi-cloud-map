// F3 回归：信息卡按实测卡片尺寸钳制（utils/nearbyCard.js 的 clampPopupPosition）。
import test from 'node:test'
import assert from 'node:assert/strict'
import { clampPopupPosition } from '../src/utils/nearbyCard.js'

test('近底边点位：344×420 的小区卡底部不再出视口', () => {
  // 1280×720 容器，图钉在 (1200, 680)：旧算法 top 钳在 720-150=570，
  // 420 高的卡底部到 990，按钮全在视口外；新算法按实测高钳制。
  const pos = clampPopupPosition({ x: 1200, y: 680 }, { width: 1280, height: 720 }, { width: 344, height: 420 })
  assert.ok(pos.top + 420 <= 720, `卡底 ${pos.top + 420} 应在容器内`)
  assert.ok(pos.left + 344 <= 1280, `卡右 ${pos.left + 344} 应在容器内`)
  assert.equal(pos.top, 720 - 420 - 8)
})

test('近右沿点位：卡片左缘回拉，右沿不溢出', () => {
  const pos = clampPopupPosition({ x: 1250, y: 300 }, { width: 1280, height: 720 }, { width: 344, height: 300 })
  assert.ok(pos.left + 344 <= 1280)
  assert.equal(pos.left, 1280 - 344 - 8)
})

test('视野中央点位：保持图钉右下方，不被无故居中', () => {
  const pos = clampPopupPosition({ x: 400, y: 300 }, { width: 1280, height: 720 }, { width: 344, height: 300 })
  assert.deepEqual(pos, { left: 416, top: 276 })
})

test('卡片比容器还高时 top 贴边，内部滚动接管', () => {
  const pos = clampPopupPosition({ x: 100, y: 400 }, { width: 500, height: 400 }, { width: 344, height: 600 })
  assert.equal(pos.top, 8)
  assert.equal(pos.left, 116)
})

test('未量到尺寸时用 344×400 兜底，仍不溢出', () => {
  const pos = clampPopupPosition({ x: 1200, y: 680 }, { width: 1280, height: 720 }, {})
  assert.ok(pos.top + 400 <= 720)
  assert.ok(pos.left + 344 <= 1280)
})
