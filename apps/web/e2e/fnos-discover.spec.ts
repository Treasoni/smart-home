import { expect, test } from '@playwright/test'

test('首页直接浏览海报、横滑看片、切换日周榜，家庭入口不展示管理功能', async ({ page }) => {
  await page.route('**/cinema', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos data-cinema-lan ') })
  })
  const rows = Array.from({ length: 14 }, (_, i) => ({
    id: 'movie-' + (i + 1), title: '电影' + i, year: '2024', released: '2024-03-08', kind: 'movie',
    poster: '/tide.webp', backdrop: '/autumn.webp', rating: null, original: 'Film', genres: [], overview: '',
  }))
  await page.route('**/api/cinema/**', route => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/libretv')) return route.fulfill({ json: { url: '' } })
    if (url.pathname.endsWith('/requests')) return route.fulfill({ json: { wall_only: true, items: [], follows: [] } })
    if (url.pathname.endsWith('/availability')) {
      const results = route.request().postDataJSON().targets.map(() => ({
        status: 'missing', reason: '', entry: 'none', episodes: [],
      }))
      return route.fulfill({ json: { results, configured: true, mode: 'wall' } })
    }
    expect(url.pathname).toBe('/api/cinema/trending')
    const items = url.searchParams.get('period') === 'week' ? [...rows].reverse() : rows
    return route.fulfill({ json: { items, source: 'tmdb' } })
  })
  await page.goto('/cinema')
  const first = page.locator('.open-film').first()
  await expect(first).toHaveAccessibleName('查看电影0详情')
  await expect(first).toContainText('2024 · 电影')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('电影0')
  await page.getByRole('button', { name: '推荐 电影1' }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('电影1')
  await page.keyboard.press('ArrowRight')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('电影2')
  await expect(page.getByRole('link', { name: '影院设置' })).toHaveCount(0)
  await expect(page.getByText(/模拟片库|本周精选|未入库/)).toHaveCount(0)
  await page.getByRole('button', { name: '下一页热门电影' }).click()
  await expect.poll(() => page.locator('.fn-rail').first().evaluate(el => el.scrollLeft)).toBeGreaterThan(0)
  await page.getByRole('button', { name: '本周', exact: true }).click()
  await expect(first).toHaveAccessibleName('查看电影13详情')
  await page.setViewportSize({ width: 320, height: 780 })
  await expect(page.getByRole('button', { name: '观看电影13预告片' })).toBeVisible()
  await expect(page.locator('a[href*="/videos"]')).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await first.click()
  await expect(page.getByRole('dialog').getByLabel('最低画质')).toBeVisible()
  await expect(page.getByRole('dialog')).not.toContainText('模拟片库')
})

test('点预告后才加载播放器，选片、换预告、失败及返回均留在墙内', async ({ page, context }) => {
  const queries: string[] = []
  const embeds: string[] = []
  await page.route('**/cinema', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await context.route(/^https:\/\//, route => {
    embeds.push(route.request().url())
    return route.fulfill({ contentType: 'text/html', body: '<p>模拟嵌入</p>' })
  })
  const one = { id: 'movie-123', title: '星海', original: 'Star', year: '2025', genres: ['科幻'],
    kind: 'movie', rating: 8.7, poster: '/tide.webp', backdrop: '/orbit.webp', overview: '一场太空旅行。' }
  const two = { ...one, id: 'tv-7', kind: 'tv', title: '片段', trailer: false }
  await page.route('**/api/cinema/**', route => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (path.endsWith('/libretv')) return route.fulfill({ json: { url: '' } })
    if (path.endsWith('/requests')) return route.fulfill({ json: { wall_only: true, items: [], follows: [] } })
    if (path.endsWith('/availability')) return route.fulfill({ json: { configured: true, mode: 'wall',
      results: req.postDataJSON().targets.map(() => ({ status: 'missing', reason: '', entry: 'none', episodes: [] })) } })
    if (path.endsWith('/trending')) return route.fulfill({ json: { source: 'collection', items: [one, two] } })
    expect(path).toBe('/api/cinema/trailer')
    expect(req.method()).toBe('POST')
    expect(req.headers()['x-cinema-action']).toBe('trailer')
    queries.push(req.postDataJSON().id)
    if (queries.length === 2) return route.fulfill({ json: { status: 'empty', items: [] } })
    return route.fulfill({ json: { status: 'found', items: [
      { site: 'YouTube', key: 'https://invalid.test/', name: '错误地址' },
      { site: 'YouTube', key: 'abc3456789_', name: '中文正式预告' },
      { site: 'Vimeo', key: '5678', name: '英文先导预告' },
    ] } })
  })
  await page.goto('/cinema')
  const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
  await click('推荐 片段')
  await expect(page.getByRole('button', { name: /观看.*预告片/ })).toHaveCount(0)
  await click('推荐 星海')
  expect(queries).toEqual([])
  expect(embeds).toEqual([])
  await click('观看星海预告片')
  const frame = page.locator('iframe')
  await expect(frame).toHaveAttribute('referrerpolicy', 'strict-origin-when-cross-origin')
  await expect.poll(() => embeds.length).toBe(1)
  expect(embeds[0]).toContain('https://www.youtube-nocookie.com/embed/abc3456789_?')
  await click('英文先导预告')
  await expect.poll(() => embeds.length).toBe(2)
  expect(embeds[1]).toContain('https://player.vimeo.com/video/5678?')
  await click('关闭预告片')
  await expect(frame).toHaveCount(0)
  await page.setViewportSize({ width: 320, height: 800 })
  await click('查看星海详情')
  await click('观看星海预告片')
  await expect(page.getByText(/暂时没有可在这里播放/)).toBeVisible()
  await expect(frame).toHaveCount(0)
  await click('重新加载')
  await expect(frame).toBeVisible()
  await click('关闭预告片')
  await expect(page.getByRole('dialog', { name: '星海', exact: true })).toBeVisible()
  expect(queries).toEqual(['movie-123','movie-123','movie-123'])
  await expect(page).toHaveURL(/\/cinema$/)
  expect(context.pages()).toHaveLength(1)
})
