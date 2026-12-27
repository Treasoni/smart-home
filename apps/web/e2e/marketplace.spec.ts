import { expect, test } from '@playwright/test'
import type { HAState } from '../src/ha'
import { ground } from '../src/plan'
import { inventoryBaseline, marketplaceLink, marketplaceSupport, newInventory, searchProjects } from '../src/marketplace'

test('Marketplace 仅为已连接且版本支持的 HA 根地址提供入口', () => {
  const state = { status: 'connected', version: '2026.11.0', url: 'https://homeassistant.local:8123' } as const
  for (const version of ['2026.11.0', '2026.12.3', '2027.1.0', '2027.02']) {
    expect(marketplaceLink({ ...state, version })).toBe(state.url + '/marketplace')
  }
  for (const version of ['2026.9.7', '2026.10.12', '2025.12.0']) {
    expect(marketplaceSupport(version)).toBe('legacy')
    expect(marketplaceLink({ ...state, version })).toBeUndefined()
  }
  for (const version of [null, 'unknown', '2026.11.0b1', '2026.13.0', '2027.0', '2026.12.0.dev1']) {
    expect(marketplaceSupport(version)).toBe('unknown')
    expect(marketplaceLink({ ...state, version })).toBeUndefined()
  }
  for (const status of ['auth_failed', 'unconfigured', 'error', 'offline'] as const) {
    expect(marketplaceLink({ ...state, status })).toBeUndefined()
  }
  for (const url of [null, '//homeassistant.local', 'javascript:void(0)', 'file:///tmp',
    state.url + '/other', state.url + '?ref=other', state.url + '#extra', 'https://name@localhost']) {
    expect(marketplaceLink({ ...state, url })).toBeUndefined()
  }
  expect(searchProjects('米家')).toHaveLength(2)
  expect(searchProjects('易微联 LAN')[0].repository).toBe('AlexxIT/SonoffLAN')
  expect(searchProjects('https://invalid.local')).toHaveLength(0)
})

test('Marketplace 新增项按登记编号比较，忽略改名、原设备脱离和未注册状态', () => {
  const device = { id: 'lamp', name: '灯', manufacturer: null, model: null }
  const entity = { registry_id: 'a', entity_id: 'light.a', device_id: 'lamp', name: '灯', state: 'on', unit: null }
  const before = inventoryBaseline({ devices: [device], entities: [entity] })
  const result = newInventory(before, {
    devices: [{ ...device, name: '台灯' }, { ...device, id: 'second' }],
    entities: [
      { ...entity, entity_id: 'light.renamed', device_id: null },
      { ...entity, registry_id: 'b', device_id: null },
      { ...entity, registry_id: null, device_id: null, entity_id: 'light.temp' },
      { ...entity, registry_id: 'c', entity_id: 'light.child' },
    ],
  })
  expect([...result.devices]).toEqual(['second'])
  expect([...result.independent]).toEqual(['b'])
})

test('Marketplace 旧版与未知版本保留指南，切换连接重置清单，独立实体可单独查看', async ({ page }) => {
  const snapshot: HAState = {
    config_version: 1, url: 'http://homeassistant.local:8123', status: 'connected', version: '2026.10.1',
    last_sync: null, last_attempt: null, error: null, entities: [],
    devices: [{ id: '1', name: '原有设备', model: null, manufacturer: null }],
  }
  const writes: string[] = []
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    if (route.request().method() !== 'GET') writes.push(path)
    if (path === '/api/auth/session') return route.fulfill({ json: {
      setup_required: false, user: { id: '1', username: '管理员', role: 'admin', enabled: true },
    } })
    if (path === '/api/ha' || path === '/api/ha/sync') return route.fulfill({ json: snapshot })
    if (path === '/api/floor-plan') return route.fulfill({ json: { revision: 0, levels: [ground] } })
    return route.fulfill({ json: [] })
  })
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  const shortcut = page.getByRole('link', { name: '打开 Marketplace' })
  const refresh = () => page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await page.goto('/')
  await button('切换到深色模式').click()
  await button('设备中心').click()
  await button('Marketplace 社区集成').click()
  await expect(page.getByText(/当前版本早于/)).toBeVisible()
  await expect(shortcut).toHaveCount(0)
  await page.setViewportSize({ width: 320, height: 780 })
  await expect(page.getByText('安装前请备份 HA。')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await page.screenshot({ path: 'test-results/marketplace-old.png' })
  snapshot.version = 'unknown'
  await refresh()
  await expect(page.getByText(/无法确认版本或地址/)).toBeVisible()
  await expect(shortcut).toHaveCount(0)
  snapshot.version = '2026.12.3'
  await refresh()
  await expect(shortcut).toHaveAttribute('href', snapshot.url + '/marketplace')
  await button('查找社区项目').click()
  await page.getByLabel('搜索社区项目').fill('易微联')
  await expect(page.locator('.community-project')).toHaveCount(1)
  await expect(page.getByRole('link', { name: 'AlexxIT/SonoffLAN' })).toHaveAttribute('rel', 'noopener noreferrer')
  // Never touch the system clipboard. Exercise both permission outcomes in the page.
  await page.evaluate(() => {
    Object.defineProperty(navigator, 'clipboard', { value: {
      writeText: async (text: string) => {
        if (document.body.dataset.copied) throw new Error('Permission denied')
        document.body.dataset.copied = text
      },
    } })
  })
  await button('复制搜索词 · Sonoff LAN').click()
  await expect(page.locator('body')).toHaveAttribute('data-copied', 'SonoffLAN')
  await button('复制搜索词 · Sonoff LAN').click()
  await expect(page.getByText('请手动复制搜索词「SonoffLAN」')).toBeVisible()
  await button('返回接入指南').click()
  snapshot.config_version++
  snapshot.url = 'http://127.0.0.1:8123'
  snapshot.devices[0].id = 'other'
  await refresh()
  await expect(shortcut).toHaveAttribute('href', snapshot.url + '/marketplace')
  await expect(page.getByLabel('搜索社区项目')).toHaveValue('')
  snapshot.entities.push({ registry_id: 'sensor', device_id: null, entity_id: 'sensor.new',
    name: '新增温度计', state: '20', unit: '°C' })
  await button('同步设备').click()
  await expect(page.getByText(/新增 1 个独立注册实体/)).toBeVisible()
  await button('查看新增项').click()
  await expect(page.getByText('新增温度计')).toBeVisible()
  await expect(button('绑定房间 · 新增温度计')).toBeEnabled()
  await expect(page.getByText('原有设备')).toHaveCount(0)
  expect(writes).toEqual(['/api/ha/sync'])
})
