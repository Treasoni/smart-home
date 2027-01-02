import { expect, test, type Page } from '@playwright/test'
import { ground } from '../src/plan'

const qr = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg=='
const phone = { host: 'smart-home-1234abcd.local', qr, link: 'smarthome-lan://pair/v1/smart-home-1234abcd.local/' + '8a'.repeat(32) }
const fingerprint = Array(32).fill('A1').join(':')
const localUrl = 'https://smart-home-ab12cd34.local:8443/'
const domain = 'homes.example.com'

async function household(page: Page, { remote = false, member = false, withCard = false } = {}) {
  const state = { activation: '', prefix: remote ? 'myhome' : '', offline: false, signedIn: true, writes: [] as string[] }
  const user = { id: '1', username: '家人', role: member ? 'member' : 'admin', enabled: true, cinema: true }
  await page.route('**/api/**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/auth/session') {
      return route.fulfill({ json: {
        setup_required: false, box: true, remote,
        user: state.signedIn ? user : null,
      } })
    }
    if (path === '/api/auth/logout') {
      state.signedIn = false
      return route.fulfill({ status: 204 })
    }
    if (path === '/api/auth/login') {
      state.signedIn = true
      return route.fulfill({ json: user })
    }
    if (path === '/api/floor-plan') {
      return route.fulfill({ json: { revision: 0, levels: [{ ...ground, rooms: [] }] } })
    }
    if (path === '/api/connect') {
      return route.fulfill({ json: { available: true, url: localUrl, host: 'smart-home-ab12cd34.local', fingerprint, qr,
        phone: withCard ? phone : undefined } })
    }
    if (path === '/api/account/remote-access/activate-factory') {
      expect(request.method()).toBe('POST')
      expect(request.headers()['x-smart-home']).toBe('1')
      expect(request.postDataJSON()).toEqual({ confirm: true })
      state.activation = 'activating'
      state.writes.push('consent')
      return route.fulfill({ status: 202, json: { status: state.activation } })
    }
    if (path === '/api/account/remote-access/activate') {
      expect(request.method()).toBe('POST')
      expect(request.headers()['x-smart-home']).toBe('1')
      expect(request.postDataJSON()).toEqual({ code: 'S' + 'A'.repeat(26) })
      state.activation = 'activating'
      return route.fulfill({ status: 202, json: { status: state.activation } })
    }
    if (path === '/api/account/remote-access') {
      if (state.activation) return route.fulfill({ json: { status: state.activation } })
      const method = request.method()
      if (method !== 'GET') {
        expect(request.headers()['x-smart-home']).toBe('1')
        if (method === 'PUT') {
          const { prefix } = request.postDataJSON()
          state.writes.push(prefix)
          if (prefix === 'taken') return route.fulfill({ status: 409, json: { detail: '该域名已被使用。' } })
          state.prefix = prefix
        } else {
          expect(method).toBe('DELETE')
          state.writes.push('DELETE')
          state.prefix = ''
        }
      }
      return route.fulfill({ json: {
        status: state.offline ? 'offline' : state.prefix ? 'online' : 'unbound',
        base_domain: domain,
        prefix: state.prefix || null,
        url: state.prefix ? 'https://' + state.prefix + '.' + domain + '/' : null,
        qr: state.prefix ? qr : null,
      } })
    }
    return route.fulfill({ json: [] })
  })
  return state
}

async function openPhoneConnect(page: Page) {
  await page.getByRole('button', { name: '手机连接' }).click()
  return page.getByRole('dialog', { name: '手机连接' })
}

