import { expect, test, type Page } from '@playwright/test'
import { example, ground, roomAt } from '../src/plan'
import type { RoomEntity, RoomInventory } from '../src/devices'
import type { Room } from '../src/rooms'

const light = (id: string, name: string, state = 'off'): RoomEntity =>
  ({ entity_id: 'light.' + id, name, state, unit: null, can_control: true })
const sensor = (id: string, name: string, state: string): RoomEntity =>
  ({ entity_id: 'sensor.' + id, name, state, unit: '°C', can_control: false })
const room = (id: string, name: string): Room => ({ id, name, kind: 'other', area: null, access: 'control' })
const inventory = (id: string, name: string, ...entities: RoomEntity[]): RoomInventory => ({
  access: 'control', stale: false, last_sync: null, devices: [{ binding_id: id, name, entities }],
})
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const refresh = (page: Page) => page.evaluate(() => window.dispatchEvent(new Event('focus')))

async function household(page: Page, floors: number, admin = false) {
  const rooms = [room('living', '客厅'), room('study', '书房'), room('kitchen', '厨房')]
  const lamp = light('kitchen', '料理灯', 'on')
  const a = light('a', '主灯'), b = light('b', '壁灯')
  const cpu = sensor('cpu', 'CPU 温度', '63.5'), air = sensor('air', '室内探头', '21')
  const data: Record<string, RoomInventory> = {
    living: inventory('pair', '双路灯', a, b),
    kitchen: inventory('single', '料理灯', lamp),
  }
  const layout = example('living')
  layout.items.find(i => i.kind === 'lamp')!.binding_id = 'pair'
  const levels = [{ ...ground, rooms: [layout] },
    { id: 'upper', name: '2F', elevation: 330, rooms: [roomAt('study', 0, 0)] }].slice(0, floors)
  const user = { id: 'test', username: '家人', role: admin ? 'admin' : 'member', enabled: true }
  const writes: { path: string; body: unknown }[] = []
  const batches: string[][] = []
  await page.route('**/api/**', route => {
    const request = route.request()
    const { pathname: path, searchParams } = new URL(request.url())
    if (request.method() !== 'GET') {
      const body = request.postDataJSON()
      writes.push({ path, body })
      if (path === '/api/rooms/kitchen/devices/single/control') {
        lamp.state = body.state
        return route.fulfill({ json: { confirmed: true } })
      }
      if (path === '/api/rooms/living/temperature-source' && admin) {
        data.living.temperature_source = body.target && { id: 'chosen', target: body.target }
        return route.fulfill({ status: 204 })
      }
      return route.fulfill({ status: 403 })
    }
    if (path === '/api/auth/session') return route.fulfill({ json: { setup_required: false, user } })
    if (path === '/api/rooms') return route.fulfill({ json: rooms })
    if (path === (admin ? '/api/floor-plan' : '/api/floor-plan/visible')) {
      return route.fulfill({ json: { revision: 1, levels } })
    }
    if (path === '/api/room-devices') {
      const ids = searchParams.getAll('room_id')
      batches.push(ids)
      if (ids.length > 40) return route.fulfill({ status: 422 })
      return route.fulfill({ json: Object.fromEntries(ids.filter(id => rooms.some(r => r.id === id))
        .map(id => [id, data[id] ?? { access: 'control', stale: false, last_sync: null, devices: [] }])) })
    }
    return route.fulfill({ status: 404 })
  })
  return { rooms, layout, data, a, b, cpu, air, writes, batches }
}

for (const floors of [2, 1, 0]) {
  test('T-34 ' + floors + ' 层布局的全屋包含未布置的厨房，楼层选取不虚构位置', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    const home = await household(page, floors)
    await page.goto('/')
    if (floors > 1) await button(page, '全屋').click()
    const quick = page.getByRole('region', { name: '快捷灯控' })
    const kitchen = quick.getByRole('switch', { name: '料理灯' })
    await expect(quick).toContainText('1 / 3 亮着')
    await expect(kitchen).toBeChecked()
    await expect(page.locator('[data-room-marker="kitchen"]')).toHaveCount(0)
    await kitchen.click()
    await expect(quick).toContainText('0 / 3 亮着')
    expect(home.writes).toEqual([{ path: '/api/rooms/kitchen/devices/single/control',
      body: { entity_id: 'light.kitchen', state: 'off' } }])
    if (floors) {
      await button(page, '聚焦楼层 1F').click()
      await expect(quick).toContainText('0 / 2 亮着')
      await expect(kitchen).toHaveCount(0)
      await button(page, '全屋').click()
      await expect(kitchen).toBeVisible()
    } else {
      await expect(page.getByRole('heading', { name: '暂无可查看的户型' })).toBeVisible()
    }
    await page.locator('.im-row').filter({ hasText: '厨房' }).click()
    await expect(quick).toContainText('0 / 1 亮着')
    await button(page, '返回全屋').click()
    await expect(quick).toContainText('0 / 3 亮着')
    home.rooms.pop()
    await refresh(page)
    await expect(kitchen).toHaveCount(0)
    await expect(page.locator('.im-data')).not.toContainText('厨房')
    expect(home.writes).toHaveLength(1)
    expect(await page.pageErrors()).toEqual([])
  })
}

