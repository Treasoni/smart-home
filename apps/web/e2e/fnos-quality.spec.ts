import { expect, test } from '@playwright/test'

test('选片墙保留 4K 订阅，只有家人明确选择才接受较低画质', async ({ page }) => {
  const title = { id: 'movie-27205', kind: 'movie', title: '盗梦空间', year: '2010' }
  const film = { ...title, original: 'Inception', genres: ['科幻'], overview: '测试影片', rating: 8.8,
    poster: null, backdrop: null }
  const job = 'a'.repeat(32)
  let grade = ''
  const writes: string[] = []
  const item = () => ({ id: job, target: { ...title, quality: grade }, status: 'review',
    qualities: ['1080p', '720p'], attempts: 1, next_run: 1900000000, updated_at: 1800000000,
    message: '有候选待管理员核对' })
  await page.setViewportSize({ width: 320, height: 844 })
  await page.route(/\/cinema(\?.*)?$/, async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos data-cinema-lan ') })
  })
  await page.route('**/api/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/cinema/trending') return route.fulfill({ json: { source: 'tmdb', items: [film] } })
    if (path === '/api/cinema/fnos/availability') {
      const results = request.postDataJSON().targets.map(() => ({
        status: 'missing', entry: 'none', episodes: [], reason: '仅找片',
      }))
      return route.fulfill({ json: { mode: 'wall', configured: true, results } })
    }
    if (path === '/api/cinema/requests' && request.method() === 'GET') {
      return route.fulfill({ json: { items: grade ? [item()] : [], player: 'quark', wall_only: true, live: false, follows: [] } })
    }
    if (!path.startsWith('/api/cinema/requests')) return route.fulfill({ status: 404 })
    expect(request.headers()['x-cinema-action']).toBe('request')
    const body = request.postDataJSON()
    if (path === '/api/cinema/requests') expect(body).toEqual({ ...title, quality: '4k' })
    else {
      expect(path).toBe('/api/cinema/requests/' + job + '/quality')
      expect(body).toEqual({ quality: '1080p' })
    }
    grade = body.quality
    writes.push(grade)
    return route.fulfill({ json: item() })
  })
  await page.goto('/cinema')
  const open = page.getByRole('button', { name: '查看盗梦空间详情', exact: true }).first()
  await open.click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('最低画质').selectOption('4k')
  await dialog.getByRole('button', { name: '想看', exact: true }).click()
  await expect(dialog).toContainText('暂时没找到 4K')
  await dialog.getByRole('button', { name: '继续等 4K' }).click()
  await expect(dialog).toContainText('不会自动降低画质')
  expect(writes).toEqual(['4k'])
  await page.reload()
  if (!await dialog.isVisible()) await open.click()
  await dialog.getByRole('button', { name: '接受 1080p' }).click()
  await expect(dialog).toContainText('最低画质 1080p')
  await expect(dialog.getByRole('button', { name: '接受 720p' })).toHaveCount(0)
  expect(writes).toEqual(['4k', '1080p'])
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '想看', exact: true }).click()
  await expect(page.getByRole('region', { name: '家庭订阅' })).toContainText('请用「夸克网盘 App」打开影片')
  await expect(page.getByText('你有哪些网盘？')).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})
