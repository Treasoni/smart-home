import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => ({
  // Tests run on their own port and must not share the developer's Vite lock.
  cacheDir: mode === 'e2e' ? 'node_modules/.vite-e2e' : undefined,
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    proxy: { '/api': process.env.API_ORIGIN || 'http://127.0.0.1:8000' },
  },
}))
