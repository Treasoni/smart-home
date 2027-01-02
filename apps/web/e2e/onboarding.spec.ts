import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'
import { brandChoices, links, matchModel, type Guidance } from '../src/onboarding'
import type { HAState } from '../src/ha'
import { disconnectHA, loginAdmin } from './homeSession'

const url = 'http://127.0.0.1:' + (process.env.SMART_HOME_E2E_HA_PORT ?? '18733')
const headers = { 'X-Smart-Home': '1' }
const credentials = { url, token: process.env.SMART_HOME_E2E_HA_TOKEN }
const write = { headers, failOnStatusCode: true }
const mode = (page: Page, value: string) => page.request.get(url + '/mode/' + value, { failOnStatusCode: true })
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const link = (page: Page, name: string) => page.getByRole('link', { name, exact: true })

async function setup(page: Page, initial: string, scenario: (rooms: string[]) => Promise<void>) {
  await loginAdmin(page)
  const { request } = page
  await mode(page, initial)
  const rooms: string[] = []
  try {
    for (const name of ['客厅', '书房']) {
      const response = await request.post('/api/rooms', { ...write, data: { name, kind: name === '客厅' ? 'living' : 'study' } })
      rooms.push((await response.json()).id)
    }
    await request.put('/api/ha', { ...write, data: credentials })
    await page.goto('/')
    await button(page, '设备中心').click()
    await button(page, '添加设备').click()
    await expect(page.getByLabel('搜索品牌或准确型号')).toBeVisible()
    await scenario(rooms)
  } finally {
    await mode(page, 'normal')
    const version = (await (await request.get('/api/ha')).json()).config_version
    if (version) await disconnectHA(page, version)
    for (const room of rooms) await request.delete('/api/rooms/' + room, write)
  }
}

async function outside(page: Page, name: string) {
  const popup = page.waitForEvent('popup')
  await link(page, name).click()
  const tab = await popup
  await expect(tab.locator('body')).toContainText('Isolated HA onboarding page')
  return tab
}

async function reopenGuide(page: Page, linkName: string) {
  await expect(page.getByRole('heading', { name: '回到原 HA 页面继续' })).toBeVisible()
  await expect(link(page, linkName)).toHaveCount(0)
  await page.getByText('没看到配置向导，或已经关闭', { exact: true }).click()
  await expect(link(page, linkName)).toBeVisible()
}

async function checkWidth(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
}

test('型号精确匹配，集成来源分开，任意发现文本不能构造跳转', () => {
  expect(matchModel('Tapo L530E')?.domain).toBe('tplink')
  expect(matchModel('L530')).toBeUndefined()
  expect(matchModel('Sonoff B05-BL')?.domain).toBe('sonoff')
  expect(matchModel('B05')).toBeUndefined()
  expect(matchModel('Yeelight YLDP13YL')?.domain).toBe('yeelight')
  expect(matchModel('MJTD01YL')?.requirement).toContain('不支持自动发现')
  expect(matchModel('xiaomi.motion.pir1g')).toBeUndefined()
  expect(brandChoices('米家')[0].domain).toBe('xiaomi_home')
  const state = { url, status: 'connected' } as HAState
  const info = { marketplace: true } as Guidance
  expect(links(state, info, 'xiaomi_home').project).toBe(
    url + '/marketplace/repository?owner=XiaoMi&repository=ha_xiaomi_home&category=integration')
  expect(links(state, info, 'xiaomi_miio').project).toBeUndefined()
  expect(links(state, info, 'xiaomi_miot').project).toContain('owner=al-one&repository=hass-xiaomi-miot')
  expect(links(state, info, 'localtuya').project).toContain('owner=rospogrigio&repository=localtuya')
  expect(brandChoices('易微联')[0].domain).toBe('sonoff')
  expect(links(state, info, 'https://example.org').setup).toBeUndefined()
  expect(links({ ...state, url: url + '/foo' }, info, 'xiaomi_home')).toEqual({})
})

test('尚未连接 HA 时可查型号，直接回到连接入口', async ({ page }) => {
  await loginAdmin(page)
  await page.setViewportSize({ width: 320, height: 660 })
  await page.goto('/')
  await button(page, '设备中心').click()
  await button(page, '添加设备').click()
  await page.getByLabel('搜索品牌或准确型号').fill('L530E')
  await page.getByRole('button', { name: /Tapo.*Home 待验证/ }).click()
  await expect(page.getByText(/使用 HA 内置 TP-Link 集成/)).toBeVisible()
  await checkWidth(page)
  await button(page, '去连接').click()
  await expect(page.getByLabel('实例地址')).toBeVisible()
})

