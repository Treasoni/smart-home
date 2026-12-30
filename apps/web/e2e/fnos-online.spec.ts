import { expect, test, type Page, type Route } from '@playwright/test'

const film = { id: 'tv-123', title: '回声航线', original: 'Echo Orbit', kind: 'tv', year: '2026',
  overview: '海岛与灯塔', rating: null, genres: [], poster: '/orbit.webp', backdrop: null }
const route = '/api/cinema/online'
const choices = [
  { provider: '片源 1 · 线路 1', label: '回声航线 · 第1集', url: 'https://video.example.org/1.mp4' },
  { provider: '片源 1 · 线路 1', label: '回声航线 · 第2集', url: 'https://video.example.org/2.mp4' },
  { provider: '片源 2 · 线路 1', label: '回声航线 · 第1集', url: 'https://video.example.org/first.webm' },
  { provider: '片源 3', label: '外链', url: 'https://video.example.org/other.html' },
  { provider: '片源 3', label: '凭证', url: 'https://someone:pass@video.example.org/film.m3u8' },
  { provider: '片源 3', label: '网址', url: 'http://video.example.org/film.mp4' },
]
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const fit = async (page: Page) => expect(await page.evaluate(
  () => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy()

async function gateway(page: Page, options: {
  admin?: boolean; unavailable?: boolean; waitFor?: Promise<void>; featured?: typeof film
} = {}) {
  const state = { requests: [] as object[], status: 'found', media: [] as string[], items: choices }
  await page.route(/^https:\/\//, req => {
    state.media.push(req.request().url())
    return req.abort()
  })
  await page.route('**/cinema', async req => {
    const response = await req.fetch()
    const html = options.admin ? '<html data-fnos ' : '<html data-fnos data-cinema-lan '
    await req.fulfill({ response, body: (await response.text()).replace('<html ', html) })
  })
  await page.route('**/api/**', async req => {
    const request = req.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/cinema/requests') {
      expect(request.method()).toBe('GET')
      return req.fulfill({ json: { wall_only: true, items: [], follows: [] } })
    }
    if (path === '/api/cinema/trending') {
      await options.waitFor
      return options.unavailable ? req.fulfill({ status: 503 })
        : req.fulfill({ json: { source: 'collection', items: [options.featured ?? film] } })
    }
    if (path === '/api/cinema/fnos/availability') {
      const results = request.postDataJSON().targets.map(() => ({ status: 'missing', reason: '', entry: 'none', episodes: [] }))
      return req.fulfill({ json: { mode: 'wall', configured: true, results } })
    }
    expect(path).toBe(route)
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-cinema-action']).toBe('online')
    state.requests.push(request.postDataJSON())
    return req.fulfill({ json: { status: state.status, items: state.status === 'found' ? state.items : [] } })
  })
  await page.goto('/cinema')
  return state
}

test('家庭在线模式按影片查找，选线路和集数才播放，切回网盘停止读取', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 780 })
  const state = await gateway(page)
  await button(page, '在线观影').click()
  await fit(page)
  const menu = await page.getByRole('navigation').boundingBox()
  const modes = await page.getByRole('group', { name: '观影方式' }).boundingBox()
  expect(menu!.x + menu!.width <= modes!.x || modes!.x + modes!.width <= menu!.x ||
    menu!.y + menu!.height <= modes!.y || modes!.y + modes!.height <= menu!.y).toBeTruthy()
  expect(state.requests).toEqual([])
  await button(page, '查看回声航线详情').first().click()
  const dialog = page.getByRole('dialog')
  const play = button(page, '播放 回声航线 · 第2集')
  await expect(play).toBeVisible()
  expect(state.requests).toEqual([{ title: film.title, kind: film.kind, original: film.original, year: film.year }])
  await expect(dialog.locator('video')).toHaveCount(0)
  expect(state.media).toEqual([])
  await expect(dialog.getByLabel('播放线路').locator('option')).toHaveCount(2)
  await play.click()
  await expect(dialog.locator('video')).toHaveAttribute('src', choices[1].url)
  await expect(dialog.getByRole('alert')).toContainText('无法播放')
  await dialog.getByLabel('播放线路').selectOption(choices[2].provider)
  await expect(dialog.locator('video')).toHaveCount(0)
  await expect(dialog.getByText(/请手动选择/)).toBeVisible()
  expect(await page.evaluate(() => localStorage.getItem('cinema.fnos.progress.v1'))).toBeNull()
  await button(page, '播放 回声航线 · 第1集').click()
  await expect(dialog.locator('video')).toHaveAttribute('src', choices[2].url)
  await expect(dialog.getByRole('alert')).toContainText('无法播放')
  expect(state.media.every(url => url === choices[1].url || url === choices[2].url)).toBeTruthy()
  await fit(page)
  await dialog.getByRole('button', { name: '网盘观影', exact: true }).click()
  await expect(dialog.locator('video')).toHaveCount(0)
  await expect(dialog.getByLabel('最低画质')).toBeVisible()
  await button(page, '关闭详情').click()
  await page.reload()
  await expect(button(page, '在线观影')).toHaveAttribute('aria-pressed', 'true')
  expect(state.requests.length).toBe(1)
})

