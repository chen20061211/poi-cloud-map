import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { reactive, ref } from 'vue'
import { useMapBoxSelect } from '../src/views/map/useMapBoxSelect.js'
import { useMapPointAssess } from '../src/views/map/useMapPointAssess.js'

// 构造最小高德地图与 MouseTool 桩，验证「选点测算 ↔ 框选评估」双向互斥切换。
function createMapStub() {
  const overlays = new Set()
  const cursors = []
  let drawHandler = null
  let rectActive = false

  const map = {
    overlays,
    cursors,
    add(items) {
      for (const item of Array.isArray(items) ? items : [items]) overlays.add(item)
    },
    remove(items) {
      for (const item of Array.isArray(items) ? items : [items]) overlays.delete(item)
    },
    setDefaultCursor(shape) {
      cursors.push(shape)
    },
  }

  class MockCircle {
    constructor(opts) { this.kind = 'circle'; this.opts = opts }
  }
  class MockMarker {
    constructor(opts) { this.kind = 'marker'; this.opts = opts }
  }
  class MockMouseTool {
    on(event, fn) {
      if (event === 'draw') drawHandler = fn
    }
    off(event, fn) {
      if (event === 'draw' && drawHandler === fn) drawHandler = null
    }
    rectangle() {
      rectActive = true
    }
    close() {
      rectActive = false
    }
  }

  const prevWindow = globalThis.window
  globalThis.window = {
    AMap: {
      Circle: MockCircle,
      Marker: MockMarker,
      MouseTool: MockMouseTool,
    },
  }

  return {
    map,
    isRectActive: () => rectActive,
    restore: () => {
      if (prevWindow === undefined) delete globalThis.window
      else globalThis.window = prevWindow
    },
  }
}

test('先点选点测算（已出结果/覆盖物）再点框选评估：必须关闭选点测算卡片、清除圆和图钉并重置光标', () => {
  const stub = createMapStub()
  try {
    const layers = reactive({ bank: true, community: true })
    const pageError = ref('')
    const highlights = []

    const boxMod = useMapBoxSelect({
      getMap: () => stub.map,
      layers,
      pageError,
      closeNearby: () => {},
      closePopup: () => {},
      closeSiteAssess: () => pointMod.closeSiteAssess(),
      onHighlightChange: (ids) => highlights.push(ids),
    })

    const pointMod = useMapPointAssess({
      getMap: () => stub.map,
      closeBox: () => {
        boxMod.stopBoxSelect()
        boxMod.closeBox()
      },
      closeNearby: () => {},
      closePopup: () => {},
      onHighlightChange: (ids) => highlights.push(ids),
    })

    // 1. 模拟已完成一次选点测算：选点卡片可见 + 圆/图钉已挂载 + 曾处于选点态
    pointMod.toggleSitePick()
    assert.equal(pointMod.pickingSite.value, true)
    // 直接发起一次测算让卡片和覆盖物落地（不依赖真实后端，覆盖物在 await 之前就会绘制）
    const pending = pointMod.assessPoint(114.05, 22.54)
    assert.equal(pointMod.siteAssess.visible, true)
    assert.equal(stub.map.overlays.size, 2, '选点测算应绘制半径圆和意向图钉')

    // 2. 切到框选评估
    boxMod.toggleBoxSelect()

    assert.equal(boxMod.boxing.value, true, '应进入框选评估模式')
    assert.equal(pointMod.pickingSite.value, false, '应退出选点模式')
    assert.equal(pointMod.siteAssess.visible, false, '选点测算卡片必须关闭，不能遮挡框选评估卡片')
    assert.equal(stub.map.overlays.size, 0, '选点测算的半径圆与图钉覆盖物必须一并清除')
    assert.equal(stub.map.cursors.at(-1), 'crosshair', '进入框选后地图光标应保持十字准星')
    assert.equal(stub.isRectActive(), true, 'MouseTool 矩形绘制应处于激活态')

    // 等异步请求自然结束（已被 gate.invalidate 丢弃，不能回填结果或报错）
    return pending.then(() => {
      assert.equal(pointMod.siteAssess.visible, false)
      assert.equal(pointMod.siteAssess.loading, false)
      assert.equal(pointMod.siteAssess.error, '')
    })
  } finally {
    stub.restore()
  }
})

test('先点选点测算（尚未点击地图，处于选点等待态）再点框选评估：必须取消选点等待态', () => {
  const stub = createMapStub()
  try {
    const layers = reactive({ bank: true, community: true })
    const pageError = ref('')

    const boxMod = useMapBoxSelect({
      getMap: () => stub.map,
      layers,
      pageError,
      closeNearby: () => {},
      closePopup: () => {},
      closeSiteAssess: () => pointMod.closeSiteAssess(),
      onHighlightChange: () => {},
    })

    const pointMod = useMapPointAssess({
      getMap: () => stub.map,
      closeBox: () => {
        boxMod.stopBoxSelect()
        boxMod.closeBox()
      },
      closeNearby: () => {},
      closePopup: () => {},
      onHighlightChange: () => {},
    })

    pointMod.toggleSitePick()
    assert.equal(pointMod.pickingSite.value, true)

    boxMod.toggleBoxSelect()
    assert.equal(pointMod.pickingSite.value, false, '切换到框选时不能同时保留选点等待态')
    assert.equal(boxMod.boxing.value, true)
  } finally {
    stub.restore()
  }
})

