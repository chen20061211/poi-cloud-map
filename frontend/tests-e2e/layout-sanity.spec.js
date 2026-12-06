// 布局体检 E2E：把系统里所有「窗口」（地图浮层、弹窗、抽屉、运营面板）逐一点开，
// 自动扫描被挤成竖排的文字。
//
// 起因：框选评估面板头部把「复制简报 / 打印 PDF / CSV / 关闭」排成不换行的一行，
// 窄面板里标题被压到只剩一个字宽，渲染成「片 / 区 / 选 / 址 / 快 / 评」竖排。
// 这种错误肉眼一眼能看出，但没有任何单测能发现——所以这里用真实浏览器把每个
// 窗口打开一遍，按「有直接文本 + 宽度 < 30px + 高度 > 60px + 高宽比 > 2」判定竖排。
// 新增窗口时，只要在对应测试里打开它并调用 scanSquashed 即可自动纳入体检。
import { expect, test } from '@playwright/test'
import { FAKE_AMAP_INIT } from './fake-amap.js'

const CENTER = [114.057868, 22.543099]

/** 在当前页面扫描所有可见的竖排文字，返回问题清单（空数组 = 通过）。 */
async function findSquashedText(page) {
  return page.evaluate(() => {
    const out = []
    for (const el of document.querySelectorAll('body *')) {
      const cs = getComputedStyle(el)
      if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) continue
      // 地图底图的 POI 标注由高德自己排版，不属于本项目窗口
      if (el.closest('.amap-container, .amap-maps, [class^="amap-"]')) continue
      const direct = Array.from(el.childNodes).some(
        (n) => n.nodeType === Node.TEXT_NODE && n.textContent.trim().length >= 4,
      )
      if (!direct) continue
      const rect = el.getBoundingClientRect()
      if (rect.width < 1 || rect.height < 1) continue
      // 竖排特征：宽度放不下 4 个汉字，高度却拉得很长
      if (rect.width >= 30 || rect.height <= 60 || rect.height < rect.width * 2) continue
      out.push({
        tag: el.tagName.toLowerCase(),
        cls: typeof el.className === 'string' ? el.className.slice(0, 60) : '',
        text: (el.textContent || '').trim().slice(0, 40),
        w: Math.round(rect.width),
        h: Math.round(rect.height),
      })
    }
    return out
  })
}

async function expectLayoutOk(page, label) {
  const issues = await findSquashedText(page)
  expect(issues, `${label} 出现竖排文字：${JSON.stringify(issues)}`).toEqual([])
}

const BANKS = [
  {
    id: 1, name: '招商银行(科技园支行)', bank_type: '股份制商业银行', address: '科技园路1号',
    district: '南山区', lng: CENTER[0], lat: CENTER[1], phone: '0755-12345678', service_type: '个人业务',
  },
]
const COMMUNITIES = Array.from({ length: 6 }, (_, i) => ({
  id: 100 + i, name: `科苑花园${i + 1}期`, address: `科苑路${i + 1}号`, district: '南山区',
  lng: CENTER[0] + i * 0.0006, lat: CENTER[1] + i * 0.0006, avg_price: 48000 + i * 1000,
  built_year: 2000 + i, property_fee: 3.5, source: 'estimated',
}))

function mockApi(route) {
  const path = new URL(route.request().url()).pathname
  const json = (body) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify(body),
  })
  if (path === '/api/health') return json({ status: 'ok', version: '1.0.0', ai: 'rules' })
  if (path === '/api/poi/map') return json({ banks: BANKS, communities: COMMUNITIES })
  if (path.startsWith('/api/poi/bank/') && path.endsWith('/nearby-communities')) {
    return json({ bank_id: 1, radius: 2000, count: 1, communities: [COMMUNITIES[0]] })
  }
  if (path === '/api/poi/bounds' || path === '/api/poi/site-assess') {
    return json({
      count: 3, truncated: false,
      banks: [BANKS[0]], communities: COMMUNITIES.slice(0, 2),
    })
  }
  return json({ total: 0, items: [], count: 0, banks: [], communities: [] })
}

async function bootstrapMap(page) {
  await page.addInitScript({ content: FAKE_AMAP_INIT })
  await page.route((url) => url.pathname.startsWith('/api/'), mockApi)
  await page.goto('/')
  await expect(page.locator('.map-view')).toBeVisible()
}