test('社区页直达 Sonoff 项目，已安装后复用配置入口', async ({ page }) => {
  await setup(page, 'onboard', async () => {
    await button(page, '设备中心').last().click()
    await button(page, 'Marketplace 社区集成').click()
    await button(page, '引导我接入Sonoff LAN').click()
    const tab = await outside(page, '打开 Sonoff LAN 项目')
    await mode(page, 'installed')
    await tab.close()
    await page.reload()
    await expect(link(page, '打开 Sonoff LAN 项目')).toHaveCount(0)
    await reopenGuide(page, '去 HA 配置')
    await expect(link(page, '去 HA 配置')).toHaveAttribute('href', url + '/config/integrations/dashboard/add?domain=sonoff')
  })
})

test('手机从米家项目回到授权，取消、刷新、离线恢复和分配后保留设备身份', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await setup(page, 'onboard', async () => {
    await checkWidth(page)
    await page.screenshot({ path: 'test-results/onboarding-phone.png', fullPage: true })
    await page.getByLabel('搜索品牌或准确型号').fill('xiaomi.motion.pir1')
    await page.getByRole('button', { name: /小米人体传感器.*Home 待验证/ }).click()
    await expect(page.getByText(/http:\/\/homeassistant.local:8123/)).toBeVisible()
    await expect(page.getByText(/若自动打开配置向导/)).toBeVisible()
    await expect(page.getByRole('region', { name: '接入结果' })).toHaveCount(0)
    await expect(link(page, '打开小米官方项目')).toBeInViewport({ ratio: 1 })
    await expect(page.getByRole('link', { name: /查看型号依据 · 小米人体传感器/ })).toBeVisible()
    await page.screenshot({ path: 'test-results/onboarding-install.png', fullPage: true })
    await page.getByText('第一次打开看到了英文风险提示', { exact: true }).click()
    await expect(page.getByText(/I understand the risks and agree/)).toBeVisible()
    await expect(page.getByText(/拿不准就点「返回」/)).toBeVisible()
    const project = await outside(page, '打开小米官方项目')
    await mode(page, 'installed')
    await project.close()
    await page.reload()
    await expect(page.getByText(/已识别米家集成/)).toBeVisible()
    await checkWidth(page)
    await expect(page.getByText(/已识别米家集成.*无需再次添加/)).toBeVisible()
    await expect(page.getByRole('region', { name: '接入结果' })).toHaveCount(0)
    await page.screenshot({ path: 'test-results/onboarding-resume.png', fullPage: true })
    await reopenGuide(page, '在 HA 配置米家')
    const setupTab = await outside(page, '在 HA 配置米家')
    await setupTab.close()
    await page.reload()
    await expect(page.getByText(/等待授权和家庭选择/)).toBeVisible()
    await expect(page.getByText('已在 HA 中接入')).toHaveCount(0)
    expect(await page.evaluate(() => JSON.stringify(sessionStorage))).not.toContain(credentials.token!)
    await reopenGuide(page, '在 HA 配置米家')
    const retry = await outside(page, '在 HA 配置米家')
    await mode(page, 'offline')
    await retry.close()
    await page.reload()
    await expect(page.getByText(/等待 HA 恢复连接/)).toBeVisible()
    await mode(page, 'imported')
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect(page.getByText(/本次新增 2 台 · 此前已接入 0 台/)).toBeVisible()
    await expect(page.getByText('同名厂商的旧协议灯')).toHaveCount(0)
    await expect(page.getByText(/只读 · 照度 150 lx/)).toBeVisible()
    await expect(page.getByText('同名建议')).toHaveCount(1)
    await expect(page.getByLabel('房间 · 门厅感应')).toHaveValue('')
    await page.getByLabel('房间 · 门厅感应').selectOption({ label: '书房' })
    await checkWidth(page)
    await page.screenshot({ path: 'test-results/onboarding-results.png', fullPage: true })
    await button(page, '确认分配 2 台').click()
    await expect(page.getByText(/已分配 2 台设备/)).toBeVisible()
    await mode(page, 'expired')
    await button(page, '检查新设备').click()
    await expect(link(page, '在 HA 重新授权')).toBeVisible()
    await mode(page, 'partial')
    await button(page, '检查新设备').click()
    await expect(page.getByText(/上次的 1 台设备已不在/)).toBeVisible()
    await expect(page.getByText('门厅感应')).toHaveCount(0)
    await expect(button(page, '确认分配 1 台')).toHaveCount(0)
    await mode(page, 'imported')
    await button(page, '检查新设备').click()
    await expect(page.getByText('门厅感应')).toBeVisible()
    await expect(page.getByRole('combobox')).toHaveCount(0)
    await button(page, '返回设备中心').click()
    await expect(button(page, '添加设备')).toBeVisible()
    expect(await page.evaluate(() => Object.keys(sessionStorage).some(k => k.startsWith('home.onboarding.')))).toBe(false)
  })
})