test('先点框选评估（未拖拽框选）再点选点测算：必须退出框选模式并关闭 MouseTool', () => {
  const stub = createMapStub()
  try {
    const layers = reactive({ bank: true, community: true })
    const pageError = ref('')

    const boxMod = useMapBoxSelect({
      getMap: () => stub.map,
      layers,
      pageError,
      closeNearby: () => {},
      closePopup: () => {},
      closeSiteAssess: () => pointMod.closeSiteAssess(),
      onHighlightChange: () => {},
    })

    const pointMod = useMapPointAssess({
      getMap: () => stub.map,
      closeBox: () => {
        boxMod.stopBoxSelect()
        boxMod.closeBox()
      },
      closeNearby: () => {},
      closePopup: () => {},
      onHighlightChange: () => {},
    })

    boxMod.toggleBoxSelect()
    assert.equal(boxMod.boxing.value, true)
    assert.equal(stub.isRectActive(), true)

    pointMod.toggleSitePick()
    assert.equal(boxMod.boxing.value, false, '切换到选点测算时必须退出框选模式')
    assert.equal(stub.isRectActive(), false, 'MouseTool 必须关闭，不能残留拖拽框选')
    assert.equal(pointMod.pickingSite.value, true)
    assert.equal(stub.map.cursors.at(-1), 'crosshair')
  } finally {
    stub.restore()
  }
})

test('useMapView 接线护栏：框选评估必须注入 closeSiteAssess，选点测算必须同时停用框选模式', () => {
  const src = readFileSync(new URL('../src/views/map/useMapView.js', import.meta.url), 'utf8')
  const boxBlock = src.match(/useMapBoxSelect\(\{[\s\S]*?\}\)/)?.[0] || ''
  assert.match(boxBlock, /closeSiteAssess\s*:/, 'useMapBoxSelect 必须传入 closeSiteAssess 回调')

  const pointBlock = src.match(/useMapPointAssess\(\{[\s\S]*?\}\)/)?.[0] || ''
  assert.match(pointBlock, /stopBoxSelect\(\)/, 'useMapPointAssess 的 closeBox 回调必须先 stopBoxSelect()')

  const showNearbyBlock = src.match(/async function showNearby[\s\S]*?nearby\.visible = true/)?.[0] || ''
  assert.match(showNearbyBlock, /stopBoxSelect\(\)/, 'showNearby 打开周边列表前必须停用框选')
  assert.match(showNearbyBlock, /closeBox\(\)/, 'showNearby 打开周边列表前必须关闭框选面板')
  assert.match(showNearbyBlock, /closeSiteAssess\(\)/, 'showNearby 打开周边列表前必须关闭选点测算面板')

  const pickBlock = src.match(/async function pickResult[\s\S]*?if \(!Number\.isFinite/)?.[0] || ''
  assert.match(pickBlock, /stopBoxSelect\(\)/, 'pickResult 定位点位时应退出未完成的框选模式')
  assert.match(pickBlock, /toggleSitePick\(\)/, 'pickResult 定位点位时应退出未完成的选点模式')
})

test('全局浮层与层级防遮挡护栏：热力图图例层级、方案重现收抽屉、左下角双胶囊避让', () => {
  const mapCss = readFileSync(new URL('../src/styles/mapview.css', import.meta.url), 'utf8')
  const legendBlock = mapCss.match(/\.heatmap-legend\s*\{[^}]*\}/)?.[0] || ''
  const legendZ = Number((legendBlock.match(/z-index:\s*(\d+)/) || [])[1])
  assert.ok(Number.isFinite(legendZ) && legendZ < 20, `.heatmap-legend 的 z-index (${legendZ}) 必须低于信息卡/抽屉`)

  const appSrc = readFileSync(new URL('../src/App.vue', import.meta.url), 'utf8')
  assert.match(appSrc, /addEventListener\('poi:replay-site-plan'/, 'App.vue 必须监听 poi:replay-site-plan 以收起抽屉露出地图')
  assert.match(appSrc, /removeEventListener\('poi:replay-site-plan'/, 'App.vue 卸载时必须移除 poi:replay-site-plan 监听')

  const planSrc = readFileSync(new URL('../src/components/SitePlanDrawer.vue', import.meta.url), 'utf8')
  assert.match(planSrc, /stacked:\s*compareList\.length/, 'SitePlanDrawer 悬浮胶囊必须在对比胶囊存在时自动上移避让')
  assert.match(planSrc, /\.sp-pill\.stacked\s*\{[^}]*bottom:\s*\d+px/, 'SitePlanDrawer 必须定义 .sp-pill.stacked 上移样式')

  const mapVue = readFileSync(new URL('../src/views/MapView.vue', import.meta.url), 'utf8')
  assert.match(mapVue, /basemapMenuOpen\.value\)[\s\S]{0,60}stopImmediatePropagation\(\)/, '底图菜单 Esc 关闭应阻断传播')
  assert.match(mapVue, /e\.key === 'Escape' && \(search\.open \|\| quickOpen\.value\)/, '搜索框 Esc 应同时收起快捷示例浮层')
})
