// 房价可解释性 + 流畅度预算：两条「体验指标」的回归网。
//
// 为什么放 e2e 而不是单测：
// - 价格构成是「点开才请求 → 渲染 4 段构成 → 再点不重复请求」的浏览器行为；
// - 流畅度是「首屏出点时间 + 图层预热后切换耗时」，只有真实浏览器 + 真实网络
//   桩才测得出。这两条都没有阈值回归网，改样式 / 改渲染很容易悄悄变慢。
import { test, expect } from '@playwright/test'
import { FAKE_AMAP_INIT } from './fake-amap.js'

const CENTER = [114.057868, 22.543099]

const BANKS = [
  { id: 1, name: '招商银行(科技园支行)', bank_type: '股份制商业银行', address: '科技园路1号', district: '南山区', lng: 114.056, lat: 22.542, phone: '0755-1', service_type: '个人业务' },
  { id: 2, name: '工商银行深圳分行', bank_type: '国有大型商业银行', address: '深南大道1号', district: '福田区', lng: 114.105, lat: 22.585, phone: '0755-2', service_type: '对公业务' },
]

const COMMUNITIES = [
  { id: 100, name: '科苑花园1期', address: '科苑路1号', district: '南山区', lng: CENTER[0], lat: CENTER[1], avg_price: 48000, price_low: 43000, price_high: 53000, built_year: 2002, property_fee: 3.5, source: 'estimated', confidence: 0.75, facility_types: ['地铁', '学校'] },
]

const EXPLAIN = {
  id: 100, name: '科苑花园1期', avg_price: 48000, source: 'estimated',
  plate: '后海', bonus_pct: 32.0,
  factors: [
    { key: 'name_luxury', label: '小区名命中高端关键词', delta_pct: 18.0, basis: '花园 / 公馆' },
    { key: 'fac_metro', label: '配套含地铁', delta_pct: 8.0, basis: 'facilities 含「地铁」' },
    { key: 'fac_school', label: '配套含学校 / 学区', delta_pct: 6.0, basis: 'facilities 含「学校」' },
  ],
  steps: [
    { key: 'baseline', label: '公开基准带', value: [50000, 74000], unit: '元/㎡', detail: '南山区·后海 5.0–7.4 万/㎡' },
    { key: 'feature', label: '特征调整', value: 32.0, unit: '%', detail: '命中小区名高端关键词、配套含地铁、配套含学校' },
    { key: 'point', label: '点估计', value: 48000, unit: '元/㎡', detail: '入库值（板块基准 + 特征加权，随机种子可复现）' },
    { key: 'spread', label: '经验波动带', value: [43000, 53000], unit: '元/㎡', detail: '带宽 ±0.36 万/㎡；这是经验带，不是统计置信区间' },
    { key: 'confidence', label: '启发式可信度', value: 0.75, unit: '', detail: '由下列加分项汇总' },
  ],
  confidence_parts: [
    { label: '基础分', weight: 0.5, basis: '区间模型默认起点' },
    { label: '板块级基准', weight: 0.15, basis: '坐标命中板块「后海」' },
    { label: '配套信息完整', weight: 0.1, basis: '已收录 2 项配套' },
    { label: '名称档次可判定', weight: 0.1, basis: '小区名命中高端关键词' },
  ],
  baseline: { id: 'shenzhen-plates-2026-10-v2', label: '深圳板块价格基准', as_of: '2026-10', granularity: '10 个区县 + 50 个板块', price_kind: '区间中值', review_status: 'refreshed' },
  caveats: ['基准带来自公开报道人工整理的板块结构 + 双期公开锚点校准', '区间为经验波动带，不是统计置信区间',
    '估价是区间参考，不是成交价', '只有人工审核通过的真实标注才参与插值'],
  note: '解释与入库值同源',
}

async function bootstrap(page, { onMapRequest } = {}) {
  await page.addInitScript({ content: FAKE_AMAP_INIT })
  await page.route((url) => url.pathname.startsWith('/api/'), (route) => {
    const path = new URL(route.request().url()).pathname
    const json = (body) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
    if (path === '/api/poi/map') {
      const layers = new URL(route.request().url()).searchParams.get('layers')
      onMapRequest?.(layers)
      return json({ banks: BANKS, communities: COMMUNITIES })
    }
    if (path === '/api/poi/community/100/price-explain') return json(EXPLAIN)
    if (path === '/api/poi/communities') return json({ total: 1, page: 1, page_size: 20, items: COMMUNITIES })
    if (path === '/api/health') return json({ status: 'ok', version: '1.0.0', ai: 'rules' })
    if (path === '/api/poi/price-baseline') return json({ baseline_id: 'x', anchors: [], sources: [], caveats: [] })
    return json({ total: 0, items: [], count: 0 })
  })
  await page.goto('/')
  await expect(page.locator('.map-view')).toBeVisible()
}

