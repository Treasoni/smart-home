import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => ({
  // Tests run on their own port and must not share the developer's Vite lock.
  cacheDir: mode === 'e2e' ? 'node_modules/.vite-e2e' : undefined,
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    // Preserve the browser's host and port for same-origin checks on drive writes.
    proxy: { '/api': { target: process.env.API_ORIGIN || 'http://127.0.0.1:8000', changeOrigin: false } },
  },
}))
