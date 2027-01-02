import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'
import type { RoomInventory } from '../src/devices'
import { example, findSpace, roomAt, type HousePlan } from '../src/plan'
import { homeBaseline } from './homeBaseline'
import { disconnectHA, loginAdmin } from './homeSession'

const fixture = ('http://127.0.0.1:' + (process.env.SMART_HOME_E2E_HA_PORT ?? '18733'))
const api = '/api/floor-plan?version=3'
const write = { headers: { 'X-Smart-Home': '1' }, failOnStatusCode: true }
const read = async (page: Page): Promise<HousePlan> => (await page.request.get('/api/floor-plan?version=2', { failOnStatusCode: true })).json()
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const view = (page: Page) => page.getByRole('img', { name: '3D 户型预览' })
const marker = (page: Page) => button(page, '选择客厅的落地灯1')
const lampControl = (page: Page) => button(page, '切换客厅的落地灯1')
const link = (page: Page) => page.getByLabel('选择真实灯具', { exact: true })
const command = { entity_id: 'light.floor_lamp', service: 'turn_off' }
const visible = '/api/floor-plan/visible'
const roomMarkers = (page: Page) => page.locator('[data-room-marker]')
const roomButton = (page: Page, name: string) => roomMarkers(page).and(button(page, '查看' + name + '的设备'))

type Home = {
  living: string; hidden: string; binding: string; calls: () => Promise<unknown>
  create: (name: string, kind: string) => Promise<string>; version: number
}

async function withHome(page: Page, linked: boolean, run: (home: Home) => Promise<void>, mode: 'normal' | 'dual' = 'normal') {
  await loginAdmin(page)
  const { request } = page
  const before = await read(page)
  const ids: string[] = []
  let version: number | undefined
  async function create(name: string, kind: string) {
    const room = await request.post('/api/rooms', { ...write, data: { name, kind } })
    const id: string = (await room.json()).id
    ids.push(id)
    return id
  }
  try {
    await request.get(fixture + '/mode/' + mode, { failOnStatusCode: true })
    const living = await create('客厅', 'living')
    const hidden = await create('私人书房', 'study')
    const connection = await request.put('/api/ha', {
      ...write, data: { url: fixture, token: process.env.SMART_HOME_E2E_HA_TOKEN },
    })
    const configVersion: number = (await connection.json()).config_version
    version = configVersion
    const bindings = await request.put('/api/bindings', {
      ...write, data: { kind: 'device', target_id: 'floor', previous_id: null, room_id: living, config_version: version },
    })
    const binding: string = (await bindings.json()).find((row: { room_id: string }) => row.room_id === living).id
    const plan = await read(page)
    const rooms = plan.levels.find(l => l.id === 'ground')!.rooms
    const layout = example(living)
    if (linked) layout.items.find(item => item.kind === 'lamp')!.binding_id = binding
    rooms.push(findSpace(rooms, layout)!)
    rooms.push(findSpace(rooms, roomAt(hidden, 0, 0, 260, 300))!)
    await request.put(api, { ...write, data: plan })
    const calls = async () => (await request.get(fixture + '/calls', { failOnStatusCode: true })).json()
    await run({ living, hidden, binding, calls, create, version: configVersion })
  } finally {
    if (version !== undefined) await disconnectHA(page, version)
    if (mode === 'dual') await request.get(fixture + '/mode/normal', { failOnStatusCode: true })
    // A shared door or a virtual boundary protects both endpoint rooms from deletion.
    // Remove all the test placements together before deleting their directory entries.
    const current = await read(page)
    const removed = current.levels.flatMap(l => l.rooms.map(r => r.room_id)).filter(id => ids.includes(id))
    if (removed.length) await request.put(api, { ...write, data: {
      revision: current.revision,
      levels: current.levels.map(l => ({ ...l, rooms: l.rooms.filter(r => !ids.includes(r.room_id)),
        structures: l.structures?.filter(s => !ids.includes(s.lower_room_id) && !ids.includes(s.upper_room_id)) })),
      removed_room_ids: removed,
      removed_structure_ids: current.levels.flatMap(l => l.structures?.filter(s =>
        ids.includes(s.lower_room_id) || ids.includes(s.upper_room_id)).map(s => s.id) ?? []),
    } })
    for (const id of ids) await request.delete('/api/rooms/' + id, write)
    // Only empty floors can be removed.
    const { revision, levels } = await read(page)
    const extra = levels.filter(l => !before.levels.some(old => old.id === l.id))
    if (extra.length) await request.put(api, {
      ...write, data: { revision, levels: before.levels, removed_level_ids: extra.map(l => l.id) },
    })
    expect((await read(page)).levels).toEqual(before.levels)
  }
}

async function openHome(page: Page) {
  await page.goto('/')
  await expect(button(page, '3D 家庭')).toHaveAttribute('aria-current', 'page')
  await expect(button(page, '详细视图')).toBeVisible()
  await expect(view(page).locator('canvas, svg')).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
}

async function openControl(page: Page) {
  await openHome(page)
  await button(page, '详细视图').click()
  await expect(view(page)).toBeVisible()
  await expect(marker(page)).toBeVisible()
  await expect(page.getByLabel('2D 户型画布')).toHaveCount(0)
  await expect(button(page, '保存户型')).toHaveCount(0)
  await expect(button(page, '光照设置')).toHaveCount(0)
}

async function saveLink(page: Page) {
  const result = page.waitForResponse(r => r.url().endsWith(api) && r.request().method() === 'PUT')
  await button(page, '关联并保存').click()
  return (await result).status()
}

async function exerciseGestures(page: Page) {
  const pin = lampControl(page)
  const lamp = (await pin.boundingBox())!
  const point = { x: lamp.x + lamp.width / 2, y: lamp.y + lamp.height / 2, id: 1 }
  const scene = (await view(page).boundingBox())!
  const cdp = await page.context().newCDPSession(page)
  const touch = (type: 'touchStart' | 'touchMove' | 'touchCancel' | 'touchEnd', ...touchPoints: typeof point[]) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints })
  try {
    // A drag ending on its starting target can still generate a browser click.
    await page.mouse.move(point.x, point.y)
    await page.mouse.down()
    await page.mouse.move(point.x - 50, point.y)
    await page.mouse.move(point.x, point.y)
    await page.mouse.up()
    await touch('touchStart', point)
    await touch('touchCancel')
    await pin.dispatchEvent('click', { detail: 1 })

    // Keep the first finger stationary on the tag while the second lands outside.
    const second = { x: point.x, y: scene.y + 60, id: 2 }
    await touch('touchStart', point)
    await touch('touchStart', point, second)
    await touch('touchMove', point, { ...second, y: scene.y + 20 })
    await touch('touchEnd')
    await pin.dispatchEvent('click', { detail: 1 })

    // A real two-finger zoom on the model should move the projected lamp.
    const finger = (dx: number) => ({ x: scene.x + scene.width / 2 + dx, y: scene.y + 32, id: dx < 0 ? 1 : 2 })
    const displacement = () => pin.evaluate((node, start) => Math.abs(node.getBoundingClientRect().x - start), lamp.x)
    await touch('touchStart', finger(-45), finger(45))
    await touch('touchMove', finger(-65), finger(65))
    await touch('touchEnd')
    await expect.poll(displacement).toBeGreaterThan(3)
    await button(page, '重置 3D 视角').tap()
    await expect.poll(displacement).toBeLessThan(2)
  } finally {
    await cdp.detach()
  }
}

test('T-33 3D 灯控回报延迟且没有推送时，查询从 HA 核实灯态且只写一次', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await withHome(page, true, async home => {
    await openHome(page)
    const toggle = page.getByRole('switch', { name: '落地灯' })
    await expect(toggle).toBeChecked()
    try {
      await page.request.get(fixture + '/mode/accepted', { failOnStatusCode: true })
      await lampControl(page).click()
      const query = button(page, '查询状态')
      await expect(query).toBeVisible()
      await expect(toggle).toBeDisabled()
      await expect(page.locator('.reading-last')).toContainText('上次状态 · 已开启')
      expect(await home.calls()).toEqual([command])
      // HA now reports off but did not deliver a state_changed event.
      await page.request.get(fixture + '/mode/updated', { failOnStatusCode: true })
      const path = '/api/rooms/' + home.living + '/devices'
      const cached = await (await page.request.get(path)).json()
      expect(cached.devices[0].entities[0].state).toBe('on')
      const response = page.waitForResponse(r => new URL(r.url()).pathname === path + '/' + home.binding + '/query')
      await query.click()
      expect(await (await response).json()).toEqual({ state: 'off' })
      await expect(toggle).not.toBeChecked()
      await expect(toggle).toBeEnabled()
      await expect(query).toHaveCount(0)
      expect(await home.calls()).toEqual([command])
    } finally {
      await page.request.get(fixture + '/mode/normal', { failOnStatusCode: true })
    }
  })
})