test('发现易来后确认，已有 Hue 同步，同一清单批量分配并按房间控制', async ({ page, request }) => {
  await setup(page, 'imported', async ([living, study]) => {
    const search = page.getByLabel('搜索品牌或准确型号')
    await search.fill('xiaomi.motion.pir1')
    await page.getByRole('button', { name: /已在 HA 中 · 1 台/ }).click()
    await expect(page.locator('.import-device')).toHaveCount(1)
    await expect(page.getByText('门厅感应')).toBeVisible()
    await button(page, '添加设备').click()
    await search.clear()
    await page.getByRole('button', { name: /书房台灯.*确认配对/ }).click()
    await expect(page.getByRole('heading', { name: '确认发现的设备' })).toBeVisible()
    const tab = await outside(page, '在 HA 确认发现的设备')
    await mode(page, 'paired')
    await tab.close()
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    await expect(page.getByText(/本次新增 1 台/)).toBeVisible()
    await expect(page.getByText(/可开关/)).toHaveCount(1)
    await button(page, '添加设备').click()
    await page.getByRole('button', { name: /同步已有设备/ }).click()
    await expect(page.getByText('客厅落地灯')).toBeVisible()
    await expect(page.getByText(/本次新增 1 台 · 此前已接入 6 台/)).toBeVisible()
    await expect(page.getByText('同名建议')).toHaveCount(3)
    await page.screenshot({ path: 'test-results/onboarding-house.png', fullPage: true })
    await button(page, '确认分配 3 台').click()
    await expect(page.getByText(/已分配 3 台设备/)).toBeVisible()
    await button(page, '检查新设备').click()
    await expect(button(page, '确认分配 3 台')).toHaveCount(0)
    const account = { username: '家庭' + randomUUID().slice(0, 8), password: randomUUID() }
    const created = await page.request.post('/api/users', { ...write, data: account })
    const access = '/api/users/' + (await created.json()).id + '/room-permissions'
    await page.request.patch(access, { ...write, data: { changes: [{ room_id: living, previous: 'none', access: 'control' }] } })
    await request.post('/api/auth/login', { ...write, data: account })
    const livingPath = '/api/rooms/' + living + '/devices'
    const studyPath = '/api/rooms/' + study + '/devices'
    const family = (await (await request.get(livingPath, { failOnStatusCode: true })).json()).devices
    expect(family.map((d: { name: string }) => d.name).sort()).toEqual(['米家灯', '客厅落地灯'].sort())
    const desk = (await (await page.request.get(studyPath)).json()).devices[0]
    expect((await request.get(studyPath)).status()).toBe(404)
    const operation = { headers, data: { entity_id: 'light.wifi', state: 'on' } }
    expect((await request.post(studyPath + '/' + desk.binding_id + '/control', operation)).status()).toBe(404)
    expect((await request.post(livingPath + '/' + desk.binding_id + '/control', operation)).status()).toBe(404)
    const mi = family.find((d: { name: string }) => d.name === '米家灯')
    await request.post(livingPath + '/' + mi.binding_id + '/control',
      { ...write, data: { entity_id: 'light.mi', state: 'on' } })
    await page.setViewportSize({ width: 390, height: 844 })
    await page.locator('.import-device').filter({ hasText: '书房台灯' }).getByRole('button', { name: '书房' }).click()
    const light = page.getByRole('dialog').getByRole('switch', { name: '台灯' })
    await expect(light).not.toBeChecked()
    await light.click()
    await expect(light).toBeChecked()
    await expect(light).toBeEnabled()
    await checkWidth(page)
    await page.screenshot({ path: 'test-results/onboarding-control.png' })
    const calls = await (await request.get(url + '/calls')).json()
    expect(calls).toEqual([{ service: 'turn_on', entity_id: 'light.mi' }, { service: 'turn_on', entity_id: 'light.wifi' }])
    const finalRoom = (await (await request.get(livingPath)).json()).devices
    expect(finalRoom.find((d: { name: string }) => d.name === '米家灯').entities[0].state).toBe('on')
  })
})

