import { expect, test, type Page } from '@playwright/test'
import type { RoomInventory } from '../src/devices'
import { example, ground } from '../src/plan'

type Feed = EventTarget & {
  url: string; closed: boolean
  onmessage?: (event: MessageEvent<string>) => void
  onerror?: () => void
}

declare global {
  interface Window { testFeeds: Feed[] }
}

function inventory(state: string, binding = 'floor', name = '落地灯'): RoomInventory {
  return {
    access: 'control', stale: false, last_sync: null,
    devices: [{ binding_id: binding, name, entities: [
      { entity_id: 'light.' + binding, name, state, unit: null, can_control: true },
    ] }],
  }
}

async function household(page: Page, withStudy = false) {
  await page.clock.install()
  await page.addInitScript(() => {
    window.testFeeds = []
    class FakeEventSource extends EventTarget {
      closed = false
      constructor(readonly url: string) {
        super()
        window.testFeeds.push(this)
      }
      // Keep callbacks so a test can deliver a frame already in flight after close().
      close() { this.closed = true }
    }
    Object.defineProperty(window, 'EventSource', { value: FakeEventSource })
  })
  const rooms = [{ id: 'living', name: '客厅', kind: 'living', area: null, access: 'control' }]
  if (withStudy) rooms.push({ ...rooms[0], id: 'study', name: '书房', kind: 'study' })
  const user = { id: 'member', username: '家人', role: 'member', enabled: true }
  const layouts = rooms.map(({ id }, index) => {
    const layout = example(id)
    layout.x = index * layout.width
    layout.items.find(item => item.kind === 'lamp')!.binding_id = id === 'living' ? 'floor' : 'desk'
    return layout
  })
  const snapshot = (state: string) => ({
    living: inventory(state), ...(withStudy && { study: inventory('off', 'desk', '台灯') }),
  })
  const rest = { state: 'off', reads: 0, writes: [] as unknown[], delay: undefined as Promise<void> | undefined }
  await page.route('**/api/**', async route => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (path === '/api/rooms/living/devices/floor/query' && req.method() === 'POST') {
      return route.fulfill({ json: { state: rest.state } })
    }
    if (req.method() !== 'GET') {
      rest.writes.push([path, req.postDataJSON()])
      return route.fulfill({ json: { confirmed: false } })
    }
    if (path === '/api/auth/session') return route.fulfill({ json: { setup_required: false, user } })
    if (path === '/api/rooms') return route.fulfill({ json: rooms })
    if (path === '/api/floor-plan/visible') return route.fulfill({ json: { levels: [{ ...ground, rooms: layouts }] } })
    if (path === '/api/room-devices') {
      const json = snapshot(rest.state)
      rest.reads++
      await rest.delay
      return route.fulfill({ json })
    }
    return route.fulfill({ status: 404 })
  })

  const lamp = page.getByRole('switch', { name: '落地灯' })
  const connected = (id: number) => expect.poll(() => page.evaluate(i => window.testFeeds[i]?.url, id))
    .toBe('/api/device-events?' + rooms.map(room => 'room_id=' + room.id).join('&'))
  const closed = (id: number) => expect.poll(() => page.evaluate(i => window.testFeeds[i]?.closed, id)).toBe(true)
  const send = (id: number, type: 'snapshot' | 'update', version: number, state: string | Record<string, RoomInventory>) => {
    const rooms = typeof state === 'string' ? snapshot(state) : state
    return page.evaluate(({ id, frame }) => window.testFeeds[id].onmessage!(new MessageEvent('message', {
      data: JSON.stringify(frame),
    })), { id, frame: { type, version, rooms, removed: [] } })
  }

  await page.goto('/')
  await connected(0)
  await expect(lamp).toHaveAttribute('aria-checked', 'false')
  await send(0, 'snapshot', 1, 'on')
  await expect(lamp).toBeChecked()
  return { rest, lamp, connected, closed, send }
}

