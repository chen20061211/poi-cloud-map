// 地图交互 e2e：用 tests-e2e/fake-amap.js 顶替真实高德 JS API，在没有 Key、没有网络、
// 不碰线上库的情况下，把「图层渲染 → 图钉点击 → 信息卡 → 周边关联」「聚合簇翻页/放大」
// 「框选查询」「热力图」四条路径真跑一遍浏览器。
//
// 这四条路径原来一行自动化测试都没有：单测跑不到（DOM + AMap 对象耦合），
// e2e 也没覆盖（旧 e2e 只断言「地图挂了搜索还能用」）。地图是决赛演示的主角，
// 没有回归网就等于每次改渲染代码都在赌。
import { test, expect } from '@playwright/test'
import { FAKE_AMAP_INIT } from './fake-amap.js'

const CENTER = [114.057868, 22.543099]

const BANKS = [
  { id: 1, name: '招商银行(科技园支行)', bank_type: '股份制商业银行', address: '科技园路1号', district: '南山区', lng: 114.056, lat: 22.542, phone: '0755-12345678', service_type: '个人业务' },
  // 与上一家拉开约 0.05°，避免两家银行在 zoom 12 就被聚成一个簇（聚类半径 60px ≈ 0.02°）
  { id: 2, name: '工商银行深圳分行', bank_type: '国有大型商业银行', address: '深南大道1号', district: '福田区', lng: 114.105, lat: 22.585, phone: '0755-87654321', service_type: '对公业务' },
]

// 20 个小区挤在极小的经纬范围内：zoom 12 时必然合并成一个聚合簇，
// 用来验证「点聚合不再只是把地图放大，而是弹出区域清单」。
const COMMUNITIES = Array.from({ length: 20 }, (_, i) => ({
  id: 100 + i,
  name: `科苑花园${i + 1}期`,
  address: `科苑路${i + 1}号`,
  district: '南山区',
  lng: CENTER[0] + (i % 5) * 0.0006,
  lat: CENTER[1] + Math.floor(i / 5) * 0.0006,
  avg_price: 48000 + i * 1000,
  built_year: 2000 + (i % 10),
  property_fee: 3.5,
  source: 'estimated',
  price_low: 42000,
  price_high: 54000,
  confidence: 0.72,
  facility_types: ['学校', '地铁', '医院'],
}))

function mockApi(route, overrides = {}) {
  const path = new URL(route.request().url()).pathname
  const json = (body, status = 200) => route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
  if (overrides[path]) return overrides[path](route, json)
  if (path === '/api/health') return json({ status: 'ok', version: '1.0.0', ai: 'rules' })
  if (path === '/api/poi/map') {
    const etag = 'W/"fake-etag-1"'
    return route.fulfill({
      status: 200,
      headers: { 'content-type': 'application/json', etag },
      body: JSON.stringify({ banks: BANKS, communities: COMMUNITIES }),
    })
  }
  if (path.startsWith('/api/poi/bank/') && path.endsWith('/nearby-communities')) {
    return json({
      bank_id: 1,
      radius: 2000,
      count: 1,
      communities: [{ id: 100, name: '科苑花园1期', distance: 320, avg_price: 48000, built_year: 2002 }],
    })
  }
  if (path === '/api/poi/bounds') {
    return json({
      count: 3,
      truncated: false,
      banks: [{ id: 1, name: '招商银行(科技园支行)' }],
      communities: [{ id: 100, name: '科苑花园1期' }, { id: 101, name: '科苑花园2期' }],
    })
  }
  return json({ total: 0, items: [], count: 0 })
}

async function bootstrap(page, overrides) {
  await page.addInitScript({ content: FAKE_AMAP_INIT })
  await page.route((url) => url.pathname.startsWith('/api/'), (route) => mockApi(route, overrides))
  await page.goto('/')
  await expect(page.locator('.map-view')).toBeVisible()
}

test('开启图层后渲染图钉，点图钉弹信息卡，再从信息卡查周边小区', async ({ page }) => {
  await bootstrap(page)

  await page.locator('.layer-switch button', { hasText: '银行' }).click()
  // 地图加载是异步的（initMap → loadPoints），等 marker 真建出来
  await expect.poll(() => page.evaluate(() => window.__fakeAMap.markerCount())).toBeGreaterThan(0)
  await expect(page.locator('.map-readout .cnt')).toContainText('2')

  // 点「招商银行(科技园支行)」这枚图钉（假 AMap 只记录回调，测试直接触发 click）
  await page.evaluate(() => {
    const m = window.__fakeAMap.markerByExtData((d) => d && d._raw && d._raw.name === '招商银行(科技园支行)')
    if (m) m.emit('click')
  })
  await expect(page.locator('.info-popup')).toBeVisible()
  await expect(page.locator('.info-popup h4')).toHaveText('招商银行(科技园支行)')
  await expect(page.locator('.info-popup')).toContainText('科技园路1号')

  // 信息卡 →「查看周边小区」→ 关联查询面板
  await page.locator('.info-popup .mini-btn', { hasText: '查看周边小区' }).click()
  await expect(page.locator('.nearby-panel')).toBeVisible()
  await expect(page.locator('.nearby-panel .nearby-head strong')).toContainText('招商银行(科技园支行)')
  await expect(page.locator('.nearby-panel .nearby-row')).toHaveCount(1)
  await expect(page.locator('.nearby-panel .nearby-row')).toContainText('0.32km')
})

