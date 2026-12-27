import { expect, test, type Page } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import { loginAdmin } from './homeSession'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const session = { enabled: true, bundled: true, claimed: true, authenticated: true }

async function layout(page: Page, name: string) {
  for (const width of [320, 390, 768, 1280]) {
    await page.setViewportSize({ width, height: 844 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth), name).toBeLessThanOrEqual(width)
    if (width === 390 || width === 1280) {
      await page.screenshot({ path: 'test-results/setup-' + name + '-' + width + '.png', fullPage: true })
    }
  }
}

test('首次认领、设置家人观看、重新登录和确认停用', async ({ page }) => {
  const password = randomUUID()
  const lanPassword = randomUUID()
  await loginAdmin(page)
  await page.goto('/')
  await expect(page.getByRole('link', { name: '影院设置' })).toBeVisible()
  await page.getByRole('link', { name: '影院设置' }).click()
  await expect(page.getByRole('heading', { name: '欢迎使用家庭影院' })).toBeVisible()
  await expect(page.getByRole('link')).toHaveCount(0)
  await layout(page, 'welcome')
  await field(page, '一次性配对码').fill(process.env.SETUP_TEST_CODE!)
  await field(page, '管理员密码').fill(password)
  await field(page, '确认管理员密码').fill(randomUUID())
  await button(page, '创建管理员').click()
  await expect(page.getByRole('alert')).toContainText('不一致')
  await field(page, '确认管理员密码').fill(password)
  await button(page, '创建管理员').click()
  await expect(button(page, '使用内置片库')).toBeVisible()
  await layout(page, 'overview')
  // Use the real setup session and API. The library behind the diagnostic is synthetic.
  await button(page, '飞牛影视 · 模拟片库验证').click()
  const episode = page.getByRole('listitem', { name: '回声航线 第2季第13集' })
  await expect(episode).toContainText('未入库')
  await layout(page, 'fnos')
  await button(page, '模拟完成入库').click()
  await expect(episode).toContainText('已入库')
  await page.getByRole('combobox', { name: '模拟场景' }).selectOption('forbidden')
  await expect(episode).toContainText('待核实')
  await expect(episode.getByRole('button')).toHaveCount(0)
  await expect(page.getByRole('button', { name: '查看模拟详情' })).toHaveCount(0)
  await page.getByRole('combobox', { name: '模拟场景' }).selectOption('ambiguous')
  await expect(episode).toContainText('同名条目')
  await expect(episode.getByRole('button')).toHaveCount(0)
  await expect(page.getByRole('listitem', { name: '回声航线 第1季第13集' })).toContainText('已入库')
  await button(page, '返回影院设置').click()
  await button(page, '家人观看').click()
  await field(page, '观看密码').fill(lanPassword)
  await field(page, '服务器局域网 IP').fill('127.0.0.1')
  await button(page, '检查设置').click()
  await expect(page.getByRole('alert')).toContainText('局域网')
  await field(page, '服务器局域网 IP').fill('192.168.1.20')
  await button(page, '检查设置').click()
  await expect(page.getByRole('status')).toContainText('仅检查格式')
  await button(page, '保存设置').click()
  await expect(page.getByText('http://192.168.1.20:8090/cinema/tv')).toBeVisible()
  const settings = await page.request.get('/api/admin/settings')
  expect((await settings.text()).includes(lanPassword)).toBe(false)
  expect((await settings.json()).secrets).toEqual(['CINEMA_LAN_PASSWORD'])
  await button(page, '退出登录').click()
  await expect(page.getByRole('heading', { name: '管理员登录' })).toBeVisible()
  await expect(page.getByRole('link')).toHaveCount(0)
  expect((await page.request.get('/api/admin/settings')).status()).toBe(401)
  await field(page, '管理员密码').fill(password)
  await button(page, '登录').click()
  await button(page, '家人观看').click()
  await expect(field(page, '观看密码')).toHaveValue('')
  await expect(field(page, '服务器局域网 IP')).toHaveValue('192.168.1.20')
  await button(page, '检查设置').click()
  await expect(button(page, '保存设置')).toBeVisible()
  await button(page, '停用此服务').click()
  await button(page, '取消').click()
  await button(page, '停用此服务').click()
  await button(page, '确认停用').click()
  await expect(page.getByRole('status')).toContainText('已停用')
  expect((await (await page.request.get('/api/admin/settings')).json()).secrets).toEqual([])
  await page.goto('/cinema?section=library')
  await expect(page.getByRole('link', { name: '连接家庭片库' })).toHaveAttribute('href', '/setup')
  await expect(page.getByRole('link', { name: '影院设置' })).toBeVisible()
})