for (const viewport of [{ width: 390, height: 844 }, { width: 1180, height: 820 }]) {
  test.describe('T-26 ' + viewport.width, () => {
    test.use({ viewport, hasTouch: true, reducedMotion: 'reduce' })
    test('点灯一次写入，选房、拖动、取消、双指缩放和已达目标不写入 HA', async ({ page }) => {
      await withHome(page, true, async home => {
        const saved = await read(page)
        const attempts: unknown[] = []
        page.on('request', req => {
          if (req.method() === 'POST' && req.url().endsWith('/control')) attempts.push(req.postDataJSON())
        })
        await openHome(page)
        const pin = lampControl(page)
        const toggle = page.getByRole('switch', { name: '落地灯' })
        await expect(toggle).toBeChecked()
        await expect(pin).toHaveAttribute('aria-pressed', 'true')
        await expect(pin).toBeInViewport({ ratio: 1 })
        await expect(toggle).toBeInViewport({ ratio: 1 })
        const panel = (await page.getByRole('complementary', { name: '家中状态' }).boundingBox())!
        const scene = (await view(page).boundingBox())!
        if (viewport.width < viewport.height) expect(panel.y).toBeGreaterThanOrEqual(scene.y + scene.height)
        else expect(panel.x).toBeGreaterThanOrEqual(scene.x + scene.width)
        await exerciseGestures(page)
        await roomButton(page, '客厅').tap()
        await expect(roomButton(page, '客厅')).toHaveAttribute('aria-pressed', 'true')
        await button(page, '返回本层').tap()
        expect(attempts).toEqual([])
        expect(await home.calls()).toEqual([])

        await pin.tap()
        await expect(toggle).not.toBeChecked()
        await expect(pin).toHaveAttribute('aria-pressed', 'false')
        await expect(button(page, '返回本层')).toHaveCount(0)
        expect(await home.calls()).toEqual([command])
        await expect(toggle).toBeEnabled()
        await pin.click()
        await expect(toggle).toBeChecked()
        await expect(pin).toHaveAttribute('aria-pressed', 'true')
        await expect(toggle).toBeEnabled()

        // The physical lamp reaches the requested state after the tap but before
        // the API checks HA. The authorized request must not call the service again.
        await page.route('**/control', async route => {
          await page.request.get(fixture + '/external/off', { failOnStatusCode: true })
          await route.continue()
        }, { times: 1 })
        const [response] = await Promise.all([page.waitForResponse('**/control'), pin.press('Enter')])
        expect(response.status()).toBe(200)
        expect(response.headers()['x-test-ha-writes']).toBe('0')
        await expect(toggle).not.toBeChecked()
        await expect(pin).toHaveAttribute('data-state', 'linked')
        expect(attempts).toEqual(['off', 'on', 'off'].map(state => ({ entity_id: command.entity_id, state })))
        expect(await home.calls()).toEqual([command, { ...command, service: 'turn_on' }])
        expect(await read(page)).toEqual(saved)
        expect(await page.pageErrors()).toEqual([])
      })
    })
  })

  test.describe('T-24 ' + viewport.width, () => {
    test.use({ viewport, hasTouch: true })
    test('模拟家庭的冷启动、热启动、灯控与外部回报基线', async ({ page, browser }, info) => {
      test.setTimeout(process.env.SMART_HOME_BASELINE === '1' ? 240000 : 45000)
      await withHome(page, true, async () => {
        const before = await read(page)
        await homeBaseline(page, browser, info)
        expect(await read(page)).toEqual(before)
      })
    })
  })
}

test('T-24 两层户型重开后保留三类跨层结构和原有单灯绑定', async ({ page }) => {
  await withHome(page, true, async home => {
    const original = await read(page)
    const plan = structuredClone(original)
    const ground = plan.levels.find(l => l.id === 'ground')!
    const lower = ground.rooms.find(r => r.room_id === home.hidden)!
    const upper = await home.create('二层走廊', 'other')
    const { x, y } = lower
    lower.width = lower.depth = 600
    const endpoints = { lower_room_id: home.hidden, upper_room_id: upper, upper_level_id: 'upper' }
    ground.structures = [
      { ...endpoints, id: 'stairs', kind: 'stairs', direction: 'east', x: x + 100, y: y + 100, width: 300, depth: 100 },
      { ...endpoints, id: 'hole', kind: 'opening', x: x + 460, y: y + 100, width: 30, depth: 30 },
      { ...endpoints, id: 'void', kind: 'void', x: x + 100, y: y + 210, width: 360, depth: 320 },
    ]
    plan.levels.push({ id: 'upper', name: '2F', elevation: 320, rooms: [roomAt(upper, x, y, 600, 600)] })
    await page.request.put(api, { ...write, data: plan })
    try {
      const saved = await read(page)
      expect(saved.levels).toEqual(plan.levels)
      for (const mode of ['实际标高', '分层展开']) {
        await openControl(page)
        await button(page, '立体分层').click()
        await button(page, mode).click()
        await expect(view(page).locator('canvas, svg')).toBeVisible()
        await expect(roomMarkers(page)).toHaveCount(3)
        await expect(marker(page)).toHaveAttribute('data-state', 'on')
        await expect(page.getByRole('switch')).toBeChecked()
      }
      expect(await home.calls()).toEqual([])
      expect(await read(page)).toEqual(saved)
    } finally {
      // Drop only our links before withHome deletes the two connected rooms.
      const current = await read(page)
      const floor = current.levels.find(l => l.id === 'ground')!
      const removed = ground.structures.map(s => s.id)
      floor.structures = floor.structures?.filter(s => !removed.includes(s.id))
      await page.request.put(api, { ...write, data: { ...current, removed_structure_ids: removed } })
    }
  })
})

test('3D 家庭详细视图可关联模型，选择灯具不发出指令，点击开关才控制', async ({ page }) => {
  await page.setViewportSize({ width: 1420, height: 950 })
  await withHome(page, false, async ({ binding, living, calls }) => {
    const original = await read(page)
    await openControl(page)
    await expect(marker(page)).toHaveAttribute('data-state', 'unlinked')
    await marker(page).click()
    await expect(marker(page)).toHaveAttribute('aria-pressed', 'true')
    await link(page).selectOption(binding)
    await page.screenshot({ path: 'test-results/control-link.png', fullPage: true })
    expect(await read(page)).toEqual(original)
    expect(await saveLink(page)).toBe(200)
    await expect(link(page)).toHaveCount(0)
    const expected = structuredClone(original)
    expected.revision++
    const room = expected.levels.flatMap(level => level.rooms).find(r => r.room_id === living)!
    room.items.find(item => item.kind === 'lamp')!.binding_id = binding
    expect(await read(page)).toEqual(expected)

    await button(page, '房间').click()
    await button(page, '3D 家庭').click()
    await expect(lampControl(page)).toBeVisible()
    await button(page, '详细视图').click()
    await marker(page).click()
    const toggle = page.getByRole('switch')
    await expect(toggle).toBeChecked()
    await expect(marker(page)).toHaveAttribute('data-state', 'on')
    expect(await calls()).toEqual([])
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/control-desktop.png', fullPage: true })
    await toggle.click()
    await expect(toggle).not.toBeChecked()
    await expect(marker(page)).toHaveAttribute('data-state', 'linked')
    expect(await calls()).toEqual([command])
    expect(await read(page)).toEqual(expected)
  })
})

