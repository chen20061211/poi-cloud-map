// 抓取任务抽屉的无障碍 / 遮挡护栏回归。
//
// 抽屉是「压在地图上的 fixed 浮层」，两件事最容易在后续改动里被悄悄破坏：
//   1) 忘了 data-overlay → Chromium 遮挡剔除让背景地图发白（tests/overlayGuard 盯的是全局，
//      这里盯抽屉自身）；
//   2) 少了 role/aria-modal/焦点陷阱/Esc → 键盘与读屏用户被困在背景页。
// 纯源码级断言，不依赖浏览器环境，跑在 node:test 里。
import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const drawer = readFileSync(new URL('../src/components/TaskDetailDrawer.vue', import.meta.url), 'utf8')
const adminView = readFileSync(new URL('../src/views/AdminView.vue', import.meta.url), 'utf8')
// 滚动锁已从组件内联移入共享实现，断言随之落在真正的实现文件上
const scrollLock = readFileSync(new URL('../src/utils/scrollLock.js', import.meta.url), 'utf8')

describe('任务详情抽屉：结构', () => {
  it('Teleport 到 body，并带 data-overlay（地图遮挡护栏）', () => {
    assert.match(drawer, /<Teleport\s+to="body">/)
    assert.match(drawer, /class="td-mask"\s+data-overlay/)
  })

  it('是标准对话框：role=dialog + aria-modal + aria-labelledby', () => {
    assert.match(drawer, /role="dialog"/)
    assert.match(drawer, /aria-modal="true"/)
    assert.match(drawer, /aria-labelledby="task-drawer-title"/)
    assert.match(drawer, /id="task-drawer-title"/)
  })

  it('关闭按钮有可读名称，且不是纯图标无标签', () => {
    assert.match(drawer, /aria-label="关闭任务详情"/)
    assert.match(drawer, /title="关闭任务详情（Esc）"/)
  })

  it('宽度上限 min(620px, 100vw)，窄屏不横向溢出', () => {
    assert.match(drawer, /width:\s*min\(620px,\s*100vw\)/)
  })

  it('遮罩点击自身才关闭（点抽屉内容不误关）', () => {
    assert.match(drawer, /@click\.self="requestClose"/)
  })
})

describe('任务详情抽屉：键盘与焦点', () => {
  it('Esc 在捕获阶段关闭并阻断冒泡（避免把整个运营页抽屉一起关掉）', () => {
    assert.match(drawer, /addEventListener\('keydown',\s*onKeyDown,\s*true\)/)
    assert.match(drawer, /event\.stopPropagation\(\)/)
    assert.match(drawer, /event\.key === 'Escape'/)
  })

  it('Tab 焦点陷阱：循环首尾可聚焦元素', () => {
    assert.match(drawer, /event\.key !== 'Tab'/)
    assert.match(drawer, /focusableNodes\(\)/)
    assert.match(drawer, /last\.focus\(\)/)
    assert.match(drawer, /first\.focus\(\)/)
  })

  it('打开时焦点进关闭按钮，关闭时还给触发元素', () => {
    assert.match(drawer, /closeBtn\.value \|\| panelEl\.value/)
    assert.match(drawer, /lastFocused\.focus\(\)/)
  })

  it('打开期间锁背景滚动，关闭 / 卸载后还原（走共享引用计数锁）', () => {
    // 直接写 document.body.style 会让两个抽屉互相踩：A 开 → B 开 → A 先关
    // 就把 B 还开着的背景解锁了。因此统一改为共用 utils/scrollLock.js，
    // 组件只负责在打开/关闭时各调用一次。
    assert.match(drawer, /lockBodyScroll\(\)/)
    assert.match(drawer, /unlockBodyScroll\(\)/)
    assert.match(drawer, /from '\.\.\/utils\/scrollLock\.js'/)
    assert.match(drawer, /overscroll-behavior:\s*contain/)
    // 真正的 DOM 写操作在共享锁里，且必须保存/还原原始值（不能一律清空）
    assert.match(scrollLock, /style\.overflow = 'hidden'/)
    assert.match(scrollLock, /savedBody/)
  })
})

describe('运营页接线', () => {
  it('渲染抽屉并透传详情状态', () => {
    assert.match(adminView, /<TaskDetailDrawer/)
    assert.match(adminView, /:open="drawerOpen"/)
    assert.match(adminView, /@close="closeTaskDrawer"/)
  })

  it('本地 toast 已删除，统一走全站 useToast', () => {
    assert.ok(!/class="toast"/.test(adminView), 'AdminView 不应再有本地 .toast 节点')
    assert.match(adminView, /useToast\(\)/)
  })

  it('触发 / 停止 / 重跑后广播 poi:crawl-changed（右上角进度胶囊据此刷新）', () => {
    const hits = adminView.match(/dispatchEvent\(new CustomEvent\('poi:crawl-changed'\)\)/g) || []
    assert.ok(hits.length >= 3, `poi:crawl-changed 只广播了 ${hits.length} 次，应覆盖触发 / 停止 / 重跑`)
  })

  it('监听 poi:admin-token-saved，在引导条里保存令牌后自动重拉管理数据', () => {
    assert.match(adminView, /addEventListener\('poi:admin-token-saved'/)
    assert.match(adminView, /function onAdminTokenSaved/)
    assert.match(adminView, /clearAdminAuthNotice\(\)/)
  })
})
