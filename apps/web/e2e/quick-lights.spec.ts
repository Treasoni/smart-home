import { expect, test, type Page } from '@playwright/test'
import { example, ground } from '../src/plan'
import type { RoomInventory } from '../src/devices'

const pin = (page: Page) => page.getByRole('button', { name: '切换客厅的落地灯1', exact: true })
const select = (page: Page) => page.getByRole('button', { name: '选择客厅的落地灯1', exact: true })
const toggle = (page: Page, name = '落地灯') => page.getByRole('switch', { name, exact: true })
const entity = (name: string, id: string) =>
  ({ name, entity_id: 'light.' + id, state: 'off', unit: null, can_control: true })
const first = { method: 'POST', path: '/api/rooms/living/devices/floor/control', body: { entity_id: 'light.floor', state: 'on' } }
const second = { method: 'POST', path: '/api/rooms/living/devices/desk/control', body: { entity_id: 'light.desk', state: 'on' } }

function gate() {
  let release!: () => void
  const wait = new Promise<void>(resolve => { release = resolve })
  return { wait, release }
}

// Keep the room permission, the device snapshot and the command response independently controllable.
async function household(page: Page, reply?: 'timeout' | 'unconfirmed' | 'denied' | 'offline' | Promise<void>) {
  const room = { id: 'living', name: '客厅', kind: 'living', area: null, access: 'control' }
  const user = { id: 'member', username: '家人', role: 'member', enabled: true }
  const layout = example(room.id)
  layout.items.find(i => i.kind === 'lamp')!.binding_id = 'floor'
  const floor = entity('落地灯', 'floor')
  const desk = entity('台灯', 'desk')
  const data: RoomInventory = { access: 'control', stale: false, last_sync: null, devices: [
    { binding_id: 'floor', name: floor.name, entities: [floor] },
    { binding_id: 'desk', name: desk.name, entities: [desk] },
  ] }
  const writes: { method: string; path: string; body: unknown }[] = []
  const home = { layout, floor, desk, data, writes, reads: 0, queries: [] as unknown[], queryFails: false }
  await page.route('**/api/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (request.method() !== 'GET') {
      const body = request.postDataJSON()
      if (path === '/api/rooms/living/devices/floor/query' && request.method() === 'POST') {
        home.queries.push(body)
        if (home.queryFails || data.stale) return route.fulfill({ status: 502, json: { detail: '未能核实灯态' } })
        return route.fulfill({ json: { state: floor.state } })
      }
      writes.push({ method: request.method(), path, body })
      if (path === first.path) {
        if (reply === 'timeout') return route.abort('timedout')
        if (reply === 'offline') {
          data.stale = true
          floor.can_control = desk.can_control = false
          return route.fulfill({ status: 502, json: { detail: '无法确认灯光状态' } })
        }
        if (reply === 'unconfirmed') return route.fulfill({ json: { confirmed: false } })
        if (reply === 'denied') {
          data.access = 'view'
          return route.fulfill({ status: 403, json: { detail: '房间控制权限已撤销' } })
        }
        await reply
      }
      const item = [floor, desk].find(e => e.entity_id === body.entity_id)
      if (item) item.state = body.state
      return route.fulfill({ json: { confirmed: true } })
    }
    if (path === '/api/auth/session') return route.fulfill({ json: { setup_required: false, user } })
    if (path === '/api/rooms') return route.fulfill({ json: [room] })
    if (path === '/api/floor-plan/visible') return route.fulfill({ json: { levels: [{ ...ground, rooms: [layout] }] } })
    if (path === '/api/room-devices') {
      home.reads++
      return route.fulfill({ json: { [room.id]: data } })
    }
    return route.fulfill({ status: 404, json: { detail: '未知请求' } })
  })
  return home
}

