// 新功能回归 E2E（3 条核心链路）：
// 1. 多城市切换 + 区县动态联动 + 刷新持久化
// 2. 小区收藏 + 候选横向评估（跨口径混排绝不标价格最优，同口径标优）
// 3. 快捷反馈提交 + 回执编号 #ID + 公开状态查询闭环（待审核 → 已采纳）
import { expect, test } from '@playwright/test'

const CITIES_PAYLOAD = {
  default: '深圳',
  items: [
    {
      name: '深圳', province: '广东省', center: [114.057868, 22.543099], zoom: 12,
      districts: ['南山区', '福田区', '罗湖区'], bank_count: 10, community_count: 10,
    },
    {
      name: '广州', province: '广东省', center: [113.264385, 23.129112], zoom: 12,
      districts: ['天河区', '越秀区', '海珠区'], bank_count: 59, community_count: 60,
      // 城市级参考均价：只有登记了公开基准的城市才返回；深圳为 null（走小区级板块基准）
      price_ref: {
        avg_price: 32059, median_price: 28571, mom_pct: -0.79, as_of: '2026-10',
        source: '中指研究院 · 2026 年 10 月百城二手住宅价格指数',
        source_short: '中指院百城指数',
        source_url: 'https://m.cih-index.com/research/indexresearch/',
        layer: 'L2', price_kind: '二手住宅样本平均价格（非成交均价、非实时挂牌价）',
        granularity: '城市级（主城区口径），不细分到区县 / 小区',
        scope_note: '',
      },
    },
  ],
}

const COMMUNITIES_MIXED = {
  total: 2,
  page: 1,
  page_size: 20,
  items: [
    {
      id: 101, name: '润府一期', district: '南山区', address: '大冲一路1号',
      avg_price: 92000, built_year: 2018, property_fee: 4.5,
      source: 'crawled', price_origin: 'crawled', price_as_of: '2026-11',
      lng: 113.95, lat: 22.54,
    },
    {
      id: 102, name: '南油花园', district: '南山区', address: '南山大道88号',
      avg_price: 58000, built_year: 2005, property_fee: 2.2,
      source: 'estimated', price_origin: 'estimated',
      lng: 113.93, lat: 22.52,
    },
  ],
}

const SCORE_MAP = {
  101: {
    score: 88, grade: '极佳', bank_count: 9, brand_count: 5,
    nearest_bank: '招商银行(高新园支行)', nearest_distance_m: 180,
    breakdown: { density_score: 40, density_max: 40, diversity_score: 35, diversity_max: 35, proximity_score: 13, proximity_max: 25 },
  },
  102: {
    score: 64, grade: '良好', bank_count: 5, brand_count: 3,
    nearest_bank: '工商银行(南油支行)', nearest_distance_m: 320,
    breakdown: { density_score: 25, density_max: 40, diversity_score: 21, diversity_max: 35, proximity_score: 18, proximity_max: 25 },
  },
}

async function setupBaseMocks(page, extraHandler = null) {
  await page.route(/webapi\.amap\.com/, (route) => route.abort())
  await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
    const path = new URL(route.request().url()).pathname
    const method = route.request().method()
    const json = async (body, status = 200) => {
      await route.fulfill({
        status, contentType: 'application/json', body: JSON.stringify(body),
      })
      return true
    }
    if (extraHandler) {
      const handled = await extraHandler(route, path, method, json)
      if (handled) return
    }
    if (path === '/api/health') return json({ status: 'ok', version: '1.0.0', ai: 'rules', auth: 'token' })
    if (path === '/api/poi/cities') return json(CITIES_PAYLOAD)
    if (path === '/api/poi/map') return json({ banks: [], communities: [] })
    if (path === '/api/poi/communities') return json(COMMUNITIES_MIXED)
    if (path === '/api/poi/banks') return json({ total: 0, page: 1, page_size: 20, items: [] })
    // 查询热点按城市返回：与后端 /stats/hot-regions?city= 的行为一致。
    // 前端若不传 city，这里就会拿到「非深圳 → 空」的结果，用例里另有对请求参数的断言。
    if (path === '/api/poi/stats/hot-regions') {
      const city = new URL(route.request().url()).searchParams.get('city') || ''
      const inShenzhen = city.startsWith('深圳')
      return json({ items: inShenzhen ? [{ district: '福田区', count: 33 }] : [] })
    }
    const scoreMatch = path.match(/^\/api\/poi\/community\/(\d+)\/finance-score$/)
    if (scoreMatch) return json(SCORE_MAP[Number(scoreMatch[1])] || SCORE_MAP[101])
    return json({ total: 0, items: [], count: 0 })
  })
}