test('3D 家庭的成员只看已授权房间，权限变化后开关与模型即时收回', async ({ page, browser, baseURL }) => {
  test.setTimeout(45000)
  await withHome(page, true, async ({ living, hidden, calls }) => {
    const account = { username: '家人' + randomUUID().slice(0, 6), password: randomUUID() }
    const member = await page.request.post('/api/users', { ...write, data: { ...account, role: 'member' } })
    const path = '/api/users/' + (await member.json()).id
    const grant = (previous: string, access: string) => page.request.patch(path + '/room-permissions', {
      ...write, data: { changes: [{ room_id: living, previous, access }] },
    })
    const phone = await browser.newPage({ baseURL, hasTouch: true, viewport: { width: 390, height: 844 } })
    try {
      await grant('none', 'view')
      await phone.request.post('/api/auth/login', { ...write, data: account })
      const paths: string[] = []
      phone.on('request', request => {
        const url = new URL(request.url())
        paths.push(url.pathname + url.search)
      })
      await openHome(phone)
      await expect(phone.getByRole('switch')).toHaveCount(0)
      await marker(phone).tap()
      await expect(button(phone, '返回本层')).toBeVisible()
      await expect(lampControl(phone)).toHaveCount(0)
      await button(phone, '详细视图').tap()
      await marker(phone).tap()
      await expect(button(phone, '户型设计')).toHaveCount(0)
      await expect(button(phone, '设备中心')).toHaveCount(0)
      await expect(link(phone)).toHaveCount(0)
      await expect(phone.getByText('私人书房')).toHaveCount(0)
      await expect(phone.getByText('落地灯', { exact: true }).first()).toBeVisible()
      const toggle = phone.getByRole('switch')
      await expect(toggle).toHaveCount(0)
      await grant('view', 'control')
      await expect(toggle).toBeChecked({ timeout: 9000 })
      for (const width of [390, 320]) {
        await phone.setViewportSize({ width, height: 844 })
        await expect.poll(() => phone.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
        await toggle.scrollIntoViewIfNeeded()
        await expect(toggle).toBeInViewport()
        if (width === 390) await phone.screenshot({ path: 'test-results/control-mobile.png', fullPage: true })
      }
      expect(await calls()).toEqual([])
      await toggle.tap()
      await expect(toggle).not.toBeChecked()
      await grant('control', 'view')
      await expect(toggle).toHaveCount(0, { timeout: 9000 })
      await expect(marker(phone)).toBeVisible()
      await grant('view', 'none')
      await expect(view(phone)).toHaveCount(0, { timeout: 9000 })
      await expect(marker(phone)).toHaveCount(0)
      await expect(phone.getByText(/客厅|落地灯/)).toHaveCount(0)
      expect(paths).toContain(visible)
      expect(paths.filter(p => p.includes(hidden) || (p.startsWith('/api/floor-plan') && p !== visible) ||
        /^\/api\/(models|textures|bindings|ha)([/?]|$)/.test(p))).toEqual([])
      expect(await calls()).toEqual([command])
    } finally {
      await phone.close()
      await page.request.patch(path, { ...write, data: { enabled: false } })
    }
  })
})

test('T-34 房间详情设置室温后首页显示同一探头，重开可取消且不写入 HA', async ({ page }) => {
  await withHome(page, true, async ({ hidden, version, calls }) => {
    await page.request.put('/api/bindings', {
      ...write, data: { kind: 'device', target_id: 'meter', previous_id: null, room_id: hidden, config_version: version },
    })
    const before = await read(page)
    await openHome(page)
    const row = page.locator('.im-row').filter({ hasText: '私人书房' })
    await expect(row).toContainText('书房温度 23.5°C')
    await button(page, '房间').click()
    await page.getByRole('button', { name: /^私人书房/ }).click()
    await button(page, '设置室温来源').click()
    await page.getByLabel('室温传感器').selectOption({ index: 1 })
    await button(page, '保存室温来源').click()
    await expect(page.locator('.room-temperature-line')).toContainText('室温 23.5 °C · 书房温度')
    await openHome(page)
    await expect(row).toContainText('室温 23.5°C')
    await row.click()
    await button(page, '更改室温来源').click()
    await page.getByLabel('室温传感器').selectOption('')
    await button(page, '保存室温来源').click()
    await expect(button(page, '设置室温来源')).toBeVisible()
    await openHome(page)
    await expect(row).toContainText('书房温度 23.5°C')
    expect(await read(page)).toEqual(before)
    expect(await calls()).toEqual([])
  })
})

test('默认展示整层设备，选房和选灯保留整层，撤销部分授权后按剩余房间重新取景', async ({ page, browser, baseURL }) => {
  test.setTimeout(45000)
  await page.setViewportSize({ width: 1420, height: 980 })
  await withHome(page, true, async ({ living, hidden: study, calls, version, create }) => {
    await page.request.put('/api/bindings', {
      ...write, data: { kind: 'device', target_id: 'meter', previous_id: null, room_id: study, config_version: version },
    })
    async function inspectFloor(target: Page) {
      const back = button(target, '返回整层')
      const temperature = target.getByText('书房温度', { exact: true })
      await openControl(target)
      await expect(roomMarkers(target)).toHaveCount(2)
      await expect(roomMarkers(target).and(target.locator('[aria-pressed=true]'))).toHaveCount(0)
      await expect(back).toHaveCount(0)
      await expect(temperature).toBeVisible()
      await expect(target.getByRole('switch')).toBeChecked()
      await expect(roomButton(target, '客厅')).toContainText('亮灯 1 盏')
      await expect(roomButton(target, '私人书房')).toContainText('23.5°C')
      if (target === page) await target.screenshot({ path: 'test-results/control-floor.png', fullPage: true })
      await roomButton(target, '客厅').click()
      await expect(roomButton(target, '客厅')).toHaveAttribute('aria-pressed', 'true')
      await expect(temperature).toHaveCount(0)
      await expect(roomButton(target, '私人书房')).toBeVisible()
      await expect(roomMarkers(target)).toHaveCount(2)
      await back.click()
      await expect(temperature).toBeVisible()
      await expect(roomButton(target, '客厅')).toHaveAttribute('aria-pressed', 'false')
      await marker(target).click()
      await expect(marker(target)).toHaveAttribute('aria-pressed', 'true')
      await expect(temperature).toHaveCount(0)
      await expect(roomMarkers(target)).toHaveCount(2)
      await expect(target.getByRole('switch')).toBeChecked()
    }
    await inspectFloor(page)

    const secret = await create('未授权卧室', 'bedroom')
    const layout = await read(page)
    const rooms = layout.levels.find(l => l.id === 'ground')!.rooms
    rooms.push(findSpace(rooms, example(secret))!)
    await page.request.put(api, { ...write, data: layout })
    const account = { username: '家人' + randomUUID().slice(0, 6), password: randomUUID() }
    const member = await page.request.post('/api/users', { ...write, data: { ...account, role: 'member' } })
    const path = '/api/users/' + (await member.json()).id
    const guest = await browser.newPage({ baseURL })
    try {
      await page.request.patch(path + '/room-permissions', {
        ...write, data: { changes: [{ room_id: living, previous: 'none', access: 'control' },
          { room_id: study, previous: 'none', access: 'view' }] },
      })
      await guest.request.post('/api/auth/login', { ...write, data: account })
      const requests: string[] = []
      guest.on('request', req => requests.push(req.url()))
      const [initial] = await Promise.all([
        guest.waitForResponse(r => new URL(r.url()).pathname === visible && r.ok()),
        inspectFloor(guest),
      ])
      const projected = (await initial.json()).levels
      expect(projected).toHaveLength(1)
      expect(projected[0].rooms).toMatchObject([{ room_id: living, x: 0 }, { room_id: study, x: 400 }])
      expect(JSON.stringify(projected)).not.toContain(secret)
      await expect(guest.getByText('未授权卧室')).toHaveCount(0)
      await expect(roomButton(guest, '未授权卧室')).toHaveCount(0)
      expect(requests.filter(url => url.includes(secret))).toEqual([])

      // Withdraw the selected room while its lamp is active. A local filter alone
      // would leave the study at x=400 and retain the geometry of the old view.
      const [updated] = await Promise.all([
        guest.waitForResponse(async r => new URL(r.url()).pathname === visible && r.ok() &&
          (await r.json()).levels[0]?.rooms.length === 1, { timeout: 10000 }),
        page.request.patch(path + '/room-permissions', {
          ...write, data: { changes: [{ room_id: living, previous: 'control', access: 'none' }] },
        }),
      ])
      expect((await updated.json()).levels[0].rooms).toMatchObject([{ room_id: study, x: 0, y: 0 }])
      await expect(roomMarkers(guest)).toHaveCount(1)
      await expect(roomButton(guest, '私人书房')).toBeVisible()
      await expect(guest.getByText('书房温度', { exact: true })).toBeVisible()
      await expect(guest.getByRole('switch')).toHaveCount(0)
      await expect(marker(guest)).toHaveCount(0)
      await expect(guest.getByText(/客厅|落地灯/)).toHaveCount(0)
      expect(await calls()).toEqual([])
    } finally {
      await guest.close()
      await page.request.patch(path, { ...write, data: { enabled: false } })
    }
  })
})

test('整栋总览逐层排列，点房间或灯泡进入对应楼层，保留设备开关', async ({ page }) => {
  await page.setViewportSize({ width: 1420, height: 1200 })
  await withHome(page, true, async ({ create, calls }) => {
    const bedroom = await create('二层卧室', 'bedroom')
    const plan = await read(page)
    plan.levels.push({ id: 'upstairs', name: '2F', elevation: 300, rooms: [example(bedroom)] })
    await page.request.put(api, { ...write, data: plan })
    const saved = await read(page)
    const first = button(page, '查看楼层 1F')
    const second = button(page, '查看楼层 2F')
    const overview = button(page, '整栋总览')
    await openControl(page)
    await expect(roomMarkers(page)).toHaveCount(2)
    await second.click()
    await expect(roomButton(page, '二层卧室')).toBeVisible()
    await expect(roomMarkers(page)).toHaveCount(1)
    await first.click()
    await expect(marker(page)).toBeVisible()
    await overview.click()
    await expect(view(page)).toHaveCount(2)
    await expect(roomMarkers(page)).toHaveCount(3)
    await expect(roomButton(page, '二层卧室')).toBeVisible()
    const boxes = await view(page).evaluateAll(views => views.map(v => v.getBoundingClientRect().toJSON()))
    expect(boxes[1].top).toBeGreaterThanOrEqual(boxes[0].bottom)
    await page.screenshot({ path: 'test-results/control-building.png', fullPage: true })
    await roomButton(page, '二层卧室').click()
    await expect(view(page)).toHaveCount(1)
    await expect(roomButton(page, '二层卧室')).toBeVisible()
    await expect(marker(page)).toHaveCount(0)
    await expect(button(page, '返回整层')).toBeVisible()
    await overview.click()
    await expect(view(page)).toHaveCount(2)
    await marker(page).click()
    await expect(view(page)).toHaveCount(1)
    await expect(marker(page)).toHaveAttribute('aria-pressed', 'true')
    await expect(roomMarkers(page)).toHaveCount(2)
    await expect(page.getByRole('switch')).toBeChecked()
    expect(await calls()).toEqual([])
    expect(await read(page)).toEqual(saved)
  })
})

test('无 WebGL 时也可选灯，并发保存冲突不会覆盖别人的户型或开关设备', async ({ page }) => {
  await page.addInitScript(() => { HTMLCanvasElement.prototype.getContext = () => null })
  await withHome(page, false, async ({ binding, living, calls }) => {
    await openControl(page)
    await expect(view(page).locator('svg')).toBeVisible()
    await marker(page).click()
    await link(page).selectOption(binding)
    const other = await read(page)
    other.levels.find(l => l.id === 'ground')!.rooms.find(r => r.room_id === living)!.height = 310
    const response = await page.request.put(api, { ...write, data: other })
    const saved = await response.json()
    expect(await saveLink(page)).toBe(409)
    await expect(page.getByText('户型已在其他位置修改，请重新加载后再试')).toBeVisible()
    await button(page, '重新加载').click()
    await expect(marker(page)).toHaveAttribute('data-state', 'unlinked')
    // Compare the complete v3 response, including upgrade and backup state.
    const latest = await page.request.get(api, { failOnStatusCode: true })
    expect(await latest.json()).toEqual(saved)
    expect(await calls()).toEqual([])
  })
})

test('选择后设备列表变化时禁止自动改绑另一盏灯', async ({ page }) => {
  await withHome(page, false, async ({ binding, living, calls }) => {
    const original = await read(page)
    let replaced = false
    await page.route('**/api/room-devices?*', async route => {
      const response = await route.fetch()
      const data = await response.json()
      if (replaced) {
        data[living].devices[0].binding_id = 'another'
        data[living].devices[0].name = '另一盏灯'
      }
      await route.fulfill({ response, json: data })
    })
    await openControl(page)
    await marker(page).click()
    await expect(link(page)).toHaveValue(binding)
    replaced = true
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect(page.getByText('原灯具已不可用，请重新选择。')).toBeVisible()
    await expect(link(page)).toHaveValue('')
    await expect(button(page, '关联并保存')).toBeDisabled()
    await link(page).selectOption('another')
    await expect(button(page, '关联并保存')).toBeEnabled()
    expect(await read(page)).toEqual(original)
    expect(await calls()).toEqual([])
  })
})

test('没有灯模型时可自动放置，编辑后直接回到同一房间控制', async ({ page }) => {
  await withHome(page, false, async ({ living, binding, calls }) => {
    const original = await read(page)
    const room = original.levels.flatMap(l => l.rooms).find(r => r.room_id === living)!
    room.items = room.items.filter(i => i.kind !== 'lamp')
    await page.request.put(api, { ...write, data: original })
    await openHome(page)
    await button(page, '详细视图').click()
    await page.getByLabel('选择房间', { exact: true }).selectOption(living)
    await button(page, '添加并关联').click()
    await expect(marker(page)).toHaveAttribute('data-state', 'on')
    const added = (await read(page)).levels.flatMap(l => l.rooms).find(r => r.room_id === living)!
    expect(added.items.slice(0, -1)).toEqual(room.items)
    expect(added.items.at(-1)).toMatchObject({ kind: 'lamp', binding_id: binding })
    await button(page, '编辑户型').click()
    await expect(page.getByLabel('当前房间')).toHaveValue(living)
    await page.getByLabel('墙高（米）').fill('3.1')
    await page.getByLabel('墙高（米）').blur()
    await button(page, '保存并进入 3D 家庭').click()
    await expect(page.getByLabel('选择房间', { exact: true })).toHaveValue(living)
    await expect(marker(page)).toHaveAttribute('data-state', 'on')
    expect((await read(page)).levels.flatMap(l => l.rooms).find(r => r.room_id === living)?.height).toBe(310)
    expect(await calls()).toEqual([])
  })
})

test('T-25 无布局时成员不见创建引导，管理员主动选择示例并保存后返回首页', async ({ page, browser, baseURL }) => {
  await loginAdmin(page)
  const before = await read(page)
  const account = { username: '家人' + randomUUID().slice(0, 6), password: randomUUID() }
  const member = await page.request.post('/api/users', { ...write, data: { ...account, role: 'member' } })
  const path = '/api/users/' + (await member.json()).id
  const response = await page.request.post('/api/rooms', { ...write, data: { name: '客厅', kind: 'living' } })
  const room = await response.json()
  const guest = await browser.newPage({ baseURL })
  try {
    await page.request.patch(path + '/room-permissions', {
      ...write, data: { changes: [{ room_id: room.id, previous: 'none', access: 'view' }] },
    })
    await guest.request.post('/api/auth/login', { ...write, data: account })
    await guest.goto('/')
    await expect(guest.getByText('暂无可查看的户型')).toBeVisible()
    await expect(button(guest, '去户型设计')).toHaveCount(0)
    await expect(button(guest, '一键布置并保存')).toHaveCount(0)
    await expect(view(guest)).toHaveCount(0)
    await page.goto('/')
    await expect(button(page, '去户型设计')).toBeVisible()
    await page.screenshot({ path: 'test-results/control-start.png', fullPage: true })
    await button(page, '去户型设计').click()
    await page.getByLabel('待绘制房间').selectOption(room.id)
    await button(page, '使用示例布局').click()
    expect(await read(page)).toEqual(before)
    await button(page, '保存户型').click()
    await expect(button(page, '3D 家庭')).toHaveAttribute('aria-current', 'page')
    await expect(roomButton(page, '客厅')).toBeVisible()
    await button(page, '详细视图').click()
    await expect(marker(page)).toHaveAttribute('data-state', 'unlinked')
    const rooms = (await read(page)).levels.find(l => l.id === 'ground')!.rooms
    expect(rooms.find(r => r.room_id === room.id)).toMatchObject(example(room.id))
    await openControl(guest)
    await expect(guest.getByRole('switch')).toHaveCount(0)
  } finally {
    await guest.close()
    await page.request.patch(path, { ...write, data: { enabled: false } })
    await page.request.delete('/api/rooms/' + room.id, write)
    expect((await read(page)).levels).toEqual(before.levels)
  }
})

async function addLevels(page: Page, home: Home) {
  const basement = await home.create('影音室', 'other')
  const upper = await home.create('二层书房', 'study')
  await page.request.put('/api/bindings', {
    ...write, data: { kind: 'device', target_id: 'meter', previous_id: null, room_id: upper, config_version: home.version },
  })
  const plan = await read(page)
  // Identical lamp coordinates on three floors with deliberately unequal elevation differences.
  plan.levels.unshift({ id: 'basement', name: 'B1', elevation: -320, rooms: [example(basement)] })
  plan.levels.push({ id: 'upstairs', name: '2F', elevation: 480, rooms: [example(upper)] })
  await page.request.put(api, { ...write, data: plan })
  return { saved: await read(page), upper, basement }
}

test('T-25 单层首页忽略空楼层，整层可控，切换详细视图及重新打开不改动户型', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await withHome(page, true, async home => {
    const plan = await read(page)
    plan.levels.push({ id: 'empty', name: '空层', elevation: 320, rooms: [] })
    await page.request.put(api, { ...write, data: plan })
    const saved = await read(page)
    await openHome(page)
    await expect(button(page, '全屋')).toHaveCount(0)
    await expect(roomMarkers(page)).toHaveCount(2)
    await expect(roomButton(page, '私人书房')).toBeVisible()
    const toggle = page.getByRole('switch')
    await expect(toggle).toBeChecked()
    await expect(toggle).toBeInViewport()
    await page.screenshot({ path: 'test-results/home-phone.png' })
    await roomButton(page, '客厅').click()
    await expect(roomButton(page, '客厅')).toHaveAttribute('aria-pressed', 'true')
    await expect(roomMarkers(page)).toHaveCount(2)
    expect(await home.calls()).toEqual([])
    await toggle.click()
    await expect(lampControl(page)).toHaveAttribute('data-state', 'linked')
    await button(page, '详细视图').click()
    await expect(page.getByLabel('选择房间', { exact: true })).toHaveValue(home.living)
    await button(page, '返回首页').click()
    await expect(roomMarkers(page)).toHaveCount(2)
    await page.reload()
    await expect(button(page, '详细视图')).toBeVisible()
    await expect(lampControl(page)).toHaveAttribute('data-state', 'linked')
    expect(await home.calls()).toEqual([command])
    expect(await read(page)).toEqual(saved)
  })
})