test('T-34 大于 40 个可见房间时分批读取，最后一间的灯仍计入全屋', async ({ page }) => {
  const home = await household(page, 1)
  for (let i = 0; i < 39; i++) home.rooms.push(room('annex' + i, '附房' + i))
  home.data.annex9 = inventory('extra', '顶灯', light('extra', '顶灯', 'on'))
  await page.goto('/')
  await expect(page.locator('.im-quick')).toContainText('2 / 4 亮着')
  expect(home.batches.every(ids => ids.length <= 40)).toBe(true)
  expect(new Set(home.batches.flat())).toEqual(new Set(home.rooms.map(r => r.id)))
  expect(home.writes).toEqual([])
})

test('T-34 后一批查询失败时不会把部分设备数当作全屋总数', async ({ page }) => {
  const home = await household(page, 1)
  for (let i = 0; i < 39; i++) home.rooms.push(room('z' + i, '附房' + i))
  let failed = true
  await page.route('**/api/room-devices?*', route => {
    const ids = new URL(route.request().url()).searchParams.getAll('room_id')
    return failed && ids.length < 40 ? route.fulfill({ status: 503 }) : route.fallback()
  })
  await page.goto('/')
  const retry = button(page, '设备暂不可用，点击重试')
  await expect(retry).toBeVisible()
  await expect(page.locator('.im-section .im-heading')).not.toContainText('台')
  await expect(page.getByRole('switch')).toHaveCount(0)
  failed = false
  await retry.click()
  await expect(page.locator('.im-quick')).toContainText('1 / 3 亮着')
  expect(home.writes).toEqual([])
})

test('T-34 快捷灯控区分可控灯与只读灯，房间全部为空时仍有入口', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 })
  const home = await household(page, 2)
  home.rooms[0].access = home.data.living.access = 'view'
  home.a.can_control = home.b.can_control = false
  home.a.state = home.b.state = 'on'
  await page.goto('/')
  await button(page, '全屋').click()
  await expect(page.locator('.im-quick .im-heading')).toContainText('可控灯 1 / 1 亮着')
  await expect(page.locator('.im-lit')).toHaveText('3 盏灯亮着')
  await expect(page.getByRole('switch')).toHaveCount(1)
  home.data.living.devices = []
  home.data.kitchen.devices = []
  await refresh(page)
  await expect(page.locator('.im-lit')).toHaveCount(0)
  await expect(page.getByRole('switch')).toHaveCount(0)
  await expect(page.locator('.im-row')).toHaveCount(3)
  await page.locator('.im-row').filter({ hasText: '厨房' }).click()
  await expect(page.locator('.im-data')).toContainText('暂无已关联的设备')
  expect(home.writes).toEqual([])
})

test('T-34 只读总览和房间按灯实体计数，模型仍对应一个绑定', async ({ page }) => {
  const home = await household(page, 1)
  home.rooms.splice(1)
  home.rooms[0].access = home.data.living.access = 'view'
  home.a.can_control = home.b.can_control = false
  home.a.state = home.b.state = 'on'
  await page.goto('/')
  for (const count of [2, 1, 0]) {
    if (count < 2) {
      (count ? home.a : home.b).state = 'off'
      await refresh(page)
    }
    await expect(page.locator('.im-section .im-heading')).toContainText('1 台')
    await expect(page.locator('.im-lit')).toHaveText(count + ' 盏灯亮着')
    await expect(page.locator('.im-row small')).toContainText('亮灯 ' + count + ' 盏')
    await expect(page.getByRole('switch')).toHaveCount(0)
    await expect(page.locator('.fp-lamp-pin')).toHaveCount(1)
    await expect(page.locator('.fp-lamp-pin')).toHaveAttribute('data-state', count ? 'on' : 'linked')
  }
  home.a.state = 'unavailable'
  await refresh(page)
  await expect(page.locator('.im-lit')).toContainText('未知')
  await expect(page.locator('.im-row')).not.toContainText('灯已关')
  expect(home.writes).toEqual([])
})

