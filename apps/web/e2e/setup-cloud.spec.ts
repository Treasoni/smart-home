import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const storage = '已授权的网盘'
const folder = '家庭视频 2026'
const longName = '春日旅行'.repeat(20)
const shared = '/' + storage + '/' + folder
// Inert pixel instead of a real authorization QR code.
const image = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='

async function start(page: Page, cloud: Record<string, string> = {}, bundled = true) {
  const calls: string[] = []
  let revision = 7
  let method = ''
  let id = ''
  let polls = 0
  await page.route('https://**', route => route.abort())
  await page.route('**/api/admin/**', route => {
    const request = route.request()
    const url = new URL(request.url())
    expect(url.search).toBe('')
    const action = url.pathname.split('/').at(-1)!
    if (action === 'session') return route.fulfill({ json: {
      enabled: true, claimed: true, authenticated: true, bundled,
    } })
    if (action === 'settings') return route.fulfill({ json: {
      revision, bundled, values: {}, secrets: bundled ? ['CINEMA_DAV_PASSWORD'] : [], cloud,
    } })
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-smart-home']).toBe('1')
    expect(request.headers()['content-type']).toBe('application/json')
    const body = request.postDataJSON()
    const { drive, path } = body
    calls.push(action + '/' + drive + (body.method ? '/' + body.method : ''))
    if (action === 'cancel') return route.fulfill({ json: { status: 'cancelled' } })
    expect(body.revision).toBe(revision)
    if (action === 'connect') {
      id = randomUUID()
      method = body.method
      polls = 0
      if (method === 'qr') {
        expect(['115', 'baidu']).toContain(drive)
        expect(Boolean(body.client_id && body.username && body.password)).toBe(true)
        expect(Boolean(body.client_secret)).toBe(drive === 'baidu')
        return route.fulfill({ json: { id, status: 'waiting', image, interval: 1, expires_in: 60,
          user_code: drive === 'baidu' ? 'demoCODE' : undefined } })
      }
      if (method === 'saved' || method === 'reuse') {
        expect(Object.keys(body).sort()).toEqual(['drive', 'method', 'revision'])
      }
      return route.fulfill({ json: { id, status: 'ready' } })
    }
    if (action !== 'disable') expect(body.id).toBe(id)
    expect(Object.keys(body).every(key => ['revision', 'drive', 'id', 'path'].includes(key))).toBe(true)
    if (action === 'poll') return route.fulfill({ json: { status: polls++ ? 'ready' : 'scanned' } })
    if (action === 'folders') return route.fulfill({ json: {
      path, selectable: path !== '/' || method === 'manual' || method === 'reuse' || method === 'saved',
      folders: path === '/' ? [storage] : path === '/' + storage ?
        [folder, longName, ...Array.from({ length: 8 }, (_, i) => '备份 ' + i)] : [],
      videos: path === shared ? 4 : 0,
    } })
    if (action === 'publish') {
      cloud[drive] = path
      revision++
      return route.fulfill({ json: { message: '已共享所选目录' } })
    }
    if (action === 'disable') {
      delete cloud[drive]
      revision++
      return route.fulfill({ json: { message: '已停止共享' } })
    }
    return route.abort()
  })
  await page.goto('/setup')
  await button(page, '网盘直放').click()
  return { calls, cloud }
}

async function scan(page: Page, baidu = false) {
  await field(page, 'OpenList 管理密码').fill(randomUUID())
  await field(page, baidu ? '百度应用 API Key' : '115 应用 ID').fill('123456')
  if (baidu) {
    await expect(field(page, '百度应用 Secret Key')).toHaveAttribute('type', 'password')
    await field(page, '百度应用 Secret Key').fill(randomUUID())
  }
  await button(page, '生成授权二维码').click()
  await expect(page.getByAltText((baidu ? '百度网盘' : '115 网盘') + '授权二维码')).toHaveAttribute('src', image)
}

async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
}