test('T-25 多层首页全屋分层展开，模型与楼层栏选层，点空白逐级返回全屋', async ({ page }) => {
  await page.setViewportSize({ width: 1180, height: 820 })
  await withHome(page, true, async home => {
    const { saved } = await addLevels(page, home)
    await openHome(page)
    const all = button(page, '全屋')
    await expect(button(page, '聚焦楼层 1F')).toHaveAttribute('aria-pressed', 'true')
    await all.click()
    await expect(all).toHaveAttribute('aria-pressed', 'true')
    await expect(roomMarkers(page)).toHaveCount(4)
    const bases = await roomMarkers(page).evaluateAll(nodes => [...new Set(nodes.map(n => Number(n.dataset.base)))])
    expect(bases).toHaveLength(3)
    expect(bases[1] - bases[0]).toBeGreaterThan(320)
    expect(bases[2] - bases[1]).toBeGreaterThan(480)
    await expect(page.getByRole('switch')).toBeChecked()
    await page.screenshot({ path: 'test-results/home-tablet.png' })
    await roomButton(page, '客厅').click()
    const first = button(page, '聚焦楼层 1F')
    await expect(first).toHaveAttribute('aria-pressed', 'true')
    await expect(roomMarkers(page)).toHaveCount(2)
    await roomButton(page, '客厅').click()
    await expect(button(page, '返回本层')).toBeVisible()
    const empty = () => view(page).click({ position: { x: 16, y: 22 } })
    await empty()
    await expect(button(page, '返回本层')).toHaveCount(0)
    await expect(first).toHaveAttribute('aria-pressed', 'true')
    await empty()
    await expect(all).toHaveAttribute('aria-pressed', 'true')
    await button(page, '聚焦楼层 2F').click()
    await expect(roomMarkers(page)).toHaveCount(1)
    await expect(page.getByRole('switch')).toHaveCount(0)
    await all.click()
    await expect(roomMarkers(page)).toHaveCount(4)
    await expect(page.getByRole('switch')).toBeChecked()
    for (const width of [390, 320]) {
      await page.setViewportSize({ width, height: 844 })
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
      await expect(view(page)).toBeInViewport()
      await expect(page.getByRole('switch')).toBeInViewport()
      if (width === 390) await page.screenshot({ path: 'test-results/home-multi-phone.png' })
    }
    expect(await home.calls()).toEqual([])
    expect(await read(page)).toEqual(saved)
    expect(await page.pageErrors()).toEqual([])
  })
})