test.describe('T-26 手机快捷灯控', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true })

  test('模型代码尚未下载时即可操作灯，首次绘图使用最新状态', async ({ page }) => {
    const home = await household(page)
    const model = gate()
    let blocked = false
    await page.route(/\/PlanPreview(?:\.tsx|-[^/]+\.js)(?:\?.*)?$/, async route => {
      blocked = true
      await model.wait
      await route.continue()
    })
    try {
      await page.goto('/', { waitUntil: 'domcontentloaded' })
      await expect.poll(() => blocked).toBe(true)
      await expect(page.locator('.fp-lamp-pin')).toHaveCount(0)
      await toggle(page).tap()
      await expect(toggle(page)).toBeChecked()
      expect(home.writes).toEqual([first])
    } finally {
      model.release()
    }
    await expect(pin(page)).toHaveAttribute('data-state', 'on')
    expect(home.writes).toEqual([first])
  })

  test('点标签后同一盏灯只发一次，另一盏可独立操作并先收到确认', async ({ page }) => {
    const slow = gate()
    const home = await household(page, slow.wait)
    await page.goto('/')
    try {
      await pin(page).tap()
      await expect(toggle(page)).toBeDisabled()
      await expect(page.locator('.im-data')).toContainText('开启中')
      await expect(pin(page)).toHaveAttribute('aria-busy', 'true')
      await expect(toggle(page)).not.toBeChecked()
      await expect(page.locator('.fp-lamp-pin')).toHaveAttribute('data-state', 'linked')
      // Exercise duplicate activation across the marker and the panel, even while disabled.
      await page.locator('.fp-lamp-pin').evaluate((node: HTMLButtonElement) => node.click())
      await toggle(page).evaluate((node: HTMLButtonElement) => node.click())
      await toggle(page, '台灯').tap()
      await expect(toggle(page, '台灯')).toBeChecked()
      await expect(toggle(page)).toBeDisabled()
      expect(home.writes).toEqual([first, second])
    } finally {
      slow.release()
    }
    await expect(toggle(page)).toBeChecked()
    await expect(toggle(page)).toBeEnabled()
    await expect(pin(page)).toHaveAttribute('data-state', 'on')
    await expect(toggle(page, '台灯')).toBeChecked()
    expect(home.writes).toEqual([first, second])
  })

  test('点第二盏灯时底部横向列表自动显示对应开关，页面宽度和取景不变', async ({ page }) => {
    const home = await household(page)
    home.layout.items.push({ kind: 'lamp', x: 45, y: 240, rotation: 0, binding_id: 'desk' })
    await page.goto('/')
    const desk = toggle(page, '台灯')
    const target = page.getByRole('button', { name: '切换客厅的落地灯2' })
    await expect(target).toBeVisible()
    await expect(desk).not.toBeInViewport()
    await target.tap()
    await expect(desk).toBeChecked()
    await expect(desk).toBeInViewport({ ratio: 1 })
    await expect(toggle(page)).not.toBeInViewport()
    await expect(target).toBeInViewport({ ratio: 1 })
    await expect(page.getByRole('button', { name: '返回本层' })).toHaveCount(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
    expect(home.writes).toEqual([second])
  })
})

for (const reply of ['timeout', 'unconfirmed'] as const) {
  test('T-26 ' + (reply === 'timeout' ? '请求超时' : '未确认状态') + '时不假亮，轮询和查询不重发', async ({ page }) => {
    const home = await household(page, reply)
    await page.goto('/')
    await pin(page).click()
    const query = page.getByRole('button', { name: /查询状态/ })
    await expect(query).toBeVisible()
    await expect(page.locator('.im-data')).toContainText('状态待确认')
    const reads = home.reads
    await expect.poll(() => home.reads).toBeGreaterThan(reads)
    await expect(toggle(page)).not.toBeChecked()
    await expect(page.locator('.fp-lamp-pin')).toHaveAttribute('data-state', 'linked')
    expect(home.writes).toEqual([first])
    home.floor.state = 'on'
    await query.click()
    await expect(toggle(page)).toBeChecked()
    await expect(pin(page)).toHaveAttribute('data-state', 'on')
    await expect(query).toHaveCount(0)
    expect(home.writes).toEqual([first])
  })
}

test('T-33 发送前核实被中止时明确告知未发送，不把它显示为回报延迟', async ({ page }) => {
  const home = await household(page)
  await page.route('**/devices/floor/control', route => route.fulfill({
    status: 502, headers: { 'X-Error-Code': 'light_not_sent' }, json: { detail: '灯具核实未完成，未发送指令。' },
  }))
  await page.goto('/')
  await toggle(page).click()
  await expect(page.getByRole('alert')).toContainText('未发送指令')
  await expect(page.getByRole('button', { name: '查询状态' })).toHaveCount(0)
  await expect(toggle(page)).toBeEnabled()
  await expect(toggle(page)).not.toBeChecked()
  expect(home.writes).toEqual([])
})