test('多城市切换：切到广州后区县下拉联动更新，且刷新后持久化保持广州', async ({ page }) => {
  await setupBaseMocks(page)
  // 记录查询热点接口实际带上的城市：这是「切到广州仍显示福田区」那类串城问题的守门断言
  const hotCities = []
  page.on('request', (req) => {
    const u = new URL(req.url())
    if (u.pathname === '/api/poi/stats/hot-regions') hotCities.push(u.searchParams.get('city'))
  })
  await page.goto('/')

  const citySel = page.locator('.city-sel')
  await expect(citySel).toHaveValue('深圳')
  await citySel.selectOption('广州')
  await expect(citySel).toHaveValue('广州')

  // 洞察抽屉：查询热点必须跟着城市走，广州不能出现深圳的区县
  await page.locator('.seg-item[data-view="stats"]').click()
  const hotCard = page.locator('.stat-card[aria-label="查询热点区域"]')
  await expect(hotCard).toBeVisible()
  await expect(hotCard).not.toContainText('福田区')
  await expect(hotCard).toContainText('广州 还没有查询记录')
  expect(hotCities).toContain('广州')
  expect(hotCities.filter((c) => !c)).toEqual([])  // 一次都不能不带 city

  // 切到台账检索页验证区县下拉已切为广州行政区（用 data-view 定位，不受菜单改名影响）
  await page.locator('.seg-item[data-view="list"]').click()
  const distOptions = await page.locator('select[aria-label="按区县筛选"] option').allTextContents()
  expect(distOptions).toContain('天河区')
  expect(distOptions).not.toContain('南山区')

  // 刷新后仍保持广州（localStorage 持久化生效）
  await page.reload()
  await expect(page.locator('.city-sel')).toHaveValue('广州')
})

test('城市级参考均价：深圳不显示（走小区级基准），切到广州显示并标注来源与数据期', async ({ page }) => {
  await setupBaseMocks(page)
  await page.goto('/')

  // 深圳：价格走小区级板块基准，顶栏不应出现「城市参考」标签
  await expect(page.locator('.city-sel')).toHaveValue('深圳')
  await expect(page.locator('.city-price-ref')).toHaveCount(0)

  // 切到广州：出现城市参考均价（32059 → 3.21 万/㎡）
  await page.locator('.city-sel').selectOption('广州')
  const ref = page.locator('.city-price-ref')
  await expect(ref).toBeVisible()
  await expect(ref).toContainText('城市参考')
  await expect(ref).toContainText('3.21')

  // 悬停说明必须点明来源与数据期，避免被读成小区价
  const title = await ref.getAttribute('title')
  expect(title).toContain('中指研究院')
  expect(title).toContain('2026-10')
  expect(title).toContain('城市级口径')

  // 切回深圳后标签消失
  await page.locator('.city-sel').selectOption('深圳')
  await expect(page.locator('.city-price-ref')).toHaveCount(0)
})

test('小区收藏与候选横向评估：跨口径混排不标价格最优并展示口径提示与金融评分', async ({ page }) => {
  await setupBaseMocks(page)
  await page.goto('/')

  await page.locator('.seg-item[data-view="list"]').click()
  await page.locator('.filter-bar .tab', { hasText: '小区' }).click()

  // 收藏第一条 + 将两条不同价格来源的小区加入 PK 对比
  await page.locator('.card').nth(0).locator('.fav-btn').click()
  await expect(page.locator('.card').nth(0).locator('.fav-btn')).toContainText('已收藏')

  await page.locator('.card').nth(0).locator('.cmp-btn').click()
  await page.locator('.card').nth(1).locator('.cmp-btn').click()

  // 点左下角对比胶囊打开并排 PK 抽屉
  await expect(page.locator('.cmp-pill')).toBeVisible()
  await page.locator('.cmp-pill .cmp-go').click()
  await expect(page.locator('.cmp-card')).toBeVisible()

  // 混排了合规实采(9.2万)与公开基准预估(5.8万)：必须显示口径警告、且不标价格最优
  await expect(page.locator('.cmp-single-tip.warn')).toContainText('不同价格来源')
  await expect(page.locator('.cmp-card .best-tag', { hasText: '同口径最低' })).toHaveCount(0)
  // 金融便利度自动拉取并标出最高覆盖（现名「覆盖最高」，原「最便捷」）
  await expect(page.locator('.cmp-card')).toContainText('88 分')
  await expect(page.locator('.cmp-card .best-tag', { hasText: '覆盖最高' })).toHaveCount(1)
})

test('快捷反馈回执闭环：提交后返回 #ID，我的回执页可刷新查到已采纳状态', async ({ page }) => {
  let currentStatus = 'pending'
  await setupBaseMocks(page, async (route, path, method, json) => {
    if (path === '/api/poi/corrections' && method === 'POST') {
      return json({ id: 88, status: 'pending', ai_suggestion: '规则引擎建议通过', ai_source: 'rules' })
    }
    if (path === '/api/poi/corrections/88/status' && method === 'GET') {
      return json({
        id: 88, target_type: 'new_bank', poi_name: '招商银行(高新园支行)',
        field: '', status: currentStatus, created_at: '2026-11-27T06:00:00Z', reviewed_at: null,
      })
    }
    return false
  })

  await page.goto('/')
  await page.locator('.feedback-pill').click()
  await expect(page.locator('.qf-card')).toBeVisible()

  await page.locator('.qf-card input[required]').fill('招商银行(高新园支行)')
  await page.locator('.qf-card button[type="submit"]').click()

  // 立刻看到回执编号 #88 与待审核状态
  await expect(page.locator('.qf-receipt-ok')).toContainText('#88')
  await expect(page.locator('.qf-receipt-ok')).toContainText('待审核')

  // 模拟后台审核通过后，点开「我的回执」自动刷新状态为「已采纳」
  currentStatus = 'approved'
  await page.locator('.qf-tab', { hasText: '我的回执' }).click()
  await expect(page.locator('.qf-receipt-list')).toContainText('#88')
  await expect(page.locator('.qf-receipt-list')).toContainText('已采纳')
})
