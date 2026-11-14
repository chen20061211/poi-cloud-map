// 错误文案 e2e：后端返回 429 / 502 / 连不上时，用户看到的必须是中文可操作提示，
// 而不是 axios 原样的 "Request failed with status code 429"。
//
// 这一条守的是「现场演示最容易翻车的时刻」：限流触发、后端没起、网关超时。
// 之前 15 处直接拼 e.message，现场只会看到一行英文，评委会以为是前端崩了。
import { expect, test } from '@playwright/test'

// 只注册路由，不导航——导航由每个用例显式做一次。
// 为什么拆开：Playwright 是「后注册的路由优先」，需要「先 mock 全部、再单独 abort search」
// 的次序；以前靠「先 goto 一次、注册 abort、再 goto 一次」来凑这个次序，
// 三次页面加载叠在一起，机器一慢第 2 次 goto 就会 30s 超时（真踩过一次）。
async function mockRoutes(page, hander) {
  await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
    const path = new URL(route.request().url()).pathname
    const body = hander(path)
    if (body) {
      return route.fulfill({
        status: body.status,
        contentType: 'application/json',
        body: JSON.stringify(body.body),
      })
    }
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'ok', version: '1.0.0', ai: 'rules', items: [], total: 0, banks: [], communities: [] }),
    })
  })
}

async function gotoMap(page) {
  await page.goto('/', { waitUntil: 'domcontentloaded' })
  await expect(page.locator('.map-view')).toBeVisible()
}

test('一句话查被限流（429）：显示后端的中文原因，而不是 axios 英文', async ({ page }) => {
  await mockRoutes(page, (path) => (path === '/api/poi/ask'
    ? { status: 429, body: { detail: '提问过于频繁，请 12 秒后再试（限流 30 次/分钟）' } }
    : null))
  await gotoMap(page)

  await page.locator('.ask-toggle').click()
  const input = page.locator('.search-inp')
  await input.fill('南山区均价5万以下的小区')
  await input.press('Enter')

  const err = page.locator('.search-drop .search-empty')
  await expect(err).toBeVisible()
  await expect(err).toContainText('提问过于频繁，请 12 秒后再试（限流 30 次/分钟）')
  await expect(err).not.toContainText('Request failed')
})

test('搜索遇到网关错误（502）：翻译成中文并给出可执行动作', async ({ page }) => {
  await mockRoutes(page, (path) => (path === '/api/poi/search'
    ? { status: 502, body: { detail: '' } }
    : null))
  await gotoMap(page)

  const input = page.locator('.search-inp')
  await input.fill('招商银行')
  await input.press('Enter')

  const err = page.locator('.search-drop .search-empty')
  await expect(err).toBeVisible()
  await expect(err).toContainText('网关无法连接后端服务')
  await expect(err).not.toContainText('Request failed')
})

test('后端连不上（网络错误）：提示无法连接，而不是空白下拉', async ({ page }) => {
  // 先 mock 全部接口，再注册 search 的 abort：后注册优先，所以只有搜索被拒，其余照常返回
  await mockRoutes(page, () => null)
  await page.route((url) => url.pathname.startsWith('/api/poi/search'), (route) => route.abort('connectionrefused'))
  await gotoMap(page)

  const input = page.locator('.search-inp')
  await input.fill('招商银行')
  await input.press('Enter')

  const err = page.locator('.search-drop .search-empty')
  await expect(err).toBeVisible()
  await expect(err).toContainText('无法连接后端服务')
})