test('地图四个浮层：信息卡 / 周边关联 / 框选快评 / 选点测算都没有竖排文字', async ({ page }) => {
  await bootstrapMap(page)

  // ① 点位信息卡
  await page.locator('.layer-switch button', { hasText: '银行' }).click()
  await expect.poll(() => page.evaluate(() => window.__fakeAMap.markerCount())).toBeGreaterThan(0)
  await page.evaluate(() => {
    const m = window.__fakeAMap.markerByExtData((d) => d && d._raw?.name?.includes('招商银行'))
    if (m) m.emit('click')
  })
  await expect(page.locator('.info-popup')).toBeVisible()
  await expectLayoutOk(page, '地图信息卡')

  // ② 周边关联面板（标题较长 + 「收起」按钮）
  await page.locator('.info-popup .mini-btn', { hasText: '查看周边小区' }).click()
  await expect(page.locator('.nearby-panel')).toBeVisible()
  await expectLayoutOk(page, '周边关联面板')
  await page.locator('.nearby-panel .close').click()

  // ③ 框选快评（截图里出问题的窗口：4 个操作按钮 + 长标题）
  await page.locator('.layer-switch button', { hasText: '框选评估' }).click()
  await expect.poll(() => page.evaluate(() => !!window.__fakeAMap.mouseTool)).toBe(true)
  await page.evaluate(() => window.__fakeAMap.drawRect())
  await expect(page.locator('.box-panel')).toBeVisible()
  const titleBox = await page.locator('.box-panel .nearby-head strong').boundingBox()
  expect(titleBox?.width, '标题必须横向占据足够宽度，不能只剩一个字宽').toBeGreaterThanOrEqual(100)
  await expectLayoutOk(page, '框选快评面板')
  await page.locator('.box-panel .close').click()

  // ④ 选点测算（同样 3 个操作按钮 + 长标题）
  await page.locator('.layer-switch button', { hasText: '选点测算' }).click()
  await expect(page.locator('.layer-switch button', { hasText: '点击地图选点' })).toBeVisible()
  // 事件参数在页面内构造：Playwright 的 evaluate 参数会被结构化克隆，函数带不进浏览器
  await page.evaluate(() => window.__fakeAMap.trigger('click', {
    lnglat: {
      getLng: () => 114.057868,
      getLat: () => 22.543099,
    },
  }))
  await expect(page.locator('.box-panel')).toBeVisible()
  await expectLayoutOk(page, '选点测算面板')
})

const CITIES = {
  default: '深圳',
  items: [{
    name: '深圳', province: '广东省', center: CENTER, zoom: 12,
    districts: ['南山区', '福田区'], bank_count: 10, community_count: 10,
  }],
}
const LIST_COMMUNITIES = {
  total: 2, page: 1, page_size: 20,
  items: COMMUNITIES.slice(0, 2).map((c, i) => ({
    ...c, price_origin: i === 0 ? 'crawled' : 'estimated',
  })),
}
const SCORE = {
  score: 88, grade: '极佳', bank_count: 9, brand_count: 5,
  nearest_bank: '招商银行(高新园支行)', nearest_distance_m: 180,
  breakdown: { density_score: 40, density_max: 40, diversity_score: 35, diversity_max: 35, proximity_score: 13, proximity_max: 25 },
}

function mockMainApi(route) {
  const path = new URL(route.request().url()).pathname
  const json = (body) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify(body),
  })
  if (path === '/api/health') return json({ status: 'ok', version: '1.0.0', ai: 'rules' })
  if (path === '/api/poi/cities') return json(CITIES)
  if (path === '/api/poi/map') return json({ banks: [], communities: [] })
  if (path === '/api/poi/communities') return json(LIST_COMMUNITIES)
  if (path === '/api/poi/banks') return json({ total: 0, page: 1, page_size: 20, items: [] })
  if (/^\/api\/poi\/community\/\d+\/finance-score$/.test(path)) return json(SCORE)
  if (path === '/api/poi/stats/district-supply-demand') return json({
    summary: { total_banks: 10, total_communities: 20, city_community_per_bank: 2, city_avg_price: 60000 },
    items: [],
  })
  if (path === '/api/poi/stats/blank-micro-areas') return json({
    grid_edge_m: 1000, candidate_cells: 2,
    items: [
      { rank: 1, center: { lng: 114.05, lat: 22.54 }, district: '福田区',
        neighborhood: { communities: 8, banks: 0, avg_price: 85000, community_per_bank: null },
        price_confidence: 'sampled', score: 92, score_breakdown: { supply: 100, price: 94, density: 80 },
        sample_communities: ['示范小区'] },
      { rank: 2, center: { lng: 114.09, lat: 22.54 }, district: '南山区',
        neighborhood: { communities: 5, banks: 1, avg_price: null, community_per_bank: 5 },
        price_confidence: 'none', score: 61, score_breakdown: { supply: 83, price: 0, density: 50 },
        sample_communities: ['种子小区'] },
    ],
  })
  if (path === '/api/poi/stats/closed-loop') return json({
    corrections: { total: 2, approved: 1, rejected: 0, adoption_rate: 0.5, avg_review_minutes: 12 },
    data: { verified_price_ratio: 0.4 },
    feedback_loop: { query_log_count: 5, hot_district_count: 2, scheduled_district_crawl_count: 1 },
    provenance: { data_version_count: 3 },
  })
  return json({ total: 0, items: [], count: 0, banks: [], communities: [] })
}