test('115 扫码后仅列授权挂载，选择中文目录并确认共享，停止共享需要再次确认', async ({ page }) => {
  const { calls, cloud } = await start(page)
  for (const width of [320, 390, 768, 1280]) {
    await page.setViewportSize({ width, height: 844 })
    await fits(page)
    if (width === 390 || width === 1280) {
      await page.screenshot({ path: 'test-results/setup-cloud-' + width + '.png', fullPage: true })
    }
  }
  await page.setViewportSize({ width: 320, height: 800 })
  await scan(page)
  await fits(page)
  await expect(page.getByRole('status')).toHaveText('已扫码，请在手机上确认')
  await button(page, storage).waitFor()
  await expect(button(page, '共享此文件夹')).toHaveCount(0)
  await button(page, storage).click()
  await field(page, '筛选文件夹').fill('不存在')
  await expect(page.getByText('没有匹配的文件夹')).toBeVisible()
  await field(page, '筛选文件夹').fill('春日')
  await button(page, longName).click()
  await expect(page.getByText('没有下一级文件夹')).toBeVisible()
  await fits(page)
  await button(page, '上一级').click()
  await expect(field(page, '筛选文件夹')).toHaveValue('')
  await button(page, folder).click()
  await expect(page.getByText(/这一层有 4 个视频/)).toBeVisible()
  await button(page, '共享此文件夹').click()
  await expect(page.getByRole('alertdialog')).toContainText(shared)
  await button(page, '取消').click()
  expect(calls).not.toContain('publish/115')
  await button(page, '共享此文件夹').click()
  await button(page, '确认共享').click()
  await expect(page.getByRole('status')).toContainText('已共享')
  expect(cloud).toEqual({ '115': shared })
  await expect(page.getByRole('link', { name: '打开网盘看影片' })).toHaveAttribute('href', '/cinema?section=cloud')
  await button(page, '网盘直放').click()
  await expect(button(page, '115 网盘')).toContainText(shared)
  await fits(page)
  await button(page, '停止共享').click()
  await button(page, '取消').click()
  expect(calls).not.toContain('disable/115')
  await button(page, '停止共享').click()
  await button(page, '确认停止共享').click()
  await expect(page.getByRole('status')).toContainText('已停止共享')
  expect(cloud).toEqual({})
  await expect(page.getByRole('link', { name: '打开网盘看影片' })).toHaveCount(0)
})

test('百度二维码过期后丢弃旧凭据，重新授权可共享；切换网盘会取消未完成扫码', async ({ page }) => {
  const { calls, cloud } = await start(page)
  await scan(page)
  await button(page, '百度网盘').click()
  await expect.poll(() => calls.includes('cancel/115')).toBe(true)
  await expect(field(page, 'OpenList 管理密码')).toHaveValue('')
  await page.route('**/api/admin/cloud/poll', route => route.fulfill({
    status: 410, json: { detail: '二维码已过期，请重新生成。' },
  }), { times: 1 })
  await scan(page, true)
  await expect(page.getByText('demoCODE', { exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: '打开百度授权页' })).toHaveAttribute('href', 'https://openapi.baidu.com/device')
  await expect(page.getByRole('alert')).toContainText('已过期')
  await expect(field(page, '百度应用 Secret Key')).toHaveValue('')
  await expect(field(page, 'OpenList 管理密码')).toHaveValue('')
  await expect(page.getByRole('img')).toHaveCount(0)
  await scan(page, true)
  await button(page, storage).click()
  await button(page, folder).click()
  await button(page, '共享此文件夹').click()
  await button(page, '确认共享').click()
  await expect(page.getByRole('status')).toContainText('已共享')
  expect(cloud).toEqual({ baidu: shared })
  expect(calls.filter(name => name === 'connect/baidu/qr')).toHaveLength(2)
})

