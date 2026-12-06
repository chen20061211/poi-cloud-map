// UI 冒烟：一条主流程，验证「页面能起来 + 搜索框能搜 + 一句话查能回显理解结果」。
//
// 三个刻意的设计：
// 1. 所有 /api 响应在浏览器里拦掉（route mock），所以这条冒烟不需要后端、
//    不需要数据库、不需要高德 Key，在任何机器上都能跑，也不会往线上写日志；
// 2. 断开高德 Key 之后还能用——顺便验证「地图挂了搜索依旧可用」这个降级行为；
// 3. 断言「一次 Enter 只发一次请求」，这是批次 2 专门改掉的行为（不能按字符防抖
//    就去打大模型），一旦有人加回 setTimeout 自动查，这条会红。
import { expect, test } from '@playwright/test'

const ASK_PAYLOAD = {
  query: '南山区均价5万以下、2000年以后的小区',
  source: 'rules',
  degraded: false,
  fallback: false,
  interpreted: {
    intent: 'community',
    filters: { intent: 'community', district: '南山区', price_max: 50000, year_min: 2000 },
    chips: ['住宅小区', '南山区', '均价 ≤ 5.0万/㎡', '建成 ≥ 2000 年'],
    notes: [],
  },
  results: {
    total: 1,
    items: [{
      type: 'community', id: 1, name: '科苑花园', address: '科苑路2号',
      district: '南山区', lng: 113.95, lat: 22.52, avg_price: 48000,
      built_year: 2002, distance: null,
    }],
  },
  result_count: 1,
  latency_ms: 4,
}

test('地图页能起来，搜索与一句话查在主流程上可用', async ({ page }) => {
  const consoleErrors = []
  page.on('pageerror', (err) => consoleErrors.push(String(err)))

  let askCalls = 0
  // 主动拦截高德外网脚本，确保本机配了 VITE_AMAP_KEY 时同样确定性验证「地图挂了搜索依旧可用」
  await page.route(/webapi\.amap\.com/, (route) => route.abort())
  // 用一个函数式匹配器统一拦后端：通配符 `**/api/**` 会连前端源码 /src/api/poi.js
  // 一起拦掉，页面直接白屏——这类坑只有真跑一次浏览器才会暴露。
  await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
    const path = new URL(route.request().url()).pathname
    const json = (body) => route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
    })
    if (path === '/api/health') return json({ status: 'ok', version: '1.0.0', ai: 'rules' })
    if (path === '/api/poi/ask') {
      askCalls += 1
      return json(ASK_PAYLOAD)
    }
    if (path === '/api/poi/search') {
      return json({
        total: 1,
        items: [{
          type: 'bank', id: 2, name: '招商银行(科技园支行)', address: '科技园路1号',
          district: '南山区', lng: 113.94, lat: 22.53, score: 1, distance: 120,
        }],
      })
    }
    if (path === '/api/poi/map') return json({ banks: [], communities: [] })
    // 其余接口一律给空结果，避免任何未 mock 的请求把测试拖进超时
    return json({ total: 0, items: [], count: 0 })
  })

  await page.goto('/')

  // 1. 外壳：顶栏与搜索框都在（高德 Key 缺失时地图会报错，但界面不能白屏）
  await expect(page.getByRole('heading', { name: 'POI 云图' })).toBeVisible()
  const input = page.locator('.search-inp')
  await expect(input).toBeVisible()
  await expect(page.locator('.ask-toggle')).toHaveText('一句话查')

  // 2. 打开「一句话查」：开关文本、输入提示、按钮文案同步切换
  await page.locator('.ask-toggle').click()
  await expect(page.locator('.ask-toggle')).toHaveText('一句话·开')
  await expect(input).toHaveAttribute('placeholder', /说一句话/)
  await expect(page.locator('.search-btn')).toHaveText('解析')

  // 3. 一句话查主流程：Enter 提交 → 回显「系统听懂了什么」→ 列出一条结果
  await input.fill('南山区均价5万以下、2000年以后的小区')
  await input.press('Enter')
  await expect(page.locator('.ask-interp')).toBeVisible()
  await expect(page.locator('.ask-badge')).toHaveText('本地规则解析')
  await expect(page.locator('.ask-chip')).toHaveCount(4)
  await expect(page.locator('.ask-meta')).toContainText('共命中 1 条')
  await expect(page.locator('.search-item')).toHaveCount(1)
  await expect(page.locator('.search-item .s-name')).toHaveText('科苑花园')

  // 4. 一次 Enter 只能发一次请求（不能按字符防抖去打大模型）
  expect(askCalls).toBe(1)

  // 5. 改词就撤掉上一次的理解结果，避免「新问题配旧理解」
  await input.fill('南山区均价5万以下')
  await expect(page.locator('.ask-interp')).toBeHidden()

  // 6. 没有未捕获异常（普通 console.error 可能是高德脚本缺失，不计入）
  expect(consoleErrors).toEqual([])
})

test('样式表拆到 styles/mapview.css 后仍然生效（scoped src 不丢样式）', async ({ page }) => {
  await page.route(/webapi\.amap\.com/, (route) => route.abort())
  await page.route((url) => url.pathname.startsWith('/api/'), (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ status: 'ok', items: [], total: 0, banks: [], communities: [] }),
  }))
  await page.goto('/')
  // 这两条规则来自被搬走的样式表：display:flex 是布局本身，height:44px 是尺寸。
  // 如果 <style scoped src> 没生效，两个值都会退回浏览器默认（block / auto）。
  // 44px 是 12-06 视觉统一轮的高度（原 42px），断言跟着设计令牌走，不锁死旧值。
  const box = page.locator('.search-box')
  await expect(box).toBeVisible()
  expect(await box.evaluate((el) => getComputedStyle(el).display)).toBe('flex')
  expect(await box.evaluate((el) => getComputedStyle(el).height)).toBe('44px')
})