test('分配只提交已展开的建议，跨入口重复和绑定不可用时可恢复', async ({ page }) => {
  await setup(page, 'many', async () => {
    await page.route('**/api/bindings?*', route => route.fulfill({ status: 502, json: { detail: '绑定暂不可读' } }))
    await button(page, '检查新设备').click()
    await expect(page.getByText('绑定暂不可读')).toBeVisible()
    await page.getByRole('button', { name: /同步已有设备/ }).click()
    await expect(page.getByText(/暂时无法核对房间绑定/)).toBeVisible()
    await expect(page.locator('.import-device')).toHaveCount(30)
    await expect(page.getByRole('combobox')).toHaveCount(0)
    await page.unroute('**/api/bindings?*')
    await button(page, '检查新设备').click()
    const first = page.getByRole('combobox', { name: '房间 · 备选灯 0', exact: true })
    const second = page.getByRole('combobox', { name: '房间 · 备选灯 1', exact: true })
    await expect(first).toHaveValue('')
    await expect(second).toHaveValue('')
    await expect(button(page, '确认分配 26 台')).toBeEnabled()
    await first.selectOption({ label: '客厅' })
    await second.selectOption({ label: '书房' })
    await expect(button(page, '确认分配 28 台')).toBeDisabled()
    await expect(page.getByText(/有两条记录可能/)).toBeVisible()
    await second.selectOption('')
    await button(page, '确认分配 27 台').click()
    await expect(page.getByText(/已分配 27 台设备/)).toBeVisible()
    const version = (await (await page.request.get('/api/ha')).json()).config_version
    const saved = await (await page.request.get('/api/bindings?config_version=' + version)).json()
    expect(saved).toHaveLength(27)
    expect(saved.some((item: { name: string }) => item.name === '备选灯 33')).toBe(false)
    await expect(page.getByText(/另一入口已在客厅/)).toBeVisible()
    await page.getByRole('button', { name: /再显示 30 台/ }).click()
    await expect(button(page, '确认分配 7 台')).toBeVisible()
  })
})

test('旧版、未知型号、能力受限和实例变更均有退路', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 660 })
  await setup(page, 'legacy', async () => {
    const query = page.getByLabel('搜索品牌或准确型号')
    await query.fill('unknown-123')
    await expect(page.getByText('暂无接入记录')).toBeVisible()
    await query.fill('米家')
    await page.getByRole('button', { name: /米家 · 小米/ }).click()
    await expect(page.getByText(/未确认 Marketplace 可用/)).toBeVisible()
    await expect(link(page, '打开小米官方项目')).toHaveCount(0)
    await checkWidth(page)
    await mode(page, 'restricted')
    await button(page, '检查新设备').click()
    await expect(page.getByText(/当前 HA 未提供设备来源/)).toBeVisible()
    await button(page, '同步已有设备').click()
    await expect(page.getByText('客厅落地灯')).toBeVisible()
    await checkWidth(page)
    await button(page, '添加设备').click()
    await query.clear()
    await expect(page.getByText(/当前连接无法读取发现列表/)).toBeVisible()
    await mode(page, 'installed')
    await button(page, '检查新设备').click()
    await expect(page.getByText('书房台灯')).toBeVisible()
    await page.getByRole('button', { name: /米家 · 小米/ }).click()
    const tab = await outside(page, '在 HA 配置米家')
    const version = (await (await page.request.get('/api/ha')).json()).config_version
    await page.request.put('/api/ha?config_version=' + version, { ...write, data: credentials })
    await tab.close()
    await page.reload()
    await expect(button(page, '添加设备')).toBeVisible()
    await expect(link(page, '在 HA 配置米家')).toHaveCount(0)
  })
})

test.describe('轻量应用在家庭窗口之外完成 HA 授权', () => {
  test.use({ userAgent: 'SmartHomeLink/1 iOS', viewport: { width: 320, height: 670 } })
  test('复制项目地址后保留原步骤，不在家庭窗口加载外站', async ({ page, context }) => {
    let copied = ''
    await page.exposeFunction('saveLink', (text: string) => { copied = text })
    await page.addInitScript(() => Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: (text: string) => (window as unknown as { saveLink: (s: string) => Promise<void> }).saveLink(text) },
    }))
    await setup(page, 'onboard', async () => {
      const home = page.url()
      await page.getByLabel('搜索品牌或准确型号').fill('xiaomi.motion.pir1')
      await page.getByRole('button', { name: /小米人体传感器.*Home 待验证/ }).click()
      const target = link(page, '打开小米官方项目')
      const path = url + '/marketplace/repository?owner=XiaoMi&repository=ha_xiaomi_home&category=integration'
      await expect(target).toHaveAttribute('href', path)
      await target.click()
      const prompt = page.getByRole('dialog', { name: '在浏览器中继续' })
      await expect(prompt).toBeVisible()
      await expect(prompt.locator('code')).toHaveText(path)
      await page.screenshot({ path: 'test-results/native-ha-link.png' })
      await checkWidth(page)
      expect(context.pages()).toHaveLength(1)
      expect(page.url()).toBe(home)
      expect(copied).toBe('')
      await prompt.getByRole('button', { name: '复制链接' }).click()
      await expect(prompt.getByRole('status')).toHaveText('链接已复制')
      expect(copied).toBe(path)
      await prompt.getByRole('button', { name: '关闭' }).click()
      await mode(page, 'installed')
      await page.reload()
      await expect(page.getByText(/已识别米家集成/)).toBeVisible()
      await expect(prompt).toHaveCount(0)
      await reopenGuide(page, '在 HA 配置米家')
    })
  })
})