test('T-29 忽略乱序和重复事件，跳号后仅接受新连接的完整快照', async ({ page }) => {
  const { rest, lamp, connected, closed, send } = await household(page)
  const reads = rest.reads
  await send(0, 'update', 2, 'off')
  await expect(lamp).not.toBeChecked()
  await send(0, 'update', 2, 'on')
  await send(0, 'update', 1, 'on')
  await page.clock.fastForward(2500)
  await expect(lamp).not.toBeChecked()
  expect(rest.reads).toBe(reads)

  await send(0, 'update', 4, 'on')
  await closed(0)
  await page.clock.fastForward(1100)
  await connected(1)
  await send(1, 'update', 1, 'on')
  await closed(1)
  await expect(lamp).not.toBeChecked()
  await page.clock.fastForward(2100)
  await connected(2)
  await send(2, 'snapshot', 1, 'on')
  await expect(lamp).toBeChecked()
  await send(0, 'update', 3, 'off')
  await page.clock.runFor(50)
  await expect(lamp).toBeChecked()
  await send(2, 'update', 2, 'off')
  await expect(lamp).not.toBeChecked()
  expect(rest.writes).toEqual([])
})

test('T-29 事件流断开后只读降级，恢复推送即停止轮询，未确认的指令不重发', async ({ page }) => {
  const { rest, lamp, connected, closed, send } = await household(page)
  rest.state = 'on'
  await lamp.click()
  await expect(page.getByRole('button', { name: '查询状态' })).toBeVisible()
  const reads = rest.reads
  await page.evaluate(() => window.testFeeds[0].onerror!())
  await closed(0)
  await expect.poll(() => rest.reads).toBeGreaterThan(reads)
  await expect(lamp).toBeChecked()
  rest.state = 'off'
  await page.clock.fastForward(2500)
  await connected(1)
  await expect(lamp).not.toBeChecked()
  await expect(lamp).toBeEnabled()
  expect(rest.reads).toBeGreaterThan(reads + 1)
  const recovered = rest.reads
  await send(1, 'snapshot', 1, 'on')
  await expect(lamp).toBeChecked()
  await page.clock.fastForward(4500)
  await expect(lamp).toBeChecked()
  expect(rest.reads).toBe(recovered)
  expect(rest.writes).toEqual([['/api/rooms/living/devices/floor/control', { entity_id: 'light.floor', state: 'off' }]])
})

test('T-29 心跳维持空闲连接，静默中断后自动恢复授权快照', async ({ page }) => {
  const { rest, lamp, connected, closed, send } = await household(page)
  // Pause after the scene is ready. Rendering time must not count towards the 20 s watchdog.
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 5000))
  const heartbeat = () => page.evaluate(() => window.testFeeds[0].dispatchEvent(new Event('heartbeat')))
  await heartbeat()
  const reads = rest.reads
  await page.clock.fastForward(12000)
  await heartbeat()
  await page.clock.fastForward(12000)
  expect(await page.evaluate(() => window.testFeeds[0].closed)).toBe(false)
  expect(rest.reads).toBe(reads)
  // Closing the stream clears stale controls before the authorized GET restores them.
  const fallback = page.waitForResponse(response =>
    response.request().method() === 'GET' && new URL(response.url()).pathname === '/api/room-devices')
  await page.clock.fastForward(9000)
  await closed(0)
  const response = await fallback
  expect(response.ok()).toBe(true)
  expect(await response.finished()).toBeNull()
  expect(rest.reads).toBeGreaterThan(reads)
  await expect(lamp).toHaveAttribute('aria-checked', 'false')
  await page.clock.fastForward(1100)
  await connected(1)
  await send(1, 'snapshot', 1, 'on')
  await expect(lamp).toBeChecked()
  expect(rest.writes).toEqual([])
})

test('T-29 书房推送不会提前结束客厅灯控查询，迟到的整层查询不会覆盖书房新状态', async ({ page }) => {
  const { rest, lamp, send } = await household(page, true)
  const desk = page.getByRole('switch', { name: '台灯' })
  rest.state = 'on'
  const firstRead = page.waitForResponse(response => new URL(response.url()).pathname === '/api/room-devices')
  await lamp.click()
  await firstRead
  const query = page.getByRole('button', { name: '查询状态' })
  await expect(query).toBeVisible()
  await expect(desk).not.toBeChecked()

  // The GET captures both lights off, but the desk lamp turns on before it arrives.
  const reads = rest.reads
  rest.state = 'off'
  let release!: () => void
  rest.delay = new Promise<void>(resolve => { release = resolve })
  try {
    await query.click()
    await expect.poll(() => rest.reads).toBe(reads + 1)
    await send(0, 'update', 2, { study: inventory('on', 'desk', '台灯') })
    await expect(desk).toBeChecked()
    await expect(lamp).toBeChecked()
    await expect(lamp).toBeDisabled()
    await expect(lamp).toHaveAttribute('aria-busy', 'true')
    await expect(page.locator('.im-data')).toContainText('查询中')
  } finally {
    release()
  }
  await expect(lamp).not.toBeChecked()
  await expect(lamp).toBeEnabled()
  await expect(desk).toBeChecked()
  expect(rest.writes).toEqual([['/api/rooms/living/devices/floor/control', { entity_id: 'light.floor', state: 'off' }]])
})