test('T-33 查询失败时操作前缓存不能解锁，重新向 HA 核实关灯后才恢复', async ({ page }) => {
  const home = await household(page, 'unconfirmed')
  home.data.last_sync = new Date(Date.now() - 30000).toISOString()
  home.queryFails = true
  await page.goto('/')
  await toggle(page).click()
  const query = page.getByRole('button', { name: '查询状态' })
  await query.click()
  await expect(page.locator('.im-data')).toContainText('查询失败，状态待确认')
  await expect(page.locator('.im-data')).toContainText('1 盏待确认')
  const roomSummary = page.locator('.im-row small')
  await expect(roomSummary).toHaveText('灯态待确认')
  await expect(roomSummary).not.toContainText('亮灯 0 盏')
  await expect(page.locator('.im-data').getByText('灯已关', { exact: true })).toHaveCount(0)
  await expect(pin(page)).toHaveAttribute('aria-busy', 'false')
  await expect(pin(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(page.locator('.reading-last')).toContainText('上次状态 · 已关闭')
  await expect(page.locator('.reading-last time')).toHaveAttribute('datetime', home.data.last_sync)
  await expect(toggle(page)).toBeDisabled()
  await expect(query).toBeVisible()
  expect(home.queries).toEqual([{ entity_id: 'light.floor' }])
  home.queryFails = false
  await query.click()
  await expect(toggle(page)).toBeEnabled()
  await expect(toggle(page)).not.toBeChecked()
  await expect(query).toHaveCount(0)
  expect(home.queries).toHaveLength(2)
  await expect(roomSummary).toHaveText('亮灯 0 盏')
  expect(home.writes).toEqual([first])
})

test('T-26 HA 操作后离线，过期回报不能解除待确认或重发', async ({ page }) => {
  const home = await household(page, 'offline')
  await page.goto('/')
  await pin(page).click()
  await expect(page.getByRole('switch')).toHaveCount(0)
  const query = page.getByRole('button', { name: '查询状态' })
  await query.click()
  await expect(page.locator('.im-data')).toContainText('状态待确认')
  await expect(select(page)).toBeVisible()
  home.data.stale = false
  home.floor.can_control = true
  await query.click()
  await expect(toggle(page)).toBeEnabled()
  await expect(toggle(page)).not.toBeChecked()
  await expect(query).toHaveCount(0)
  expect(home.writes).toEqual([first])
})

test('T-26 403 后按最新设备权限降为只读，再次点标签仅查看', async ({ page }) => {
  const home = await household(page, 'denied')
  await page.goto('/')
  await pin(page).click()
  await expect(select(page)).toBeVisible()
  await expect(page.getByRole('switch')).toHaveCount(0)
  await select(page).click()
  await expect(page.locator('.im-data')).toContainText('仅查看')
  await expect(page.locator('.fp-lamp-pin')).toHaveAttribute('data-state', 'linked')
  expect(home.writes).toEqual([first])
})

test('T-26 过期的设备快照只能查看', async ({ page }) => {
  const home = await household(page)
  home.data.stale = true
  await page.goto('/')
  await select(page).click()
  await expect(page.locator('.im-data')).toContainText('状态过期')
  await expect(page.getByRole('switch')).toHaveCount(0)
  expect(home.writes).toEqual([])
})

test('T-26 离线的灯仅能查看，同房间的其他灯仍能操作', async ({ page }) => {
  const home = await household(page)
  home.floor.state = 'unavailable'
  await page.goto('/')
  await expect(toggle(page, '台灯')).toBeEnabled()
  await select(page).click()
  await expect(toggle(page)).toHaveCount(0)
  await toggle(page, '台灯').click()
  await expect(toggle(page, '台灯')).toBeChecked()
  expect(home.writes).toEqual([second])
})

test('T-26 一项绑定含两盏灯时点标签仅选中，指定实体后才控制', async ({ page }) => {
  const home = await household(page)
  home.data.devices.pop()
  home.data.devices[0].entities.push(home.desk)
  await page.goto('/')
  await expect(toggle(page, '台灯')).toBeEnabled()
  await select(page).click()
  await expect(select(page)).toHaveAttribute('aria-pressed', 'true')
  expect(home.writes).toEqual([])
  await toggle(page, '台灯').click()
  await expect(toggle(page, '台灯')).toBeChecked()
  await expect(toggle(page)).not.toBeChecked()
  expect(home.writes).toEqual([{ ...first, body: second.body }])
})

test('T-26 按住面板开关期间重新绑定同一实体，旧手势不操作新绑定', async ({ page }) => {
  const home = await household(page)
  await page.goto('/')
  await expect(pin(page)).toBeVisible()
  await toggle(page).hover()
  await page.mouse.down()
  home.data.devices[0].binding_id = 'rebound'
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(select(page)).toBeVisible()
  await page.mouse.up()
  await expect(toggle(page)).toBeEnabled()
  await expect(toggle(page)).not.toBeChecked()
  await toggle(page).click()
  await expect(toggle(page)).toBeChecked()
  expect(home.writes).toEqual([{ ...first, path: '/api/rooms/living/devices/rebound/control' }])
})

test('T-26 按住标签时收到外部开灯回报，松手不会反向关灯', async ({ page }) => {
  const home = await household(page)
  await page.goto('/')
  await pin(page).hover()
  await page.mouse.down()
  home.floor.state = 'on'
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(pin(page)).toHaveAttribute('data-state', 'on')
  await page.mouse.up()
  await expect(toggle(page)).toBeEnabled()
  await expect(toggle(page)).toBeChecked()
  expect(home.writes).toEqual([])
})