test('不依赖 TMDB，直接搜索任意片名，家庭端不展示设置链接', async ({ page }) => {
  const state = await gateway(page, { unavailable: true })
  await expect(page.getByText(/影视墙暂时无法载入/)).toBeVisible()
  state.status = 'unconfigured'
  const search = page.getByLabel('搜索片名')
  await search.fill('未上榜影片')
  expect(state.requests.length).toBe(0)
  await search.press('Enter')
  await expect(page.getByText('还没有在线片源，请联系管理员添加。')).toBeVisible()
  await expect(page.locator('[href^="/setup"]')).toHaveCount(0)
  expect(state.requests).toEqual([{ title: '未上榜影片' }])
  state.status = 'empty'
  await button(page, '重新查找').click()
  await expect(page.getByText(/暂未找到这部影片/)).toBeVisible()
  state.status = 'incompatible'
  await button(page, '重新查找').click()
  await expect(page.getByText(/找到了影片，但当前片源/)).toBeVisible()
  state.status = 'partial'
  await button(page, '重新查找').click()
  await expect(page.getByText(/部分片源暂时无法连接/)).toBeVisible()
  state.status = 'found'
  await search.fill('回声航线')
  await button(page, '搜索在线片源').click()
  await expect(button(page, '播放 回声航线 · 第2集')).toBeVisible()
  expect(state.requests.at(-1)).toEqual({ title: film.title })
  await button(page, '网盘观影').click()
  await expect(page.getByLabel('在线片源', { exact: true })).toHaveCount(0)
})

test('热榜还没返回时就能搜索在线片源，载入后保留结果', async ({ page }) => {
  let finish!: () => void
  const waitFor = new Promise<void>(resolve => { finish = resolve })
  const state = await gateway(page, { waitFor })
  await button(page, '在线观影').click()
  const field = page.getByLabel('搜索片名')
  await field.fill(film.title)
  await field.press('Enter')
  await expect(button(page, '播放 回声航线 · 第2集')).toBeVisible()
  const loaded = page.waitForResponse('**/api/cinema/trending')
  finish()
  await loaded
  await expect(button(page, '播放 回声航线 · 第2集')).toBeVisible()
  expect(state.requests).toEqual([{ title: film.title }])
})

test('影片详情允许临时切换在线观影，未设置时只有管理员可前往设置', async ({ page }) => {
  const state = await gateway(page, { admin: true })
  await button(page, '查看回声航线详情').first().click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByLabel('最低画质')).toBeVisible()
  expect(state.requests).toEqual([])
  state.status = 'unconfigured'
  await dialog.getByRole('button', { name: '在线观影' }).click()
  await expect(page.getByRole('link', { name: '设置在线片源' })).toHaveAttribute('href', '/setup#online')
  await button(page, '关闭详情').click()
  await expect(page.getByRole('banner').getByRole('button', { name: '网盘观影' })).toHaveAttribute('aria-pressed', 'true')
})

