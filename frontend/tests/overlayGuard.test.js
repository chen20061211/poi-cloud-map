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
// 列表页的本地 toast 已改为全站 useToast，渲染出口统一在 ToastHost；
// 护栏检查随之指向真正的宿主，而不是为了迁就旧断言把已删除的本地 toast 加回来。
const toastHost = readFileSync(new URL('../src/components/ToastHost.vue', import.meta.url), 'utf8')
// 运营页的任务详情已从内联块改为 Teleport 到 body 的右侧抽屉：它是压在地图上的
// 大块浮层，必须带 data-overlay，否则会触发遮挡剔除、让抽屉背后地图发白。
const taskDrawer = readFileSync(new URL('../src/components/TaskDetailDrawer.vue', import.meta.url), 'utf8')
const tokenBanner = readFileSync(new URL('../src/components/TokenBanner.vue', import.meta.url), 'utf8')
const taskPill = readFileSync(new URL('../src/components/GlobalTaskPill.vue', import.meta.url), 'utf8')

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

test('所有新增浮层都带 data-overlay（提示宿主 / 纠错遮罩 / 任务抽屉 / 授权条 / 进度胶囊）', () => {
  assert.match(toastHost, /class="toast-host"[^>]*data-overlay/, 'ToastHost 的提示宿主缺少 data-overlay')
  assert.match(listView, /class="feedback-mask"[^>]*data-overlay/, 'ListView 的 .feedback-mask 缺少 data-overlay')
  // 运营页任务详情抽屉：Teleport 到 body 的大块浮层，缺了它抽屉背后的地图会发白
  assert.match(taskDrawer, /class="td-mask"[^>]*data-overlay/, 'TaskDetailDrawer 的遮罩缺少 data-overlay')
  // 授权引导条与进度胶囊常驻在页面上（可能一直开着），同样在护栏范围内
  assert.match(tokenBanner, /class="auth-bar"[^>]*data-overlay/, 'TokenBanner 缺少 data-overlay')
  assert.match(taskPill, /class="task-pill"[^>]*data-overlay/, 'GlobalTaskPill 缺少 data-overlay')
  // 本地 toast 已全部迁到全局宿主：运营页里不应再残留自建 .toast 节点
  assert.ok(!/class="toast"/.test(adminView), 'AdminView 不应再保留本地 .toast 节点，应使用全局 ToastHost')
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