test('立体分层按实际标高投影，展开、旋转、复位和选择灯具保留整栋控制', async ({ page }) => {
  await page.setViewportSize({ width: 1420, height: 1120 })
  await withHome(page, true, async home => {
    const { saved } = await addLevels(page, home)
    await openControl(page)
    await button(page, '立体分层').click()
    await expect(view(page)).toHaveCount(1)
    await expect(button(page, '实际标高')).toHaveAttribute('aria-pressed', 'true')
    await expect(roomMarkers(page)).toHaveCount(4)
    const lamps = [button(page, '选择二层书房的落地灯1'), marker(page), button(page, '选择影音室的落地灯1')]
    for (const lamp of lamps) await expect(lamp).toBeVisible()
    // Orthographic projection may fit the building at any scale. The height ratio must be preserved.
    async function gapRatio() {
      const [top, middle, bottom] = await Promise.all(lamps.map(lamp => lamp.evaluate(el => el.getBoundingClientRect().y)))
      return (middle - top) / (bottom - middle)
    }
    await expect.poll(gapRatio).toBeCloseTo(480 / 320, 1)
    const [top, middle, bottom] = await Promise.all(lamps.map(lamp => lamp.evaluate(el => el.getBoundingClientRect().toJSON())))
    expect(top.y).toBeLessThan(middle.y)
    expect(bottom.y).toBeGreaterThan(middle.y)
    expect(top.x).toBeCloseTo(middle.x, 0)
    expect(bottom.x).toBeCloseTo(middle.x, 0)
    await expect(page.getByRole('switch')).toBeChecked()
    await page.screenshot({ path: 'test-results/control-stacked.png', fullPage: true })
    await button(page, '分层展开').click()
    await expect(button(page, '分层展开')).toHaveAttribute('aria-pressed', 'true')
    await expect.poll(gapRatio).toBeLessThan(1.45)
    const box = (await view(page).boundingBox())!
    const before = await view(page).screenshot()
    await page.mouse.move(box.x + box.width * .1, box.y + box.height * .5)
    await page.mouse.down()
    await page.mouse.move(box.x + box.width * .45, box.y + box.height * .5, { steps: 8 })
    await page.mouse.up()
    await expect.poll(async () => (await view(page).screenshot()).equals(before)).toBe(false)
    await expect(roomMarkers(page).and(page.locator('[aria-pressed=true]'))).toHaveCount(0)
    await button(page, '重置 3D 视角').click()
    await expect(marker(page)).toHaveAttribute('data-state', 'on')
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/control-expanded.png', fullPage: true })
    await marker(page).click()
    await expect(marker(page)).toHaveAttribute('aria-pressed', 'true')
    await expect(button(page, '分层展开')).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByText('书房温度', { exact: true })).toBeVisible()
    expect(await home.calls()).toEqual([])
    await page.getByRole('switch').click()
    await expect(marker(page)).toHaveAttribute('data-state', 'linked')
    await button(page, '实际标高').click()
    await expect.poll(gapRatio).toBeCloseTo(480 / 320, 1)
    await expect(page.getByRole('switch')).not.toBeChecked()
    expect(await home.calls()).toEqual([command])
    expect(await read(page)).toEqual(saved)
  })
})

test('立体分层避免把下层灯泡投到上层房间，展开后恢复选灯且不改写图纸', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 980 })
  await withHome(page, true, async home => {
    const plan = await read(page)
    const above = await home.create('整层展厅', 'other')
    plan.levels.push({ id: 'upper', name: '2F', elevation: 315, rooms: [roomAt(above, 0, 0, 900, 820)] })
    await page.request.put(api, { ...write, data: plan })
    const saved = await read(page)
    await openControl(page)
    await button(page, '立体分层').click()
    await expect(view(page).locator('canvas,svg')).toBeVisible()
    const lamp = page.locator('.fp-lamp-pin')
    await expect(lamp).toHaveCount(1)
    await expect(lamp).toBeHidden()
    await expect(page.getByRole('switch')).toBeChecked()
    await button(page, '分层展开').click()
    await expect(marker(page)).toBeVisible()
    const gap = page.getByRole('slider', { name: '额外展开间距' })
    await gap.press('End')
    await expect(gap).toHaveAttribute('aria-valuetext', '8 米')
    await button(page, '显示标记').click()
    await expect(roomMarkers(page)).toHaveCount(0)
    await button(page, '显示标记').click()
    await marker(page).click()
    await expect(page.locator('.live-linked').getByRole('switch')).toBeChecked()
    await button(page, '进入所在层').click()
    await expect(button(page, '查看楼层 1F')).toHaveAttribute('aria-pressed', 'true')
    await expect(marker(page)).toHaveAttribute('aria-pressed', 'true')
    expect(await home.calls()).toEqual([])
    expect(await read(page)).toEqual(saved)
  })
})

test('立体分层在窄屏 SVG 场景同步隐藏楼层和设备，至少保留一个可见楼层', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.addInitScript(() => { HTMLCanvasElement.prototype.getContext = () => null })
  await withHome(page, true, async home => {
    const { saved } = await addLevels(page, home)
    const layer = (name: string) => page.getByRole('checkbox', { name: '显示楼层 ' + name, exact: true })
    const temperature = page.getByText('书房温度', { exact: true })
    await openControl(page)
    await button(page, '立体分层').click()
    await button(page, '分层展开').click()
    await expect(view(page).locator('svg')).toBeVisible()
    await expect(temperature).toBeVisible()
    await layer('1F').uncheck()
    await expect(marker(page)).toHaveCount(0)
    await expect(page.getByRole('switch')).toHaveCount(0)
    await expect(temperature).toBeVisible()
    await layer('B1').uncheck()
    await expect(layer('2F')).toBeDisabled()
    await expect(roomMarkers(page)).toHaveCount(1)
    await layer('1F').check()
    await expect(page.getByRole('switch')).toBeChecked()
    await layer('2F').uncheck()
    await expect(temperature).toHaveCount(0)
    await expect(marker(page)).toHaveAttribute('data-state', 'on')
    await expect(roomMarkers(page)).toHaveCount(2)
    for (const width of [390, 320]) {
      await page.setViewportSize({ width, height: 844 })
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    }
    expect(await home.calls()).toEqual([])
    expect(await read(page)).toEqual(saved)
  })
})