async function setupOnline(page: Page, getRevision: () => number, respond: (req: Route, path: string) => Promise<void>) {
  await page.setViewportSize({ width: 320, height: 820 })
  await page.route('**/setup', async req => {
    const response = await req.fetch()
    await req.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('**/api/**', req => {
    const revision = getRevision()
    const path = new URL(req.request().url()).pathname
    if (path.endsWith('/session')) return req.fulfill({ json: { enabled: true, authenticated: true, claimed: true } })
    if (path.endsWith('/config')) return req.fulfill({ json: {
      revision, wall_only: true, player: 'none', player_drives: [], configured: false, tmdb_enabled: false,
      family_enabled: false, family_port: '18622', libraries: [],
    } })
    if (path.endsWith('/search')) return req.fulfill({ json: {
      revision, mode: 'manual', wall_only: true, items: [], drives: [], live: { enabled: false }, url: '',
      discovery: { sources: [], ai: { url: '', model: '', has_key: false } },
    } })
    return respond(req, path)
  })
  await page.goto('/setup')
}

test('在线观影设置按需读取，校验地址，保存后不回显，清除需单独勾选', async ({ page }) => {
  let count = 0
  let revision = 1
  const urls = ['https://example.org/a.json?token=sample # 测试源', 'http://example.org/api.php/provide/vod']
  await serveClip(page)
  await setupOnline(page, () => revision, (req, path) => {
    const r = req.request()
    if (path === '/api/admin/fnos/online/preview') {
      expect(r.postDataJSON()).toEqual({ revision, urls, upgrade: false })
      return req.fulfill({ json: {
        ticket: 'test', reports: [{ line: 1, count: 3, notes: [] }, { line: 2, count: 0, notes: ['仅提供 HTTP'] }],
        options: [1, 2, 3].map(i => ({ line: 1, label: '站点 ' + i + ' · 点播' })),
      } })
    }
    if (path === route) {
      expect(r.postDataJSON()).toEqual({ title: '回声航线' })
      return req.fulfill({ json: { status: 'found', items: [{ ...choices[0], url: 'https://video.example.org/clip.webm' }] } })
    }
    expect(path).toBe('/api/admin/fnos/online')
    count++
    if (r.method() === 'POST') {
      expect(r.headers()['x-smart-home']).toBe('1')
      expect(r.postDataJSON()).toEqual({ revision, enabled: revision === 1, urls: [],
        ...(revision === 1 && { ticket: 'test', selected: [0, 2], keep: [] }) })
      revision++
    }
    return req.fulfill({ json: { revision, enabled: revision === 2, count: revision === 2 ? 2 : 0,
      message: revision === 2 ? '地址已更新' : '已停用在线片源' } })
  })
  const summary = page.locator('summary').filter({ hasText: '在线观影' }).first()
  await expect(summary).toBeVisible()
  expect(count).toBe(0)
  await summary.click()
  const field = page.getByLabel('在线片源地址', { exact: true })
  await field.fill(urls.join('\n'))
  await button(page, '检查片源').click()
  await expect(page.getByText(/第 2 行 · 未通过/)).toContainText('HTTP')
  await expect(field).toHaveValue(urls.join('\n'))
  expect(count).toBe(1)
  await page.getByLabel('第 1 行 · 站点 2 · 点播').uncheck()
  await button(page, '保存所选片源').click()
  await expect(page.getByText('地址已更新')).toBeVisible()
  await expect(field).toHaveValue('')
  await page.getByLabel('试播片名或频道名').fill('回声航线')
  await button(page, '在本机试播').click()
  await expect(button(page, '播放 回声航线 · 第1集')).toBeVisible()
  await expect(page.getByText('本机已播放出画面')).toHaveCount(0)
  await button(page, '播放 回声航线 · 第1集').click()
  await expect(page.getByText('本机已播放出画面')).toBeVisible()
  await fit(page)
  await button(page, '结束试播').click()
  await expect(page.locator('video')).toHaveCount(0)
  await page.getByLabel(/停用并清除全部在线片源/).check()
  await button(page, '确认清除片源').click()
  await expect(page.getByText('已停用在线片源')).toBeVisible()
  await page.goto('/setup#online')
  await expect(field).toBeVisible()
})

test('单仓和多仓标题不占 32 条额度，按原址读取 HTTP 需主动选择，切换方式后重新检查', async ({ page }) => {
  let revision = 1
  const urls = [' “单仓： ', ' # 说明', '', ...Array.from({ length: 31 }, (_, i) => 'https://example.org/' + i),
    '多仓 :”', 'http://中文.test:81/目录.json # 备用']
  const checks: object[] = []
  await setupOnline(page, () => revision, (req, path) => {
    if (path === '/api/admin/fnos/online/preview') {
      checks.push(req.request().postDataJSON())
      return req.fulfill({ json: { ticket: 'preview-' + checks.length,
        reports: [{ line: urls.length, count: 1, notes: [] }], options: [{ line: urls.length, label: '站点 1 · 点播' }] } })
    }
    expect(path).toBe('/api/admin/fnos/online')
    if (req.request().method() === 'POST') {
      expect(req.request().postDataJSON()).toEqual({ revision, urls: [], enabled: true, ticket: 'preview-2', selected: [0], keep: [] })
      revision++
    }
    return req.fulfill({ json: { revision, enabled: revision === 2, count: revision - 1, message: '已保存在线片源。' } })
  })
  const summary = page.locator('#online > summary')
  const field = page.getByLabel('在线片源地址', { exact: true })
  const original = page.getByLabel('按原址读取 HTTP')
  const upgrade = page.getByLabel(/尝试检查同一站点的 HTTPS 版本/)
  await summary.click()
  await expect(original).not.toBeChecked()
  await expect(upgrade).not.toBeChecked()
  await original.check()
  await summary.click()
  await expect(field).toHaveCount(0)
  await summary.click()
  await expect(original).not.toBeChecked()
  await field.fill([...urls, 'https://example.org/extra'].join('\n'))
  await button(page, '检查片源').click()
  await expect(page.getByText(/一次最多检查 32 条地址/)).toBeVisible()
  expect(checks).toHaveLength(0)
  await field.fill(urls.join('\n'))
  await original.check()
  await upgrade.check()
  await expect(original).not.toBeChecked()
  await button(page, '检查片源').click()
  await expect(button(page, '保存所选片源')).toBeVisible()
  await original.check()
  await expect(upgrade).not.toBeChecked()
  await expect(button(page, '保存所选片源')).toHaveCount(0)
  await expect(page.getByText(/HTTP 明文传输/)).toContainText('中转 HTTP 视频')
  await button(page, '检查片源').click()
  await expect(page.getByLabel('第 36 行 · 站点 1 · 点播')).toBeChecked()
  expect(checks).toEqual([{ revision, urls, upgrade: true }, { revision, urls, upgrade: false, allow_http: true }])
  await fit(page)
  await button(page, '保存所选片源').click()
  await expect(page.getByText('已保存在线片源。')).toBeVisible()
  await expect(original).not.toBeChecked()
  await expect(field).toHaveValue('')
})

// One minute of silent 16×16 VP8 black frames. Each cluster starts one second later.
const header = Buffer.from('GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwH/////////FUmpZqAq17GDD0JATYCETGF2ZldBhExhdmZEiYhA7UwAAAAAABZUrmvMrgEAAAAAAABD14EBc8WIAAAAAAAAAAGcgQAitZyDdW5kiIEAhoVWX1ZQOIOBASPjg4Q7msoA4JSwgRC6gRCagQJVsIhVt4ECVbiBAg==', 'base64')
const video = Buffer.concat([header, ...Array.from({ length: 60 }, (_, second) => {
  const frame = Buffer.from('H0O2dannggAAo6OBAACAEAIAnQEqEAAQAABHCIWFiIWEiAICAAwNYAD+/6tQgA==', 'base64')
  frame.writeUInt16BE(second * 1000, 7)
  return frame
})])

async function serveClip(page: Page, pattern = 'https://video.example.org/**') {
  await page.route(pattern, req => {
    const range = req.request().headers().range?.match(/^bytes=(\d+)-(\d*)$/)
    const from = Number(range?.[1] || 0)
    const to = range?.[2] ? Math.min(Number(range[2]), video.length - 1) : video.length - 1
    return req.fulfill({
      status: range ? 206 : 200, body: video.subarray(from, to + 1), contentType: 'video/webm',
      headers: { 'Access-Control-Allow-Origin': '*', 'Accept-Ranges': 'bytes',
        ...(range && { 'Content-Range': 'bytes ' + from + '-' + to + '/' + video.length }) },
    })
  })
}

async function pauseAt(page: Page, seconds: number) {
  const player = page.locator('video')
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => !el.paused && el.readyState >= 3)).toBeTruthy()
  await player.evaluate(async (el: HTMLVideoElement, time) => {
    el.pause()
    const seeked = new Promise(resolve => el.addEventListener('seeked', resolve, { once: true }))
    el.currentTime = time
    await seeked
  }, seconds)
  await expect(player).toHaveJSProperty('currentTime', seconds)
}

