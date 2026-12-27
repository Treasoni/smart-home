import { expect, test, type Page } from '@playwright/test'
import { spawn, type ChildProcess } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { once } from 'node:events'
import { unlink } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

// One minute of silent 16×16 VP8 black frames. Each cluster starts one second later.
const header = Buffer.from('GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwH/////////FUmpZqAq17GDD0JATYCETGF2ZldBhExhdmZEiYhA7UwAAAAAABZUrmvMrgEAAAAAAABD14EBc8WIAAAAAAAAAAGcgQAitZyDdW5kiIEAhoVWX1ZQOIOBASPjg4Q7msoA4JSwgRC6gRCagQJVsIhVt4ECVbiBAg==', 'base64')
const video = Buffer.concat([header, ...Array.from({ length: 60 }, (_, second) => {
  const frame = Buffer.from('H0O2dannggAAo6OBAACAEAIAnQEqEAAQAABHCIWFiIWEiAICAAwNYAD+/6tQgA==', 'base64')
  frame.writeUInt16BE(second * 1000, 7)
  return frame
})])
const movie = { Id: 'a'.repeat(32), Type: 'Movie', Name: '北岸样片', ProductionYear: 2025 }
const show = { Id: 'b'.repeat(32), Type: 'Series', Name: '星海样剧', ProductionYear: 2025 }
const episodes = [1, 2].map(n => ({
  Id: String(n).repeat(32), Type: 'Episode', SeriesId: show.Id, ParentIndexNumber: 1, IndexNumber: n,
}))
const streams: string[] = []
const fixture = createServer((req, res) => {
  const url = new URL(req.url!, 'http://localhost')
  if (url.pathname === '/Items' || url.pathname === '/Shows/' + show.Id + '/Episodes') {
    const items = url.pathname === '/Items' ? [movie, show].filter(item =>
      (!url.searchParams.has('ids') || item.Id === url.searchParams.get('ids'))
      && item.Name.includes(url.searchParams.get('searchTerm') ?? '')) : episodes
    res.writeHead(200, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify({ Items: items, TotalRecordCount: items.length }))
  } else if ([movie, ...episodes].some(item => url.pathname === '/Videos/' + item.Id + '/stream')) {
    streams.push(url.pathname)
    const range = req.headers.range?.match(/^bytes=(\d+)-(\d*)$/)
    const from = range ? Number(range[1]) : 0
    const to = range?.[2] ? Math.min(Number(range[2]), video.length - 1) : video.length - 1
    if (range) res.setHeader('Content-Range', 'bytes ' + from + '-' + to + '/' + video.length)
    res.writeHead(range ? 206 : 200, {
      'Content-Type': 'video/webm', 'Content-Length': to - from + 1, 'Accept-Ranges': 'bytes',
    })
    res.end(video.subarray(from, to + 1))
  } else {
    res.writeHead(404).end()
  }
})

// Keep real library tickets, pairing, command validation and sync isolated from other specs.
const db = join(tmpdir(), 'smart-home-tv-' + randomUUID() + '.sqlite3')
let backend: ChildProcess
let origin: string
test.beforeAll(async () => {
  fixture.listen(0, '127.0.0.1')
  await once(fixture, 'listening')
  const address = fixture.address()
  if (!address || typeof address === 'string') throw new Error('Missing test port')
  const python = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python'
  backend = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '0', '--no-access-log'], {
    cwd: fileURLToPath(new URL('../../api/', import.meta.url)),
    env: {
      PATH: process.env.PATH, SystemRoot: process.env.SystemRoot, SMART_HOME_DB: db,
      JELLYFIN_URL: 'http://127.0.0.1:' + address.port, JELLYFIN_API_KEY: 'fixture-key',
    },
  })
  origin = await new Promise<string>((resolve, reject) => {
    let startup = ''
    backend.once('error', reject)
    backend.once('exit', () => reject(new Error(startup)))
    backend.stderr!.on('data', chunk => {
      startup += chunk.toString()
      const url = startup.match(/http:\/\/127\.0\.0\.1:\d+/)
      if (url) resolve(url[0])
    })
  })
})

test.afterAll(async () => {
  if (backend?.pid && backend.exitCode === null && !backend.signalCode) {
    const done = once(backend, 'exit')
    backend.kill()
    await done
  }
  fixture.close()
  await unlink(db).catch(error => { if (error.code !== 'ENOENT') throw error })
})

async function connect(page: Page, path: string) {
  await page.route('**/api/cinema/**', async route => {
    const request = route.request()
    const url = new URL(request.url())
    const response = await route.fetch({
      url: origin + url.pathname + url.search, headers: { ...request.headers(), origin, host: new URL(origin).host },
    })
    await route.fulfill({ response })
  })
  await page.goto(path)
}

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const player = (page: Page) => page.locator('video[aria-label="电视播放器"]')
async function playing(page: Page) {
  await expect(player(page)).toBeVisible()
  await expect.poll(() => player(page).evaluate((el: HTMLVideoElement) =>
    !el.paused && el.videoWidth === 16 && el.currentTime > 0)).toBe(true)
}

