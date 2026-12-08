import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The dev server proxies /api to the FastAPI backend, so `npm run dev` and
// `flightdebrief serve` can run side by side with hot reload.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.FLIGHTDEBRIEF_API ?? 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    // Served by the backend from frontend/dist.
    outDir: 'dist',
    sourcemap: true,
  },
})
