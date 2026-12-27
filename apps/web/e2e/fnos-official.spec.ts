import { expect, test, type Page, type Route } from '@playwright/test'

const api = '**/api/admin/fnos/official'
const origin = 'https://nas.example.test'
const authorization_url = origin + ':443/signin?state=temporary'
const ticket = 'temporary-ticket'
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const entry = (page: Page) => page.getByRole('link', { name: '飞牛官方授权' })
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
  await page.context().route('https://**', () => { throw new Error('测试禁止访问飞牛和外部服务') })
  await page.route('**/api/**', route => { throw new Error('意外请求 ' + new URL(route.request().url()).pathname) })
  await page.route('**/api/admin/session', route => route.fulfill({
    json: { enabled: true, authenticated: true, claimed: true, bundled: false },
  }))
  await page.route('**/api/admin/fnos/config', route => route.fulfill({ json: {
    mode: 'simulation', configured, revision: 48, library_id: 'family', scenario: 'normal', imported: false,
    libraries: [{ id: 'family', name: '家庭片库', description: '电影和剧集' }],
    tmdb_enabled: false, family_enabled: false, family_port: '18622',
  } }))
  await page.route(api, route => {
    expect(route.request().method()).toBe('GET')
    counts.reads++
    return route.fulfill({ json: local })
  })
  await page.goto(direct ? '/setup#fnos-official' : '/setup')
  if (!direct) {
    await expect(entry(page)).toBeVisible()
    expect(counts.reads).toBe(0)
    await entry(page).click()
  }
  await expect(page.getByRole('heading', { name: '飞牛官方授权' })).toBeVisible()
  await expect.poll(() => counts.reads).toBe(1)
  return { counts, local }
}

async function start(page: Page) {
  await expect(button(page, '开始授权')).toBeDisabled()
  await page.getByRole('checkbox', { name: /我已了解权限范围/ }).check()
  await button(page, '开始授权').click()
}

async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
}

