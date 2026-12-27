import { expect, test, type Page } from '@playwright/test'
import { adjustItem, alignItem } from '../src/alignment'
import { collide, fits, footprint, itemSize, polygonRoom, roomAt, validate, type Item, type Plan } from '../src/plan'

const lamp: Item = { x: 100, y: 100, kind: 'lamp', rotation: 0, binding_id: null }
const headers = { 'X-Smart-Home': '1' }
const click = (page: Page, name: string) => page.getByRole('button', { name, exact: true }).click()
const field = (page: Page, label: string) => page.getByLabel(label + (label === '旋转角度' ? '（度）' : '（米）'), { exact: true })
async function set(page: Page, label: string, value: string) {
  const input = field(page, label)
  await input.fill(value)
  await input.press('Enter')
}

test('旋转后的真实矩形允许投影重叠，凹角、斜墙、门扇与高度限制均生效', () => {
  const a = { ...lamp, width: 100, depth: 20, rotation: 45 }
  const b = { ...a, y: 129 }
  expect(footprint(a).depth).toBeGreaterThan(29)
  expect(collide(a, b)).toBe(false)
  expect(collide(a, { ...b, y: 128 })).toBe(true)
  expect(collide(a, { ...b, rotation: 135 })).toBe(true)
  const room = roomAt('a', 0, 0)
  const notch = polygonRoom(room, [[0, 0], [95, 0], [95, 100], [105, 100], [105, 0],
    [400, 0], [400, 300], [0, 300]].map(([x, y]) => ({ x, y })))
  expect(fits(notch, a)).toBe(false)
  expect(fits(notch, { ...a, y: 122 })).toBe(true)
  const check = (item: Item) => validate([{ ...room, items: [item] }])
  expect(check({ ...a, height: 281 })).toContain('墙高')
  expect(check({ ...a, width: 9 })).toContain('家具宽度')
  expect(check({ ...a, rotation: 0.1 })).toContain('整数')
  room.openings = [{ kind: 'door', wall: 'north' }]
  expect(check({ ...a, x: 200, y: 100 })).toContain('门扇')
  expect(check({ ...a, x: 200, y: 100, rotation: 0 })).toBe('')
})

test('贴墙、房间居中、家具对齐与斜墙吸附只采用合法落点', () => {
  const room = roomAt('a', 200, -80)
  room.items = [lamp, { ...lamp, x: 270, y: 210, width: 60 }]
  const align = (x: number, y: number) => alignItem(room, 0, { ...lamp, x, y }, 1, [room])
  expect(align(24, 154).item).toMatchObject({ x: 20, y: 150 })
  expect(align(267, 23).item).toMatchObject({ x: 270, y: 20 })
  expect(align(259, 25).item).toMatchObject({ x: 260, y: 20 })
  expect(align(223, 214).item).toMatchObject({ x: 220, y: 210 })
  expect(align(223, 214).guides).toHaveLength(2)
  expect(align(83, 102).item).toMatchObject({ x: 80, y: 100 })
  expect(align(204, 153).item).toMatchObject({ x: 200, y: 150 })
  expect(alignItem(room, 0, { ...lamp, x: 24, width: 41 }, 1, []).item.x).toBe(21)
  const sloped = { ...lamp, width: 100, depth: 20, rotation: 45, x: 134, y: 122 }
  const aligned = alignItem({ ...room, items: [lamp, sloped] }, 0, { ...sloped, x: 115, y: 140 }, 1, [])
  expect(aligned.label).toBe('贴边')
  expect(collide(aligned.item, sloped)).toBe(false)
  expect(collide({ ...aligned.item, x: aligned.item.x + 1 }, sloped)).toBe(true)
  const lShape = polygonRoom(room, [[0, 0], [500, 0], [500, 200], [200, 200], [200, 500], [0, 500]]
    .map(([x, y]) => ({ x, y })))
  const table: Item = { ...lamp, kind: 'table', rotation: 315, x: 155, y: 140 }
  lShape.items = [table]
  expect(alignItem(lShape, 0, table, 1.5, []).item).toEqual(table)
  const triangle = polygonRoom(room, [{ x: 0, y: 0 }, { x: 400, y: 0 }, { x: 0, y: 400 }])
  const diagonal = alignItem(triangle, 0, { ...lamp, x: 123, y: 231 }, 1, [])
  expect(diagonal.label).toBe('贴墙')
  expect(diagonal.item.x + diagonal.item.y).toBe(360)
  expect(fits(triangle, diagonal.item)).toBe(true)
  // The neighbouring room's outward door reaches x=90. At y=150 the
  // sector blocks a centre-line snap but the requested position stays free.
  const peer = roomAt('peer', -200, -80)
  peer.openings = [{ kind: 'door', wall: 'east', direction: 'out' }]
  const raw = { ...lamp, x: 106, y: 156 }
  expect(validate([peer, { ...room, items: [{ ...raw, y: 150 }] }])).toContain('相邻房间')
  const adjusted = alignItem(room, 0, raw, 1, [room, peer])
  expect(adjusted.item.y).toBe(156)
  expect(validate([peer, { ...room, items: [adjusted.item] }])).toBe('')
})

