import { expect, test, type Page } from '@playwright/test'

test.use({ viewport: { width: 320, height: 780 }, hasTouch: true })

const film = { id: 'tv-123', title: '北岸样片', original: 'North Shore', kind: 'tv', year: '2025',
  genres: [], rating: null, overview: '', poster: null, backdrop: null }
const device = { id: 'fixture-device', name: '客厅电视' }
const token = 'dlna.fixture-token'
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })

async function openMovie(page: Page, airplay = false, backup = false) {
  const state = {
    calls: [] as { api: string; body: Record<string, unknown> }[],
    enabled: true, status: 200, phase: 'playing', seconds: 37, expired: false,
  }
  // Simulate Safari's picker and media time without sending any network request to a renderer.
  await page.addInitScript(safari => {
    const proto = HTMLVideoElement.prototype
    Object.defineProperties(proto, {
      duration: { get: () => 120 },
      currentTime: { get() { return Number(this.dataset.time ?? 15) }, set(value) { this.dataset.time = value } },
      src: { get() { return this.dataset.source }, set(value) {
        this.dataset.source = value
        queueMicrotask(() => this.dispatchEvent(new Event('loadedmetadata')))
      } },
    })
    proto.play = async function () { this.dataset.local = 'playing'; this.dispatchEvent(new Event('playing')) }
    proto.pause = function () { this.dataset.local = 'paused'; this.dispatchEvent(new Event('pause')) }
    proto.load = function () {}
    if (!safari) return
    proto.canPlayType = () => 'probably'
    Object.defineProperty(proto, 'webkitShowPlaybackTargetPicker', {
      value() {
        if (this.dataset.reject) throw new Error('unavailable')
        this.webkitCurrentPlaybackTargetIsWireless = !this.webkitCurrentPlaybackTargetIsWireless
        this.dispatchEvent(new Event('webkitcurrentplaybacktargetiswirelesschanged'))
      },
    })
  }, airplay)
  const items = [1, 2].map(n => ({
    label: '北岸样片 · 第' + n + '集', provider: '片源 1', quality: 1080,
    url: 'https://video.example.org/episode' + n + (airplay ? '.m3u8' : '.mp4') + '?signature=fixture',
  }))
  if (backup) items.push({ ...items[0], provider: '片源 2', url: 'https://video.example.org/backup1.mp4' })
  await page.route('https://**', route => route.abort())
  await page.route('**/cinema', async route => {
    const response = await route.fetch()
    const marker = airplay ? '<html data-fnos ' : '<html data-fnos data-cinema-lan '
    await route.fulfill({ response, body: (await response.text()).replace('<html ', marker) })
  })
  await page.route('**/api/**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.endsWith('/requests')) return route.fulfill({ json: { wall_only: true, items: [], follows: [] } })
    if (path.endsWith('/trending')) return route.fulfill({ json: { source: 'collection', items: [film] } })
    if (path.endsWith('/availability')) return route.fulfill({ json: { mode: 'wall', configured: true,
      results: [{ status: 'missing', reason: '', entry: 'none', episodes: [] }] } })
    if (path.endsWith('/online')) return route.fulfill({ json: { status: 'found', items } })
    expect(path).toMatch(/^\/api\/cinema\/cast\/(devices|connect|command|close|state)$/)
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-cinema-action']).toBe('cast')
    const api = path.split('/').pop()!
    const body = request.postDataJSON()
    state.calls.push({ api, body })
    if (api === 'devices') return route.fulfill({ json: { enabled: state.enabled, devices: [device] } })
    if (api === 'connect') {
      expect(body).toEqual({ id: device.id })
      return route.fulfill({ json: { token } })
    }
    expect(body.token).toBe(token)
    if (api === 'state') {
      if (state.expired) return route.fulfill({ status: 410 })
      return route.fulfill({ json: {
        phase: state.phase, online: true, title: film.title, label: items[0].label, position: state.seconds, duration: 120,
      } })
    }
    if (api === 'command') {
      if (state.status !== 200) return route.fulfill({ status: state.status })
      if (body.action === 'pause') state.phase = 'paused'
      if (body.action === 'play' || body.action === 'load') state.phase = 'playing'
      if (body.action === 'seek') state.seconds = body.position
    }
    return route.fulfill({ json: { ok: true } })
  })
  await page.goto('/cinema')
  await button(page, '在线观影').click()
  await button(page, '查看北岸样片详情').first().click()
  await button(page, '播放 ' + items[0].label).click()
  const video = page.getByRole('dialog').locator('video')
  await expect(video).toHaveAttribute('data-local', 'playing')
  expect(state.calls).toEqual([])
  return { state, items, video }
}

