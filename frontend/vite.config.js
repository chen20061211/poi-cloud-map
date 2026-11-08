import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 开发代理目标：默认指向本地后端 http://localhost:8000。
// 需要联调线上后端时，可显式设置 VITE_API_PROXY_TARGET（例如 http://x.x.x.x）。
// 风险提示：把写操作（抓取 / 纠错审核 / 提交纠错等 POST/PUT/PATCH/DELETE）
// 代理到线上会直接改动线上数据库，还可能触发真实抓取任务、消耗高德配额，
// 请务必确认目标环境后再设置，切勿在演示环境误指向生产地址。
const proxyTarget = process.env.VITE_API_PROXY_TARGET || 'http://localhost:8000'

export default defineConfig({
  plugins: [vue()],
  build: {
    // 代码分包：把三方库拆成独立 vendor chunk，业务代码与库代码分离。
    // 库版本几乎不变，可被浏览器长期缓存；业务代码更新时无需重新下载库。
    rollupOptions: {
      output: {
        manualChunks: {
          vue: ['vue'],
          vendor: ['axios', 'supercluster'],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: proxyTarget,
        changeOrigin: true,
      },
    },
  },
})
