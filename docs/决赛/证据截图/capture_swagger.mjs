// 补拍评委指出的「缺明确接口调用实测证据」（初赛评语 T6/W6）——决赛·线上版。
// 在线上 Swagger UI 里真实展开 GET /api/poi/cities 并点 Execute，滚动到 Responses 区，
// 拍到 HTTP 200 + 真实 JSON 返回；另拍健康检查原始 JSON。
// 目标：线上服务器 http://47.120.71.87（不再用本地 Docker），接口数应为 60（11-29 B端选址轮后实测 60/66）。
//
// 依赖：playwright 装在 frontend/node_modules，从脚本所在 docs 目录解析不到，显式从 frontend 加载。
// 用法（在仓库根）：
//   cd frontend
//   node ../docs/决赛/证据截图/capture_swagger.mjs
//
// 可选环境变量：
//   POI_BASE   线上地址，默认 http://47.120.71.87
//   POI_TOKEN  评审/管理令牌（Swagger Authorize 用；不带也能看公开接口与 GET 200）
import { createRequire } from 'node:module'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const require = createRequire(path.resolve(process.cwd(), 'node_modules/'))
const { chromium } = require('playwright')

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const OUT = __dirname
const BASE = process.env.POI_BASE || 'http://47.120.71.87'
const TOKEN = process.env.POI_TOKEN || ''
const VIEWPORT = { width: 1600, height: 1000 }

const browser = await chromium.launch({ headless: true })
const page = await browser.newPage({ viewport: VIEWPORT })

await page.goto(`${BASE}/api/docs`, { wait_until: 'domcontentloaded', timeout: 45000 })
await page.waitForSelector('.swagger-ui .opblock', { timeout: 45000 })
await page.waitForTimeout(1500)

// 有令牌则注入 Swagger Authorize，让写接口也可见；失败不阻塞（公开接口照拍）
if (TOKEN) {
  try {
    await page.getByRole('button', { name: /Authorize/ }).click()
    await page.waitForTimeout(400)
    const input = page.locator('.auth-container input')
    await input.fill(TOKEN)
    await page.getByRole('button', { name: /Authorize/, exact: false }).last().click()
    await page.getByRole('button', { name: 'Close' }).click()
    await page.waitForTimeout(500)
    console.log('  已注入评审令牌')
  } catch (e) {
    console.log('  ! Authorize 注入失败（继续拍公开接口）:', String(e).slice(0, 120))
  }
}

// 截图 01：先滚动到 poi 组末尾，确保 /api/poi/cities 与 price-ref 接口可见（它们在列表下方）
try {
  const citiesBlock = page.locator('.swagger-ui .opblock').filter({ hasText: '/cities' }).first()
  await citiesBlock.scrollIntoViewIfNeeded()
  await page.waitForTimeout(400)
} catch (e) {
  console.log('  ! 滚动到 /cities 失败（按默认首屏拍）:', String(e).slice(0, 120))
}
await page.screenshot({ path: path.join(OUT, '接口实测_01_Swagger接口列表.png') })
console.log('  saved 接口实测_01_Swagger接口列表.png')

let target = null
for (const op of await page.locator('.swagger-ui .opblock').all()) {
  try {
    if ((await op.innerText()).includes('/cities')) { target = op; break }
  } catch { /* ignore */ }
}
if (target) {
  await target.locator('.opblock-summary').click()
  await page.waitForTimeout(400)
  try {
    await target.getByRole('button', { name: 'Try it out' }).click()
    await page.waitForTimeout(300)
    await target.getByRole('button', { name: 'Execute' }).click()
    await page.waitForTimeout(1500)
  } catch (e) {
    console.log('  ! Execute 异常:', String(e).slice(0, 120))
  }
  try {
    const responses = target.locator('.responses-wrapper')
    await responses.scrollIntoViewIfNeeded()
    await page.mouse.wheel(0, 220)
    await page.waitForTimeout(400)
  } catch (e) {
    console.log('  ! 滚动 Responses 失败:', String(e).slice(0, 120))
  }
  await page.screenshot({ path: path.join(OUT, '接口实测_02_Swagger执行返回200.png') })
  console.log('  saved 接口实测_02_Swagger执行返回200.png')
} else {
  console.log('  ! 未找到 /cities 接口块')
}

await page.goto(`${BASE}/api/health`, { wait_until: 'domcontentloaded', timeout: 30000 })
await page.waitForTimeout(600)
await page.screenshot({ path: path.join(OUT, '接口实测_03_健康检查JSON.png') })
console.log('  saved 接口实测_03_健康检查JSON.png')

await browser.close()
console.log(`Swagger 实测截图完成（BASE=${BASE}）`)
