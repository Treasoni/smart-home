import { expect, test, type Page } from '@playwright/test'

const film = { title: '星路', original: 'Star Path', year: '2025' }
const skipped = { status: 'skipped', items: [] }
const error = { status: 'error', items: [] }
const found = (...items: ReturnType<typeof choice>[]) => ({ status: 'found', items })
const choice = (label: string, url: string, provider = '', code = '') => ({ label, url, provider, code })
const resolveUrl = '**/api/cinema/resolve'

async function openFilm(page: Page, kind = 'movie') {
  const item = { ...film, kind, id: kind + '-42', genres: [], rating: 8, overview: '', poster: null, backdrop: null }
  await page.route('**/api/cinema/trending', route => route.fulfill({ json: { source: 'tmdb', items: [item] } }))
  await page.goto('/cinema')
  await page.getByRole('button', { name: '查看星路详情' }).click()
  return page.getByRole('dialog')
}

test.beforeEach(async ({ page }) => {
  await page.route('https://**', route => route.abort())
})

test('片库命中后按需选集，播放同源视频，关闭详情释放播放器', async ({ page }) => {
  // Locally generated silent 16x16 WebM frame for an actual decode, without a media server.
  const frame = Buffer.from('GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwH/////////EU2bdKtNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIG7TbuMU6uEElTDZ1OsggEM7AEAAAAAAABoAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmlSrXsYMPQkBNgIRMYXZmV0GETGF2ZhZUrmvMrgEAAAAAAABD14EBc8WIAAAAAAAAAAGcgQAitZyDdW5kiIEAhoVWX1ZQOIOBASPjg4QCYloA4JSwgRC6gRCagQJVsIhVt4ECVbiBAhJUw2esc3OpY8CLY8WIAAAAAAAAAAFnyJhFo4dFTkNPREVSRIeLTGF2YyBsaWJ2cHgfQ7Z1qOeBAKOjgQAAgBACAJ0BKhAAEAAARwiFhYiFhIgCAgAMDWAA/v+rUIA=', 'base64')
  const library = found(choice('第 1 集', '/api/cinema/play/one'), choice('第 2 集', '/api/cinema/play/two'))
  const requests: unknown[] = []
  const streams: string[] = []
  await page.route(resolveUrl, route => {
    requests.push(route.request().postDataJSON())
    return route.fulfill({ json: { library, online: skipped, drives: skipped } })
  })
  await page.route('**/api/cinema/play/**', route => {
    streams.push(new URL(route.request().url()).pathname)
    return route.fulfill({ contentType: 'video/webm', body: frame })
  })
  const dialog = await openFilm(page, 'tv')
  const second = dialog.getByRole('button', { name: /第 2 集/ })
  await expect(second).toBeVisible()
  expect(requests).toEqual([{ ...film, kind: 'tv', tmdb_id: 42 }])
  expect(streams).toEqual([])
  await expect(dialog.getByRole('region', { name: '在线影视' })).toHaveCount(0)
  await second.click()
  const video = dialog.locator('video')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.videoWidth)).toBe(16)
  expect(streams[0]).toBe('/api/cinema/play/two')
  await dialog.getByRole('button', { name: /第 1 集/ }).click()
  await expect(video).toHaveAttribute('src', '/api/cinema/play/one')
  const handle = await video.elementHandle()
  await dialog.getByRole('button', { name: '关闭详情' }).click()
  await expect(dialog).toHaveCount(0)
  await expect.poll(() => handle.evaluate(el => (el as HTMLVideoElement).paused && !el.getAttribute('src'))).toBe(true)
})

test('窄屏显示在线和网盘结果，直链按需加载，失败后可以关闭', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 740 })
  const online = found(
    choice('高清', 'https://media.invalid/film.mp4?signature=private'),
    choice('网页', 'https://media.invalid/watch'),
    choice('非法链接', 'javascript:alert(1)'),
    choice('包含凭据', 'https://user:password@media.invalid/watch'),
  )
  const drives = found(choice('星路'.repeat(30), 'https://115.com/s/example', '115 网盘', 'ABCD'))
  const library = { status: 'empty', items: [] }
  await page.route(resolveUrl, route => route.fulfill({ json: { library, online, drives } }))
  let loads = 0
  await page.route('https://media.invalid/**', route => {
    loads++
    return route.fulfill({ status: 404, headers: { 'access-control-allow-origin': '*' } })
  })
  const dialog = await openFilm(page)
  const share = dialog.getByRole('link', { name: /115 网盘/ })
  await expect(share).toContainText('提取码 ABCD')
  await expect(share).toHaveAttribute('href', 'https://115.com/s/example')
  await expect(share).toHaveAttribute('rel', 'noopener noreferrer')
  await expect(dialog.getByRole('link', { name: /网页/ })).toHaveAttribute('target', '_blank')
  await expect(dialog).not.toContainText(/非法链接|包含凭据|signature/)
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
  expect(loads).toBe(0)
  await dialog.getByRole('button', { name: /高清/ }).click()
  await expect(dialog.getByRole('alert')).toContainText('播放失败')
  expect(loads).toBeGreaterThan(0)
  await dialog.getByRole('button', { name: '关闭播放器' }).click()
  await expect(dialog.locator('video')).toHaveCount(0)
})

test('服务异常可重试，片库故障时需确认后才向其它来源查询', async ({ page }) => {
  const requests: unknown[] = []
  await page.route(resolveUrl, route => {
    const body = route.request().postDataJSON()
    requests.push(body)
    if (requests.length === 1) return route.fulfill({ status: 503 })
    const online = found(choice('在线播放', 'https://media.invalid/watch'))
    return route.fulfill({ json: body.external_only
      ? { library: skipped, online, drives: error }
      : { library: error, online: skipped, drives: skipped } })
  })
  const dialog = await openFilm(page)
  await expect(dialog.getByRole('alert')).toContainText('暂时无法获取片源')
  await dialog.getByRole('button', { name: '重试' }).click()
  await expect(dialog).toContainText('尚未向其他来源发送片名')
  const selection = { ...film, kind: 'movie', tmdb_id: 42 }
  expect(requests).toEqual([selection, selection])
  await dialog.getByRole('button', { name: '搜索在线与网盘' }).click()
  await expect(dialog.getByRole('link', { name: /在线播放/ })).toBeVisible()
  await expect(dialog.getByRole('region', { name: '网盘资源' })).toContainText('暂时无法连接')
  expect(requests[2]).toEqual({ ...selection, external_only: true })
  await dialog.getByRole('button', { name: '返回片库' }).click()
  await expect(dialog).toContainText('尚未向其他来源发送片名')
  expect(requests[3]).toEqual(selection)
})
