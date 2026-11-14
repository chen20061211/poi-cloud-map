import { defineConfig, devices } from '@playwright/test'

// UI 冒烟配置：只跑 Chromium、只跑一条主流程，5 秒级完成。
// 不依赖真实后端：全部 /api 响应在测试里用 route 拦掉（见 tests-e2e/ui.spec.js），
// 因此这条冒烟在任何机器上都能跑，不会往线上库写 query_logs。
export default defineConfig({
  testDir: './tests-e2e',
  timeout: 30_000,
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
    // dev 模式下 vue 单文件组件才带源码定位；preview 需要先 build，冒烟没必要等
    command: 'npm run dev -- --port 5199 --strictPort',
    url: 'http://127.0.0.1:5199',
    reuseExistingServer: true,
    timeout: 60_000,
    stdout: 'ignore',
    stderr: 'pipe',
  },
})
