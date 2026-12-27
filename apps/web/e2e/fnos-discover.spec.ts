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
  await expect(first).toContainText('2024 年 03 月 08 日')
  await expect(page.getByRole('link', { name: '影院设置' })).toHaveCount(0)
  await expect(page.getByText(/模拟片库|本周精选|未入库/)).toHaveCount(0)
  await page.getByRole('button', { name: '下一页趋势' }).click()
  await expect.poll(() => page.locator('.fn-rail').first().evaluate(el => el.scrollLeft)).toBeGreaterThan(0)
  await page.getByRole('button', { name: '本周', exact: true }).click()
  await expect(first).toHaveAccessibleName('查看电影13详情')
  await page.setViewportSize({ width: 320, height: 780 })
  await expect(page.getByRole('link', { name: '在 TMDB 查看电影13预告片' })).toHaveAttribute(
    'href', 'https://www.themoviedb.org/movie/14/videos?language=zh-CN')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await first.click()
  await expect(page.getByRole('dialog').getByLabel('最低画质')).toBeVisible()
  await expect(page.getByRole('dialog')).not.toContainText('模拟片库')
})
