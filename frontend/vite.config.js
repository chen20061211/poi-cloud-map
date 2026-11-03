import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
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