test('成员立体分层仅显示有权访问的楼层，收回灯具所在楼层权限后安全回到单层', async ({ page, browser, baseURL }) => {
  await withHome(page, true, async home => {
    const { upper, basement } = await addLevels(page, home)
    const account = { username: '家人' + randomUUID().slice(0, 6), password: randomUUID() }
    const member = await page.request.post('/api/users', { ...write, data: { ...account, role: 'member' } })
    const path = '/api/users/' + (await member.json()).id
    const guest = await browser.newPage({ baseURL })
    try {
      await page.request.patch(path + '/room-permissions', {
        ...write, data: { changes: [{ room_id: home.living, previous: 'none', access: 'control' },
          { room_id: upper, previous: 'none', access: 'view' }] },
      })
      await guest.request.post('/api/auth/login', { ...write, data: account })
      const requests: string[] = []
      guest.on('request', req => requests.push(req.url()))
      await openHome(guest)
      await expect(button(guest, '全屋')).toHaveAttribute('aria-pressed', 'false')
      await expect(roomMarkers(guest)).toHaveCount(1)
      await expect(guest.getByText(/影音室|私人书房/)).toHaveCount(0)
      await button(guest, '全屋').click()
      await expect(button(guest, '全屋')).toHaveAttribute('aria-pressed', 'true')
      await expect(roomMarkers(guest)).toHaveCount(2)
      await expect(guest.getByRole('switch')).toBeChecked()
      await expect(guest.getByText(/影音室|私人书房/)).toHaveCount(0)
      await button(guest, '详细视图').click()
      await button(guest, '立体分层').click()
      await button(guest, '分层展开').click()
      await expect(guest.getByRole('checkbox', { name: /^显示楼层 / })).toHaveCount(2)
      await expect(roomMarkers(guest)).toHaveCount(2)
      await expect(guest.getByText(/影音室|私人书房/)).toHaveCount(0)
      await marker(guest).click()
      await expect(guest.getByRole('switch')).toBeChecked()
      await button(guest, '返回首页').click()
      await expect(lampControl(guest)).toBeVisible()
      await roomButton(guest, '客厅').click()
      await expect(button(guest, '返回本层')).toBeVisible()
      await page.request.patch(path + '/room-permissions', {
        ...write, data: { changes: [{ room_id: home.living, previous: 'control', access: 'none' }] },
      })
      await expect(button(guest, '全屋')).toHaveCount(0, { timeout: 9000 })
      await expect(guest.getByText('书房温度', { exact: true })).toBeVisible()
      await expect(guest.getByText(/客厅|落地灯/)).toHaveCount(0)
      await expect(lampControl(guest)).toHaveCount(0)
      await expect(guest.getByRole('switch')).toHaveCount(0)
      await button(guest, '详细视图').click()
      await expect(button(guest, '立体分层')).toHaveCount(0)
      await expect(roomMarkers(guest)).toHaveCount(1)
      await expect(guest.getByText('书房温度', { exact: true })).toBeVisible()
      await expect(guest.getByRole('switch')).toHaveCount(0)
      await expect(marker(guest)).toHaveCount(0)
      expect(requests.filter(url => url.includes(basement) || url.includes(home.hidden) ||
        (url.includes('/api/floor-plan') && !url.endsWith(visible)))).toEqual([])
      expect(await home.calls()).toEqual([])
    } finally {
      await guest.close()
      await page.request.patch(path, { ...write, data: { enabled: false } })
    }
  })
})

test('T-26 沉浸预览全屋点灯不切层，选房后点空白逐级返回，Esc 退出恢复原楼层', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 960 })
  await withHome(page, true, async home => {
    const { saved } = await addLevels(page, home)
    await openControl(page)
    const original = button(page, '查看楼层 2F')
    await original.click()
    await expect(page.getByText('书房温度', { exact: true })).toBeVisible()
    await button(page, '沉浸预览').click()
    const dialog = page.getByRole('dialog', { name: '沉浸预览' })
    const all = button(page, '全屋')
    const preview = dialog.getByRole('img', { name: '3D 户型预览' })
    const toggle = dialog.getByRole('switch')
    await expect(dialog).toBeVisible()
    await expect(view(page)).toHaveCount(1)
    await expect(preview.locator('canvas, svg')).toBeVisible()
    await expect(all).toHaveAttribute('aria-pressed', 'true')
    await expect(toggle).toBeChecked()
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/control-immersive.png' })

    await lampControl(page).click()
    await expect(toggle).not.toBeChecked()
    await expect(all).toHaveAttribute('aria-pressed', 'true')
    await expect(button(page, '返回本层')).toHaveCount(0)
    expect(await home.calls()).toEqual([command])

    await button(page, '聚焦楼层 1F').click()
    await expect(all).toHaveAttribute('aria-pressed', 'false')
    await expect(lampControl(page)).toHaveAttribute('data-state', 'linked')
    await expect(roomButton(page, '私人书房')).toHaveCount(0)
    await roomButton(page, '客厅').click()
    await expect(button(page, '返回本层')).toBeVisible()
    await expect(toggle).not.toBeChecked()
    await expect(dialog.getByText('书房温度', { exact: true })).toHaveCount(0)
    await page.screenshot({ path: 'test-results/control-immersive-lamp.png' })
    expect(await home.calls()).toEqual([command])
    await toggle.click()
    await expect(toggle).toBeChecked()
    await expect(lampControl(page)).toHaveAttribute('data-state', 'on')

    // Upper left of the scene is clear of the controls and the fitted model.
    async function clickBackground() {
      const box = (await preview.boundingBox())!
      await preview.click({ position: { x: box.width * .2, y: box.height * .17 } })
    }
    await clickBackground()
    await expect(button(page, '返回本层')).toHaveCount(0)
    await expect(toggle).toBeChecked()
    await expect(all).toHaveAttribute('aria-pressed', 'false')
    await clickBackground()
    await expect(all).toHaveAttribute('aria-pressed', 'true')
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
    await expect(original).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByText('书房温度', { exact: true })).toBeVisible()
    await expect(page.locator('html')).toHaveCSS('color-scheme', 'light')
    expect(await home.calls()).toEqual([command, { ...command, service: 'turn_on' }])
    expect(await read(page)).toEqual(saved)
    expect(await page.pageErrors()).toEqual([])
  })
})

// Keep the transition history in the page so a short animation between two
// Playwright polls is still observed, including an unexpected reduced-motion one.
async function cameraHistory(page: Page) {
  const dialog = page.getByRole('dialog', { name: '沉浸预览' })
  const history = await dialog.getByRole('img', { name: '3D 户型预览' }).evaluateHandle(host => {
    const events: (string | null)[] = []
    new MutationObserver(() => {
      const motion = host.getAttribute('data-camera-motion')
      if (motion !== (events.at(-1) ?? null)) events.push(motion)
    }).observe(host, { attributeFilter: ['data-camera-motion'] })
    return events
  })
  return () => history.evaluate(events => events)
}

test('沉浸预览切层和复位有镜头过渡，连续切换后灯位恢复并跟随外部关灯', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.setViewportSize({ width: 1440, height: 960 })
  await withHome(page, true, async home => {
    const { saved } = await addLevels(page, home)
    await openControl(page)
    await button(page, '沉浸预览').click()
    await expect(button(page, '全屋')).toHaveAttribute('aria-pressed', 'true')
    await expect(lampControl(page)).toHaveAttribute('data-state', 'on')
    const history = await cameraHistory(page)
    const ground = button(page, '聚焦楼层 1F')
    await ground.click()
    await expect.poll(history).toEqual(['moving', null])
    const fitted = (await lampControl(page).boundingBox())!
    async function distanceFromFit() {
      const box = (await lampControl(page).boundingBox())!
      return Math.hypot(box.x - fitted.x, box.y - fitted.y)
    }
    await button(page, '缩小 3D 视图').click()
    await expect.poll(distanceFromFit).toBeGreaterThan(4)
    await button(page, '重置 3D 视角').click()
    await expect.poll(history).toEqual(['moving', null, 'moving', null])
    await expect.poll(distanceFromFit).toBeLessThan(2)

    await button(page, '聚焦楼层 2F').click()
    await button(page, '全屋').click()
    await button(page, '聚焦楼层 B1').click()
    await ground.click()
    await expect(ground).toHaveAttribute('aria-pressed', 'true')
    await expect(view(page)).not.toHaveAttribute('data-camera-motion')
    await expect.poll(distanceFromFit).toBeLessThan(2)
    await roomButton(page, '客厅').click()
    const toggle = page.getByRole('dialog').getByRole('switch')
    await expect(toggle).toBeChecked()
    await page.request.get(fixture + '/external/off', { failOnStatusCode: true })
    await expect(lampControl(page)).toHaveAttribute('data-state', 'linked', { timeout: 9000 })
    await expect(toggle).not.toBeChecked()
    await expect(lampControl(page)).toHaveAttribute('aria-pressed', 'false')
    await expect(roomButton(page, '客厅')).toHaveAttribute('aria-pressed', 'true')
    expect(await home.calls()).toEqual([])
    expect(await read(page)).toEqual(saved)
    expect(await page.pageErrors()).toEqual([])
  })
})

