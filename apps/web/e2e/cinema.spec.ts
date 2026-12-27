import { expect, test, type Page } from '@playwright/test'
import { loginAdmin } from './homeSession'

async function noOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
}

test('从中控打开影视墙，切换精选和类型，查看详情并保存想看', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await loginAdmin(page)
  await page.goto('/')
  await page.getByRole('link', { name: '家庭影院' }).click()
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  await expect(page.getByText('示例片目')).toBeVisible()
  await expect(page.getByRole('heading', { name: '潮汐邮局' })).toBeVisible()
  await expect.poll(() => page.locator('.backdrop img').evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0)
  await noOverflow(page)
  await button('下一部精选').click()
  await expect(page.getByRole('heading', { name: '回声航线' })).toBeVisible()
  await button('上一部精选').click()
  await button('影片详情').click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('115 网盘')).toBeVisible()
  await dialog.getByRole('button', { name: '想看' }).click()
  await page.keyboard.press('Escape')
  await expect(button('影片详情')).toBeFocused()
  await page.reload()
  await page.getByRole('navigation').getByText('想看').click()
  await expect(button('查看潮汐邮局详情')).toBeVisible()
  await button('移出想看 潮汐邮局').click()
  await expect(page.getByText('还没有想看的影片')).toBeVisible()
  await button('去发现').click()
  await button('剧集').click()
  await expect(page.locator('.open-film')).toHaveCount(3)
  await page.getByRole('combobox', { name: '筛选类型' }).click()
  await page.getByRole('option', { name: '古装' }).click()
  await expect(page.locator('.open-film')).toHaveCount(1)
  await button('查看竹间客详情').click()
  await expect(dialog.getByText('高清线路')).toBeVisible()
  await button('关闭详情').click()
  await page.getByRole('link', { name: '返回中控' }).click()
  await expect(button('3D 家庭')).toHaveAttribute('aria-current', 'page')
  await button('房间').click()
  await expect(page.getByRole('heading', { name: '我的家' })).toBeVisible()
})

test('独立影院管理入口保留设置，不显示家居入口', async ({ page }) => {
  await page.route('**/cinema', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html', '<html data-cinema-only') })
  })
  await page.goto('/cinema')
  await expect(page.getByRole('link', { name: '影院设置' })).toBeVisible()
  await expect(page.getByRole('link', { name: '返回中控' })).toHaveCount(0)
})

test('窄屏搜索、无匹配、清空和查看海报详情', async ({ browser, baseURL }) => {
  const page = await browser.newPage({ baseURL, viewport: { width: 320, height: 740 }, hasTouch: true })
  await page.goto('/cinema')
  await expect(page.getByText('本周精选')).toBeVisible()
  await noOverflow(page)
  const search = page.getByRole('searchbox')
  await search.fill('没有这样的片名')
  await expect(page.getByText('当前列表里没有匹配的影片')).toBeVisible()
  expect((await search.boundingBox())?.width).toBeGreaterThan(45)
  await search.fill('Autumn')
  await expect(page.locator('.open-film')).toHaveCount(1)
  await page.getByRole('button', { name: '查看第七个秋天详情' }).tap()
  await expect(page.getByRole('dialog')).toContainText('115 网盘')
  await noOverflow(page)
  await page.getByRole('button', { name: '关闭详情' }).tap()
  await page.getByRole('button', { name: '清空搜索' }).tap()
  await expect(page.getByText('本周精选')).toBeVisible()
  await page.close()
})

test('热榜异常可重试，TMDB 的长片名和缺图有回退且不混入演示片源', async ({ page }) => {
  let failed = true
  const title = '一部片名很长而且海报还没有发布的电影'
  const row = { id: 'movie-42', kind: 'movie', title, original: 'Film', overview: '',
    year: '2025', genres: [], rating: null, poster: null, backdrop: '/tide.webp' }
  await page.route('**/api/cinema/trending', route => failed
    ? route.fulfill({ status: 503, headers: { 'Retry-After': '1' }, json: {} })
    : route.fulfill({ json: { source: 'tmdb', items: [row] } }))
  await page.setViewportSize({ width: 375, height: 812 })
  await page.goto('/cinema')
  await expect(page.getByText(/热榜暂时不可用/)).toBeVisible()
  await expect(page.getByRole('button', { name: /秒后可重试/ })).toBeDisabled()
  await page.getByRole('button', { name: '加入想看 竹间客' }).click()
  failed = false
  await page.getByRole('button', { name: '重新加载' }).click()
  await expect(page.getByRole('heading', { name: title })).toBeVisible()
  await expect(page.locator('.poster .missing')).toBeVisible()
  await noOverflow(page)
  await page.getByRole('button', { name: '影片详情' }).click()
  await expect(page.getByRole('dialog')).toContainText('暂未关联播放源')
  await expect(page.getByRole('dialog')).not.toContainText('115 网盘')
  await noOverflow(page)
  await page.keyboard.press('Escape')
  await page.getByRole('navigation').getByText('想看').click()
  await expect(page.getByText('还没有想看的影片')).toBeVisible()
})

test('两个已打开的影视墙同步新增和移除想看', async ({ context, page }) => {
  const other = await context.newPage()
  await Promise.all([page.goto('/cinema'), other.goto('/cinema')])
  await other.getByRole('navigation').getByText('想看').click()
  await page.getByRole('button', { name: '加入想看 回声航线' }).click()
  await expect(other.getByRole('button', { name: '查看回声航线详情' })).toBeVisible()
  await other.getByRole('button', { name: '移出想看 回声航线' }).click()
  await expect(page.getByRole('button', { name: '加入想看 回声航线' })).toBeVisible()
})

test('搜索周榜外的 TMDB 影片，仅打开详情后解析片源，想看仍在本地过滤', async ({ page }) => {
  const row = { id: 'movie-90', kind: 'movie', title: '雨天', original: 'Rain', overview: '',
    year: '2025', genres: ['剧情'], rating: null, poster: null, backdrop: null }
  const result = { ...row, id: 'movie-99', title: '飞往南方', original: 'Winter Flight' }
  await page.route('**/api/cinema/trending', route => route.fulfill({ json: { source: 'tmdb', items: [row] } }))
  const searches: unknown[] = []
  await page.route('**/api/cinema/search', route => {
    searches.push(route.request().postDataJSON())
    return route.fulfill({ json: { source: 'tmdb', items: [result] } })
  })
  let requests = 0
  page.on('request', request => { if (request.url().endsWith('/api/cinema/resolve')) requests++ })
  await page.goto('/cinema')
  await page.getByRole('button', { name: '电影', exact: true }).click()
  const input = page.getByRole('searchbox')
  await input.fill('候鸟')
  await page.getByRole('button', { name: '加入想看 飞往南方' }).click()
  expect(searches).toEqual([{ query: '候鸟', kind: 'movie' }])
  expect(requests).toBe(0)
  await page.getByRole('navigation').getByText('想看').click()
  await input.fill('Flight')
  await page.getByRole('button', { name: '查看飞往南方详情' }).click()
  await expect(page.getByRole('dialog')).toContainText('暂未关联播放源')
  expect(searches).toHaveLength(1)
  expect(requests).toBe(1)
})
