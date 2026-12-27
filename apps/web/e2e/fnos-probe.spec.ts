import { expect, test, type Page } from '@playwright/test'

const panel = '飞牛影视 · 模拟片库验证'
const endpoint = '/api/admin/fnos/probe'
const unavailable = { offline: '片库离线', forbidden: '无访问权限', incompatible: '版本不兼容', incomplete: '同步未完成' }
const series = { kind: 'tv', title: '回声航线', year: '2026', tmdb_id: 201 }
const targets = [
  { kind: 'movie', title: '潮汐邮局', year: '2026', tmdb_id: 101 },
  { kind: 'movie', title: '潮汐邮局', year: '2016', tmdb_id: 102 },
  { ...series, season: 1, episode: 13 },
  { ...series, season: 2, episode: 12 },
  { ...series, season: 2, episode: 13 },
]
const row = (page: Page, name: string) => page.getByRole('listitem', { name, exact: true })
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const scenario = (page: Page) => page.getByRole('combobox', { name: '模拟场景' })

test.beforeEach(async ({ page, baseURL }) => {
  const origin = new URL(baseURL!).origin
  await page.context().route('**/*', async route => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.origin === origin && request.method() === 'GET') {
      if (url.pathname === '/api/admin/session') return route.fulfill({ json: {
        enabled: true, bundled: true, claimed: true, authenticated: true,
      } })
      if (url.pathname === '/api/admin/settings') return route.fulfill({ json: {
        bundled: true, revision: 0, values: {}, secrets: [],
      } })
      if (url.pathname === '/setup' || url.pathname === '/favicon.svg' || (!url.pathname.startsWith('/api/') &&
          ['script', 'stylesheet', 'font', 'image'].includes(request.resourceType()))) {
        return route.continue()
      }
    }
    if (url.origin === origin && url.pathname === endpoint && request.method() === 'POST') {
      const body = request.postDataJSON()
      expect.soft(body.targets).toEqual(targets)
      const reason = unavailable[body.scenario as keyof typeof unavailable]
      const none = { entry: 'none', detail_path: null, home_path: '/v/' }
      const present = body.scenario === 'no_deeplink'
        ? { ...none, status: 'present', reason: '详情链接失效', entry: 'home' }
        : { ...none, status: 'present', reason: '已匹配', entry: 'detail', detail_path: '/v/detail/101' }
      const missing = { ...none, status: 'missing', reason: '未找到对应版本或集数' }
      const results = reason
        ? targets.map(() => ({ ...none, status: 'unverified', reason }))
        : [present, missing, present, present, body.imported ? present : missing]
      return route.fulfill({ json: { mode: 'simulation', results } })
    }
    await route.abort()
    throw new Error('模拟验证不能发起其他请求 ' + request.method() + ' ' + url.pathname)
  })
  await page.goto('/setup')
  await button(page, panel).click()
  await expect(page.getByRole('status')).toContainText('已核对 5 项')
})

test('分辨同名电影和不同季的同一集，只更新待入库的剧集', async ({ page }) => {
  const movie = row(page, '潮汐邮局 2026')
  const older = row(page, '潮汐邮局 2016')
  const pending = row(page, '回声航线 第2季第13集')
  await expect(movie).toContainText('已入库')
  await expect(older).toContainText('未入库')
  await expect(older.getByRole('button')).toHaveCount(0)
  await expect(row(page, '回声航线 第1季第13集')).toContainText('已入库')
  await expect(row(page, '回声航线 第2季第12集')).toContainText('已入库')
  await expect(pending).toContainText('未入库')
  await expect(pending).toContainText('正在等待飞牛影视收录')
  await movie.getByRole('button', { name: '查看模拟详情' }).click()
  await expect(page.getByRole('dialog', { name: '飞牛影视 · 模拟详情' })).toContainText('潮汐邮局 2026')
  await button(page, '返回验证结果').click()
  await pending.getByRole('button', { name: '模拟完成入库' }).click()
  await expect(pending).toContainText('已入库')
  await expect(pending).not.toContainText('正在等待飞牛影视收录')
  await expect(pending.getByRole('button', { name: '查看模拟详情' })).toBeVisible()
  await expect(older).toContainText('未入库')
  await button(page, '重置模拟片库').click()
  await expect(pending).toContainText('未入库')
  await button(page, '返回影院设置').click()
  await expect(button(page, panel)).toBeVisible()
})

test('离线、无权限和不兼容时所有结果待核实，不能模拟入库', async ({ page }) => {
  const rows = page.getByRole('listitem')
  for (const [value, reason] of Object.entries(unavailable)) {
    await scenario(page).selectOption(value)
    await expect(rows.filter({ hasText: reason })).toHaveCount(5)
    await expect(rows.filter({ hasText: '待核实' })).toHaveCount(5)
    await expect(rows.filter({ hasText: /未入库|已入库/ })).toHaveCount(0)
    await expect(rows.getByRole('button')).toHaveCount(0)
  }
  await scenario(page).selectOption('normal')
  await expect(button(page, '模拟完成入库')).toBeVisible()
})

test('窄屏详情失效时回到模拟首页，保留影片信息', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 })
  await scenario(page).selectOption('no_deeplink')
  const movie = row(page, '潮汐邮局 2026')
  const home = movie.getByRole('button', { name: '打开模拟首页' })
  await expect(home).toBeVisible()
  await expect(button(page, '查看模拟详情')).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await home.click()
  const dialog = page.getByRole('dialog', { name: '飞牛影视 · 模拟首页' })
  await expect(dialog).toContainText('潮汐邮局 2026')
  await expect(dialog).toContainText('详情链接失效')
  expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true)
  await button(page, '返回验证结果').click()
  await expect(dialog).toBeHidden()
  await expect(page).toHaveURL(/\/setup$/)
})