test('T-34 室温由管理员指定，顺序变化不影响读数，来源离线不替换为 CPU 温度', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 })
  const home = await household(page, 2, true)
  home.rooms.splice(2)
  Object.assign(home.layout.items.find(item => item.kind === 'lamp')!, { x: 20, y: 280 })
  home.data.living = inventory('meter', '环境监测', home.cpu, home.air)
  await page.goto('/')
  await button(page, '全屋').click()
  const metric = page.locator('.im-metric')
  const row = page.locator('.im-row').filter({ hasText: '客厅' })
  await expect(page.locator('.reading-name').filter({ hasText: 'CPU 温度' })).toBeVisible()
  await expect(metric).not.toContainText('63.5')
  await expect(row).not.toContainText('63.5')
  await row.click()
  await button(page, '设置室温来源').click()
  const picker = page.getByLabel('室温传感器')
  await expect(picker).toBeInViewport({ ratio: .95 })
  await expect(button(page, '保存室温来源')).toBeInViewport({ ratio: .95 })
  const marker = page.locator('.fp-room-pin[data-room-marker="living"]')
  await marker.click({ trial: true })
  await expect.poll(() => marker.evaluate(pin => {
    const room = pin.getBoundingClientRect()
    const zoom = document.querySelector('.fp-zoom')!.getBoundingClientRect()
    return room.right <= zoom.left || room.bottom <= zoom.top
  })).toBe(true)
  const key = await picker.locator('option').filter({ hasText: '室内探头' }).getAttribute('value')
  await picker.selectOption({ value: key! })
  await button(page, '保存室温来源').click()
  await expect.poll(() => home.writes.length).toBe(1)
  expect(home.writes[0]).toEqual({ path: '/api/rooms/living/temperature-source', body: {
    previous_id: null, target: { binding_id: 'meter', entity_id: 'sensor.air' },
  } })
  home.data.living.devices[0].entities.reverse()
  await page.reload()
  await expect(metric).toContainText('21°C')
  await expect(metric).toContainText('客厅室温')
  await expect(row).toContainText('室温 21°C')
  home.air.state = 'unavailable'
  await refresh(page)
  await expect(metric).toContainText('室温暂不可用')
  await expect(row).toContainText('室温暂不可用')
  await expect(metric).not.toContainText('63.5')
  for (const value of ['  ', '0x15', '2_1']) {
    home.air.state = value
    await refresh(page)
    await expect(page.locator('.room-reading').filter({ hasText: '室内探头' }))
      .toHaveText('室内探头' + value + ' °C')
    await expect(metric).toContainText('室温暂不可用')
  }
  home.air.state = '70'
  home.air.unit = '°F'
  await refresh(page)
  await expect(metric).toContainText('70°F')
  expect(home.writes).toHaveLength(1)
})

test('T-34 同名探头即使读数不同也能按实体区分，刷新后保留原选择', async ({ page }) => {
  const home = await household(page, 0, true)
  home.rooms.splice(1)
  home.cpu.name = home.air.name = '温度'
  home.data.living = inventory('meter', '环境监测', home.air, home.cpu)
  await page.goto('/')
  await page.locator('.im-row').click()
  await button(page, '设置室温来源').click()
  const picker = page.getByLabel('室温传感器')
  const option = picker.locator('option').filter({ hasText: 'sensor.air' })
  await expect(option).toHaveCount(1)
  await picker.selectOption({ value: (await option.getAttribute('value'))! })
  home.data.living.devices[0].entities.reverse()
  home.air.state = '22'
  await refresh(page)
  await expect(option).toContainText('22 °C')
  await button(page, '保存室温来源').click()
  await expect(page.locator('.room-temperature-line')).toContainText('22 °C · 温度 · sensor.air')
  expect(home.data.living.temperature_source?.target?.entity_id).toBe('sensor.air')
})

test('T-34 单一设备温度保留原名，不能自动作为室温，成员无设置入口', async ({ page }) => {
  const home = await household(page, 1)
  home.rooms.splice(1)
  home.data.living = inventory('processor', '主机', home.cpu)
  await page.goto('/')
  await expect(page.locator('.im-row')).toContainText('CPU 温度 63.5°C')
  await expect(page.locator('.im-metric')).not.toContainText('63.5')
  await expect(page.locator('.im-data')).not.toContainText('客厅温度')
  await page.locator('.im-row').click()
  await expect(page.getByText('CPU 温度', { exact: true })).toBeVisible()
  await expect(button(page, '设置室温来源')).toHaveCount(0)
  expect(home.writes).toEqual([])
})

test('T-34 另一位管理员改变来源时旧选择不能覆盖新设置，来源缺失时可解除', async ({ page }) => {
  const home = await household(page, 0, true)
  home.rooms.splice(1)
  const data = home.data.living = inventory('meter', '温度计', home.air)
  await page.goto('/')
  await page.locator('.im-row').click()
  await button(page, '设置室温来源').click()
  await page.getByLabel('室温传感器').selectOption({ index: 1 })
  const save = button(page, '保存室温来源')
  await expect(save).toBeEnabled()
  data.temperature_source = { id: 'other', target: null }
  data.devices = []
  await refresh(page)
  await expect(page.getByRole('alert')).toContainText('室温来源已变更')
  await expect(save).toBeDisabled()
  await button(page, '取消').click()
  await expect(page.locator('.room-temperature')).toContainText('室温暂不可用')
  await button(page, '更改室温来源').click()
  await page.getByLabel('室温传感器').selectOption({ value: '' })
  await save.click()
  await expect(page.locator('.im-data')).toContainText('暂无已关联的设备')
  expect(home.writes).toEqual([{ path: '/api/rooms/living/temperature-source',
    body: { previous_id: 'other', target: null } }])
})