test('管理员填写域名前缀，绑定成功后可分享公网二维码和家庭备用入口', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 })
  const state = await household(page)
  await page.goto('/')
  await expect(page.getByRole('link', { name: '影视', exact: true })).toHaveAttribute('href', /:18622\/cinema$/)
  await page.getByRole('button', { name: '我的账号' }).click()
  const panel = await openPhoneConnect(page)
  const prefix = panel.getByRole('textbox', { name: '域名前缀' })
  await expect(panel.getByRole('img', { name: '家庭 Wi-Fi 二维码' })).toBeVisible()
  await prefix.fill('bad!')
  await panel.getByRole('button', { name: '绑定域名' }).click()
  await expect(panel.getByRole('alert')).toContainText('请输入 3–32 位')
  expect(state.writes).toEqual([])

  await prefix.fill('taken')
  await panel.getByRole('button', { name: '绑定域名' }).click()
  await expect(panel.getByRole('alert')).toHaveText('该域名已被使用。')
  await expect(panel.getByRole('img', { name: '家庭 Wi-Fi 二维码' })).toBeVisible()

  await prefix.fill('myhome')
  const url = 'https://myhome.' + domain + '/'
  await expect(panel.getByText(url, { exact: true })).toBeVisible()
  await panel.getByRole('button', { name: '绑定域名' }).click()
  await expect(panel.getByRole('link', { name: url })).toHaveAttribute('href', url)
  await expect(panel.getByRole('link', { name: '下载公网二维码' })).toHaveAttribute('download', 'smart-home-public.png')
  await expect(panel.getByRole('img', { name: '公网二维码' })).toHaveAttribute('src', qr)
  expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true)
  await panel.getByText('家庭 Wi-Fi 入口', { exact: true }).click()
  await expect(panel.getByText(fingerprint)).toBeVisible()
  await expect(panel.getByText(localUrl, { exact: true })).toBeVisible()

  state.offline = true
  await panel.getByRole('button', { name: '刷新状态' }).click()
  await expect(panel.getByRole('status').filter({ hasText: '连接中断' })).toBeVisible()
  await expect(panel.getByRole('link', { name: url })).toBeVisible()
  expect(state.writes).toEqual(['taken', 'myhome'])
})

test('公网同域进入影视墙，管理员确认后可以停用公网网址', async ({ page }) => {
  const state = await household(page, { remote: true })
  await page.goto('/')
  await expect(page.getByRole('link', { name: '影视', exact: true })).toHaveAttribute('href', '/wall/')
  await page.getByRole('button', { name: '我的账号' }).click()
  await expect(page.getByRole('link', { name: '影视墙设置' })).toHaveAttribute('href', '/wall/setup')
  const panel = await openPhoneConnect(page)
  const disable = panel.getByRole('button', { name: '停用公网访问' })
  page.once('dialog', dialog => dialog.dismiss())
  await disable.click()
  expect(state.writes).toEqual([])
  page.once('dialog', async dialog => {
    const warning = dialog.message()
    await dialog.accept()
    expect(warning).toContain('当前页面也会断开')
  })
  await disable.click()
  await expect(panel.getByText('已停用公网访问。')).toBeVisible()
  await expect(panel.getByRole('img', { name: '公网二维码' })).toHaveCount(0)
  await expect(panel.getByRole('img', { name: '家庭 Wi-Fi 二维码' })).toBeVisible()
  expect(state.writes).toEqual(['DELETE'])
})

test('家庭成员看不到公网绑定和二维码管理入口', async ({ page }) => {
  await household(page, { remote: true, member: true })
  await page.goto('/')
  await page.getByRole('button', { name: '我的账号' }).click()
  await expect(page.getByRole('button', { name: '修改密码' })).toBeVisible()
  await expect(page.getByRole('button', { name: '手机连接' })).toHaveCount(0)
})

test('退出并重新登录后仍使用当前域名的影视入口', async ({ page }) => {
  await household(page, { remote: true })
  await page.goto('/')
  await page.getByRole('button', { name: '我的账号' }).click()
  await page.getByRole('button', { name: '退出登录' }).click()
  await page.getByRole('textbox', { name: '用户名' }).fill('家人')
  await page.getByLabel('密码', { exact: true }).fill('test-password')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.getByRole('link', { name: '影视', exact: true })).toHaveAttribute('href', '/wall/')
})

test('自装管理员输入一次激活码，自动刷新后再选域名', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 })
  const state = await household(page)
  state.activation = 'activation_required'
  await page.goto('/')
  await page.getByRole('button', { name: '我的账号' }).click()
  const panel = await openPhoneConnect(page)
  const code = panel.getByLabel('自装激活码')
  await expect(code).toHaveAttribute('type', 'password')
  await expect(panel.getByLabel('域名前缀')).toHaveCount(0)
  await code.fill('S' + 'A'.repeat(26))
  await panel.getByRole('button', { name: '激活设备' }).click()
  await expect(panel.getByText('开通中', { exact: true })).toBeVisible()
  await expect(code).toHaveCount(0)
  state.activation = ''
  await expect(panel.getByLabel('域名前缀')).toBeVisible({ timeout: 8000 })
  expect(state.writes).toEqual([])
})