test('沉浸预览在减少动态效果的窄屏 SVG 下立即切层和复位，选房不误控', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.addInitScript(() => { HTMLCanvasElement.prototype.getContext = () => null })
  await withHome(page, true, async home => {
    const { saved } = await addLevels(page, home)
    await openControl(page)
    await button(page, '沉浸预览').click()
    await expect(button(page, '全屋')).toHaveAttribute('aria-pressed', 'true')
    await expect(view(page).locator('svg')).toBeVisible()
    const history = await cameraHistory(page)
    await button(page, '聚焦楼层 2F').click()
    await expect(page.locator('.fp-lamp-pin')).toHaveCount(0)
    await expect(roomButton(page, '二层书房')).toContainText('23.5°C')
    await button(page, '聚焦楼层 1F').click()
    await expect(lampControl(page)).toHaveAttribute('data-state', 'on')
    await button(page, '缩小 3D 视图').click()
    await button(page, '重置 3D 视角').click()
    await roomButton(page, '客厅').click()
    await expect(button(page, '返回本层')).toBeVisible()
    await expect(page.getByRole('dialog').getByRole('switch')).toBeChecked()
    await button(page, '全屋').click()
    await expect(roomButton(page, '二层书房')).toHaveCount(1)
    expect(await history()).toEqual([])
    expect(await home.calls()).toEqual([])
    expect(await read(page)).toEqual(saved)
    expect(await page.pageErrors()).toEqual([])
  })
})

test('T-26 沉浸预览在单层手机上隐藏楼层导航，触屏控灯和退出保留原深色模式', async ({ browser, baseURL }) => {
  const phone = await browser.newPage({ baseURL, hasTouch: true, viewport: { width: 390, height: 844 } })
  try {
    await withHome(phone, true, async home => {
      const saved = await read(phone)
      await openControl(phone)
      await button(phone, '切换到深色模式').tap()
      await button(phone, '沉浸预览').tap()
      const dialog = phone.getByRole('dialog', { name: '沉浸预览' })
      await expect(dialog).toBeVisible()
      await expect(button(phone, '全屋')).toHaveCount(0)
      await expect(button(phone, '聚焦楼层 1F')).toHaveCount(0)
      await expect(lampControl(phone)).toHaveAttribute('data-state', 'on')
      await expect(roomButton(phone, '私人书房')).toHaveCount(0)
      await lampControl(phone).tap()
      await expect(dialog.getByRole('switch')).not.toBeChecked()
      await expect(lampControl(phone)).toHaveAttribute('aria-pressed', 'false')
      for (const width of [390, 320]) {
        await phone.setViewportSize({ width, height: 844 })
        await expect.poll(() => dialog.evaluate(el => el.scrollWidth)).toBeLessThanOrEqual(width)
        await expect(dialog.getByRole('switch')).toBeInViewport()
        await expect(button(phone, '退出沉浸预览')).toBeInViewport()
        if (width === 390) await phone.screenshot({ path: 'test-results/control-immersive-phone.png' })
      }
      await button(phone, '退出沉浸预览').tap()
      await expect(dialog).toBeHidden()
      await expect(phone.locator('html')).toHaveCSS('color-scheme', 'dark')
      await expect(roomButton(phone, '私人书房')).toBeVisible()
      expect(await home.calls()).toEqual([command])
      expect(await read(phone)).toEqual(saved)
      expect(await phone.pageErrors()).toEqual([])
    })
  } finally {
    await phone.close()
  }
})

// Observe the application's real EventSource without replacing its networking or reconnect logic.
async function deviceMessages(page: Page) {
  const session = await page.context().newCDPSession(page)
  const requests = new Set<string>()
  const messages: { type: string; version: number; rooms: Record<string, RoomInventory> }[] = []
  session.on('Network.requestWillBeSent', ({ requestId, request }) => {
    if (new URL(request.url).pathname === '/api/device-events') requests.add(requestId)
  })
  session.on('Network.eventSourceMessageReceived', ({ requestId, eventName, data }) => {
    if (requests.has(requestId) && (!eventName || eventName === 'message')) messages.push(JSON.parse(data))
  })
  await session.send('Network.enable')
  return messages
}

async function lampVisible(page: Page, on: boolean) {
  const ready = await page.waitForFunction(expected => {
    const lamp = document.querySelector('[aria-label="切换客厅的落地灯1"]')
    const toggle = document.querySelector('[role="switch"][aria-label="落地灯"]')
    return lamp?.getClientRects().length && toggle?.getClientRects().length &&
      lamp.getAttribute('data-state') === (expected ? 'on' : 'linked') &&
      toggle.getAttribute('aria-checked') === String(expected) && !toggle.hasAttribute('disabled')
  }, on, { timeout: 5000 })
  await ready.dispose()
}

test.describe('T-29 家庭实时同步', () => {
  test.use({ viewport: { width: 1180, height: 820 }, hasTouch: true, reducedMotion: 'reduce' })

  test('手机、平板和实体按键双向更新，重连补快照，撤权清场且未授权订阅不泄露', async ({ page: tablet, browser, baseURL }) => {
    test.setTimeout(45000)
    await withHome(tablet, true, async ({ living, hidden, binding, calls, version }) => {
      await tablet.request.put('/api/bindings', {
        ...write, data: { kind: 'device', target_id: 'meter', previous_id: null, room_id: hidden, config_version: version },
      })
      const phone = await browser.newPage({ baseURL, viewport: { width: 390, height: 844 }, hasTouch: true })
      const guest = await browser.newPage({ baseURL })
      const members: string[] = []
      async function login(target: Page) {
        const account = { username: '家人' + randomUUID().slice(0, 6), password: randomUUID() }
        const user = await tablet.request.post('/api/users', { ...write, data: { ...account, role: 'member' } })
        const path = '/api/users/' + (await user.json()).id
        members.push(path)
        await target.request.post('/api/auth/login', { ...write, data: account })
        return path
      }
      try {
        const member = await login(phone)
        await login(guest)
        const grant = (previous: string, access: string) => tablet.request.patch(member + '/room-permissions', {
          ...write, data: { changes: [{ room_id: living, previous, access }] },
        })
        await grant('none', 'control')
        const [mobile, wide] = await Promise.all([deviceMessages(phone), deviceMessages(tablet)])
        await Promise.all([openHome(phone), openHome(tablet), guest.goto('/')])
        await expect(guest.getByText('暂无可访问的房间')).toBeVisible()
        // Even an explicit request with two known private IDs must receive an empty projection.
        const probe = await guest.evaluateHandle(ids => {
          const source = new EventSource('/api/device-events?' + new URLSearchParams(ids.map(id => ['room_id', id])))
          const frames: string[] = []
          source.onmessage = event => frames.push(event.data)
          return { source, frames }
        }, [living, hidden])
        await expect.poll(() => probe.evaluate(p => p.frames.length)).toBe(1)
        await expect.poll(() => mobile.some(m => m.type === 'snapshot' && m.rooms[living]?.access === 'control')).toBe(true)
        await expect.poll(() => wide.some(m => m.type === 'snapshot' && m.rooms[hidden]?.devices.length)).toBe(true)
        await Promise.all([lampVisible(phone, true), lampVisible(tablet, true)])

        // Move the camera away from its initial pose, then compare the projected pin after each update.
        const pin = lampControl(tablet)
        const position = () => pin.evaluate(el => {
          const box = el.getBoundingClientRect()
          return { x: box.x, y: box.y }
        })
        const start = await position()
        const distance = async (from: typeof start) => {
          const to = await position()
          return Math.hypot(to.x - from.x, to.y - from.y)
        }
        await button(tablet, '缩小 3D 视图').tap()
        await expect.poll(() => distance(start)).toBeGreaterThan(3)
        const zoomed = await position()
        const external = (state: string) => tablet.request.get(fixture + '/external/' + state, { failOnStatusCode: true })
        async function change(action: () => Promise<unknown>, on: boolean) {
          const before = performance.now()
          await action()
          await Promise.all([lampVisible(phone, on), lampVisible(tablet, on)])
          const elapsed = Math.round(performance.now() - before)
          await expect.poll(() => distance(zoomed)).toBeLessThan(2)
          return elapsed
        }
        const timings = [
          await change(() => lampControl(phone).tap(), false),
          await change(() => tablet.getByRole('switch', { name: '落地灯' }).tap(), true),
          await change(() => external('off'), false),
        ]
        console.log('T-29 phone, tablet, external to both views (ms)', timings)
        expect([...timings].sort((a, b) => a - b)[1]).toBeLessThan(1500)
        for (const messages of [mobile, wide]) {
          const updates = messages.filter(m => m.type === 'update')
          expect(updates.map(m => Object.keys(m.rooms))).toEqual([[living], [living], [living]])
          expect(updates.map(m => m.rooms[living].devices[0].entities[0].state)).toEqual(['off', 'on', 'off'])
          expect(updates[1].version).toBeGreaterThan(updates[0].version)
          expect(updates[2].version).toBeGreaterThan(updates[1].version)
        }

        await phone.context().setOffline(true)
        await expect.poll(() => phone.evaluate(() => navigator.onLine)).toBe(false)
        await external('on')
        await lampVisible(tablet, true)
        const lost = mobile.length
        await phone.context().setOffline(false)
        await lampVisible(phone, true)
        await expect.poll(() => mobile[lost]?.type).toBe('snapshot')
        expect(mobile[lost].rooms[living].devices[0].entities[0].state).toBe('on')

        await grant('control', 'view')
        await expect(phone.getByRole('switch')).toHaveCount(0)
        await marker(phone).tap()
        await expect(button(phone, '返回本层')).toBeVisible()
        await grant('view', 'none')
        await expect(phone.getByText('暂无可访问的房间')).toBeVisible()
        await expect(view(phone)).toHaveCount(0)
        await expect(phone.getByText(/客厅|落地灯/)).toHaveCount(0)
        const revokedAt = mobile.length
        await external('off')
        await lampVisible(tablet, false)
        expect(mobile.slice(revokedAt).some(m => m.rooms[living])).toBe(false)
        for (const secret of [hidden, '私人书房', 'sensor.study_temperature', 'fixture-private-attribute']) {
          expect(JSON.stringify(mobile)).not.toContain(secret)
        }
        const guestFeed = await probe.evaluate(({ source, frames }) => {
          const open = source.readyState === EventSource.OPEN
          source.close()
          return { open, frames }
        })
        expect(guestFeed.open).toBe(true)
        expect(guestFeed.frames).toHaveLength(1)
        const empty = JSON.parse(guestFeed.frames[0])
        expect(empty.type).toBe('snapshot')
        expect(empty.rooms).toEqual({})
        expect(empty.removed).toEqual([])
        for (const secret of [living, hidden, binding, command.entity_id, '客厅', '落地灯', '书房']) {
          expect(guestFeed.frames[0]).not.toContain(secret)
        }
        expect(await calls()).toEqual([command, { ...command, service: 'turn_on' }])
        expect(await phone.pageErrors()).toEqual([])
        expect(await tablet.pageErrors()).toEqual([])
      } finally {
        await Promise.all([phone.close(), guest.close()])
        for (const path of members) await tablet.request.patch(path, { ...write, data: { enabled: false } })
      }
    })
  })
})