test('家庭端按需发现 DLNA，沿用原始地址、进度和电视，遥控、切集与停播', async ({ page }) => {
  const { state, video, items } = await openMovie(page)
  await expect(button(page, 'AirPlay')).toHaveCount(0)
  await button(page, 'DLNA 投屏').click()
  await button(page, device.name).click()
  const slider = page.getByLabel('电视播放进度')
  await expect(slider).toHaveValue('37')
  await expect(video).toHaveAttribute('data-local', 'paused')
  await expect(video).toBeHidden()
  expect(state.calls[2]).toEqual({ api: 'command', body: {
    token, action: 'load', position: 15, title: film.title, label: items[0].label, url: items[0].url,
  } })
  expect(await page.locator('.fo-cast').evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy()
  await button(page, '暂停').click()
  await expect(page.getByText('已暂停', { exact: true })).toBeVisible()
  await button(page, '播放').click()
  await expect(page.getByText('正在播放', { exact: true })).toBeVisible()
  await button(page, '快进 10 秒').click()
  await expect(slider).toHaveValue('47')
  const history = await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))
  expect(history).toContain('47')
  expect(history).not.toContain(token)
  expect(history).not.toContain('signature=fixture')
  await button(page, '下一集').click()
  await expect.poll(() => state.calls.filter(c => c.body.action === 'load').map(c => c.body.url))
    .toEqual(items.map(item => item.url))
  expect(state.calls.filter(c => c.api === 'connect')).toHaveLength(1)
  await button(page, '停止播放').click()
  await expect(video).toBeVisible()
  await expect(video).toHaveAttribute('data-time', '47')
  await expect(video).not.toHaveAttribute('data-local', 'playing')
  await expect.poll(() => state.calls.at(-1)?.api).toBe('close')
  expect(state.calls.some(c => c.body.action === 'stop')).toBeTruthy()
})

test('发现关闭或投屏地址过期时本机继续播放，重新连接后关闭播放器只解绑', async ({ page }) => {
  const { state, video } = await openMovie(page)
  state.enabled = false
  await button(page, 'DLNA 投屏').click()
  await expect(page.getByText(/尚未启用 DLNA/)).toBeVisible()
  state.enabled = true
  state.status = 422
  await button(page, '刷新设备').click()
  await button(page, device.name).click()
  await expect(page.getByRole('alert')).toContainText('请重新搜索片源')
  await expect(video).toHaveAttribute('data-local', 'playing')
  state.status = 200
  await button(page, device.name).click()
  await expect(page.getByLabel('电视播放进度')).toHaveValue('37')
  await button(page, '断开连接').click()
  await expect(video).toHaveAttribute('data-time', '37')
  await button(page, 'DLNA 投屏').click()
  await button(page, device.name).click()
  await expect(page.getByLabel('电视播放进度')).toBeVisible()
  await button(page, '关闭播放器').click()
  await expect.poll(() => state.calls.filter(c => c.api === 'close').length).toBe(3)
  expect(state.calls.some(c => c.body.action === 'stop')).toBeFalsy()
})

test('电视切换到其他影片后解除本机控制，不再发送指令', async ({ page }) => {
  const { state, video } = await openMovie(page)
  state.expired = true
  await button(page, 'DLNA 投屏').click()
  await button(page, device.name).click()
  await expect(page.getByRole('alert')).toContainText('连接已失效')
  await expect(video).toBeVisible()
  expect(state.calls.filter(c => c.api === 'command')).toHaveLength(1)
})

test('管理端 Safari 使用原生 HLS 和系统 AirPlay，不向服务端申请票据', async ({ page }) => {
  const { state, items, video } = await openMovie(page, true)
  await expect(video).toHaveAttribute('data-source', items[0].url)
  await button(page, 'AirPlay').click()
  await expect(button(page, 'AirPlay 投屏中')).toHaveAttribute('aria-pressed', 'true')
  await expect(button(page, 'DLNA 投屏')).toBeDisabled()
  await button(page, 'AirPlay 投屏中').click()
  await expect(button(page, 'AirPlay')).toHaveAttribute('aria-pressed', 'false')
  await video.evaluate(element => element.setAttribute('data-reject', '1'))
  await button(page, 'AirPlay').click()
  await expect(page.getByRole('alert')).toContainText('无法打开 AirPlay')
  expect(state.calls).toEqual([])
})

test('电视明确报告播放失败时，同一设备自动改用同集的备选线路并保持进度', async ({ page }) => {
  const { state, items } = await openMovie(page, false, true)
  await button(page, 'DLNA 投屏').click()
  await button(page, device.name).click()
  await expect(page.getByLabel('电视播放进度')).toHaveValue('37')
  state.phase = 'error'
  await button(page, '快进 10 秒').click()
  await expect.poll(() => state.calls.filter(c => c.body.action === 'load').map(c => c.body.url))
    .toEqual([items[0].url, items[2].url])
  expect(state.calls.filter(c => c.body.action === 'load').at(-1)?.body.position).toBe(37)
  expect(state.calls.filter(c => c.api === 'connect')).toHaveLength(1)
  await expect(page.getByText(/已自动换源/)).toBeVisible()
})