test('夸克通过已有挂载或复用只读连接，根目录需明确确认，配置冲突保留原共享', async ({ page }) => {
  const { calls, cloud } = await start(page, { quark: '/旧目录' })
  await button(page, '夸克网盘').click()
  await expect(button(page, '扫码授权')).toHaveCount(0)
  await button(page, '浏览文件夹').click()
  await button(page, '重新选择连接方式').click()
  await button(page, '内置 OpenList 已挂载').click()
  await field(page, 'OpenList 管理密码').fill(randomUUID())
  await button(page, '浏览文件夹').click()
  await expect(button(page, storage)).toBeVisible()
  await expect(button(page, '共享此文件夹')).toHaveCount(0)
  await button(page, '重新选择连接方式').click()
  await button(page, '沿用网盘入库账号').click()
  await button(page, '浏览文件夹').click()
  await button(page, '共享此文件夹').click()
  await expect(page.getByRole('alertdialog')).toContainText('整个可访问的根目录')
  await expect(page.getByRole('alertdialog')).toContainText('原共享目录将被替换')
  await button(page, '取消').click()
  await button(page, storage).click()
  await button(page, folder).click()
  await page.route('**/api/admin/cloud/publish', route => route.fulfill({
    status: 409, json: { detail: '其他页面已修改设置' },
  }), { times: 1 })
  await button(page, '共享此文件夹').click()
  await button(page, '确认共享').click()
  await expect(page.getByRole('alert')).toContainText('其他页面已修改设置')
  await expect(button(page, '共享此文件夹')).toBeDisabled()
  await button(page, '重新加载设置').click()
  await button(page, '网盘直放').click()
  await expect(button(page, '夸克网盘')).toContainText('旧目录')
  expect(calls.filter(name => name.startsWith('connect/'))).toEqual([
    'connect/quark/saved', 'connect/quark/builtin', 'connect/quark/reuse',
  ])
  expect(cloud).toEqual({ quark: '/旧目录' })
})

test('取消扫码后到达的旧目录不会覆盖当前表单', async ({ page }) => {
  const { calls } = await start(page)
  let resume!: () => void
  const paused = new Promise<void>(resolve => { resume = resolve })
  await page.route('**/api/admin/cloud/folders', async route => {
    await paused
    await route.fallback()
  })
  const loading = page.waitForRequest('**/api/admin/cloud/folders')
  await scan(page)
  await loading
  await button(page, '取消扫码').click()
  await expect.poll(() => calls.includes('cancel/115')).toBe(true)
  const finished = page.waitForResponse('**/api/admin/cloud/folders')
  resume()
  await (await finished).finished()
  await page.evaluate(() => new Promise<void>(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))))
  await expect(button(page, '生成授权二维码')).toBeVisible()
  await expect(button(page, storage)).toHaveCount(0)
})

test('非内置部署使用已有 WebDAV，读取失败可重新连接，确认后只共享所选文件夹', async ({ page }) => {
  const { calls, cloud } = await start(page, {}, false)
  await button(page, '夸克网盘').click()
  await expect(button(page, '扫码授权')).toHaveCount(0)
  await expect(button(page, '内置 OpenList 已挂载')).toHaveCount(0)
  await field(page, 'WebDAV 根地址').fill('https://storage.test/dav')
  await field(page, '只读账号').fill('viewer')
  await field(page, 'WebDAV 密码').fill(randomUUID())
  await page.route('**/api/admin/cloud/folders', route => route.fulfill({
    status: 502, json: { detail: '暂时无法读取网盘' },
  }), { times: 1 })
  await button(page, '浏览文件夹').click()
  await expect(page.getByRole('alert')).toContainText('暂时无法读取网盘')
  expect(cloud).toEqual({})
  await button(page, '浏览文件夹').click()
  await button(page, storage).click()
  await button(page, folder).click()
  await button(page, '共享此文件夹').click()
  await button(page, '确认共享').click()
  await expect(page.getByRole('status')).toContainText('已共享')
  expect(calls.filter(name => name === 'connect/quark/manual')).toHaveLength(2)
  expect(cloud).toEqual({ quark: shared })
})
