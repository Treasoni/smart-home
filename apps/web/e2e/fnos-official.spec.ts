import { expect, test, type Page, type Route } from '@playwright/test'

const api = '**/api/admin/fnos/official'
const origin = 'https://nas.example.test'
const authorization_url = origin + ':443/signin?state=temporary'
const ticket = 'temporary-ticket'
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const code = (page: Page) => page.getByLabel('一次性授权码', { exact: true })

test.use({ viewport: { width: 320, height: 820 }, isMobile: true, hasTouch: true })

function post(route: Route, body: object) {
  expect(route.request().method()).toBe('POST')
  expect(route.request().headers()['x-smart-home']).toBe('1')
  expect(route.request().postDataJSON()).toEqual(body)
}

async function setup(page: Page, { configured = false, available = true, connected = false, direct = false } = {}) {
  const local = { available, connected, revision: 7, origin }
  const counts = { reads: 0 }
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.context().route(url => url.protocol === 'https:' || url.hostname !== '127.0.0.1',
    () => { throw new Error('测试禁止访问飞牛和外部服务') })
  await page.route('**/api/**', route => { throw new Error('意外请求 ' + new URL(route.request().url()).pathname) })
  await page.route('**/api/admin/session', route => route.fulfill({
    json: { enabled: true, authenticated: true, claimed: true, bundled: false },
  }))
  await page.route('**/api/admin/fnos/config', route => route.fulfill({ json: {
    mode: 'simulation', configured, revision: 48, library_id: 'family', scenario: 'normal', imported: false,
    libraries: [{ id: 'family', name: '家庭片库', description: '电影和剧集' }],
    tmdb_enabled: false, family_enabled: false, family_port: '18622',
  } }))
  await page.route('**/api/admin/fnos/search', route => route.fulfill({ json: {
    revision: 48, mode: 'manual', url: '', has_token: false, items: [],
  } }))
  await page.route(api, route => {
    expect(route.request().method()).toBe('GET')
    counts.reads++
    return route.fulfill({ json: local })
  })
  await page.goto(direct ? '/setup#fnos-official' : '/setup')
  await expect(page.getByRole('heading', { name: '飞牛官方授权' })).toBeVisible()
  await expect.poll(() => counts.reads).toBe(1)
  return { counts, local }
}

async function start(page: Page) {
  await expect(button(page, '连接飞牛')).toBeDisabled()
  await page.getByRole('checkbox', { name: /我已了解权限范围/ }).check()
  await button(page, '连接飞牛').click()
}

async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
}

test('首次设置前即可授权，只连接飞牛，不读取网盘容量或文件夹', async ({ page }) => {
  const { counts, local } = await setup(page)
  await page.route(api + '/start', route => {
    post(route, { origin, revision: 7 })
    return route.fulfill({ json: { authorization_url, ticket, expires_in: 300 } })
  })
  await page.route(api + '/finish', route => {
    post(route, { revision: 7, ticket, code: 'unique-secret', skip_baidu: true })
    return route.fulfill({ json: { ...local, connected: true, revision: 8 } })
  })
  await page.route(api + '/disconnect', route => {
    post(route, { revision: 8 })
    return route.fulfill({ json: { ...local, revision: 9 } })
  })
  await expect(page.getByText(/文件写入、Docker 管理/)).toBeVisible()
  await fits(page)
  await start(page)
  const login = page.getByRole('link', { name: '打开飞牛授权页' })
  await expect(login).toHaveAttribute('href', authorization_url)
  await expect(login).toHaveAttribute('target', '_blank')
  await expect(login).toHaveAttribute('rel', 'noopener noreferrer')
  await expect(code(page)).toHaveAttribute('type', 'password')
  await expect(code(page)).toHaveAttribute('autocomplete', 'off')
  await fits(page)
  await code(page).fill(' unique-secret ')
  await button(page, '确认授权').click()
  await expect(page.getByText('已连接飞牛')).toBeVisible()
  await expect(code(page)).toHaveCount(0)
  await expect(page).toHaveURL(/\/setup$/)
  expect(await page.evaluate(() => JSON.stringify([history.state, localStorage, sessionStorage]))).not.toContain('unique-secret')
  await expect(button(page, '查看文件夹')).toHaveCount(0)
  await expect(button(page, '检查百度网盘')).toHaveCount(0)
  await page.getByText('如何在飞牛连接 115、夸克和百度网盘？').click()
  await expect(page.getByText(/文件管理 → 远程挂载 → 挂载网盘/)).toBeVisible()
  await expect(page.getByRole('link', { name: '飞牛建库教程' })).toHaveAttribute('href', /help.fnnas.com/)
  await fits(page)
  await button(page, '解除本地连接').click()
  await button(page, '取消').click()
  await button(page, '解除本地连接').click()
  await button(page, '确认解除').click()
  await expect(page.getByText('已解除本地连接。')).toBeVisible()
  expect(counts.reads).toBe(1)
})

