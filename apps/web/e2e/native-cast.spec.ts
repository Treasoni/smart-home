import { expect, test, type Page } from '@playwright/test'

test.use({ viewport: { width: 390, height: 844 }, hasTouch: true })

const film = {
  id: 'library-fixture', kind: 'movie', title: '北岸样片', original: 'North Shore',
  year: '2025', genres: [], rating: null, overview: '', poster: null, backdrop: null,
}
const device = { id: 'fixture-device', name: '客厅电视' }
const local = '/api/cinema/play/fixture-ticket'
const receiver = '/api/cinema/receiver/fixture-receiver.mp4'
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
// One synthetic, silent WebM frame. The test never contacts a receiver.
const frame = Buffer.from('GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwH/////////FUmpZqAq17GDD0JATYCETGF2ZldBhExhdmZEiYhA7UwAAAAAABZUrmvMrgEAAAAAAABD14EBc8WIAAAAAAAAAAGcgQAitZyDdW5kiIEAhoVWX1ZQOIOBASPjg4Q7msoA4JSwgRC6gRCagQJVsIhVt4ECVbiBAh9DtnWp54IAAKOjgQAAgBACAJ0BKhAAEAAARwiFhYiFhIgCAgAMDWAA/v+rUIA=', 'base64')

type Failure = 'disabled' | 'devices' | 'connect' | 'airplay' | 'bad-link'
async function openMovie(page: Page, failure?: Failure) {
  const calls: { api: string; body: Record<string, unknown> }[] = []
  let phase = 'idle'
  let position = 0
  let paired = false
  await page.route('https://**', route => route.abort())
  await page.route('**/api/cinema/**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === local || path === receiver) return route.fulfill({ contentType: 'video/webm', body: frame })
    if (path.endsWith('/trending')) return route.fulfill({ json: { source: 'unconfigured', items: [] } })
    if (path.endsWith('/library')) return route.fulfill({ json: { status: 'found', items: [film], total: 1, next: null } })
    if (path.endsWith('/library/select')) return route.fulfill({ json: {
      status: 'found', items: [{ label: '正片', provider: 'Jellyfin', url: local, code: '' }],
    } })
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-cinema-action']).toBe('cast')
    expect(request.headers()['content-type']).toContain('application/json')
    const api = path.replace('/api/cinema/cast/', '')
    const body = request.postDataJSON()
    calls.push({ api, body })
    if (api === failure) return route.fulfill({ status: 503, json: { detail: 'private-receiver-error' } })
    switch (api) {
      case 'airplay':
        return route.fulfill({ json: { url: failure === 'bad-link' ? 'https://wrong.invalid/movie.mp4' : receiver } })
      case 'devices': {
        if (failure === 'disabled') return route.fulfill({ json: { enabled: false, devices: [] } })
        const initial = calls.filter(call => call.api === api).length === 1
        return route.fulfill({ json: { enabled: true, devices: initial && !failure ? [] : [device] } })
      }
      case 'connect':
        return route.fulfill({ json: { token: 'dlna-controller' } })
      case 'join':
        paired = true
        return route.fulfill({ json: { token: 'web-controller' } })
      case 'state':
        return route.fulfill({ json: {
          phase, position, duration: 90, online: true, title: film.title, label: '正片',
          ...(!paired && { device: device.name, resumed: false }),
        } })
      case 'command':
        if (body.action === 'load' || body.action === 'play') phase = 'playing'
        if (body.action === 'pause') phase = 'paused'
        if (body.action === 'seek') position = body.position
        if (body.action === 'stop') phase = 'idle'
        return route.fulfill({ json: { ok: true } })
      case 'close':
        return route.fulfill({ json: { ok: true } })
      default:
        throw new Error('Unexpected cinema request ' + path)
    }
  })
  await page.goto('/cinema')
  await button(page, '片库').tap()
  await button(page, '查看北岸样片详情').tap()
  await page.getByRole('button', { name: /正片/ }).tap()
  await expect.poll(() => page.locator('video').evaluate((el: HTMLVideoElement) => el.videoWidth)).toBe(16)
  return (api: string) => calls.filter(call => call.api === api).map(call => call.body)
}