test('连续播放按集号，换线保留位置，重开后只记住成功的线路和本机进度', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 800 })
  const state = await gateway(page)
  await serveClip(page)
  const secondLine = { ...choices[2], label: '回声航线 · EP02', url: 'https://video.example.org/2.mp4?sign=private-test' }
  state.items = [choices[1], choices[0], choices[2], secondLine]
  await button(page, '在线观影').click()
  await button(page, '查看回声航线详情').first().click()
  await button(page, '播放 回声航线 · 第1集').click()
  const player = page.locator('video')
  await expect(player).toHaveAttribute('src', choices[0].url)
  await expect(button(page, '上一集')).toHaveCount(0)
  await button(page, '下一集').click()
  await expect(player).toHaveAttribute('src', choices[1].url)
  await expect(button(page, '下一集')).toHaveCount(0)
  await expect(button(page, '上一集')).toBeVisible()
  await pauseAt(page, 32)
  const line = page.getByLabel('播放线路', { exact: true })
  await line.selectOption(secondLine.provider)
  await expect(player).toHaveAttribute('src', secondLine.url)
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeGreaterThanOrEqual(32)
  await pauseAt(page, 36)
  await button(page, '关闭详情').click()
  const log = await page.evaluate(() => localStorage.getItem('cinema.fnos.progress.v1'))
  expect(log).toContain('"seconds":36')
  expect(log).not.toMatch(/video\.example|private-test|回声航线|https|线路|EP02/)
  await page.reload()
  await button(page, '查看回声航线详情').first().click()
  await expect(line).toHaveValue(secondLine.provider)
  await expect(player).toHaveCount(0)
  await fit(page)
  await page.getByRole('button', { name: /继续观看.*EP02.*00:36/ }).click()
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeGreaterThanOrEqual(36)
  await player.evaluate((el: HTMLVideoElement) => { el.currentTime = el.duration - 0.2 })
  await expect(page.getByText('已播完', { exact: true })).toBeVisible()
  await button(page, '关闭播放器').click()
  await expect(page.getByRole('button', { name: /继续观看/ })).toHaveCount(0)
  await button(page, '清除进度').click()
  expect(await page.evaluate(() => localStorage.getItem('cinema.fnos.progress.v1'))).toBeNull()
})

