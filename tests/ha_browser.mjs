// Simulated provider, real HA frontend and Home. No requests to a Xiaomi account.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium, expect, devices } = createRequire(new URL('../apps/web/package.json', import.meta.url))('@playwright/test')
const { url, home, password, token, marketplace, mainland } = JSON.parse(readFileSync(0, 'utf8'))
const label = (en, zh) => mainland ? zh : en
for (const origin of [url, home]) assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'chrome' })
let step = 'create test home'
try {
  const context = await browser.newContext({
    ...(mainland ? devices['Pixel 7'] : { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true }),
    locale: label('en-US', 'zh-CN'), serviceWorkers: 'block',
  })
  context.setDefaultTimeout(18000)
  const page = await context.newPage()
  const post = async (path, data, method = 'POST') => {
    const response = await page.request.fetch(home + '/api/' + path, {
      method, headers: { 'X-Smart-Home': '1' }, data, maxRedirects: 0,
    })
    assert.ok(response.ok(), path + ' ' + response.status())
  }
  await post('auth/setup', { username: 'LabOwner', password: randomUUID() })
  await post('rooms', { name: 'Lab', kind: 'living' })
  await post('ha', { url, token }, 'PUT')

  // The test browser has no physical Wi-Fi or mDNS. Return the simulated
  // authorization code only to this fresh HA, never to an address from a link.
  let callback = false
  await context.route('**/*', async route => {
    const request = new URL(route.request().url())
    if (request.origin === url || request.origin === home) return route.continue()
    if (!callback && request.origin === 'https://account.xiaomi.com' && route.request().isNavigationRequest()) {
      const redirect = new URL(request.searchParams.get('redirect_uri'))
      assert.equal(redirect.origin, 'http://homeassistant.local:8123')
      assert.match(redirect.pathname, /^\/api\/webhook\/[A-Za-z0-9_-]+$/)
      const state = request.searchParams.get('state')
      assert.ok(state)
      const location = url + redirect.pathname + '?' + new URLSearchParams({ code: 'lab-only', state })
      callback = true
      return route.fulfill({ status: 302, headers: { location } })
    }
    return route.abort()
  })

  step = 'Home device chooser'
  await page.goto(home)
  await page.getByRole('button', { name: '设备中心', exact: true }).click()
  await page.getByRole('button', { name: '添加设备', exact: true }).click()
  await page.getByRole('button', { name: /米家 · 小米/ }).click()
  const opened = page.waitForEvent('popup')
  await page.getByRole('link', { name: marketplace ? '打开小米官方项目' : '在 HA 配置米家' }).click()
  const setup = await opened
  step = 'HA sign-in'
  await setup.locator('input[name=username],input[type=text]').first().fill('testowner')
  const secret = setup.locator('input[type=password]').first()
  await secret.fill(password)
  await secret.press('Enter')
  if (marketplace) {
    step = 'Marketplace warning in disposable HA'
    await setup.getByText('I understand the risks and agree', { exact: true }).last().click()
    await setup.getByRole('button', { name: label('Continue', '继续'), exact: true }).last().click()
    step = 'Xiaomi Home release check'
    const install = { name: label('Install', '安装'), exact: true }
    await setup.getByRole('button', install).filter({ visible: true }).last().click({ timeout: 35000 })
    const dialog = setup.getByRole('dialog', { name: 'Xiaomi Home', exact: true })
    // HA renders the install text inside nested shadow roots.
    const release = (await dialog.ariaSnapshot()).replace(/\s+/g, '')
    const shows = text => release.includes(text.replace(/\s+/g, ''))
    assert.ok(shows(label('Xiaomi Home is made by XiaoMi.', 'Xiaomi Home 是由 XiaoMi 开发的。')))
    assert.ok(shows(label('This installs Xiaomi Home version v0.5.0 in Home Assistant.', '安装 Xiaomi Home 的 v0.5.0 版本。')))
    step = 'confirm the pinned install in the active dialog'
    // The confirmation is slotted into the dialog, not a DOM child of it.
    await setup.getByRole('button', install).filter({ visible: true }).last().click()
    step = 'start configuration in the original tab'
    await setup.getByRole('dialog', { name: label('Risk Notice', '风险告知') }).waitFor({ timeout: 90000 })
    step = 'check downloaded files and enable the simulated provider'
    const verified = await page.request.post(url + '/api/services/lab_mock/after_install', {
      data: {}, headers: { Authorization: 'Bearer ' + token }, maxRedirects: 0,
    })
    assert.equal(verified.status(), 200)
    await page.bringToFront()
    await page.reload()
    await expect(page.getByText(/已识别米家集成.*无需再次添加/)).toBeVisible({ timeout: 15000 })
    await expect(page.getByRole('link', { name: '在 HA 配置米家' })).toHaveCount(0)
    await setup.bringToFront()
    console.log('Marketplace: pinned Xiaomi Home installed, files verified, original HA wizard retained')
  } else {
    step = 'HA confirmation'
    await setup.getByRole('heading', { name: label(/set up Xiaomi Home/, /Xiaomi Home/) }).waitFor()
    await setup.getByRole('button', { name: label(/^OK$/, /^(确定|确认|OK)$/) }).last().click()
  }
  step = 'risk notice'
  const notice = label('I am aware of the above risks and willing to voluntarily assume any risks associated with the use of the integration.',
    '我已悉知以上风险并自愿承担因使用集成所带来的相关风险。')
  await setup.getByText(notice, { exact: true }).last().click()
  const next = () => setup.getByRole('button', { name: label('Next', '下一步'), exact: true }).last().click()
  step = 'accept test notice'
  await next()
  step = 'region'
  const region = { name: label(/Login Region/, /登录地区/) }
  const picker = setup.getByRole('button', region).or(setup.getByRole('combobox', region))
  if (mainland) {
    // HA can expose the label before the selected value. Only accept the
    // current control, even if the region also appears in explanatory text.
    const active = picker.filter({ visible: true })
    await expect.poll(async () => (await active.count()) === 1 &&
      (await active.ariaSnapshot()).includes('中国大陆')).toBe(true)
  } else {
    await picker.or(setup.getByText('中国大陆', { exact: true })).filter({ visible: true }).first().click()
    await setup.getByText('United States', { exact: true }).filter({ visible: true }).last().click()
  }
  await next()
  step = 'simulated login and webhook'
  const popup = context.waitForEvent('page')
  await setup.getByRole('link', { name: label('Click here to login', '请点击此处进行登录') }).click()
  const result = await popup
  step = 'callback result'
  // Xiaomi's success page tries window.close() immediately. The original
  // HA tab reaching household selection is stronger evidence than its HTML.
  const household = setup.getByText(/Test home\s*\[\s*3(?!\d)[^\]]*\]/).last()
  await household.waitFor()
  assert.ok(callback)
  if (!result.isClosed()) await result.close()
  step = 'choose one household'
  await household.click()
  await next()
  await setup.getByRole('button', { name: label('Finish', '完成'), exact: true }).last().click()
  step = 'HA device count'
  await setup.getByRole('link', { name: label(/3 devices/, /3\s*(个|台)?\s*设备/) }).first().waitFor()
  await setup.close()

  step = 'Home return and assignment'
  await page.bringToFront()
  await page.reload()
  await expect(page.getByText(/本次新增 3 台 · 此前已接入 0 台/)).toBeVisible({ timeout: 18000 })
  await expect(page.locator('.import-device')).toHaveCount(3)
  await expect(page.getByText('synthetic-3')).toHaveCount(0)
  await page.getByRole('button', { name: '确认分配 3 台' }).click()
  await expect(page.getByText(/已分配 3 台设备/)).toBeVisible({ timeout: 15000 })
  console.log('Mobile Chrome: Home → Xiaomi Home → simulated login → HA household → Home room assignment passed')
} catch (error) {
  for (const view of browser.contexts()[0].pages()) {
    const tree = await view.locator('body').ariaSnapshot({ timeout: 1200 }).catch(() => '')
    const flags = ['Xiaomi Home', 'I am aware', 'Login Region', 'Error', 'Finish', 'Next', 'Save login',
      'Click here to login', 'Test home', 'Success', 'Do you want to set up', 'Already in progress']
    console.log('Test UI markers', flags.filter(s => tree.includes(s)).join(', '))
  }
  // Browser traces or raw exceptions can contain one-time redirect values.
  console.error('Browser test failed at ' + step + ' (' + error.name + ')')
  process.exitCode = 1
} finally {
  await browser.close()
}