test('局域网 HTTP 须确认明文风险，地址改变后重新确认，连通后按原端口授权', async ({ page }) => {
  const { local } = await setup(page)
  const nas = 'http://192.168.1.20:5666'
  const address = page.getByLabel('飞牛桌面地址')
  const login = page.getByRole('link', { name: '打开飞牛授权页' })
  const allow = page.getByRole('checkbox', { name: /同意使用 HTTP 明文连接/ })
  let resume!: () => void
  const checking = new Promise<void>(resolve => { resume = resolve })
  const url = nas + '/signin?state=temporary'
  await page.route(api + '/start', async route => {
    post(route, { origin: nas + '/v/', revision: 7, allow_http: true })
    await checking
    await route.fulfill({ json: { authorization_url: url, ticket, expires_in: 300 } })
  })
  await page.route(api + '/finish', route => {
    post(route, { revision: 7, ticket, code: 'one-time', skip_baidu: true })
    return route.fulfill({ json: { ...local, origin: nas, connected: true, revision: 8 } })
  })
  await expect(allow).toHaveCount(0)
  await address.fill(nas)
  await expect(page.getByText(/登录密码、授权码和令牌/)).toBeVisible()
  await allow.check()
  await address.fill(nas + '/v/')
  await expect(allow).not.toBeChecked()
  await fits(page)
  await start(page)
  await expect(page.getByText('影视墙正在检查飞牛地址…')).toBeVisible()
  await expect(login).toHaveCount(0)
  await expect(address).toBeDisabled()
  resume()
  await expect(login).toHaveAttribute('href', url)
  await code(page).fill('one-time')
  await button(page, '确认授权').click()
  await expect(page.getByText('已连接飞牛')).toBeVisible()
  await expect(page.getByText(nas, { exact: true })).toBeVisible()
  await expect(code(page)).toHaveCount(0)
  await fits(page)
})

test('拦截非局域网 HTTP 和错误入口，检查失败或授权地址改变时不收取授权码', async ({ page }) => {
  await setup(page)
  const nas = 'http://172.16.0.31'
  const address = page.getByLabel('飞牛桌面地址')
  let checks = 0
  await page.route(api + '/start', route => {
    post(route, { origin: nas, revision: 7, allow_http: true })
    if (++checks === 1) return route.fulfill({ status: 422, json: { detail: '无法连接飞牛端口，请检查地址。' } })
    const url = [nas + ':5666/signin', 'https://172.16.0.31/signin', nas + '/other'][checks - 2]
    return route.fulfill({ json: { authorization_url: url, ticket, expires_in: 300 } })
  })
  for (const invalid of ['nas.test', '172.32.0.2', '10.1', '127.0.0.1', 'u:p@192.168.1.20', '10.1.1.1/v/?a=2']) {
    await address.fill('http://' + invalid)
    await start(page)
    await expect(page.getByRole('alert')).toContainText('HTTP 只支持局域网')
  }
  expect(checks).toBe(0)
  await address.fill(nas)
  await start(page)
  await expect(page.getByRole('alert')).toContainText('无法连接飞牛端口')
  await expect(code(page)).toHaveCount(0)
  for (let n = 2; n <= 4; n++) {
    await button(page, '连接飞牛').click()
    await expect.poll(() => checks).toBe(n)
    await expect(page.getByRole('alert')).toContainText('授权地址与飞牛入口不符')
    await expect(code(page)).toHaveCount(0)
  }
})