test('不同季、同名重复和不连续的集数均需用户选择', async ({ page }) => {
  const state = await gateway(page)
  await serveClip(page)
  state.items = ['S01E01', 'S02E02', 'S01E03', '第1集', 'S02E01', 'S01E01', '第1季第1集'].map((label, i) => ({
    provider: choices[i < 4 ? 0 : 2].provider, label: film.title + ' · ' + label,
    url: 'https://video.example.org/season' + i + '.mp4',
  }))
  await button(page, '在线观影').click()
  await button(page, '查看回声航线详情').first().click()
  await button(page, '播放 回声航线 · S01E01').click()
  await expect(page.locator('video')).toHaveAttribute('src', state.items[0].url)
  await expect(button(page, '下一集')).toHaveCount(0)
  await page.getByLabel('播放线路', { exact: true }).selectOption(choices[2].provider)
  await expect(page.getByText(/请手动选择/)).toBeVisible()
  await expect(page.locator('video')).toHaveCount(0)
})

test('无法跳转的线路保留原进度，不把开头几秒当作续播位置', async ({ page }) => {
  await gateway(page)
  await serveClip(page)
  await page.evaluate(() => {
    const prototype = HTMLMediaElement.prototype
    const property = Object.getOwnPropertyDescriptor(prototype, 'currentTime')!
    Object.defineProperty(prototype, 'currentTime', {
      ...property,
      set(this: HTMLMediaElement, seconds: number) {
        if (this.src.endsWith('/first.webm')) throw new Error('Seek unavailable')
        property.set!.call(this, seconds)
      },
    })
  })
  await button(page, '在线观影').click()
  await button(page, '查看回声航线详情').first().click()
  await button(page, '播放 回声航线 · 第1集').click()
  await pauseAt(page, 24)
  await page.getByLabel('播放线路', { exact: true }).selectOption(choices[2].provider)
  await expect(page.getByText(/已保留原进度/)).toBeVisible()
  await button(page, '关闭详情').click()
  await button(page, '查看回声航线详情').first().click()
  await expect(page.getByRole('button', { name: /继续观看.*第1集.*00:24/ })).toBeVisible()
})

const smartLine = (id: number, quality: number, part = '第1集', title = '回声航线 (2026)') => ({
  provider: '在线源 ' + id + ' · 线路 1', quality, label: title + ' · ' + part,
  url: 'https://video.example.org/line-' + id + '.webm?sign=fixture-only',
})

async function openLines(page: Page, items: ReturnType<typeof smartLine>[], movie = false) {
  const state = await gateway(page, { featured: movie ? { ...film, id: 'movie-123', kind: 'movie' } : film })
  state.items = items
  const requested = new Set<string>()
  page.on('request', request => {
    if (request.url().startsWith('https://video.example.org/')) requested.add(request.url())
  })
  await serveClip(page)
  await button(page, '在线观影').click()
  await button(page, '查看回声航线详情').first().click()
  const quality = page.getByLabel('优先画质', { exact: true })
  await expect(quality).toHaveValue('auto')
  return { quality, requested, start: button(page, '播放 ' + items[0].label), player: page.locator('video') }
}