test('旋转可跨越零度，吸附至墙角或同伴方向，按局部轴缩放且不改变绑定', () => {
  const room = roomAt('b', -60, 20)
  room.items = [{ ...lamp, binding_id: 'sample' }, { ...lamp, rotation: 23, x: 300 }]
  function turn(angle: number, snap = true) {
    const rad = Math.PI * angle / 180
    return adjustItem(room, { action: 'rotate', index: 0 }, { x: 40, y: 20 },
      { x: 100 * Math.sin(rad), y: 100 * (1 - Math.cos(rad)) }, 1, snap, []).item.rotation
  }
  expect(turn(-2)).toBe(0)
  expect(turn(-2, false)).toBe(358)
  expect(turn(44)).toBe(45)
  expect(turn(25)).toBe(23)
  expect(turn(116)).toBe(113)
  room.items[0].rotation = 90
  const resized = adjustItem(room, { action: 'resize', index: 0, sx: 1, sy: 1 },
    lamp, { x: 5, y: 12 }, 1, true, []).item
  expect(itemSize(resized)).toEqual({ width: 64, depth: 30, height: 165 })
  expect(resized).toMatchObject({ x: 100, y: 100, rotation: 90, binding_id: 'sample' })
})

test('家具调宽深高、旋转手柄、对齐参考线、撤销与重开实际户型', async ({ page }) => {
  test.setTimeout(65000)
  const errors: string[] = []
  page.on('pageerror', e => errors.push(e.message))
  await page.setViewportSize({ width: 1380, height: 1200 })
  const session = await (await page.request.get('/api/auth/session')).json()
  const data = { username: '本地管理员', password: process.env.SMART_HOME_E2E_PASSWORD }
  const auth = session.setup_required ? 'setup' : 'login'
  expect((await page.request.post('/api/auth/' + auth, { headers, data })).ok()).toBe(true)
  const room = await (await page.request.post('/api/rooms', { headers, data: { name: '阳光客厅', kind: 'living' } })).json()
  try {
    await page.goto('/')
    await click(page, '户型设计')
    await page.getByLabel('待绘制房间').selectOption(room.id)
    await click(page, '放入 4 × 3 m')
    await set(page, '宽度', '5.2')
    await set(page, '进深', '3.6')
    await click(page, '适应画布')
    await click(page, '窗')
    await set(page, '窗宽', '2.2')
    await page.getByLabel('选择墙面').selectOption('west')
    await click(page, '门')
    await click(page, '添加沙发')
    await set(page, '家具宽', '2.45')
    await expect(field(page, '家具宽')).toHaveValue('2.45')
    await set(page, '家具深', '0.96')
    await click(page, '添加落地灯')
    await click(page, '添加木桌')
    const board = page.locator('.fp-board')
    const view = page.getByRole('img', { name: '3D 户型预览' })
    await expect(view.locator('canvas, svg')).toBeVisible()
    const before = await view.screenshot()
    await field(page, '家具宽').fill('1.38')
    await board.locator('[data-item=sofa]').click()
    await board.locator('[data-item=table]').click()
    await expect(field(page, '家具宽')).toHaveValue('1.38')
    await set(page, '家具宽', '1.2')
    await set(page, '家具高', '0.55')
    await expect.poll(async () => (await view.screenshot()).equals(before)).toBe(false)
    await set(page, '家具高', '2.81')
    await expect(page.getByRole('alert')).toContainText('墙高')
    await expect(field(page, '家具高')).toHaveValue('0.55')
    await set(page, '旋转角度', '360')
    await expect(page.getByRole('alert')).toContainText('359')
    await set(page, '旋转角度', '31')
    await expect(field(page, '旋转角度')).toHaveValue('31')
    await set(page, '垂直位置', '0.9')
    await expect(page.getByRole('alert')).toContainText('家具重叠')
    await expect(field(page, '垂直位置')).toHaveValue('2.34')
    await click(page, '关闭提示')
    const scale = (await board.locator('.fp-space > rect').boundingBox())!.width / 520
    const point = async (selector: string) => {
      const box = (await board.locator(selector).boundingBox())!
      return { x: box.x + box.width / 2, y: box.y + box.height / 2 }
    }
    async function start(selector: string) {
      const p = await point(selector)
      await page.mouse.move(p.x, p.y)
      await page.mouse.down()
      return p
    }
    await field(page, '家具高').fill('0.56')
    const p = await start('[data-item-resize="1,0"]')
    const angle = 31 * Math.PI / 180
    await page.mouse.move(p.x + 15 * scale * Math.cos(angle), p.y + 15 * scale * Math.sin(angle), { steps: 4 })
    const dragged = await field(page, '家具宽').inputValue()
    expect(+dragged).toBeCloseTo(1.5, 1)
    await expect(field(page, '家具深')).toHaveValue('0.75')
    await page.mouse.up()
    await click(page, '撤销')
    await expect(field(page, '家具宽')).toHaveValue('1.2')
    await click(page, '重做')
    await expect(field(page, '家具宽')).toHaveValue(dragged)
    await expect(field(page, '家具高')).toHaveValue('0.56')
    await set(page, '家具高', '0.55')
    await set(page, '家具宽', '1.5')
    const center = await point('[data-item=table]')
    const handle = await start('[data-rotate-handle]')
    const radius = Math.hypot(handle.x - center.x, handle.y - center.y)
    const target = 44 * Math.PI / 180
    await page.mouse.move(center.x + radius * Math.sin(target), center.y - radius * Math.cos(target), { steps: 4 })
    await expect(field(page, '旋转角度')).toHaveValue('45')
    await page.mouse.up()
    await click(page, '恢复默认尺寸')
    await expect(field(page, '家具宽')).toHaveValue('1.2')
    await expect(field(page, '旋转角度')).toHaveValue('45')
    await click(page, '撤销')
    await set(page, '旋转角度', '26')
    await set(page, '家具深', '0.8')
    const t = await start('[data-item=table]')
    await page.mouse.move(t.x + 4 * scale, t.y + 21 * scale, { steps: 4 })
    await expect(board.locator('[data-guide]')).toHaveCount(1)
    await expect(field(page, '水平位置')).toHaveValue('2.6')
    await page.screenshot({ path: 'test-results/furniture-align.png', fullPage: true })
    await page.keyboard.down('Alt')
    await page.mouse.move(t.x + 5 * scale, t.y + 21 * scale)
    await page.mouse.up()
    await page.keyboard.up('Alt')
    const unsnapped = +await field(page, '水平位置').inputValue()
    expect(unsnapped).toBeGreaterThan(2.6)
    expect(unsnapped).toBeLessThan(2.7)
    await set(page, '水平位置', '2.65')
    await expect(board.locator('[data-guide]')).toHaveCount(0)
    await click(page, '吸附对齐')
    const pos = await start('[data-item=table]')
    await page.mouse.move(pos.x - 2 * scale, pos.y - 20 * scale, { steps: 3 })
    await page.mouse.up()
    const fine = +await field(page, '水平位置').inputValue()
    expect(fine).toBeGreaterThan(2.6)
    expect(fine).toBeLessThan(2.65)
    await click(page, '吸附对齐')
    const drag = await start('[data-item=table]')
    await page.mouse.move(drag.x + 15 * scale, drag.y + 180 * scale, { steps: 4 })
    await expect(page.locator('.fp-adjustment')).toContainText('贴墙')
    await page.mouse.up()
    await click(page, '撤销')
    await set(page, '水平位置', '2.6')
    await set(page, '垂直位置', '2.35')
    await click(page, '保存并继续编辑')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    const saved: Plan = await (await page.request.get('/api/floor-plan')).json()
    const result = saved.rooms.find(r => r.room_id === room.id)!
    expect(result.items[2]).toMatchObject({ x: 260, y: 235, rotation: 26, width: 150, depth: 80, height: 55 })
    await page.reload()
    await click(page, '户型设计')
    await board.locator('[data-item=table]').click()
    await expect(field(page, '旋转角度')).toHaveValue('26')
    await expect(field(page, '家具深')).toHaveValue('0.8')
    await expect(field(page, '家具高')).toHaveValue('0.55')
    await expect(view.locator('canvas, svg')).toBeVisible()
    await page.screenshot({ path: 'test-results/furniture.png', fullPage: true })
    for (const width of [320, 768, 980, 1141, 390]) {
      await page.setViewportSize({ width, height: 844 })
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    }
    await click(page, '适应画布')
    await page.screenshot({ path: 'test-results/furniture-mobile.png', fullPage: true })
    expect(errors).toEqual([])
  } finally { await page.request.delete('/api/rooms/' + room.id, { headers }) }
})

