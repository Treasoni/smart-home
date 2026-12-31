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
    if (path === '/api/cinema/libretv') return route.fulfill({ json: { url: '' } })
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
  await expect(page.getByRole('region', { name: '家庭订阅' })).toContainText('在本地片库播放')
  await expect(page.getByText('你有哪些网盘？')).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})

test('家庭端提示备选网盘，分清所选网盘和备选画质，首选命中后移除提示', async ({ page }) => {
  const target = { id: 'movie-27205', kind: 'movie', title: '盗梦空间', year: '2010', quality: '4k' }
  const film = { ...target, original: 'Inception', genres: ['科幻'], overview: '测试影片', rating: 8.8, poster: null, backdrop: null }
  const item = { id: 'b'.repeat(32), target, status: 'review', attempts: 1, updated_at: 1800000000,
    next_run: 1900000000, message: '已选网盘暂未找到符合要求的资源，后台会继续寻找',
    quality_scope: 'preferred', qualities: ['1080p'], other_providers: ['百度网盘', '阿里云盘'],
    candidates: [{ url: 'https://example.test/secret', code: 'test-code' }] }
  await page.setViewportSize({ width: 320, height: 844 })
  await page.route(/\/cinema(\?.*)?$/, async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos data-cinema-lan ') })
  })
  await page.route('**/api/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/cinema/libretv') return route.fulfill({ json: { url: '' } })
    if (path === '/api/cinema/trending') return route.fulfill({ json: { source: 'tmdb', items: [film] } })
    if (path === '/api/cinema/fnos/availability') {
      const results = request.postDataJSON().targets.map(() => ({ status: 'missing', entry: 'none', episodes: [] }))
      return route.fulfill({ json: { mode: 'wall', configured: true, results } })
    }
    if (path !== '/api/cinema/requests' || request.method() !== 'GET') throw new Error('不应代替家人修改订阅或操作网盘')
    return route.fulfill({ json: { items: [item], wall_only: true, live: false, follows: [] } })
  })
  await page.goto('/cinema')
  await page.getByRole('button', { name: '查看盗梦空间详情', exact: true }).first().click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('百度网盘、阿里云盘有备选')
  await expect(dialog).toContainText('所选网盘暂时没找到 4K')
  await expect(dialog).not.toContainText(/example.test|test-code/)
  await dialog.getByRole('button', { name: '继续等 4K' }).click()
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '想看', exact: true }).click()
  const list = page.getByRole('region', { name: '家庭订阅' })
  await expect(list).toContainText('百度网盘、阿里云盘有备选')
  await expect(list).toContainText('后台会继续寻找')
  await expect(list).not.toContainText(/example.test|test-code/)
  item.qualities = ['4k']
  item.quality_scope = 'alternative'
  await page.getByRole('button', { name: '刷新订阅' }).click()
  await expect(list).toContainText('其他网盘找到标注为 4K 的资源')
  await expect(list.getByRole('button', { name: '接受 1080p' })).toHaveCount(0)
  item.quality_scope = 'preferred'
  item.other_providers = []
  item.message = '有候选待管理员核对'
  await page.getByRole('button', { name: '刷新订阅' }).click()
  await expect(list).toContainText('所选网盘找到标注为 4K 的资源')
  await expect(list).not.toContainText('有备选')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})

test('无候选时在详情下调最低画质，家庭订阅可取消限制并保留原任务', async ({ page }) => {
  const title = { id: 'movie-27205', kind: 'movie', title: '盗梦空间', year: '2010' }
  const film = { ...title, original: 'Inception', genres: ['科幻'], overview: '测试影片', rating: 8.8,
    poster: null, backdrop: null }
  const item = { id: 'c'.repeat(32), target: { ...title, quality: '4k' as string | null },
    status: 'waiting', attempts: 3, next_run: 1900000000, updated_at: 1800000000,
    quality_editable: true, message: '暂未找到资源' }
  const writes: unknown[] = []
  await page.setViewportSize({ width: 320, height: 720 })
  await page.route(/\/cinema(\?.*)?$/, async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos data-cinema-lan ') })
  })
  await page.route('**/api/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/cinema/libretv') return route.fulfill({ json: { url: '' } })
    if (path === '/api/cinema/trending') return route.fulfill({ json: { source: 'tmdb', items: [film] } })
    if (path === '/api/cinema/fnos/availability') {
      const results = request.postDataJSON().targets.map(() => ({ status: 'missing', entry: 'none', episodes: [] }))
      return route.fulfill({ json: { mode: 'wall', configured: true, results } })
    }
    if (path === '/api/cinema/requests' && request.method() === 'GET') {
      return route.fulfill({ json: { items: [item], wall_only: true, live: false, follows: [] } })
    }
    if (!path.startsWith('/api/cinema/requests')) return route.fulfill({ status: 404 })
    expect(path).toBe('/api/cinema/requests/' + item.id + '/quality')
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-cinema-action']).toBe('request')
    const body = request.postDataJSON()
    writes.push(body)
    expect(body.expected).toBe(item.target.quality)
    item.target.quality = body.quality
    item.status = 'queued'
    item.message = '已更新最低画质，正在重新找片'
    return route.fulfill({ json: item })
  })
  await page.goto('/cinema')
  await page.getByRole('button', { name: '查看盗梦空间详情', exact: true }).first().click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('最低画质 4K')
  await dialog.getByRole('button', { name: '修改画质' }).click()
  const save = dialog.getByRole('button', { name: '保存并重新找片' })
  await expect(save).toBeDisabled()
  await dialog.getByLabel('最低画质').selectOption('720p')
  await dialog.getByRole('button', { name: '取消修改' }).click()
  await dialog.getByRole('button', { name: '修改画质' }).click()
  await expect(dialog.getByLabel('最低画质')).toHaveValue('4k')
  await dialog.getByLabel('最低画质').selectOption('1080p')
  expect(writes).toEqual([])
  await save.click()
  await expect(dialog).toContainText('最低画质 1080p')
  await expect(dialog).toContainText('正在重新找片')
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '想看', exact: true }).click()
  const list = page.getByRole('region', { name: '家庭订阅' })
  await expect(list).toContainText('最低画质 1080p')
  const edit = list.getByRole('button', { name: '修改画质' })
  await edit.click()
  await list.getByLabel('最低画质').selectOption('')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await list.getByRole('button', { name: '保存并重新找片' }).click()
  await expect(list).toContainText('最低画质 不限')
  await edit.click()
  await list.getByLabel('最低画质').selectOption('720p')
  await list.getByRole('button', { name: '保存并重新找片' }).click()
  await expect(list).toContainText('最低画质 720p')
  await edit.click()
  await list.getByLabel('最低画质').selectOption('4k')
  item.target.quality = '1080p'
  await list.getByRole('button', { name: '刷新订阅' }).click()
  await expect(list).toContainText('最低画质 1080p')
  await expect(list.getByRole('button', { name: '保存并重新找片' })).toHaveCount(0)
  item.quality_editable = false
  await list.getByRole('button', { name: '刷新订阅' }).click()
  await expect(edit).toHaveCount(0)
  expect(writes).toEqual([{ expected: '4k', quality: '1080p' }, { expected: '1080p', quality: null },
    { expected: null, quality: '720p' }])
})
