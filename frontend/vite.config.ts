import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 本地开发：5173 端口，/api 代理到 FastAPI 8000；
// 生产/容器：FastAPI 直接托管 dist（见 backend/app/main.py 与 Dockerfile）。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    host: '0.0.0.0',
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
    },
  },
  build: { outDir: 'dist', chunkSizeWarningLimit: 2000 },
})