test('手机按需刷新 DLNA 设备并投送，暂停、快进、继续、停止和断开', async ({ page }) => {
  const calls = await openMovie(page)
  expect(calls('devices')).toEqual([])
  await expect(button(page, 'AirPlay')).toHaveCount(0)
  await button(page, '投屏到电视').tap()
  await expect(page.getByText(/未发现设备/)).toBeVisible()
  await button(page, '刷新设备').tap()
  await button(page, device.name).tap()
  await expect(page.getByText('DLNA · ' + device.name)).toBeVisible()
  await expect(page.getByText(/电视不支持续播/)).toBeVisible()
  expect(calls('devices')).toEqual([{}, {}])
  expect(calls('connect')).toEqual([{ id: device.id }])
  await button(page, '暂停').tap()
  await expect(page.getByText('已暂停')).toBeVisible()
  await button(page, '快进 10 秒').tap()
  await expect(page.getByRole('slider', { name: '电视播放进度' })).toHaveValue('10')
  await button(page, '播放').tap()
  await expect(page.getByText('正在播放')).toBeVisible()
  await button(page, '停止播放').tap()
  await expect(page.getByText('等待选片')).toBeVisible()
  await button(page, '断开连接').tap()
  await expect(page.getByRole('textbox', { name: '电视配对码' })).toBeVisible()
  const token = 'dlna-controller'
  expect(calls('command')).toEqual([
    { token, action: 'load', title: film.title, label: '正片', url: local, position: expect.any(Number) },
    { token, action: 'pause' }, { token, action: 'seek', position: 10 },
    { token, action: 'play' }, { token, action: 'stop' },
  ])
  expect(calls('close')).toEqual([{ token }])
  expect(calls('airplay')).toEqual([])
})

for (const [failure, description, reason] of [
  ['devices', '设备发现失败', /无法查找 DLNA 设备/],
  ['connect', '连接失败', /连接或播放失败/],
  ['disabled', '未启用', /尚未启用 DLNA/],
] as const) {
  test('DLNA ' + description + '时仍能网页配对投送', async ({ page }) => {
    const calls = await openMovie(page, failure)
    await button(page, '投屏到电视').tap()
    if (failure === 'connect') await button(page, device.name).tap()
    await expect(page.getByText(reason)).toBeVisible()
    await expect(page.locator('body')).not.toContainText('private-receiver-error')
    await page.getByRole('textbox', { name: '电视配对码' }).fill('012345')
    await button(page, '配对并投屏').tap()
    await expect(page.getByText('正在播放')).toBeVisible()
    expect(calls('join')).toEqual([{ code: '012345' }])
    expect(calls('command')).toEqual([expect.objectContaining({ token: 'web-controller', action: 'load', url: local })])
  })
}

// Model the WebKit picker contract. Opening the system picker requires a user gesture.
async function webkit(page: Page) {
  await page.addInitScript(() => {
    let inClick = false
    window.addEventListener('click', event => { inClick = event.isTrusted }, true)
    window.addEventListener('click', () => { inClick = false })
    Object.defineProperties(HTMLVideoElement.prototype, {
      webkitCurrentPlaybackTargetIsWireless: { configurable: true, writable: true, value: false },
      webkitShowPlaybackTargetPicker: { value(this: HTMLVideoElement) {
        this.dataset.picker = inClick && navigator.userActivation.isActive ? 'gesture' : 'background'
      } },
    })
  })
}

test('WebKit 播放片库影片时使用接收端链接，点击 AirPlay 才选屏，跟随无线状态', async ({ page }) => {
  await webkit(page)
  const calls = await openMovie(page)
  const video = page.locator('video')
  const airplay = button(page, 'AirPlay')
  expect(calls('airplay')).toEqual([{ url: local }])
  await expect(video).toHaveAttribute('src', receiver)
  expect(await video.getAttribute('data-picker')).toBeNull()
  await airplay.tap()
  await expect(video).toHaveAttribute('data-picker', 'gesture')
  for (const wireless of [true, false]) {
    await video.evaluate((el, active) => {
      Object.assign(el, { webkitCurrentPlaybackTargetIsWireless: active })
      el.dispatchEvent(new Event('webkitcurrentplaybacktargetiswirelesschanged'))
    }, wireless)
    await expect(airplay).toHaveAttribute('aria-pressed', String(wireless))
  }
  // Switching protocols must not hand the AirPlay ticket to a different receiver.
  await button(page, '投屏到电视').tap()
  await expect(page.getByText(/未发现设备/)).toBeVisible()
  await button(page, '刷新设备').tap()
  await button(page, device.name).tap()
  await expect(page.getByText('正在播放')).toBeVisible()
  expect(calls('command')).toEqual([expect.objectContaining({ action: 'load', url: local })])
})

for (const failure of ['airplay', 'bad-link'] as const) {
  test('AirPlay ' + (failure === 'airplay' ? '签发失败' : '链接异常') + '保留本机播放', async ({ page }) => {
    await webkit(page)
    const calls = await openMovie(page, failure)
    expect(calls('airplay')).toEqual([{ url: local }])
    await expect(page.locator('video')).toHaveAttribute('src', local)
    await expect(page.getByText(/AirPlay 暂不可用/)).toBeVisible()
    await expect(button(page, 'AirPlay')).toBeDisabled()
    await expect(button(page, '投屏到电视')).toBeEnabled()
  })
}