test('预装设备离线自动重试，保留家庭连接卡，撤销后不重复领码', async ({ page }) => {
  const state = await household(page)
  state.activation = 'activation_waiting'
  await page.goto('/')
  await page.getByRole('button', { name: '我的账号' }).click()
  const panel = await openPhoneConnect(page)
  await expect(panel.getByText(/设备会自动重试/)).toBeVisible()
  await expect(panel.getByRole('img', { name: '家庭 Wi-Fi 二维码' })).toBeVisible()
  await expect(panel.getByLabel('自装激活码')).toHaveCount(0)
  state.activation = 'revoked'
  await panel.getByRole('button', { name: '刷新状态' }).click()
  await expect(panel.getByText('已撤销', { exact: true })).toBeVisible()
  await expect(panel.getByLabel('自装激活码')).toHaveCount(0)
  expect(state.writes).toEqual([])
})

test('预装盒子查看、刷新或放弃均不登记，管理员主动登记后才选域名', async ({ page }) => {
  await page.setViewportSize({ width: 340, height: 710 })
  const state = await household(page)
  state.activation = 'factory_ready'
  await page.goto('/')
  await page.getByRole('button', { name: '我的账号' }).click()
  const panel = await openPhoneConnect(page)
  await expect(panel.getByText(/仅在家中使用无需登记/)).toBeVisible()
  await expect(panel.getByLabel('自装激活码')).toHaveCount(0)
  await expect(panel.getByLabel('域名前缀')).toHaveCount(0)
  await panel.getByRole('button', { name: '刷新状态' }).click()
  await expect(panel.getByRole('img', { name: '家庭 Wi-Fi 二维码' })).toBeVisible()
  await panel.getByRole('button', { name: '返回', exact: true }).click()
  await openPhoneConnect(page)
  expect(state.writes).toEqual([])
  await panel.getByRole('button', { name: '同意并登记本机' }).click()
  await expect(panel.getByText('开通中', { exact: true })).toBeVisible()
  state.activation = ''
  const prefix = panel.getByLabel('域名前缀')
  await expect(prefix).toBeVisible({ timeout: 8000 })
  await expect(panel.getByText('https://myhome.' + domain + '/')).toHaveCount(0)
  await prefix.fill('happy')
  await expect(panel.getByText('https://happy.' + domain + '/')).toBeVisible()
  expect(state.writes).toEqual(['consent'])
  expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
})


test('Home 手机卡优先显示，浏览器二维码可单独展开，复制连接码不会绑定公网', async ({ page }) => {
  await page.setViewportSize({ width: 340, height: 730 })
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  const state = await household(page, { withCard: true })
  await page.goto('/')
  await page.getByRole('button', { name: '我的账号' }).click()
  const panel = await openPhoneConnect(page)
  await expect(panel.getByRole('heading', { name: '用 Home 手机端连接' })).toBeVisible()
  await expect(panel.getByRole('link', { name: '下载手机连接卡' })).toHaveAttribute('download', 'home-phone.png')
  await expect(panel.getByRole('img', { name: '手机连接卡' })).toHaveAttribute('src', qr)
  await expect(panel.getByRole('img', { name: '家庭 Wi-Fi 二维码' })).toBeHidden()
  await panel.getByText('无法扫码？使用连接码').click()
  await panel.getByRole('button', { name: '复制连接码' }).click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(phone.link)
  expect(await panel.evaluate(p => p.scrollWidth <= p.clientWidth)).toBe(true)
  await panel.getByText('用浏览器打开家庭网址').click()
  await expect(panel.getByRole('img', { name: '家庭 Wi-Fi 二维码' })).toBeVisible()
  expect(state.writes).toEqual([])
})

test('公网管理员不会看到本地手机连接卡', async ({ page }) => {
  await household(page, { remote: true, withCard: true })
  await page.goto('/')
  await page.getByRole('button', { name: '我的账号' }).click()
  const panel = await openPhoneConnect(page)
  await expect(panel.getByRole('img', { name: '公网二维码' })).toBeVisible()
  await expect(panel.getByText('用 Home 手机端连接')).toHaveCount(0)
  await expect(panel.getByText(phone.link)).toHaveCount(0)
})

test('支持连接卡的中枢从工具栏直达手机连接，不显示旧的证书安装指南', async ({ page }) => {
  await household(page, { withCard: true })
  await page.route('**/', async route => {
    const response = await route.fetch()
    const body = (await response.text()).replace('<html', '<html data-home-lan data-home-pairing')
    await route.fulfill({ response, body })
  })
  await page.goto('/')
  await page.getByRole('button', { name: '连接手机和平板' }).click()
  await expect(page.getByRole('dialog', { name: '手机连接' }).getByRole('img', { name: '手机连接卡' })).toBeVisible()
  await expect(page.getByText('仅限本机使用')).toHaveCount(0)
})
