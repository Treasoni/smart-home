import { defineConfig } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const api = 'http://127.0.0.1:18731'
const baseURL = 'http://127.0.0.1:18732'
const python = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python'

export default defineConfig({
  testDir: './e2e',
  workers: 1,
  use: { baseURL, channel: process.env.BROWSER_CHANNEL || 'chrome' },
  webServer: [
    {
      cwd: '../api',
      command: python + ' -m uvicorn app.main:app --host 127.0.0.1 --port 18731',
      url: api + '/api/health',
      env: {
        SMART_HOME_DB: join(tmpdir(), 'smart-home-e2e-' + randomUUID() + '.sqlite3'),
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
      command: 'npm run dev -- --mode e2e --port 18732 --strictPort',
      url: baseURL,
      env: { API_ORIGIN: api },
    },
  ],
})