test('未配对时手机独立搜索和播放，配对后电视接续当前进度', async ({ page, browser, baseURL }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await connect(page, '/cinema')
  await button(page, '片库').click()
  await expect(button(page, '查看星海样剧详情')).toBeVisible()
  await page.getByRole('searchbox').fill('北岸')
  await expect(button(page, '查看星海样剧详情')).toHaveCount(0)
  await button(page, '查看北岸样片详情').click()
  await page.getByRole('button', { name: /正片/ }).click()
  const local = page.locator('video')
  await expect.poll(() => local.evaluate((el: HTMLVideoElement) =>
    !el.paused && el.currentTime > 0 && el.duration > 50)).toBe(true)
  const tv = await browser.newPage({ baseURL })
  try {
    await connect(tv, '/cinema/tv')
    await button(tv, '手机投屏').click()
    const code = tv.getByLabel('电视配对码')
    await expect(code).toHaveText(/^\d{6}$/)
    await local.evaluate((el: HTMLVideoElement) => { el.currentTime = 12 })
    await expect.poll(() => local.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeGreaterThan(12)
    await button(page, '投屏到电视').click()
    await page.getByRole('textbox', { name: '电视配对码' }).fill(await code.innerText())
    await button(page, '配对并投屏').click()
    await playing(tv)
    const position = await local.evaluate((el: HTMLVideoElement) => el.paused ? el.currentTime : 0)
    expect(position).toBeGreaterThan(12)
    const resume = () => player(tv).evaluate((el: HTMLVideoElement) => el.currentTime)
    await expect.poll(resume).toBeGreaterThanOrEqual(position - 0.25)
    expect(await resume()).toBeLessThan(position + 5)
    await button(page, '断开连接').click()
  } finally {
    await tv.close()
  }
})

test('电视方向键移动焦点，独立浏览片库并选择第二集', async ({ page }) => {
  await connect(page, '/cinema/tv')
  const details = button(page, '影片详情')
  await expect(details).toBeFocused()
  await page.keyboard.press('ArrowUp')
  const library = button(page, '家庭片库')
  for (let i = 0; i < 3 && !await library.evaluate(el => el === document.activeElement); i++) {
    await page.keyboard.press('ArrowRight')
  }
  await expect(library).toBeFocused()
  await page.keyboard.press('Enter')
  const title = button(page, '查看星海样剧详情')
  await expect(title).toBeVisible()
  await page.keyboard.press('ArrowDown')
  if (await details.evaluate(el => el === document.activeElement)) await page.keyboard.press('ArrowDown')
  if (await button(page, '查看北岸样片详情').evaluate(el => el === document.activeElement)) {
    await page.keyboard.press('ArrowRight')
  }
  await expect(title).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: /第 1 集/ })).toBeFocused()
  const second = page.getByRole('button', { name: /第 2 集/ })
  await page.keyboard.press('ArrowDown')
  await expect(second).toBeFocused()
  await page.keyboard.press('Enter')
  await playing(page)
  expect(streams.at(-1)).toBe('/Videos/' + episodes[1].Id + '/stream')
  await page.keyboard.press('Escape')
  await expect(player(page)).not.toBeVisible()
  await expect(second).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(title).toBeFocused()
})

test('电视拒绝自动播放时可用确定键恢复，浏览器返回键退出播放器', async ({ page }) => {
  await page.addInitScript(() => {
    const play = HTMLMediaElement.prototype.play
    HTMLMediaElement.prototype.play = function () {
      HTMLMediaElement.prototype.play = play
      return Promise.reject(new DOMException('Confirmation required', 'NotAllowedError'))
    }
  })
  await connect(page, '/cinema/tv')
  await button(page, '家庭片库').click()
  await button(page, '查看北岸样片详情').click()
  const play = page.getByRole('button', { name: /正片/ })
  await play.click()
  await expect(page.getByText('按确定开始播放')).toBeVisible()
  await page.keyboard.press('Enter')
  await playing(page)
  await page.keyboard.press('ArrowRight')
  await expect.poll(() => player(page).evaluate((el: HTMLVideoElement) => el.currentTime)).toBeGreaterThan(9)
  await page.goBack()
  await expect(play).toBeFocused()
  await expect(player(page)).not.toBeVisible()
})

test('手机投送到独立电视会话，遥控暂停、继续、停止，断开后电视继续播放', async ({ page: tv, browser, baseURL }) => {
  test.setTimeout(45000)
  const phone = await browser.newPage({ baseURL, viewport: { width: 390, height: 844 }, hasTouch: true })
  try {
    await Promise.all([connect(tv, '/cinema/tv'), connect(phone, '/cinema')])
    await button(tv, '手机投屏').click()
    const code = tv.getByLabel('电视配对码')
    await expect(code).toHaveText(/^\d{6}$/)
    await button(phone, '连接电视').tap()
    await phone.getByRole('textbox', { name: '电视配对码' }).fill(await code.innerText())
    await button(phone, '配对').tap()
    await expect(button(tv, '手机已连接')).toBeVisible()
    await button(phone, '关闭投屏面板').tap()
    await button(phone, '片库').tap()
    await button(phone, '查看北岸样片详情').tap()
    const send = phone.getByRole('button', { name: /正片/ })
    await send.tap()
    await playing(tv)
    expect(streams.at(-1)).toBe('/Videos/' + movie.Id + '/stream')
    await expect(phone.locator('video')).toHaveCount(0)
    await button(phone, '暂停').tap()
    await expect.poll(() => player(tv).evaluate((el: HTMLVideoElement) => el.paused)).toBe(true)
    await button(phone, '播放').tap()
    await playing(tv)
    await button(phone, '停止播放').tap()
    await expect(player(tv)).not.toBeVisible()
    await expect(button(tv, '手机已连接')).toBeFocused()
    await expect(phone.getByText('等待选片')).toBeVisible()
    await button(phone, '关闭投屏面板').tap()
    await send.tap()
    await playing(tv)
    await button(phone, '断开连接').tap()
    await expect(phone.getByRole('textbox', { name: '电视配对码' })).toBeVisible()
    await expect(tv.locator('header button').filter({ hasText: '手机投屏' })).toHaveCount(1)
    const time = () => player(tv).evaluate((el: HTMLVideoElement) => el.currentTime)
    const before = await time()
    await expect.poll(time).toBeGreaterThan(before)
  } finally {
    await phone.close()
  }
})
