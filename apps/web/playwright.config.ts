import { defineConfig } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const preview = process.env.SMART_HOME_BASELINE === '1'
// Keep parallel worktree runs on different loopback ports.
const apiPort = Number(process.env.CINEMA_TEST_PORT ?? 18731)
if (!Number.isInteger(apiPort) || apiPort < 1024 || apiPort > 65534) throw new Error('Invalid CINEMA_TEST_PORT')
const api = 'http://127.0.0.1:' + apiPort
const baseURL = 'http://127.0.0.1:' + (apiPort + 1)
const haPort = Number(process.env.SMART_HOME_E2E_HA_PORT ?? 18733)
if (!Number.isInteger(haPort) || haPort < 1024 || haPort > 65535) throw new Error('Invalid SMART_HOME_E2E_HA_PORT')
const python = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python'

// Share a different test-only credential with the workers of each run.
process.env.SMART_HOME_E2E_PASSWORD ??= randomUUID()
process.env.SMART_HOME_E2E_HA_TOKEN ??= randomUUID()

export default defineConfig({
  testDir: './e2e',
  workers: 1,
  use: { baseURL, channel: process.env.BROWSER_CHANNEL || 'chrome' },
  webServer: [
    {
      cwd: '../api',
      command: python + ' ../../tests/ha_fixture.py',
      url: 'http://127.0.0.1:' + haPort + '/health',
      env: { SMART_HOME_E2E_HA_TOKEN: process.env.SMART_HOME_E2E_HA_TOKEN },
    },
    {
      cwd: '../api',
      command: python + ' -m uvicorn --app-dir ../../tests timing_api:app --host 127.0.0.1 --port ' + apiPort,
      url: api + '/api/health',
      env: {
        SMART_HOME_DB: join(tmpdir(), 'smart-home-e2e-' + randomUUID() + '.sqlite3'),
      },
    },
    {
      command: preview
        ? 'npm run build && npm exec -- vite preview --host 127.0.0.1 --port ' + (apiPort + 1) + ' --strictPort'
        : 'npm run dev -- --mode e2e --port ' + (apiPort + 1) + ' --strictPort',
      url: baseURL,
      env: { API_ORIGIN: api, SMART_HOME_E2E: '1' },
    },
  ],
})
