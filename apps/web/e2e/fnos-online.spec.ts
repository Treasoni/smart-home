import { expect, test, type Page } from '@playwright/test'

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

async function gateway(page: Page, options: { admin?: boolean; unavailable?: boolean; waitFor?: Promise<void> } = {}) {
  const state = { requests: [] as object[], status: 'found', media: [] as string[] }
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
      return options.unavailable ? req.fulfill({ status: 503 }) : req.fulfill({ json: { source: 'collection', items: [film] } })
    }
    if (path === '/api/cinema/fnos/availability') {
      const results = request.postDataJSON().targets.map(() => ({ status: 'missing', reason: '', entry: 'none', episodes: [] }))
      return req.fulfill({ json: { mode: 'wall', configured: true, results } })
    }
    expect(path).toBe(route)
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-cinema-action']).toBe('online')
    state.requests.push(request.postDataJSON())
    return req.fulfill({ json: { status: state.status, items: state.status === 'found' ? choices : [] } })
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
  expect(menu!.x + menu!.width).toBeLessThanOrEqual(modes!.x)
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

test('在线观影设置按需读取，校验地址，保存后不回显，清除需单独勾选', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 820 })
  let count = 0
  let revision = 1
  const urls = ['https://example.org/a.json?token=sample', 'https://example.org/api.php/provide/vod']
  await page.route('**/setup', async req => {
    const response = await req.fetch()
    await req.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('**/api/**', req => {
    const r = req.request()
    const path = new URL(r.url()).pathname
    if (path.endsWith('/session')) return req.fulfill({ json: { enabled: true, authenticated: true, claimed: true } })
    if (path.endsWith('/config')) return req.fulfill({ json: {
      revision, wall_only: true, player: 'none', player_drives: [], configured: false, tmdb_enabled: false,
      family_enabled: false, family_port: '18622', libraries: [],
    } })
    if (path.endsWith('/search')) return req.fulfill({ json: {
      revision, mode: 'manual', wall_only: true, items: [], drives: [], live: { enabled: false }, url: '',
      discovery: { sources: [], ai: { url: '', model: '', has_key: false } },
    } })
    expect(path).toBe('/api/admin/fnos/online')
    count++
    if (r.method() === 'POST') {
      expect(r.headers()['x-smart-home']).toBe('1')
      expect(r.postDataJSON()).toEqual({ revision, enabled: revision === 1, urls: revision === 1 ? urls : [] })
      revision++
    }
    return req.fulfill({ json: { revision, enabled: revision === 2, count: revision === 2 ? 2 : 0,
      message: revision === 2 ? '地址已更新' : '已停用在线片源' } })
  })
  await page.goto('/setup')
  const summary = page.locator('summary').filter({ hasText: '在线观影' }).first()
  await expect(summary).toBeVisible()
  expect(count).toBe(0)
  await summary.click()
  const field = page.getByLabel('在线片源地址', { exact: true })
  await field.fill('https://example.org/test.json\nhttp://example.org/')
  await button(page, '验证并保存片源').click()
  await expect(page.getByRole('alert')).toContainText('HTTPS')
  expect(count).toBe(1)
  await field.fill(urls.join('\n'))
  await button(page, '验证并保存片源').click()
  await expect(page.getByText('地址已更新')).toBeVisible()
  await expect(field).toHaveValue('')
  await fit(page)
  await page.getByLabel(/停用并清除全部在线片源/).check()
  await button(page, '确认清除片源').click()
  await expect(page.getByText('已停用在线片源')).toBeVisible()
  await page.goto('/setup#online')
  await expect(field).toBeVisible()
})
