import { expect, test, type Page, type Route } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const api = '**/api/admin/fnos/'

test.use({ viewport: { width: 320, height: 820 }, isMobile: true, hasTouch: true })

function check(route: Route, body: object) {
  expect(route.request().method()).toBe('POST')
  expect(route.request().headers()['x-smart-home']).toBe('1')
  expect(route.request().postDataJSON()).toEqual(body)
}

test.beforeEach(async ({ page }) => {
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('https://**', () => { throw new Error('管理页禁止直接访问外部链接') })
  await page.route('**/api/**', route => { throw new Error('意外请求 ' + new URL(route.request().url()).pathname) })
  await page.route('**/api/admin/session', route => route.fulfill({
    json: { enabled: true, authenticated: true, claimed: true, bundled: false },
  }))
  await page.route(api + 'config', route => route.fulfill({ json: {
    mode: 'simulation', configured: true, revision: 4, library_id: 'family', scenario: 'normal', imported: false,
    libraries: [{ id: 'family', name: '家庭片库', description: '电影和剧集' }],
    tmdb_enabled: true, family_enabled: false, family_port: '18622',
  } }))
  await page.route('**/api/admin/fnos/official', route => route.fulfill({ json: {
    available: true, connected: false, revision: 0, origin: '',
  } }))
  await page.route('**/api/admin/fnos/search', route => route.fulfill({ json: {
    revision: 4, mode: 'manual', url: '', has_token: false, items: [],
  } }))
  await page.goto('/setup')
  await page.locator('summary').filter({ hasText: '飞牛片库' }).click()
  await button(page, '管理飞牛片库').click()
})

test('首次安装可直接核对已有飞牛，开通搜索需要另行勾选', async ({ page }) => {
  const config = {
    mode: 'simulation', configured: false, live: false, revision: 0, library_id: 'family', scenario: 'normal',
    libraries: [{ id: 'family', name: '家庭片库', description: '电影和剧集' }], bundled_pansou: true,
    tmdb_enabled: false, family_enabled: false, family_port: '18622', imported: false,
  }
  const url = 'https://nas.test/v/'
  let saved = false
  await page.route(api + 'config', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: config })
    check(route, { revision: 0, library_id: 'family', scenario: 'normal', imported: false,
      tmdb_enabled: true, tmdb_token: 'test-token', family_enabled: false, family_password: '',
      connect: { revision: 0, enabled: true, url, ticket: 'ticket', library: 'films' }, bundled: true })
    saved = true
    return route.fulfill({ json: { ...config, configured: true, revision: 1, tmdb_enabled: true, live: true, mode: 'live' } })
  })
  await page.route(api + 'libraries', route => {
    check(route, { url, revision: 0, username: 'family', password: 'test-nas-password' })
    return route.fulfill({ json: { ticket: 'ticket', libraries: [{ id: 'films', name: '家庭电影' }] } })
  })
  await page.route(api + 'search', route => route.fulfill({ json: {
    revision: 0, mode: 'manual', url: '', has_token: false, items: [],
  } }))
  await page.reload()
  await page.locator('summary').filter({ hasText: '飞牛片库' }).click()
  await button(page, '管理飞牛片库').click()
  await expect(field(page, '连接家里的飞牛影视')).toBeChecked()
  await button(page, '下一步').click()
  await expect(field(page, '示例影片')).toHaveCount(0)
  await field(page, 'TMDB 读取令牌').fill('test-token')
  await button(page, '下一步').click()
  await button(page, '下一步').click()
  await expect(field(page, '启用配套 PanSou')).not.toBeChecked()
  await field(page, '启用配套 PanSou').check()
  await field(page, '飞牛影视地址').fill(url)
  await field(page, '飞牛影视用户名').fill('family')
  await field(page, '飞牛影视密码').fill('test-nas-password')
  await button(page, '登录并读取片库').click()
  await page.getByRole('combobox', { name: '共享片库' }).selectOption('films')
  expect(saved).toBeFalsy()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await button(page, '核对并连接片库').click()
  await expect(page.getByText('已连接飞牛影视', { exact: true })).toBeVisible()
  expect(saved).toBeTruthy()
})


test('配套服务免填地址，切换时不发送外接令牌', async ({ page }) => {
  const data = {
    revision: 4, mode: 'demo', url: '', has_token: false, items: [],
    search_configured: false, bundled_pansou: true, using_bundled: false,
  }
  await page.route(api + 'search', route => {
    if (route.request().method() === 'POST') {
      check(route, { revision: 4, mode: 'pansou', bundled: true })
      Object.assign(data, { revision: 5, mode: 'pansou', using_bundled: true, search_configured: true })
    }
    return route.fulfill({ json: data })
  })
  await button(page, '管理自动找片').click()
  const bundled = field(page, '配套 PanSou')
  const external = field(page, '外接 PanSou')
  await expect(bundled).toBeChecked()
  await expect(field(page, 'PanSou 服务地址')).toHaveCount(0)
  await external.check()
  await field(page, 'PanSou 服务地址').fill('https://pan.example.test')
  await field(page, 'PanSou 令牌').fill('discard-me')
  await bundled.check()
  await expect(field(page, 'PanSou 令牌')).toHaveCount(0)
  await external.check()
  await expect(field(page, 'PanSou 令牌')).toHaveValue('')
  await bundled.check()
  await button(page, '检查并保存').click()
  await expect(page.getByRole('status')).toContainText('已保存找片来源')
  await expect(bundled).toBeChecked()
  await external.check()
  await expect(field(page, 'PanSou 服务地址')).toHaveValue('')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})