test('未准备好授权时可以重新检测，仍可直接选片', async ({ page }) => {
  const { local } = await setup(page, { configured: true, available: false })
  await expect(page.getByText(/请更新原安装后重新检测/)).toBeVisible()
  await expect(page.getByText(/docker compose/i)).toHaveCount(0)
  await expect(button(page, '连接飞牛')).toHaveCount(0)
  local.available = true
  await button(page, '重新检测飞牛授权').click()
  await expect(button(page, '连接飞牛')).toBeVisible()
  await expect(page.getByRole('link', { name: '打开影视墙' })).toHaveAttribute('href', '/cinema')
  await fits(page)
})

test('直接进入授权页，拒绝跨域和降级链接，取消和失败后清空票据与授权码', async ({ page }) => {
  await setup(page, { direct: true })
  let starts = 0
  let exchanges = 0
  await page.route(api + '/start', route => {
    post(route, { origin, revision: 7 })
    const url = ['https://elsewhere.example.test/signin', 'http://nas.example.test/signin'][starts++] ?? authorization_url
    return route.fulfill({ json: { authorization_url: url, ticket: ticket + starts, expires_in: 180 } })
  })
  await page.route(api + '/cancel', route => {
    post(route, { ticket: ticket + 3, revision: 7 })
    return route.fulfill({ json: { ok: true } })
  })
  await page.route(api + '/finish', route => {
    exchanges++
    post(route, { ticket: ticket + 4, revision: 7, code: 'rejected', skip_baidu: true })
    return route.fulfill({ status: 422, json: { detail: '授权码过期，请重新开始。' } })
  })
  await start(page)
  await expect(page.getByRole('alert')).toContainText('授权地址与飞牛入口不符')
  await expect(page.getByRole('link', { name: '打开飞牛授权页' })).toHaveCount(0)
  await button(page, '连接飞牛').click()
  await expect(page.getByRole('alert')).toContainText('授权地址与飞牛入口不符')
  await expect(code(page)).toHaveCount(0)
  await button(page, '连接飞牛').click()
  await code(page).fill('cancelled')
  await button(page, '取消授权').click()
  await expect(page.getByText(/已取消本次授权/)).toBeVisible()
  await start(page)
  await expect(code(page)).toHaveValue('')
  await code(page).fill('rejected')
  await button(page, '确认授权').click()
  await expect(page.getByRole('alert')).toContainText('授权码过期')
  await expect(code(page)).toHaveCount(0)
  await expect(button(page, '连接飞牛')).toBeDisabled()
  expect(exchanges).toBe(1)
})

test('误粘网址不提交，超时立即移除授权链接与输入框', async ({ page }) => {
  await page.clock.install()
  await setup(page, { direct: true })
  await page.route(api + '/start', route => {
    post(route, { revision: 7, origin })
    return route.fulfill({ json: { authorization_url, ticket, expires_in: 300 } })
  })
  await start(page)
  await code(page).fill(authorization_url)
  await button(page, '确认授权').click()
  await expect(page.getByRole('alert')).toContainText('不要粘贴网址')
  await expect(code(page)).toHaveValue('')
  await code(page).fill('will-expire')
  await page.clock.fastForward(301000)
  await expect(page.getByRole('alert')).toContainText('本次授权已过期')
  await expect(page.getByRole('link', { name: '打开飞牛授权页' })).toHaveCount(0)
  await expect(code(page)).toHaveCount(0)
  await expect(button(page, '连接飞牛')).toBeDisabled()
})

test('旧授权链接在已连接时显示飞牛状态，无网盘管理入口', async ({ page }) => {
  await setup(page, { configured: true, connected: true, direct: true })
  await expect(page.getByText('已连接飞牛')).toBeVisible()
  await expect(button(page, '检查百度网盘')).toHaveCount(0)
  await expect(button(page, '查看文件夹')).toHaveCount(0)
  await expect(page.getByText('选择共享片库')).toHaveCount(0)
})