test('智能选源只在点播放后检测，优先选择指定画质，重开页面仍保留偏好', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 780 })
  const lines = [smartLine(1, 720, '正片'), smartLine(2, 2160, '正片'), smartLine(3, 1080, '正片')]
  const { quality, requested, start, player } = await openLines(page, lines, true)
  await quality.selectOption('1080')
  await fit(page)
  expect(requested.size).toBe(0)
  await start.click()
  await expect(player).toHaveAttribute('src', lines[2].url)
  await pauseAt(page, 12)
  await expect(page.getByLabel('播放线路', { exact: true })).toHaveValue(lines[2].provider)
  await fit(page)
  await page.reload()
  await button(page, '查看回声航线详情').first().click()
  await expect(quality).toHaveValue('1080')
  await expect(player).toHaveCount(0)
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toMatch(/video\.example|fixture-only/)
})

test('找不到指定画质时先等观看者同意，接受本次备选不更改日常偏好', async ({ page }) => {
  const lines = [smartLine(1, 720), smartLine(2, 1080)]
  const { quality, start, player } = await openLines(page, lines)
  await quality.selectOption('2160')
  await start.click()
  const confirm = button(page, '使用备选画质')
  await expect(confirm).toBeVisible()
  await expect(player).toHaveCount(0)
  expect(await page.evaluate(() => localStorage.getItem('cinema.fnos.progress.v1'))).toBeNull()
  await confirm.click()
  await expect(player).toHaveAttribute('src', lines[1].url)
  await pauseAt(page, 20)
  await expect(quality).toHaveValue('2160')
})

test('首条线路不可用时只检测同片、同年、同季、同集的备选', async ({ page }) => {
  const first = smartLine(1, 2160, 'S01E01')
  const backup = smartLine(2, 1080, '第1季第1集')
  const { requested, start, player } = await openLines(page, [
    first, backup, smartLine(3, 2160, 'S02E01'), smartLine(4, 2160, 'S01E02'),
    smartLine(5, 2160, 'S01E01', '回声航线 (2019)'), smartLine(6, 2160, 'S01E01', '回声航线外传 (2026)'),
  ])
  await page.route(first.url, req => req.fulfill({ status: 404, headers: { 'Access-Control-Allow-Origin': '*' } }))
  await start.click()
  await expect(player).toHaveAttribute('src', backup.url)
  await pauseAt(page, 17)
  expect(requested).toEqual(new Set([first.url, backup.url]))
})

test('播放中断后在同一集恢复进度，备用线路也失败时停止重试', async ({ page }) => {
  const lines = [smartLine(1, 2160), smartLine(2, 1080, 'EP01')]
  const { player, start } = await openLines(page, lines)
  await start.click()
  await expect(player).toHaveAttribute('src', lines[0].url)
  await pauseAt(page, 31)
  await player.evaluate(async (el: HTMLVideoElement) => {
    await el.play()
    el.dispatchEvent(new Event('error'))
  })
  await expect(player).toHaveAttribute('src', lines[1].url)
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => !el.paused && el.currentTime >= 31)).toBeTruthy()
  await player.dispatchEvent('error')
  await expect(page.getByRole('alert')).toContainText('无法播放')
  await button(page, '关闭详情').click()
  await button(page, '查看回声航线详情').first().click()
  await expect(page.getByRole('button', { name: /继续观看.*EP01/ })).toBeVisible()
})

test('探测过程中关掉详情会取消检测，迟到的结果不启动播放', async ({ page }) => {
  const lines = [smartLine(1, 2160), smartLine(2, 1080)]
  const { start, player } = await openLines(page, lines)
  let release!: () => void
  const pending = new Promise<void>(resolve => { release = resolve })
  await page.route('https://video.example.org/**', async req => {
    await pending
    await req.fallback()
  })
  const started = page.waitForRequest(lines[0].url)
  await start.click()
  try {
    await started
    await button(page, '关闭详情').click()
  } finally { release() }
  await button(page, '查看回声航线详情').first().click()
  await expect(start).toBeVisible()
  await expect(player).toHaveCount(0)
  expect(await page.evaluate(() => localStorage.getItem('cinema.fnos.progress.v1'))).toBeNull()
})

