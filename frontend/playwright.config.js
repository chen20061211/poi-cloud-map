import { defineConfig, devices } from '@playwright/test'

// UI 冒烟配置：只跑 Chromium、只跑一条主流程，5 秒级完成。
// 不依赖真实后端：全部 /api 响应在测试里用 route 拦掉（见 tests-e2e/ui.spec.js），
// 因此这条冒烟在任何机器上都能跑，不会往线上库写 query_logs。
export default defineConfig({
  testDir: './tests-e2e',
  // 30s 在冷启动时不够：第一次 goto 要等 vite 现场编译整棵依赖树，机器一忙就顶到超时，
  // 表现成「page.goto: Test timeout」这种和断言完全无关的报错（真在 CI 里踩过一次）。
  timeout: 45_000,
  expect: { timeout: 8_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://127.0.0.1:5199',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    ...devices['Desktop Chrome'],
    viewport: { width: 1280, height: 800 },
  },
  webServer: {
    // 用「先 build 再 preview」而不是 dev server：dev 模式按需编译整棵依赖树，
    // 冷启动时单次 goto 能顶到 40s+，CI 里会随机把某条用例拖成「page.goto 超时」
    // （踩过两次，失败用例每次都不一样）。preview 服务的是构建产物，每次加载都在百毫秒级，
    // 也顺带证明「e2e 跑的就是要交付的那份代码」。
    command: 'npm run build && npm run preview -- --port 5199 --strictPort',
    url: 'http://127.0.0.1:5199',
    // 必须每次起一个新的 preview：reuseExistingServer 会「只要 5199 有东西在听就复用」，
    // 而本机可能残留一个 `npm run dev`（开发服务器按需编译整棵依赖树），
    // 于是 e2e 实际跑在 dev 上、单次 goto 顶到 45s 超时——这正是之前两次
    // 「随机某条用例 page.goto 超时」的真根因。端口被占时宁可报错，
    // 也不要悄悄测到一份「不是本次构建产物」的旧服务。
    reuseExistingServer: false,
    timeout: 90_000,
    stdout: 'ignore',
    stderr: 'pipe',
  },
})