test('低缩放下的聚合簇：点开是区域清单，翻页与放大可用', async ({ page }) => {
  await bootstrap(page)

  await page.locator('.layer-switch button', { hasText: '小区' }).click()
  await expect.poll(() => page.evaluate(
    () => window.__fakeAMap.markers.filter((m) => m.map && m.extData && m.extData.isCluster).length,
  )).toBeGreaterThan(0)

  await page.evaluate(() => {
    const m = window.__fakeAMap.markerByExtData((d) => d && d.isCluster)
    if (m) m.emit('click')
  })
  await expect(page.locator('.info-popup')).toBeVisible()
  // 聚合弹窗每页 8 条（CLUSTER_PAGE_SIZE=8），20 个点 → 第一页 8 条
  await expect(page.locator('.info-popup .cluster-list li')).toHaveCount(8)
  await expect(page.locator('.info-popup h4')).toContainText('个点位')

  // 下一页：清单换成第二批点位，且第一页首项不再出现
  const firstPageItem = await page.locator('.info-popup .cluster-list li button').first().innerText()
  await page.locator('.info-popup .mini-btn', { hasText: '下一页' }).click()
  await expect(page.locator('.info-popup .cluster-list li')).toHaveCount(8)
  expect(await page.locator('.info-popup .cluster-list li button').first().innerText()).not.toBe(firstPageItem)

  // 放大查看该区域：zoom 必须真的抬到 15 级以上
  await page.locator('.info-popup .mini-btn', { hasText: '放大查看该区域' }).click()
  await expect.poll(() => page.evaluate(() => window.__fakeAMap.maps[0].getZoom())).toBeGreaterThanOrEqual(15)
})

test('框选评估：拖出矩形后命中范围内点位并列出结果', async ({ page }) => {
  await bootstrap(page)

  await page.locator('.layer-switch button', { hasText: '框选评估' }).click()
  // 进入框选模式后 MouseTool 就绪，画一个矩形
  await expect.poll(() => page.evaluate(() => !!window.__fakeAMap.mouseTool)).toBe(true)
  await page.evaluate(() => window.__fakeAMap.drawRect())

  await expect(page.locator('.box-panel')).toBeVisible()
  // 现名为「片区选址快评（N 点位）」，用前缀匹配避免计数文案调整就挂
  await expect(page.locator('.box-panel .nearby-head strong')).toContainText('片区选址快评')
  await expect(page.locator('.box-panel .nearby-head strong')).toContainText('3')
  await expect(page.locator('.box-panel .nearby-item')).toHaveCount(3)
  await expect(page.locator('.box-panel .nearby-item .s-dot.bank')).toHaveCount(1)
  // 明细按「网点 / 小区」分组列出，不再靠圆点颜色区分两组
  await expect(page.locator('.box-panel .nearby-group')).toHaveCount(2)
  // 潜力分结构：分数与 /100 锁在同一行（窄面板下曾被 flex-wrap 拆成两行）
  await expect(page.locator('.box-panel .sa-pot-num')).toContainText('/100')

  // 关掉面板：高亮必须撤掉（否则后续点全被淡化，像是渲染坏了）
  await page.locator('.box-panel .close').click()
  await expect(page.locator('.box-panel')).toBeHidden()
})

test('热力图开关：插件异步就绪后喂入小区均价数据，并显示图例', async ({ page }) => {
  await bootstrap(page)

  await page.locator('.layer-switch button', { hasText: '小区' }).click()
  await expect.poll(() => page.evaluate(() => window.__fakeAMap.markerCount())).toBeGreaterThan(0)

  await page.locator('.layer-switch button', { hasText: '热力图' }).click()
  await expect(page.locator('.heatmap-legend')).toBeVisible()
  await expect.poll(() => page.evaluate(
    () => (window.__fakeAMap.heatmapData && window.__fakeAMap.heatmapData.data.length) || 0,
  )).toBe(20)

  await page.locator('.layer-switch button', { hasText: '热力图' }).click()
  await expect(page.locator('.heatmap-legend')).toBeHidden()
})