test('浏览器拒绝自动播放时等待用户确认，保持原线路', async ({ page }) => {
  await page.clock.install()
  await page.addInitScript(() => {
    const play = HTMLMediaElement.prototype.play
    HTMLMediaElement.prototype.play = function () {
      HTMLMediaElement.prototype.play = play
      return Promise.reject(new DOMException('Confirmation required', 'NotAllowedError'))
    }
  })
  const lines = [smartLine(1, 2160), smartLine(2, 1080)]
  const { player, start } = await openLines(page, lines)
  await start.click()
  const message = page.getByText(/请点击视频中的播放按钮/)
  await expect(message).toBeVisible()
  await page.clock.runFor(15000)
  await expect(player).toHaveAttribute('src', lines[0].url)
  await expect(message).toBeVisible()
  await player.evaluate((el: HTMLVideoElement) => el.play())
  await pauseAt(page, 14)
  await expect(message).toHaveCount(0)
})

test('暂停时不切换，播放持续卡顿才换到同集的备用线路', async ({ page }) => {
  await page.clock.install()
  const lines = [smartLine(1, 2160), smartLine(2, 1080)]
  const { player, start } = await openLines(page, lines)
  await start.click()
  await expect(player).toHaveAttribute('src', lines[0].url)
  await pauseAt(page, 26)
  await player.dispatchEvent('waiting')
  await player.dispatchEvent('stalled')
  await page.clock.runFor(15000)
  await expect(player).toHaveAttribute('src', lines[0].url)
  await expect(player).toHaveJSProperty('paused', true)
  await player.evaluate(async (el: HTMLVideoElement) => {
    await el.play()
    // Keep the play intent, but make this element stop advancing as if the buffer ran dry.
    Object.defineProperty(el, 'currentTime', { value: el.currentTime })
    Object.defineProperty(el, 'readyState', { value: HTMLMediaElement.HAVE_CURRENT_DATA })
    el.dispatchEvent(new Event('waiting'))
    el.dispatchEvent(new Event('stalled'))
  })
  await page.clock.runFor(15000)
  await expect(player).toHaveAttribute('src', lines[1].url)
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => !el.paused && el.currentTime >= 26)).toBeTruthy()
})

test('播放失败后等待降级确认，确认后从原位置接着看并保留前后集', async ({ page }) => {
  const lines = [smartLine(1, 2160, '第十二集'), smartLine(2, 1080, 'EP12'),
    { ...smartLine(3, 2160, '第十三集'), provider: smartLine(1, 2160).provider }]
  const { player, quality, start } = await openLines(page, lines)
  await quality.selectOption('2160')
  await start.click()
  await pauseAt(page, 29)
  await player.dispatchEvent('error')
  await expect(button(page, '使用备选画质')).toBeVisible()
  await expect(player).toHaveCount(0)
  await expect(page.getByText(/将从 00:29 继续/)).toBeVisible()
  await button(page, '使用备选画质').click()
  await expect(player).toHaveAttribute('src', lines[1].url)
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeGreaterThanOrEqual(29)
  await expect(quality).toHaveValue('2160')
  await button(page, '下一集').click()
  await expect(player).toHaveAttribute('src', lines[2].url)
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeLessThan(5)
})

test('所有线路都失效时停止，用户可以手动重新检测', async ({ page }) => {
  const lines = [smartLine(1, 2160), smartLine(2, 1080)]
  const { player, start } = await openLines(page, lines)
  let broken = true
  await page.route('https://video.example.org/**', route => broken
    ? route.fulfill({ status: 404, headers: { 'Access-Control-Allow-Origin': '*' } }) : route.fallback())
  await start.click()
  await expect(page.getByRole('alert')).toContainText('均无法播放')
  await expect(player).toHaveCount(0)
  broken = false
  await button(page, '重新检测').click()
  await expect(player).toHaveAttribute('src', lines[0].url)
  await pauseAt(page, 4)
})

test('HLS 多档清单按实际档位选择，优先加载指定的 1080p', async ({ page }) => {
  const master = 'https://video.example.org/master.m3u8'
  const lines = [{ ...smartLine(1, 720), url: master }, smartLine(2, 720)]
  const { quality, start } = await openLines(page, lines)
  const variants: string[] = []
  await page.route('https://video.example.org/*.m3u8', async route => {
    const url = route.request().url()
    if (url !== master) {
      variants.push(url)
      return route.abort()
    }
    await route.fulfill({ contentType: 'application/vnd.apple.mpegurl', headers: { 'Access-Control-Allow-Origin': '*' },
      body: ['#EXTM3U', '#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=1280x720', '720.m3u8',
        '#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1920x1080', '1080.m3u8',
        '#EXT-X-STREAM-INF:BANDWIDTH=4000000,RESOLUTION=3840x2160', '2160.m3u8', ''].join('\n') })
  })
  await quality.selectOption('1080')
  await start.click()
  await expect.poll(() => variants[0]).toBe('https://video.example.org/1080.m3u8')
})

