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
const python = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python'
const code = process.env.SETUP_TEST_CODE ??= randomUUID()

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
      url: 'http://127.0.0.1:18733/health',
      env: { SMART_HOME_E2E_HA_TOKEN: process.env.SMART_HOME_E2E_HA_TOKEN },
    },
    {
      cwd: '../api',
      command: python + ' -m uvicorn --app-dir ../../tests timing_api:app --host 127.0.0.1 --port ' + apiPort,
      url: api + '/api/health',
      env: {
        SMART_HOME_DB: join(tmpdir(), 'smart-home-e2e-' + randomUUID() + '.sqlite3'),
        CINEMA_SETUP: '1', CINEMA_BUNDLED: '1', CINEMA_PAIRING_CODE: code,
        CINEMA_SETUP_DIR: join(tmpdir(), 'smart-home-setup-' + randomUUID()),
        CINEMA_LAN_PASSWORD: '', CINEMA_LAN_IP: '', CINEMA_LAN_PORT: '8090', CINEMA_OPENLIST_PORT: '8444',
        TMDB_READ_TOKEN: '', JELLYFIN_URL: '', JELLYFIN_API_KEY: '', JELLYFIN_USER_ID: '',
        TVBOX_API_URL: '', PANSOU_URL: '', PANSOU_TOKEN: '',
        PAN115_COOKIE: '', PAN115_FOLDER_ID: '', QUARK_COOKIE: '', QUARK_FOLDER_ID: '',
        BAIDU_COOKIE: '', BAIDU_FOLDER_PATH: '',
        CINEMA_DAV_URL: '', CINEMA_DAV_USER: '', CINEMA_DAV_PASSWORD: '', CINEMA_MOUNT_ROOT: '',
        CINEMA_STREAM_ORIGIN: '', JELLYFIN_CREATE_LIBRARIES: 'false',
        CINEMA_DLNA_LOCATIONS: '', CINEMA_DLNA_INTERFACE: '', CINEMA_DLNA_ORIGIN: '',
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