test('T-33 核实期间同房其他读数和前台刷新不能用旧灯态解除等待', async ({ page }) => {
  const { rest, lamp, send } = await household(page)
  rest.state = 'on'
  await lamp.click()
  const query = page.getByRole('button', { name: '查询状态' })
  await expect(query).toBeVisible()
  let release!: () => void
  const delayed = new Promise<void>(resolve => { release = resolve })
  await page.route('**/devices/floor/query', async route => {
    await delayed
    await route.fulfill({ status: 502, json: { detail: '无法核实' } })
  })
  try {
    await query.click()
    await expect(page.locator('.im-data')).toContainText('查询中')
    await send(0, 'update', 2, 'on')
    const read = page.waitForResponse(response => new URL(response.url()).pathname === '/api/room-devices')
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await read
    await expect(lamp).toBeDisabled()
    await expect(page.locator('.im-data')).toContainText('查询中')
  } finally {
    release()
  }
  await expect(query).toBeVisible()
  await expect(lamp).toBeDisabled()
  await send(0, 'update', 3, 'off')
  await expect(lamp).toBeEnabled()
  await expect(lamp).not.toBeChecked()
  expect(rest.writes).toHaveLength(1)
})

test('T-33 网络恢复后旧查询的迟到响应不能解锁开关', async ({ page }) => {
  const { rest, lamp, connected, closed, send } = await household(page)
  rest.state = 'on'
  await lamp.click()
  const query = page.getByRole('button', { name: '查询状态' })
  let release!: () => void
  const delayed = new Promise<void>(resolve => { release = resolve })
  await page.route('**/devices/floor/query', async route => {
    await delayed
    await route.fulfill({ json: { state: 'on' } })
  }, { times: 1 })
  const old = page.waitForResponse('**/devices/floor/query')
  try {
    await query.click()
    await expect(page.locator('.im-data')).toContainText('查询中')
    await page.evaluate(() => window.dispatchEvent(new Event('offline')))
    await closed(0)
    await page.evaluate(() => window.dispatchEvent(new Event('online')))
    await connected(1)
    await send(1, 'snapshot', 1, 'on')
    await expect(query).toBeVisible()
  } finally {
    release()
  }
  await (await old).finished()
  await send(1, 'update', 2, 'on')
  await expect(lamp).toBeDisabled()
  await query.click()
  await expect(lamp).toBeEnabled()
  expect(rest.writes).toHaveLength(1)
})

test('T-29 连续变化期间补读只发一次，失败前的缓存不再显示', async ({ page }) => {
  const { rest, lamp, send } = await household(page, true)
  await page.route(/\/api\/room-devices\?/, route => route.fulfill({ status: 503 }), { times: 1 })
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(page.getByRole('button', { name: /设备暂不可用/ })).toBeVisible()
  await expect(lamp).toHaveCount(0)
  const reads = rest.reads
  let release!: () => void
  rest.delay = new Promise<void>(resolve => { release = resolve })
  try {
    for (let version = 2; version <= 10; version++) {
      await send(0, 'update', version, { study: inventory(version % 2 ? 'off' : 'on', 'desk', '台灯') })
    }
    await expect.poll(() => rest.reads).toBe(reads + 1)
    await expect(lamp).toHaveCount(0)
  } finally {
    release()
  }
  await expect(lamp).toHaveAttribute('aria-checked', 'false')
  await expect(page.getByRole('switch', { name: '台灯' })).toBeChecked()
  expect(rest.reads).toBe(reads + 1)
  expect(rest.writes).toEqual([])
})

test('T-29 浏览器提示离线时可手动重试仍可达的本地服务', async ({ page }) => {
  const { rest, lamp, connected, closed, send } = await household(page)
  await page.evaluate(() => {
    Object.defineProperty(navigator, 'onLine', { value: false, configurable: true })
    window.dispatchEvent(new Event('offline'))
  })
  await closed(0)
  await expect(lamp).toHaveCount(0)
  await page.getByRole('button', { name: /设备暂不可用/ }).click()
  await connected(1)
  await expect(lamp).toHaveAttribute('aria-checked', 'false')
  await send(1, 'snapshot', 1, 'on')
  await expect(lamp).toBeChecked()
  expect(rest.writes).toEqual([])
})
