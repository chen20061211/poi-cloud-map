import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

// 源码级回归护栏：Chromium 会把「不透明且压在地图 canvas 上的合成层」当作遮挡物，
// 跳过其下方高德 canvas 的绘制，表现为「打开卡片后，卡片背后一大块地图发白」。
// 约定：所有覆盖地图的浮层都必须落在 global.css 的统一护栏里（或带 data-overlay）。
const css = readFileSync(new URL('../src/styles/global.css', import.meta.url), 'utf8')
const badge = readFileSync(new URL('../src/components/PriceSourceBadge.vue', import.meta.url), 'utf8')
const listView = readFileSync(new URL('../src/views/ListView.vue', import.meta.url), 'utf8')
const adminView = readFileSync(new URL('../src/views/AdminView.vue', import.meta.url), 'utf8')

test('统一护栏覆盖五类浮层位置：页头 / 抽屉 / 地图页覆盖层 / Teleport 到 body', () => {
  for (const sel of ['.app > .topbar', '.app > .drawer', '.map-view > :not(.map-canvas)', 'body > :not(#app)']) {
    assert.ok(css.includes(sel), `global.css 缺少浮层选择器 ${sel}`)
  }
})

test('统一护栏生效值必须是 0.9999（0.0001 差值肉眼不可见）', () => {
  const rule = css.match(/\{[^}]*opacity:\s*([\d.]+)[^}]*\}/g) || []
  assert.ok(
    /body > :not\(#app\)[\s\S]{0,240}?opacity:\s*0\.9999/.test(css),
    'body 直系浮层未套用 opacity: 0.9999 护栏',
  )
  assert.ok(rule.length > 0)
})

test('提供 [data-overlay] 显式标记，供更深层浮层使用', () => {
  assert.match(css, /\[data-overlay\][\s\S]{0,240}?opacity:\s*0\.9999/)
})

test('价格来源卡 .ps-pop 带 data-overlay，且未把 opacity 写回 1', () => {
  assert.match(badge, /class="ps-pop"\s+data-overlay/)
  const psPopBlocks = badge.match(/\.ps-pop\s*\{[^}]*\}/g) || []
  for (const block of psPopBlocks) {
    assert.ok(!/opacity:\s*1\b/.test(block), `.ps-pop 不应声明 opacity: 1：${block}`)
  }
})

test('列表 / 运营页的 fixed 浮层（toast、纠错遮罩）都带 data-overlay', () => {
  assert.match(listView, /class="toast"[^>]*data-overlay/, 'ListView 的 .toast 缺少 data-overlay')
  assert.match(listView, /class="feedback-mask"[^>]*data-overlay/, 'ListView 的 .feedback-mask 缺少 data-overlay')
  assert.match(adminView, /class="toast"[^>]*data-overlay/, 'AdminView 的 .toast 缺少 data-overlay')
})

test('全局样式里不允许出现 position: fixed 的浮层绕过护栏（白名单：ps-pop / toast / feedback-mask）', () => {
  const files = { ListView: listView, AdminView: adminView, PriceSourceBadge: badge }
  for (const [name, src] of Object.entries(files)) {
    const blocks = src.match(/\.[a-z-]+\s*\{[^}]*position:\s*fixed[^}]*\}/gi) || []
    for (const block of blocks) {
      const cls = (block.match(/\.([a-z-]+)\s*\{/i) || [])[1]
      assert.ok(
        ['ps-pop', 'toast', 'feedback-mask'].includes(cls),
        `${name} 新增了未护栏的 fixed 浮层 .${cls}，请在模板加 data-overlay`,
      )
    }
  }
})