test('已有 Jellyfin 更换地址要求新密钥，测试失败和保存冲突都不覆盖原设置', async ({ page }) => {
  const saved = {
    bundled: true, revision: 1, inherited: ['jellyfin'], secrets: ['JELLYFIN_API_KEY', 'TVBOX_API_URL'],
    values: { JELLYFIN_URL: 'http://192.168.1.22:8096' },
  }
  let checked = 0
  let applied = 0
  await page.route('**/api/admin/**', route => {
    const action = route.request().url().split('/').pop()
    if (action === 'session') return route.fulfill({ json: session })
    if (action === 'settings') return route.fulfill({ json: saved })
    if (action === 'test') {
      checked++
      return checked === 1 ? route.fulfill({ status: 422, json: { detail: '密钥不正确' } })
        : route.fulfill({ json: { message: '已连接 Jellyfin' } })
    }
    applied++
    return route.fulfill({ status: 409, json: { detail: '其他页面已修改设置' } })
  })
  await page.goto('/setup')
  await button(page, '管理片库').click()
  await expect(page.getByText(/当前配置来自环境变量/)).toBeVisible()
  await layout(page, 'library')
  await field(page, 'Jellyfin 服务地址').fill('http://192.168.1.23:8096')
  await expect(field(page, 'API 密钥')).toHaveAttribute('required', '')
  await field(page, 'API 密钥').fill(randomUUID())
  await button(page, '测试连接').click()
  await expect(page.getByRole('alert')).toHaveText('密钥不正确')
  expect(applied).toBe(0)
  await field(page, 'API 密钥').fill(randomUUID())
  await button(page, '测试连接').click()
  await expect(button(page, '保存设置')).toBeVisible()
  await field(page, '片库用户 ID').fill('test')
  await button(page, '测试连接').click()
  await button(page, '保存设置').click()
  await button(page, '重新加载设置').click()
  expect(applied).toBe(1)
  await button(page, '管理片库').click()
  await expect(field(page, 'Jellyfin 服务地址')).toHaveValue(saved.values.JELLYFIN_URL)
  await expect(field(page, 'API 密钥')).toHaveValue('')
  await button(page, '返回影院设置').click()
  await button(page, '在线片源').click()
  await expect(field(page, '采集接口地址')).toHaveValue('')
  await expect(field(page, '采集接口地址')).toHaveAttribute('type', 'password')
})

test('内置片库、WebDAV 地址和高级网盘选项', async ({ page }) => {
  let configured = false
  let readable = false
  await page.route('**/api/cinema/library', route => route.fulfill({ json: readable
    ? { status: 'found', items: [{ title: '测试电影' }], total: 1 } : { status: 'error' } }))
  await page.route('**/api/admin/**', route => {
    const request = route.request()
    if (request.url().endsWith('/session')) return route.fulfill({ json: session })
    if (request.url().endsWith('/settings')) return route.fulfill({ json: {
      bundled: true, revision: Number(configured), openlist_port: '8444',
      values: configured ? { JELLYFIN_URL: 'http://jellyfin:8096' } : {},
      secrets: configured ? ['JELLYFIN_API_KEY'] : [],
    } })
    configured = request.url().endsWith('/apply') && request.postDataJSON().service === 'builtin'
    return route.fulfill({ json: { message: '已连接内置片库' } })
  })
  await page.goto('/setup')
  await button(page, '使用内置片库').click()
  await field(page, '内置片库管理员密码').fill(randomUUID())
  await button(page, '启用内置片库').click()
  await expect(page.getByRole('link', { name: '打开片库' })).toHaveAttribute('href', '/cinema?section=library')
  await expect(page.getByText(/暂时读不到影片/)).toBeVisible()
  readable = true
  await button(page, '重新检查').click()
  await expect(page.getByText(/已找到《测试电影》/)).toBeVisible()
  await button(page, '网盘入库').click()
  await expect(page.getByRole('link', { name: '打开内置 OpenList' })).toHaveCount(0)
  await button(page, '使用内置地址').click()
  await expect(field(page, 'WebDAV 根地址')).toHaveValue('http://openlist:5244/dav')
  await button(page, '返回影院设置').click()
  await page.getByText('自动转存', { exact: true }).click()
  await button(page, '百度网盘').click()
  await expect(field(page, '已授权的会话 Cookie')).toHaveAttribute('type', 'password')
  await expect(field(page, '账号标识')).toHaveValue('home')
})

test('旧部署不展示入口，家庭观看页不访问管理接口', async ({ page }) => {
  let requests = 0
  await page.route('**/api/admin/**', route => {
    requests++
    return route.fulfill({ json: { enabled: false } })
  })
  await page.goto('/setup')
  await expect(page.getByRole('heading', { name: '网页设置尚未启用' })).toBeVisible()
  await page.goto('/cinema')
  await expect.poll(() => requests).toBe(2)
  await expect(page.getByRole('link', { name: '影院设置' })).toHaveCount(0)
  await page.route('**/cinema', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html', '<html data-cinema-lan') })
  })
  await page.reload()
  await expect(button(page, '家庭影院')).toBeVisible()
  await expect(page.getByRole('link', { name: '影院设置' })).toHaveCount(0)
  expect(requests).toBe(2)
})

test('远程管理只接受 HTTPS，内置 OpenList 在同主机新标签页打开', async ({ page, baseURL }) => {
  // Route every asset back to the local Vite server and suppress its HMR socket.
  let ready = false
  await page.routeWebSocket('**/*', () => {})
  await page.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/admin/session') {
      return route.fulfill({ json: { ...session, claimed: ready, authenticated: ready } })
    }
    if (url.pathname === '/api/admin/settings') return route.fulfill({ json: {
      bundled: true, revision: 1, openlist_port: '9844', values: {}, secrets: [],
    } })
    const response = await page.request.get(baseURL + url.pathname + url.search)
    await route.fulfill({ response })
  })
  await page.goto('http://cinema.test/setup')
  await expect(page.getByRole('heading', { name: '请使用安全管理入口' })).toBeVisible()
  await expect(page.locator('input')).toHaveCount(0)
  await page.goto('https://cinema.test/setup')
  await expect(page.getByText(/tls.sha256/)).toBeVisible()
  ready = true
  await page.reload()
  await button(page, '网盘入库').click()
  const link = page.getByRole('link', { name: '打开内置 OpenList' })
  await expect(link).toHaveAttribute('target', '_blank')
  await expect(link).toHaveAttribute('rel', 'noreferrer')
  await expect(link).toHaveAttribute('href', 'https://cinema.test:9844/')
})
