import { expect, test, type Page } from '@playwright/test'
import { loginAdmin } from './homeSession'

const trigger = (p: Page) => p.getByRole('button', { name: '连接手机和平板', exact: true })
const modal = (p: Page) => p.getByRole('dialog', { name: '连接手机和平板' })
const qr = (p: Page) => p.getByRole('img', { name: '家庭中控连接二维码' })
const retry = (p: Page) => p.getByRole('button', { name: '重新检查', exact: true })
const png = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
const ready = (host: string) => ({
  state: 'ready', mode: 'mac', url: 'https://' + host + ':8443/', qr: png,
  fingerprint: Array.from({ length: 32 }, (_, n) => n.toString(16).toUpperCase().padStart(2, '0')).join(':'),
  download: true,
})

test('T-36 本机登录页直接打开连接指南，保留已填内容，显示两种证书和完整指纹', async ({ page }) => {
  const card = ready('192.168.33.62')
  await page.route('**/api/mobile-access', route => route.fulfill({ json: card }))
  await page.goto('/')
  await page.getByLabel('用户名', { exact: true }).fill('临时输入')
  await trigger(page).click()
  await expect(modal(page)).toBeVisible()
  await expect(qr(page)).toBeVisible()
  await expect(page.getByText(card.url, { exact: true })).toBeVisible()
  const cert = page.getByRole('link', { name: /下载证书/ })
  await expect(cert).toHaveAttribute('href', '/api/mobile-access/ca.cer')
  await page.getByRole('button', { name: 'Android' }).click()
  await expect(cert).toHaveAttribute('href', '/api/mobile-access/ca.crt')
  await page.getByText('核对家庭证书指纹').click()
  const lines = await modal(page).locator('.mobile-fingerprint code span').allTextContents()
  expect(lines.join(':')).toBe(card.fingerprint)
  await page.getByText('换房间或换 Wi-Fi 后怎么办？').click()
  await expect(modal(page).getByText(/不改变房间和设备绑定/)).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(modal(page)).toHaveCount(0)
  await expect(page.getByLabel('用户名', { exact: true })).toHaveValue('临时输入')
  await expect(trigger(page)).toBeFocused()
  await page.evaluate(() => { location.hash = '#mobile-access' })
  await expect(qr(page)).toBeVisible()
  await expect(page).not.toHaveURL(/#mobile-access/)
})

test('T-36 工具栏接入、复制、暗色与窄屏，关闭后不切换当前管理页面', async ({ page }) => {
  await loginAdmin(page)
  const card = ready('10.1.2.3')
  await page.route('**/api/mobile-access', route => route.fulfill({ json: card }))
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await page.goto('/')
  await page.getByRole('navigation').getByRole('button', { name: '房间', exact: true }).click()
  await page.getByRole('button', { name: '切换到深色模式' }).click()
  await trigger(page).click()
  await page.getByRole('button', { name: '复制网址' }).click()
  await expect(page.getByText('已复制')).toBeVisible()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(card.url)
  for (const width of [320, 360, 375, 390, 404, 405, 430, 510, 561, 650, 768, 811, 880, 905, 941, 1021, 1041, 1121, 1180, 1251, 1440]) {
    await page.setViewportSize({ width, height: 844 })
    await expect(qr(page)).toBeVisible()
    const fit = await page.evaluate(() => {
      const top = document.querySelector('.topbar')!
      const dialog = document.querySelector('dialog')!
      const last = document.querySelector('.account-button')!.getBoundingClientRect()
      const logo = document.querySelector('.brand')!.getBoundingClientRect()
      const tools = document.querySelector('.tools')!.getBoundingClientRect()
      return top.scrollWidth <= top.clientWidth + 1 && last.right <= innerWidth + 1 &&
        dialog.scrollWidth <= dialog.clientWidth + 1 && tools.top < logo.bottom + 1
    })
    expect(fit, 'width ' + width).toBe(true)
    if (width >= 1121) await expect(page.locator('.topbar .status')).toBeVisible()
  }
  await modal(page).getByRole('button', { name: '关闭', exact: true }).click()
  await expect(page.getByRole('navigation').getByRole('button', { name: '房间', exact: true })).toHaveAttribute('aria-current', 'page')
})

test('T-36 长用户名和影视入口同时出现时，连接按钮和账号仍在工具栏内', async ({ page }) => {
  await loginAdmin(page)
  await page.route('**/api/auth/session', async route => {
    const source = await route.fetch()
    const session = await source.json()
    await route.fulfill({ json: { ...session, box: true,
      user: { ...session.user, username: '一楼客厅家庭中控管理员', cinema: true } } })
  })
  await page.goto('/')
  const cinema = page.getByRole('link', { name: '影视', exact: true })
  for (const width of [320, 405, 561, 810, 811, 871, 1021, 1040, 1041, 1121, 1180, 1250, 1251, 1280, 1440]) {
    await page.setViewportSize({ width, height: 820 })
    await expect(cinema).toBeInViewport({ ratio: 1 })
    await expect(trigger(page)).toBeInViewport({ ratio: 1 })
    await expect(page.getByRole('button', { name: '我的账号' })).toBeInViewport({ ratio: 1 })
    expect(await page.locator('header').evaluate(el => el.scrollWidth), String(width)).toBeLessThanOrEqual(width)
  }
})

test('T-36 地址自动变化，停用离线旧码并拒绝异常目标', async ({ page }) => {
  let response: object = ready('192.168.50.4')
  await page.route('**/api/mobile-access', route => route.fulfill({ json: response }))
  await page.goto('/#mobile-access')
  await expect(qr(page)).toBeVisible()
  response = ready('192.168.50.8')
  await expect(modal(page).getByText('https://192.168.50.8:8443/')).toBeVisible({ timeout: 8000 })
  await expect(modal(page)).not.toContainText('192.168.50.4')
  await expect(modal(page).getByRole('status').filter({ hasText: '地址已更新' })).toBeVisible()
  for (const state of ['offline', 'checking', 'stopped', 'error', 'local']) {
    response = { mode: 'mac', state }
    await retry(page).click()
    await expect(qr(page)).toHaveCount(0)
    await expect(modal(page)).not.toContainText('192.168.50.8')
    if (state === 'stopped') await expect(page.getByRole('link', { name: /启动手机入口/ })).toBeVisible()
  }
  for (const bad of ['127.0.0.1', '172.32.12.9', '192.168.1.5@evil.invalid']) {
    response = ready(bad)
    await retry(page).click()
    await expect(modal(page)).toContainText('暂时无法获取地址')
    await expect(qr(page)).toHaveCount(0)
  }
})

test('T-36 新网络必须在主机确认，旧请求不能覆盖换址后的二维码', async ({ page }) => {
  await loginAdmin(page)
  const challenge = 'a'.repeat(32)
  let posted = 0
  let calls = 0
  let release!: () => void
  const wait = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/mobile-access', async route => {
    const n = ++calls
    if (n === 1) {
      await wait
      await route.fulfill({ json: ready('10.0.0.1') })
    } else if (!posted) {
      await route.fulfill({ json: { mode: 'mac', state: 'confirm', candidate: '10.1.0.3', challenge } })
    } else await route.fulfill({ json: ready('10.1.0.3') })
  })
  await page.route('**/api/mobile-access/approve', async route => {
    expect(route.request().method()).toBe('POST')
    expect(route.request().postDataJSON()).toEqual({ challenge })
    posted++
    await route.fulfill({ status: 204 })
  })
  await page.goto('/')
  await trigger(page).click()
  await expect.poll(() => calls).toBe(1)
  await retry(page).click()
  await expect(modal(page)).toContainText('10.1.0.3')
  await expect(qr(page)).toHaveCount(0)
  expect(posted).toBe(0)
  await page.getByRole('button', { name: '确认这是家庭网络并开启' }).click()
  await expect(qr(page)).toBeVisible()
  release()
  await expect(modal(page)).toContainText('https://10.1.0.3:8443/')
  await expect(modal(page)).not.toContainText('10.0.0.1')
  expect(posted).toBe(1)
})

test('T-36 只提供本机服务时不显示无效二维码', async ({ page }) => {
  await page.goto('/')
  await trigger(page).click()
  await expect(modal(page)).toContainText('仅限本机使用')
  await expect(qr(page)).toHaveCount(0)
  await expect(modal(page).getByRole('link')).toHaveCount(0)
})