async function openCommunity(page) {
  // 默认只开银行图层：要先开小区，否则小区点位根本不会被渲染
  await page.locator('.layer-switch button', { hasText: '小区' }).click()
  await expect.poll(() => page.evaluate(() => window.__fakeAMap.markerCount())).toBeGreaterThan(0)
  await page.evaluate(() => {
    const m = window.__fakeAMap.maps[0]
    m.setZoom(16)
    window.__fakeAMap.trigger('moveend')
  })
  await expect.poll(() => page.evaluate(
    () => window.__fakeAMap.markers.some((m) => m.map && m.extData && m.extData._raw && m.extData._raw.name === '科苑花园1期'),
  )).toBe(true)
  await page.evaluate(() => {
    const m = window.__fakeAMap.markerByExtData((d) => d && d._raw && d._raw.name === '科苑花园1期')
    if (m) m.emit('click')
  })
  await expect(page.locator('.info-popup')).toBeVisible()
}

test('价格构成：点开才请求，四段构成齐全，收起再打开不重复请求', async ({ page }) => {
  // 用 request 事件计数（Playwright 的 route 是后注册优先，再叠一层计数路由会被通用桩盖掉）
  let explainCalls = 0
  page.on('request', (req) => {
    if (new URL(req.url()).pathname === '/api/poi/community/100/price-explain') explainCalls += 1
  })
  await bootstrap(page)
  await openCommunity(page)

  // 未点开前不应请求：解释是「按需」而不是「每张卡都预取」
  expect(explainCalls).toBe(0)

  await page.locator('.info-popup .px-toggle').click()
  await expect(page.locator('.info-popup .px-row')).toHaveCount(4)
  await expect(page.locator('.info-popup .px-chips')).toContainText('+18%')
  await expect(page.locator('.info-popup .px-row-head')).toContainText(['公开基准带', '特征调整', '经验波动带', '参考可信度'])
  expect(explainCalls).toBe(1)

  // 收起再打开：命中的是组件内缓存，不再打网络
  await page.locator('.info-popup .px-toggle').click()
  await page.locator('.info-popup .px-toggle').click()
  await expect(page.locator('.info-popup .px-row')).toHaveCount(4)
  expect(explainCalls).toBe(1)
})

test('列表页价格构成：卡片末尾就地展开，Esc 一次关抽屉', async ({ page }) => {
  await bootstrap(page)

  await page.locator('.seg-item', { hasText: '列表' }).click()
  await expect(page.locator('.drawer')).toBeVisible()
  // 列表默认是「银行网点」，价格构成只属于小区：先切到小区 tab
  await page.locator('.filter-bar .tab', { hasText: '小区' }).click()
  await page.locator('.card .px-toggle').first().click()
  await expect(page.locator('.card .px-row')).toHaveCount(4)
  // 结论先行：先给「比基准带中位高/低多少」，再给四段明细
  await expect(page.locator('.card .px-sum')).toContainText('基准带中位')

  // 抽屉可以被 Esc 关掉（键盘可达性，不需要去找右上角的 ×）
  await page.keyboard.press('Escape')
  await expect(page.locator('.drawer')).toBeHidden()
  await expect(page.locator('.map-view')).toBeVisible()
})

test('流畅度预算：首屏出点 < 3s；空闲预热另一图层，切层 < 400ms', async ({ page }) => {
  const layerRequests = []
  await bootstrap(page, { onMapRequest: (layers) => layerRequests.push(layers) })

  const t0 = Date.now()
  await page.locator('.layer-switch button', { hasText: '银行' }).click()
  await expect.poll(() => page.evaluate(() => window.__fakeAMap.markerCount())).toBeGreaterThan(0)
  const firstPaint = Date.now() - t0
  expect(firstPaint).toBeLessThan(3000)

  // 空闲预热：首屏只拉当前图层，另一层随后自动补齐（共 2 次 map 请求，且不重复）
  await expect.poll(() => layerRequests.length, { timeout: 5000 }).toBe(2)
  expect(layerRequests).toEqual(expect.arrayContaining(['bank', 'community']))

  // 预热命中后，切到小区图层是纯本地渲染，不应再发网络请求
  const before = layerRequests.length
  const t1 = Date.now()
  await page.locator('.layer-switch button', { hasText: '小区' }).click()
  await expect(page.locator('.map-readout .cnt')).toContainText('1')
  const switchMs = Date.now() - t1
  expect(switchMs).toBeLessThan(400)
  expect(layerRequests.length).toBe(before)
})