test('T-38 旧整机显式拆分保留原灯，模型点位和只读传感器可移除，布置不发指令', async ({ page }) => {
  test.setTimeout(65000)
  page.setDefaultTimeout(7500)
  await withHome(page, true, async ({ living, binding, version, calls, hidden }) => {
    const click = (label: string) => button(page, label).click()
    const panel = page.getByRole('complementary', { name: '布置设备' })
    const select = async (surface: string, id = living) => {
      await click(surface)
      await page.getByLabel('选择布置房间').selectOption(id)
    }
    const choose = (key: string) => panel.getByRole('button').filter({ hasText: key }).click()
    const room = async () => (await read(page)).levels.flatMap(l => l.rooms).find(r => r.room_id === living)!
    await openHome(page)
    await expect(lampControl(page)).toHaveCount(0)
    await click('布置设备')
    await select('家具模型')
    await choose('light.strip')
    await expect(panel).toContainText('整机绑定')
    await expect(button(page, '确认按实体拆分')).toBeDisabled()
    await expect(page.getByRole('switch')).toHaveCount(0)
    expect((await room()).items[2].binding_id).toBe(binding)
    await page.getByLabel('保留原落地灯关联').selectOption({ index: 1 })
    await click('确认按实体拆分')
    await expect(panel).toContainText('已拆分')
    const ids = await (await page.request.get('/api/bindings?config_version=' + version)).json()
    expect(ids).toHaveLength(2)
    expect((await room()).items[2].binding_id).toBe(ids.find((b: { name: string }) => b.name === '主灯').id)
    await select('家具模型')
    await choose('light.strip')
    await click('确认绑定')
    await expect.poll(async () => (await room()).points?.[0]).toMatchObject({ anchor: 'model', item: 0, x: 210, y: 65 })
    const attached = panel.locator('.placement-list button').filter({ hasText: 'light.strip' })
    await expect(attached).toContainText('可控')
    await attached.click()
    await panel.getByLabel('附着到').selectOption('2')
    await click('确认移动')
    await expect(panel.getByRole('status')).toContainText('已布置')
    await expect.poll(async () => (await room()).points?.[0]?.item).toBe(2)
    await select('墙面')
    await expect(panel.getByRole('alert')).toHaveCount(0)
    await choose('sensor.study_temperature')
    await expect(panel).toContainText('只读')
    await click('确认绑定')
    await expect.poll(async () => (await room()).points?.length).toBe(2)
    await select('地面', hidden)
    await panel.getByLabel('包含其他房间').check()
    await choose('light.strip')
    await expect(panel).toContainText('已分配到「客厅」')
    await expect(button(page, '确认绑定')).toHaveCount(0)
    await click('完成布置')
    await expect(button(page, '切换灯带')).toBeVisible()
    await expect(lampControl(page)).toBeVisible()
    // The old lamp and its new second circuit share one model. Both
    // switches must remain independently tappable.
    const nonOverlapping = async () => {
      const a = await page.locator('.fp-lamp-pin:not([data-point])').boundingBox()
      const b = await page.locator('[data-point][aria-label$="灯带"]').boundingBox()
      return a && b && (a.x + a.width <= b.x || b.x + b.width <= a.x ||
        a.y + a.height <= b.y || b.y + b.height <= a.y)
    }
    await expect.poll(nonOverlapping).toBe(true)
    await page.reload()
    await expect(lampControl(page)).toBeVisible()
    await expect(button(page, '切换灯带')).toBeVisible()
    await expect.poll(nonOverlapping).toBe(true)
    await page.setViewportSize({ width: 360, height: 740 })
    await expect(lampControl(page)).toBeVisible()
    await expect.poll(nonOverlapping).toBe(true)
    await click('详细视图')
    await expect(marker(page)).toBeVisible()
    await expect.poll(nonOverlapping).toBe(true)
    await page.screenshot({ path: 'test-results/t38-shared-mobile.png' })
    await page.setViewportSize({ width: 1280, height: 840 })
    await expect.poll(nonOverlapping).toBe(true)
    await page.screenshot({ path: 'test-results/t38-shared-model.png' })
    await click('返回首页')
    await button(page, '查看书房温度').click()
    await expect(page.locator('.im-data')).toContainText('23.5 °C')
    await click('布置设备')
    page.once('dialog', dialog => dialog.accept())
    await click('移除标记 书房温度')
    await expect(panel).toContainText('已移除标记')
    expect((await room()).points).toHaveLength(1)
    await click('完成布置')
    await click('设备中心')
    await expect(page.getByRole('button', { name: /已按实体分配.*2 路/ })).toBeVisible()
    await page.getByRole('button', { name: /已按实体分配.*2 路/ }).click()
    await expect(button(page, '更换房间 · 灯带')).toBeVisible()
    await click('更换房间 · 灯带')
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('radio', { name: '私人书房' }).check()
    await dialog.getByRole('button', { name: /保存|确认更换/ }).click()
    await expect(dialog).toHaveCount(0)
    await expect.poll(async () => (await room()).points ?? []).toHaveLength(0)
    expect(await calls()).toEqual([])
    expect(await page.pageErrors()).toEqual([])
  }, 'dual')
})

test('T-38 点房间平滑靠近，返回后恢复整层，点击和拖动不发送命令', async ({ page }) => {
  await page.setViewportSize({ width: 1250, height: 860 })
  await withHome(page, false, async ({ calls }) => {
    await openHome(page)
    const scene = view(page)
    const room = roomButton(page, '私人书房')
    const x = () => room.evaluate(node => {
      const rect = node.getBoundingClientRect()
      return rect.left + rect.width / 2
    })
    const frame = (await scene.boundingBox())!
    const center = frame.x + frame.width / 2
    const initial = await x()
    expect(Math.abs(initial - center)).toBeGreaterThan(40)
    await room.click()
    await expect(button(page, '返回本层')).toBeVisible()
    await expect.poll(async () => Math.abs(await x() - center)).toBeLessThan(8)
    await expect(scene).not.toHaveAttribute('data-camera-motion')
    await button(page, '返回本层').click()
    await expect.poll(async () => Math.abs(await x() - initial)).toBeLessThan(2)
    expect(await calls()).toEqual([])
  })
})
