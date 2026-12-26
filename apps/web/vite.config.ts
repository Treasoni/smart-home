import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  build: { license: { fileName: 'licenses.md' } },
  // Keep the test server's dependencies and lock separate from the local preview.
  cacheDir: process.env.SMART_HOME_E2E === '1' ? 'node_modules/.vite-e2e' : undefined,
  server: {
    host: '127.0.0.1',
    // The API compares browser Origin with Host, including the Web port.
    proxy: {
      '/api': { target: process.env.API_ORIGIN || 'http://127.0.0.1:8000', changeOrigin: false },
    },
  },
})