test('首次设置前即可授权，检查容量、按需浏览文件夹并解除本地连接', async ({ page }) => {
  const { counts, local } = await setup(page)
  const requests: object[] = []
  const long = '目录'.repeat(65)
  const saved = { ...local, connected: true, revision: 8 }
  await page.route(api + '/start', route => {
    post(route, { origin, revision: 7 })
    return route.fulfill({ json: { authorization_url, ticket, expires_in: 300 } })
  })
  await page.route(api + '/finish', route => {
    post(route, { revision: 7, ticket, code: 'unique-secret' })
    return route.fulfill({ json: { ...saved, baidu: {
      state: 'authorized', message: '应用可以访问', total: 2 ** 41, used: 0, free: 2 ** 41,
    } } })
  })
  await page.route(api + '/folders', route => {
    const { path, page: index } = route.request().postDataJSON()
    post(route, { revision: 8, path, page: index })
    requests.push({ path, page: index })
    const folders = path === '/' && index === 2 ? [{ name: long, path: '/' + long }] : []
    return route.fulfill({ json: { folders, more: path === '/' && index === 1 } })
  })
  await page.route(api + '/check', route => {
    post(route, { revision: 8 })
    return route.fulfill({ json: { ...saved, revision: 9, baidu: { state: 'unknown', message: '请检查应用权限' } } })
  })
  await page.route(api + '/disconnect', route => {
    post(route, { revision: 9 })
    return route.fulfill({ json: { ...local, revision: 10 } })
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
  await button(page, '确认授权并检查').click()
  await expect(page.getByText('百度网盘已授权')).toBeVisible()
  await expect(page.getByText('2 TiB')).toHaveCount(2)
  await expect(page.getByText('0 字节')).toBeVisible()
  await expect(code(page)).toHaveCount(0)
  await expect(page).toHaveURL(/\/setup#fnos-official$/)
  expect(await page.evaluate(() => JSON.stringify([history.state, localStorage, sessionStorage]))).not.toContain('unique-secret')
  expect(requests).toHaveLength(0)
  await button(page, '查看文件夹').click()
  await button(page, '下一页').click()
  await button(page, long).click()
  await expect(button(page, '上一级')).toBeVisible()
  await fits(page)
  await button(page, '上一级').click()
  await expect(button(page, long)).toBeVisible()
  await button(page, '上一页').click()
  await expect(button(page, '上一页')).toBeDisabled()
  expect(requests).toEqual([{ path: '/', page: 1 }, { path: '/', page: 2 }, { path: '/' + long, page: 1 },
    { path: '/', page: 2 }, { path: '/', page: 1 }])
  await button(page, '重新检查').click()
  await expect(page.getByText('请检查应用权限')).toBeVisible()
  await expect(button(page, '查看文件夹')).toHaveCount(0)
  await expect(page.getByText('2 TiB')).toHaveCount(0)
  await button(page, '解除本地连接').click()
  await button(page, '取消').click()
  await button(page, '解除本地连接').click()
  await button(page, '确认解除').click()
  await expect(page.getByText('已解除本地连接。')).toBeVisible()
  await button(page, '返回影视墙设置').click()
  await expect(page).toHaveURL(/\/setup$/)
  await expect(page.getByRole('heading', { name: '选择共享片库' })).toBeVisible()
  expect(counts.reads).toBe(1)
})

test('剩余空间按字节计算，忽略免费额度，异常容量不影响文件夹浏览', async ({ page }) => {
  const { local } = await setup(page, { connected: true, direct: true })
  const quota = [
    { total: 2 ** 41, used: 2 ** 39, free: 2 ** 30 },
    { total: 42, used: 42 },
    { total: 42, free: 1 },
    { total: 42, used: 43, free: 1 },
  ]
  await page.route(api + '/check', route => route.fulfill({ json: { ...local,
    baidu: { state: 'authorized', message: '已连接', ...quota.shift() },
  } }))
  await button(page, '检查百度网盘').click()
  await expect(page.locator('dd')).toHaveText(['2 TiB', '512 GiB', '1.5 TiB'])
  await expect(page.getByText('1.5 TiB')).toHaveAttribute('title', '1,649,267,441,664 字节')
  await fits(page)
  await button(page, '重新检查').click()
  await expect(page.locator('dd')).toHaveText(['42 字节', '42 字节', '0 字节'])
  for (const expected of [['42 字节'], ['42 字节', '43 字节']]) {
    await button(page, '重新检查').click()
    await expect(page.locator('dd')).toHaveText(expected)
    await expect(page.getByText(/暂时无法计算剩余空间/)).toBeVisible()
    await expect(button(page, '查看文件夹')).toBeEnabled()
  }
})

test('已有配置按需加载官方授权，未部署时仅展示 Compose 说明', async ({ page }) => {
  await setup(page, { configured: true, available: false })
  await expect(page.getByText(/deploy\/compose.fnos-cli.yaml/)).toBeVisible()
  await expect(button(page, '开始授权')).toHaveCount(0)
  await fits(page)
  await page.goBack()
  await expect(page.getByRole('heading', { name: '影视墙已就绪' })).toBeVisible()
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
    post(route, { ticket: ticket + 4, revision: 7, code: 'rejected' })
    return route.fulfill({ status: 422, json: { detail: '授权码过期，请重新开始。' } })
  })
  await start(page)
  await expect(page.getByRole('alert')).toContainText('授权地址与飞牛入口不符')
  await expect(page.getByRole('link', { name: '打开飞牛授权页' })).toHaveCount(0)
  await button(page, '开始授权').click()
  await expect(page.getByRole('alert')).toContainText('授权地址与飞牛入口不符')
  await expect(code(page)).toHaveCount(0)
  await button(page, '开始授权').click()
  await code(page).fill('cancelled')
  await button(page, '取消授权').click()
  await expect(page.getByText(/已取消本次授权/)).toBeVisible()
  await start(page)
  await expect(code(page)).toHaveValue('')
  await code(page).fill('rejected')
  await button(page, '确认授权并检查').click()
  await expect(page.getByRole('alert')).toContainText('授权码过期')
  await expect(code(page)).toHaveCount(0)
  await expect(button(page, '开始授权')).toBeDisabled()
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
  await button(page, '确认授权并检查').click()
  await expect(page.getByRole('alert')).toContainText('不要粘贴网址')
  await expect(code(page)).toHaveValue('')
  await code(page).fill('will-expire')
  await page.clock.fastForward(301000)
  await expect(page.getByRole('alert')).toContainText('本次授权已过期')
  await expect(page.getByRole('link', { name: '打开飞牛授权页' })).toHaveCount(0)
  await expect(code(page)).toHaveCount(0)
  await expect(button(page, '开始授权')).toBeDisabled()
})

test('已连接状态不会自动查网盘，检查失败不自动重试，允许手动再查', async ({ page }) => {
  const { local } = await setup(page, { connected: true, direct: true })
  let calls = 0
  await page.route(api + '/check', route => {
    post(route, { revision: 7 })
    if (++calls === 1) return route.fulfill({ status: 503, json: { detail: '应用暂不可用' } })
    return route.fulfill({ json: { ...local, baidu: { state: 'unavailable', message: '请检查百度账号' } } })
  })
  await expect(button(page, '检查百度网盘')).toBeEnabled()
  expect(calls).toBe(0)
  await button(page, '检查百度网盘').click()
  await expect(page.getByRole('alert')).toContainText('应用暂不可用')
  await expect(button(page, '检查百度网盘')).toBeEnabled()
  expect(calls).toBe(1)
  await button(page, '检查百度网盘').click()
  await expect(page.getByText('百度网盘授权不可用')).toBeVisible()
  await expect(button(page, '查看文件夹')).toHaveCount(0)
  expect(calls).toBe(2)
})