test('列表 / 反馈弹窗 / 对比抽屉 / 统计两个视角都没有竖排文字', async ({ page }) => {
  await page.route((url) => url.pathname.startsWith('/api/'), mockMainApi)
  await page.goto('/')

  // ① 列表页
  await page.locator('.seg-item[data-view="list"]').click()
  await page.locator('.filter-bar .tab', { hasText: '小区' }).click()
  await expect(page.locator('.card').first()).toBeVisible()
  await expectLayoutOk(page, '列表页')

  // ② 快捷反馈弹窗
  await page.locator('.feedback-pill').click()
  await expect(page.locator('.qf-card')).toBeVisible()
  await expectLayoutOk(page, '快捷反馈弹窗')
  await page.locator('.qf-card .qf-close').click()

  // ③ 候选横向评估抽屉
  await page.locator('.card').nth(0).locator('.cmp-btn').click()
  await page.locator('.card').nth(1).locator('.cmp-btn').click()
  await page.locator('.cmp-pill .cmp-go').click()
  await expect(page.locator('.cmp-card')).toBeVisible()
  await expectLayoutOk(page, '横向评估抽屉')
  await page.locator('.cmp-card .cmp-close').click()
  await expect(page.locator('.cmp-mask')).toBeHidden()

  // ④ 统计页两个视角
  await page.locator('.seg-item[data-view="stats"]').click()
  await expect(page.locator('.stats-view')).toBeVisible()
  // 算法推荐的空白微片区卡片出现且不竖排（新增 UI 纳入体检）
  await expect(page.locator('.blank-area-item').first()).toBeVisible()
  await expect(page.locator('.blank-area-item').first()).toContainText('空白微片区')
  await expectLayoutOk(page, '片区供需洞察 · 空白微片区推荐')
  // 点击推荐卡：切回地图并自动发起选点测算（面板标题为「选点商圈测算」）
  await page.locator('.blank-area-item').first().click()
  await expect(page.locator('.nearby-panel[aria-label="意向选点商圈测算"]')).toBeVisible()
  await expectLayoutOk(page, '推荐卡片飞图后的选点测算面板')
  await page.locator('.seg-item[data-view="stats"]').click()
  await expectLayoutOk(page, '片区供需洞察')
  await page.locator('.mode-tab', { hasText: '数据治理与合规' }).click()
  await expect(page.locator('.mode-tab.on')).toContainText('数据治理与合规')
  await expectLayoutOk(page, '数据治理与合规')
})

test('运营中心四个分组都没有竖排文字', async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem('poiAdminToken', 'layout-test-token'))
  await page.route((url) => url.pathname.startsWith('/api/'), mockMainApi)
  await page.goto('/')

  // 运营中心不是顶部 tab，而是右上角令牌控制的入口
  await expect(page.locator('.admin-pill')).toBeVisible()
  await page.locator('.admin-pill').click()
  await expect(page.locator('.admin-view')).toBeVisible()
  await expectLayoutOk(page, '运营中心 · 纠错审核分组')

  const groups = ['数据采集', '数据维护', '授权与版本', '全部展开']
  for (const label of groups) {
    const btn = page.locator('button', { hasText: label }).first()
    if (await btn.count()) {
      await btn.click()
      await expectLayoutOk(page, `运营中心 · ${label}`)
    }
  }
})

test('运营中心深链 ?view=ops 可直达（对外参数，admin 会被云防火墙当探测拦截）', async ({ page }) => {
  // 线上实测：查询串里出现 admin（不分大小写）时，云防火墙直接返回 43 字节的 1×1 GIF，
  // 页面既不渲染也不报错——评委按文档拼 ?view=admin 会看到一片空白。
  // 所以对外深链改用 ?view=ops，App.onMounted 里把 ops 映射回 admin。
  await page.addInitScript(() => sessionStorage.setItem('poiAdminToken', 'layout-test-token'))
  await page.route((url) => url.pathname.startsWith('/api/'), mockMainApi)
  await page.goto('/?view=ops')
  await expect(page.locator('.admin-view')).toBeVisible()
})
