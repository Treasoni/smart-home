import { expect, test, type Page } from '@playwright/test'

const film = { title: '试映片', original: 'Sample', year: '2025', kind: 'movie', id: 'movie-123',
  genres: [], overview: '用于本机转存测试', poster: '/tide.webp', backdrop: null, rating: null }
const skipped = { status: 'skipped', items: [] }
const ticket = 'a'.repeat(32)
const offer = { status: 'ready', ticket, destination: '文件夹 ID 1234' }
const choices = [
  { label: '试映片 · 电影', provider: '115 网盘', url: 'https://115.com/s/example', code: 'TEST', transfer: offer },
  { label: '试映片 · 预告', provider: '夸克网盘', url: 'https://pan.quark.cn/s/example', code: '',
    transfer: { ...offer, destination: '文件夹 ID ' + 'd'.repeat(32), ticket: 'b'.repeat(32) } },
  { label: '试映片 · 花絮', provider: '百度网盘', url: 'https://pan.baidu.com/s/1example', code: '',
    transfer: { ...offer, destination: '/家庭影院/收藏', ticket: 'c'.repeat(32) } },
  { label: '试映片 · 分享', provider: '阿里云盘', url: 'https://alipan.com/s/example', code: 'ABCD' },
]

async function view(page: Page, items = choices) {
  await page.route('https://**', route => route.abort())
  await page.route('**/api/cinema/trending', route => route.fulfill({ json: { source: 'tmdb', items: [film] } }))
  await page.route('**/api/cinema/resolve', route => route.fulfill({
    json: { library: { ...skipped, status: 'empty' }, online: skipped, drives: { status: 'found', items } },
  }))
  await page.goto('/cinema')
  await page.getByRole('button', { name: '查看试映片详情' }).click()
  await expect(page.getByRole('region', { name: '网盘资源' })).toBeVisible()
  return page.getByRole('dialog')
}

test('浏览器经过开发代理发起同源转存时能到达后端票据检查', async ({ page }) => {
  await page.goto('/cinema')
  const status = await page.evaluate(async ticket => {
    const response = await fetch('/api/cinema/transfers/start', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Cinema-Action': 'transfer' },
      body: JSON.stringify({ ticket }),
    })
    return response.status
  }, ticket)
  expect(status).toBe(410)
})

test('只转存选中的分享，轮询结果，保留手动入口', async ({ page }) => {
  const calls: string[] = []
  await page.route('**/api/cinema/transfers/*', route => {
    const req = route.request()
    expect(req.method()).toBe('POST')
    expect(req.headers()['x-cinema-action']).toBe('transfer')
    expect(req.postDataJSON()).toEqual({ ticket })
    const start = req.url().endsWith('/start')
    calls.push(start ? 'start' : 'status')
    return route.fulfill({ json: { status: start ? 'running' : 'saved' } })
  })
  const dialog = await view(page)
  await expect(dialog.getByRole('button', { name: /一键转存/ })).toHaveCount(3)
  await expect(dialog.getByRole('link', { name: /阿里云盘/ })).toContainText('ABCD')
  await expect(dialog.getByText('整份分享存入 文件夹 ID dddd…dddd')).toBeVisible()
  expect(calls).toEqual([])
  await dialog.getByRole('button', { name: '一键转存 · 115 网盘' }).click()
  await expect(dialog).toContainText('正在转存')
  await expect(dialog).toContainText('已转存')
  await expect(dialog.getByRole('link', { name: /115 网盘/ })).toHaveAttribute('href', choices[0].url)
  expect(calls).toEqual(['start', 'status'])
})

test('手机上明确拒绝后才允许重试，受理不等于完成', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 740 })
  const attempts: unknown[] = []
  await page.route('**/api/cinema/transfers/start', route => {
    attempts.push(route.request().postDataJSON())
    return route.fulfill({ json: attempts.length === 1 ? { status: 'failed', reason: 'auth' } : { status: 'submitted' } })
  })
  const dialog = await view(page)
  await dialog.getByRole('button', { name: '一键转存 · 夸克网盘' }).click()
  await expect(dialog).toContainText('网盘登录已失效')
  await dialog.getByRole('button', { name: '重试转存 · 夸克网盘' }).click()
  await expect(dialog).toContainText('网盘已受理')
  await expect(dialog).not.toContainText('已转存')
  await expect(dialog.getByRole('button', { name: /夸克网盘/ })).toHaveCount(0)
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
  expect(attempts).toEqual([{ ticket: 'b'.repeat(32) }, { ticket: 'b'.repeat(32), retry: true }])
})

test('网络中断后仅查询状态，结果不明不会重复写入', async ({ page }) => {
  let starts = 0
  await page.route('**/api/cinema/transfers/start', route => { starts++; return route.abort() })
  await page.route('**/api/cinema/transfers/status', route => route.fulfill({ json: { status: 'unknown' } }))
  const dialog = await view(page)
  await dialog.getByRole('button', { name: '一键转存 · 百度网盘' }).click()
  await dialog.getByRole('button', { name: '查询进度 · 百度网盘' }).click()
  await expect(dialog).toContainText('结果未确认')
  await expect(dialog.getByRole('button', { name: /百度网盘/ })).toHaveCount(0)
  expect(starts).toBe(1)
})

test('重新打开已转存结果或已过期入口时，不自动发起写入', async ({ page }) => {
  let starts = 0
  await page.route('**/api/cinema/transfers/start', route => { starts++; return route.fulfill({ status: 410 }) })
  const dialog = await view(page, [{ ...choices[0], transfer: { ...offer, status: 'saved' } }, choices[2]])
  await expect(dialog).toContainText('已转存')
  expect(starts).toBe(0)
  await dialog.getByRole('button', { name: '一键转存 · 百度网盘' }).click()
  await expect(dialog).toContainText('转存入口已过期')
  await expect(dialog.getByRole('button', { name: /转存/ })).toHaveCount(0)
  expect(starts).toBe(1)
})
