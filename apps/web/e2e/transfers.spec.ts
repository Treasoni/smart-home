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

async function view(page: Page, items: unknown[] = choices) {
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

const episode = (label: string, url: string) => ({ label, url, provider: 'Jellyfin', code: '' })
const saved = (ingest: string) => ({
  ...choices[0], transfer: { ...offer, status: 'saved', ingest },
})

test('网盘受理后继续查询挂载和扫描，选集后才请求同源视频', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 740 })
  const calls: string[] = []
  const streams: string[] = []
  await page.route('**/api/cinema/play/**', route => {
    streams.push(new URL(route.request().url()).pathname)
    return route.fulfill({ status: 404 })
  })
  await page.route('**/api/cinema/transfers/*', route => {
    const request = route.request()
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-cinema-action']).toBe('transfer')
    expect(request.postDataJSON()).toEqual({ ticket })
    calls.push(request.url().split('/').pop()!)
    const playback = [
      episode('第 1 季 · 第 1 集', '/api/cinema/play/one'),
      episode('第 1 季 · 第 2 集', '/api/cinema/play/two'),
    ]
    const states = [
      { status: 'submitted', ingest: 'mounting' },
      { status: 'submitted', ingest: 'scanning' },
      { status: 'submitted', ingest: 'ready', playback },
    ]
    return route.fulfill({ json: states[calls.length - 1] })
  })
  const dialog = await view(page, [choices[0]])
  await dialog.getByRole('button', { name: /一键转存/ }).click()
  await expect(dialog).toContainText('正在挂载网盘文件')
  await expect(dialog).toContainText('正在刷新 Jellyfin 片库')
  await expect(dialog).toContainText('已入库')
  expect(calls).toEqual(['start', 'status', 'status'])
  expect(streams).toEqual([])
  const group = dialog.getByRole('group', { name: /Jellyfin 播放/ })
  await expect(group.getByRole('button')).toHaveCount(2)
  expect(await group.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
  await group.getByRole('button', { name: /第 2 集/ }).press('Enter')
  await expect(dialog.locator('video')).toHaveAttribute('src', '/api/cinema/play/two')
  await expect(dialog.getByRole('alert')).toContainText('播放失败')
  expect(streams[0]).toBe('/api/cinema/play/two')
  await dialog.getByRole('button', { name: '关闭播放器' }).click()
  await expect(dialog.getByRole('link', { name: /115 网盘/ })).toHaveAttribute('href', choices[0].url)
})

test('重新打开已入库详情时只取播放票据，丢弃非片库和越界地址', async ({ page }) => {
  const calls: string[] = []
  await page.route('**/api/cinema/transfers/*', route => {
    calls.push(route.request().url().split('/').pop()!)
    const playback = [
      episode('外站', 'https://example.invalid/api/cinema/play/not-local'),
      episode('协议相对地址', '//example.invalid/api/cinema/play/not-local'),
      episode('其他接口', '/api/cinema/play/../transfers/start'),
      episode('附带参数', '/api/cinema/play/abc?target=bad'),
      episode('路径编码', '/api/cinema/play/a%2fb'),
      episode('正片', '/api/cinema/play/main'),
    ]
    return route.fulfill({ json: { status: 'saved', ingest: 'ready', playback } })
  })
  const dialog = await view(page, [saved('ready')])
  for (const pass of [1, 2]) {
    if (pass === 2) {
      await dialog.getByRole('button', { name: '关闭详情' }).click()
      await expect(dialog).toHaveCount(0)
      await page.getByRole('button', { name: '查看试映片详情' }).click()
    }
    const buttons = dialog.getByRole('group', { name: /Jellyfin 播放/ }).getByRole('button')
    await expect(buttons).toHaveCount(1)
    await expect(buttons).toContainText('播放 正片')
    await expect(dialog.locator('video')).toHaveCount(0)
  }
  expect(calls).toEqual(['status', 'status'])
})

test('挂载失败后只重试入库，断线和过期时仍可手动打开网盘', async ({ page }) => {
  const calls: string[] = []
  await page.route('**/api/cinema/transfers/*', route => {
    const request = route.request()
    expect(request.postDataJSON()).toEqual({ ticket })
    calls.push(request.url().split('/').pop()!)
    if (calls.length === 1) return route.fulfill({ json: { status: 'saved', ingest: 'scanning' } })
    if (calls.length === 2) return route.abort()
    return route.fulfill({ status: 410 })
  })
  const dialog = await view(page, [saved('mount_failed')])
  await expect(dialog).toContainText('挂载失败')
  await dialog.getByRole('button', { name: /重试入库/ }).click()
  await expect(dialog).toContainText('正在刷新 Jellyfin')
  await dialog.getByRole('button', { name: /查询进度/ }).click()
  await expect(dialog).toContainText('转存入口已过期')
  await expect(dialog.getByRole('button', { name: /入库|转存|查询进度/ })).toHaveCount(0)
  await expect(dialog.getByRole('link', { name: /115 网盘/ })).toBeVisible()
  expect(calls).toEqual(['rescan', 'status', 'status'])
})

test('入库可独立重试，已完成但暂无播放地址时只自动补查一次', async ({ page }) => {
  const calls: string[] = []
  const phases = ['scan_failed', 'timeout', 'ready', 'ready', 'ready']
  await page.route('**/api/cinema/transfers/*', route => {
    const request = route.request()
    expect(request.postDataJSON()).toEqual({ ticket })
    calls.push(request.url().split('/').pop()!)
    return route.fulfill({ json: {
      status: 'saved', ingest: phases[calls.length - 1],
      playback: calls.length === 5 ? [episode('正片', '/api/cinema/play/main')] : [],
    } })
  })
  const dialog = await view(page, [saved('no_match')])
  for (const message of ['未找到匹配的视频', '片库刷新失败', '暂未确认入库']) {
    await expect(dialog).toContainText(message)
    await dialog.getByRole('button', { name: /重试入库/ }).click()
  }
  await expect(dialog).toContainText('暂未获取到播放入口')
  expect(calls).toEqual(['rescan', 'rescan', 'rescan', 'status'])
  await dialog.getByRole('button', { name: /查询进度/ }).click()
  await expect(dialog.getByRole('button', { name: /播放 正片/ })).toBeVisible()
  expect(calls).toEqual(['rescan', 'rescan', 'rescan', 'status', 'status'])
})

test('重试入库遇到限流时仅查询进度，恢复后可继续选片', async ({ page }) => {
  const calls: string[] = []
  await page.route('**/api/cinema/transfers/*', route => {
    calls.push(route.request().url().split('/').pop()!)
    if (calls.length === 1) return route.fulfill({ status: 429 })
    return route.fulfill({ json: {
      status: 'submitted', ingest: 'ready', playback: [episode('正片', '/api/cinema/play/main')],
    } })
  })
  const dialog = await view(page, [saved('timeout')])
  await dialog.getByRole('button', { name: /重试入库/ }).click()
  await expect(dialog).toContainText('任务较多')
  await dialog.getByRole('button', { name: /查询进度/ }).click()
  await expect(dialog.getByRole('button', { name: /播放 正片/ })).toBeVisible()
  expect(calls).toEqual(['rescan', 'status'])
})
