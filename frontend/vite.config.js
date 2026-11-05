import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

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
        // 本地开发直接走线上后端（服务器已部署）；若本地起后端则改回 http://localhost:8000
        target: 'http://47.120.71.87',
        changeOrigin: true,
      },
    },
  },
})