test('小屏触摸旋转、角点缩放、取消和贴窗移动，无 WebGL 时预览仍更新', async ({ browser, baseURL }) => {
  const context = await browser.newContext({ baseURL, hasTouch: true, viewport: { width: 390, height: 850 } })
  const page = await context.newPage()
  try {
    await page.addInitScript(() => { HTMLCanvasElement.prototype.getContext = () => null })
    const room = roomAt('mobile', 0, 0)
    room.items = [{ ...lamp, kind: 'table', x: 200, y: 150 }, { ...lamp, x: 200, y: 20, width: 20 }]
    room.openings = [{ kind: 'window', wall: 'north' }]
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname
      if (path === '/api/auth/session') return route.fulfill({ json: {
        setup_required: false, user: { id: '1', username: '管理员', role: 'admin', enabled: true },
      } })
      if (path === '/api/rooms/mobile/devices') return route.fulfill({ json: { devices: [], stale: false } })
      if (path === '/api/floor-plan') return route.fulfill({ json: { revision: 1, rooms: [room] } })
      return route.fulfill({ json: [{ id: room.room_id, name: '书房', kind: 'study' }] })
    })
    await page.goto('/')
    await click(page, '户型设计')
    const board = page.locator('.fp-board')
    const svg = page.locator('[aria-label="3D 户型预览"] svg')
    await expect(svg).toBeVisible()
    await board.locator('[data-item=table]').tap()
    const cdp = await context.newCDPSession(page)
    async function touch(selector: string, dx: number, dy: number, cancel = false) {
      await board.scrollIntoViewIfNeeded()
      const box = (await board.locator(selector).boundingBox())!
      const x = box.x + box.width / 2, y = box.y + box.height / 2
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: x + dx, y: y + dy }] })
      await cdp.send('Input.dispatchTouchEvent', { type: cancel ? 'touchCancel' : 'touchEnd', touchPoints: [] })
    }
    const before = await svg.innerHTML()
    await touch('[data-item-resize="1,1"]', 12, 10, true)
    await expect(field(page, '家具宽')).toHaveValue('1.2')
    await expect(page.getByRole('button', { name: '撤销' })).toBeDisabled()
    await touch('[data-item-resize="1,1"]', 12, 10)
    expect(+await field(page, '家具宽').inputValue()).toBeGreaterThan(1.4)
    expect(+await field(page, '家具深').inputValue()).toBeGreaterThan(0.9)
    await touch('[data-rotate-handle]', 28, 10)
    expect(+await field(page, '旋转角度').inputValue()).toBeGreaterThan(20)
    await expect.poll(() => svg.innerHTML()).not.toBe(before)
    await touch('[data-item-resize="1,1"]', 90, 125)
    await expect(page.getByRole('alert')).toContainText('家具超出房间')
    await click(page, '关闭提示')
    await page.getByLabel('选择家具').selectOption('1')
    await touch('[data-item=lamp]', 52, 0)
    expect(+await field(page, '水平位置').inputValue()).toBeGreaterThan(2.5)
    await expect(field(page, '窗中心距起点')).toHaveValue('2')
    await expect(page.locator('.fp-adjustment')).toHaveCount(0)
  } finally { await context.close() }
})
