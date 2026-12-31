import { expect, test, type Page } from '@playwright/test'

const libretv = 'https://libretv.test/'
const film = { id: 'tv-123', title: '回声 & 航线/第二季', original: 'Echo Orbit', kind: 'tv', year: '2026',
  overview: '海岛与灯塔', rating: null, genres: [], poster: null, backdrop: null }

async function wall(page: Page, { admin = false, url = libretv, waitFor }: {
  admin?: boolean; url?: string; waitFor?: Promise<void>
} = {}) {
  const legacy = [] as string[]
  await page.context().route('https://libretv.test/**', route => route.fulfill({ body: 'LibreTV' }))
  await page.route('**/cinema', async route => {
    const response = await route.fetch()
    const html = admin ? '<html data-fnos ' : '<html data-fnos data-cinema-lan '
    await route.fulfill({ response, body: (await response.text()).replace('<html ', html) })
  })
  await page.route('**/api/cinema/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/cinema/libretv') {
      expect(request.method()).toBe('GET')
      return route.fulfill({ json: { url } })
    }
    if (path === '/api/cinema/requests') return route.fulfill({ json: { wall_only: true, items: [], follows: [] } })
    if (path === '/api/cinema/trending') {
      await waitFor
      return route.fulfill({ json: { source: 'collection', items: [film] } })
    }
    if (path === '/api/cinema/fnos/availability') {
      const results = request.postDataJSON().targets.map(() => ({ status: 'missing', reason: '', entry: 'none', episodes: [] }))
      return route.fulfill({ json: { mode: 'wall', configured: true, results } })
    }
    if (path === '/api/cinema/online' || path.startsWith('/api/cinema/relay/')) legacy.push(path)
    return route.fulfill({ status: 404 })
  })
  await page.goto('/cinema', { waitUntil: 'domcontentloaded' })
  return legacy
}

test('旧在线偏好升级后直接打开 LibreTV，在线入口不等待 TMDB', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 780 })
  await page.addInitScript(() => localStorage.setItem('cinema.fnos.mode', 'online'))
  let loaded!: () => void
  const waitFor = new Promise<void>(resolve => { loaded = resolve })
  try {
    const legacy = await wall(page, { waitFor })
    const entry = page.getByRole('banner').getByRole('link', { name: '在线观影', exact: true })
    await expect(entry).toHaveAttribute('href', libretv)
    await expect(entry).toHaveAttribute('rel', 'noopener noreferrer')
    const opened = page.context().waitForEvent('page')
    await entry.click()
    const tab = await opened
    await tab.waitForURL(libretv)
    expect(await tab.evaluate(() => window.opener)).toBeNull()
    await tab.close()
    loaded()
    await expect(page.getByRole('button', { name: `查看${film.title}详情` }).first()).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy()
    expect(legacy).toEqual([])
    await expect(page.locator('[href^="/setup"]')).toHaveCount(0)
  } finally {
    loaded()
  }
})

test('影片详情带原片名打开 LibreTV，网盘画质选择仍可用', async ({ page }) => {
  const legacy = await wall(page, { admin: true })
  await page.getByRole('button', { name: `查看${film.title}详情` }).first().click()
  const detail = page.getByRole('dialog')
  await expect(detail.getByLabel('最低画质')).toBeVisible()
  const link = detail.getByRole('link', { name: '在线观影', exact: true })
  const target = new URL(libretv)
  target.searchParams.set('s', film.title)
  await expect(link).toHaveAttribute('href', target.href)
  const opened = page.context().waitForEvent('page')
  await link.click()
  const tab = await opened
  await tab.waitForURL(target.href)
  expect(new URL(tab.url()).searchParams.get('s')).toBe(film.title)
  await tab.close()
  expect(legacy).toEqual([])
})

test('管理员可前往在线设置，未配置时家人看不到管理入口', async ({ page, browser, baseURL }) => {
  await wall(page, { admin: true, url: '' })
  await expect(page.getByRole('banner').locator('a[href="/setup#online"]')).toBeVisible()
  const family = await browser.newPage({ baseURL })
  try {
    await wall(family, { url: '' })
    await expect(family.getByRole('button', { name: `查看${film.title}详情` }).first()).toBeVisible()
    await expect(family.getByText(/在线观影.*未配置|尚未配置.*LibreTV/)).toBeVisible()
    await expect(family.locator('[href^="/setup"]')).toHaveCount(0)
  } finally {
    await family.close()
  }
})

test('管理员设置中仅保存 LibreTV 地址，更新后可从同一处打开', async ({ page }) => {
  const config = { revision: 1, wall_only: true, player: 'none', player_drives: [], configured: false,
    tmdb_enabled: false, family_enabled: false, family_port: '18622', libraries: [], libretv_url: '' }
  const updates: object[] = []
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    const body = (await response.text()).replace('<html ', '<html data-fnos ')
    await route.fulfill({ response, body })
  })
  await page.route('**/api/admin/**', route => {
    const request = route.request()
    switch (new URL(request.url()).pathname) {
      case '/api/admin/session': return route.fulfill({ json: { enabled: true, authenticated: true, claimed: true } })
      case '/api/admin/fnos/config': return route.fulfill({ json: config })
      case '/api/admin/fnos/search': return route.fulfill({ json: { revision: config.revision, mode: 'manual',
        wall_only: true, items: [], drives: [], live: { enabled: false }, url: '',
        discovery: { sources: [], ai: { url: '', model: '', has_key: false } } } })
      case '/api/admin/fnos/wall': {
        expect(request.method()).toBe('POST')
        expect(request.headers()['x-smart-home']).toBe('1')
        const body = request.postDataJSON()
        updates.push(body)
        config.libretv_url = body.libretv_url
        config.revision++
        return route.fulfill({ json: config })
      }
      default: return route.fulfill({ status: 404 })
    }
  })
  await page.goto('/setup#online')
  const online = page.locator('#online')
  const input = online.getByLabel('LibreTV 网页地址')
  const save = online.getByRole('button', { name: '保存地址' })
  await expect(input).toBeVisible()
  await expect(input).toHaveAccessibleDescription(/点击「在线观影」时会打开这个网页/)
  await expect(online.getByText(/LibreTV 使用独立的观看密码/)).toBeVisible()
  await input.fill(libretv)
  await save.click()
  await expect(online.getByRole('link', { name: '打开 LibreTV' })).toHaveAttribute('href', libretv)
  await expect(online.getByLabel('在线片源地址')).toHaveCount(0)
  await input.clear()
  await save.click()
  await expect(online.getByRole('link', { name: '打开 LibreTV' })).toHaveCount(0)
  expect(updates).toEqual([{ revision: 1, libretv_url: libretv }, { revision: 2, libretv_url: '' }])
})