test('同一集直连失败只切换一次站内中转，下一集直接走中转，进度不含地址', async ({ page }) => {
  const state = await gateway(page)
  const first = '/api/cinema/relay/' + 'a'.repeat(32) + '.webm'
  const second = '/api/cinema/relay/' + 'b'.repeat(32) + '.webm'
  const direct = { ...choices[0], relay: first }
  state.items = [direct, { ...choices[1], url: second },
    ...['/api/cinema/local/cloud', first + '?url=test', first + '/extra', '//other.test/a.mp4']
      .map(url => ({ ...choices[3], url }))]
  await serveClip(page, '**/api/cinema/relay/**')
  await button(page, '在线观影').click()
  await button(page, '查看回声航线详情').first().click()
  await expect(button(page, '播放 外链')).toHaveCount(0)
  await button(page, '播放 回声航线 · 第1集').click()
  const player = page.locator('video')
  await expect(player).toHaveAttribute('src', first)
  await expect(page.getByText('正在通过影视墙中转播放')).toBeVisible()
  await pauseAt(page, 15)
  expect(state.media).toContain(direct.url)
  await button(page, '下一集').click()
  await expect(player).toHaveAttribute('src', second)
  await pauseAt(page, 8)
  await button(page, '关闭详情').click()
  const progress = await page.evaluate(() => localStorage.getItem('cinema.fnos.progress.v1'))
  expect(progress).toBeTruthy()
  expect(progress).not.toMatch(/relay|http|回声航线/)
})

test('探测直连失败后仍可选择同站中转，伪造中转地址不能触发请求', async ({ page }) => {
  const relay = '/api/cinema/relay/' + 'd'.repeat(32) + '.webm'
  const valid = { ...smartLine(1, 1080), relay }
  const invalid = { ...smartLine(2, 720), relay: '/api/admin/config' }
  const { start, player } = await openLines(page, [valid, invalid])
  await page.route('https://video.example.org/**', request => request.abort())
  await serveClip(page, '**/api/cinema/relay/**')
  await start.click()
  await expect(player).toHaveAttribute('src', relay)
  await pauseAt(page, 20)
})

test('遇到虚拟地址展开备用 DNS，明确勾选后重查', async ({ page }) => {
  const checks: object[] = []
  await setupOnline(page, () => 1, (req, path) => {
    if (path.endsWith('/preview')) {
      checks.push(req.request().postDataJSON())
      return req.fulfill({ json: { ticket: '', options: [], reports: [{
        line: 1, count: 0, notes: ['DNS 返回代理虚拟地址，可启用备用 DNS 后重新检查'],
      }] } })
    }
    return req.fulfill({ json: { revision: 1, enabled: false, count: 0 } })
  })
  const urls = ['https://box.test/vod']
  await page.locator('#online > summary').click()
  await page.getByLabel('在线片源地址').fill(urls[0])
  const dns = page.getByLabel(/启用备用 DNS，遇到代理虚拟地址/)
  await expect(dns).toBeHidden()
  await button(page, '检查片源').click()
  await expect(dns).toBeVisible()
  await expect(dns).not.toBeChecked()
  await dns.check()
  await button(page, '检查片源').click()
  await expect.poll(() => checks.length).toBe(2)
  expect(checks).toEqual([{ revision: 1, urls, upgrade: false }, { revision: 1, urls, upgrade: false, public_dns: true }])
})

test('有中转的 HLS 从探测到正式播放都不向清单原站发送请求', async ({ page }) => {
  const relay = '/api/cinema/relay/' + 'c'.repeat(32) + '.m3u8'
  const variant = '/api/cinema/relay/' + 'e'.repeat(32) + '.m3u8'
  const first = { ...smartLine(1, 1080), url: 'https://video.example.org/master.m3u8', relay }
  const { start, requested, quality } = await openLines(page, [first])
  let masters = 0
  let variants = 0
  await page.route('**' + relay, async route => {
    masters++
    await route.fulfill({ contentType: 'application/vnd.apple.mpegurl',
      body: '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1920x1080\n' + variant + '\n' })
  })
  await page.route('**' + variant, route => { variants++; return route.abort() })
  await quality.selectOption('1080')
  await start.click()
  await expect.poll(() => variants).toBeGreaterThan(0)
  expect(masters).toBeGreaterThanOrEqual(2)
  expect(requested.size).toBe(0)
})