test('保留已保存的演示选择，移除配套容器后可切换到外部服务', async ({ page }) => {
  const data = {
    revision: 4, mode: 'demo', url: '', has_token: false, items: [],
    search_configured: true, bundled_pansou: true, using_bundled: false,
  }
  await page.route(api + 'search', route => {
    if (route.request().method() === 'POST') {
      check(route, { revision: 4, mode: 'pansou', url: 'https://pan.example.test', token: '' })
      Object.assign(data, { revision: 5, url: 'https://pan.example.test', using_bundled: false })
    }
    return route.fulfill({ json: data })
  })
  await button(page, '管理自动找片').click()
  await expect(field(page, '离线演示')).toBeChecked()
  await button(page, '返回影视墙设置').click()
  Object.assign(data, { mode: 'pansou', bundled_pansou: false, using_bundled: true })
  await button(page, '管理自动找片').click()
  await expect(field(page, '配套 PanSou')).toBeChecked()
  await expect(field(page, '配套 PanSou')).toBeDisabled()
  await expect(page.getByText(/当前部署缺少配套服务/)).toBeVisible()
  await expect(button(page, '检查并保存')).toBeDisabled()
  await expect(field(page, 'PanSou 服务地址')).toHaveCount(0)
  await field(page, '外接 PanSou').check()
  await field(page, 'PanSou 服务地址').fill('https://pan.example.test')
  await button(page, '检查并保存').click()
  await expect(field(page, 'PanSou')).toBeChecked()
})

test('登记已挂载网盘、复制分享、跟踪收录和恢复找片，不写网盘或清除独立转存', async ({ page }) => {
  const share = {
    id: 'link', label: '第七个秋天 2026', drive: 'quark', provider: '夸克网盘', files: [], reason: '请核对影片',
    url: 'https://pan.quark.cn/s/' + 'abc'.repeat(22), code: 'qwer', expires_at: Date.now() / 1000 + 600,
  }
  const item = {
    id: 'movie', target: { kind: 'movie', title: '第七个秋天', year: '2026' }, candidates: [share],
    status: 'review', message: '找到一个候选', attempts: 1, next_run: null, watching: false,
  }
  const data = {
    revision: 4, mode: 'manual', url: '', has_token: false, items: [item], tmdb_enabled: true,
    live: { enabled: true, url: 'https://nas.example.test/v/', library: 'family', home: '' },
    drives: ['115', 'quark', 'baidu'].map(drive => ({ drive, mounted: false, enabled: drive === 'quark',
      destination: drive === 'quark' ? 'a'.repeat(32) : '' })),
  }
  await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { value: {
    writeText: async (value: string) => { document.body.dataset.copied = value },
  } }))
  await page.route(api + 'search', route => route.fulfill({ json: data }))
  await page.route(api + 'mounts', route => {
    check(route, { revision: data.revision, drive: 'quark', enabled: !data.drives[1].mounted })
    data.drives[1].mounted = !data.drives[1].mounted
    data.revision++
    return route.fulfill({ json: data })
  })
  await page.route(api + 'candidates/link/watch', route => {
    check(route, { revision: 5 })
    Object.assign(item, { status: 'queued', candidates: [], watching: true })
    return route.fulfill({ json: data })
  })
  await page.route(api + 'requests/movie/retry', route => {
    check(route, {})
    return route.fulfill({ json: { ok: true } })
  })
  await page.route(api + 'requests/movie/unwatch', route => {
    check(route, { revision: 5 })
    Object.assign(item, { status: 'queued', watching: false })
    return route.fulfill({ json: data })
  })
  await button(page, '管理自动找片').click()
  await page.getByRole('button', { name: /夸克网盘 已配置/ }).click()
  await expect(field(page, '夸克网盘网页会话 Cookie')).toHaveCount(0)
  const register = button(page, '登记已挂载网盘')
  await expect(register).toBeDisabled()
  await page.getByRole('checkbox', { name: /我已在飞牛挂载夸克网盘/ }).check()
  await register.click()
  await expect(page.getByRole('button', { name: /夸克网盘 已登记/ })).toBeVisible()
  await page.getByText('核对分享 · 夸克网盘').click()
  await expect(page.locator('a[href*="pan.quark.cn"]')).toHaveCount(0)
  await expect(button(page, '读取网盘文件')).toBeVisible()
  await button(page, '复制分享信息').click()
  await expect(page.locator('body')).toHaveAttribute('data-copied', share.url + '\n提取码 ' + share.code)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await button(page, '已保存，跟踪入库').click()
  await expect(page.getByText('等待收录', { exact: true })).toBeVisible()
  await expect(button(page, '添加手动来源')).toHaveCount(0)
  await button(page, '立即复查').click()
  await expect(page.getByRole('status')).toContainText('已请求立即复查')
  await button(page, '恢复找片').click()
  await expect(button(page, '添加手动来源')).toBeVisible()
  await button(page, '取消登记').click()
  await expect(page.getByRole('button', { name: /夸克网盘 已配置/ })).toBeVisible()
  await page.getByText('独立转存设置 · 已配置').click()
  await expect(field(page, '接收文件夹 ID')).toHaveValue(data.drives[1].destination)
  await expect(field(page, '夸克网盘网页会话 Cookie')).toHaveValue('')
})
