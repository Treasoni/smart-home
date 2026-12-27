import { expect, test, type Page } from '@playwright/test'
import {
  edges, example, offsetRange, placeItem, placeOpening, polygonRoom, roomAt, validate, type Opening, type Plan,
} from '../src/plan'
import { openingHeight, openingWidth, sillHeight, sweeps, sweepPoints } from '../src/swing'

const headers = { 'X-Smart-Home': '1' }
const click = (page: Page, name: string) => page.getByRole('button', { name, exact: true }).click()
const input = (page: Page, label: string) => page.getByLabel(label + '（米）', { exact: true })
async function setMetres(page: Page, label: string, value: string) {
  const field = input(page, label)
  await field.fill(value)
  await field.press('Enter')
}

test('尺寸按实际洞口计算，斜墙双开保留半厘米，推拉门不占地', () => {
  const room = roomAt('a', 0, 0)
  const window: Opening = { kind: 'window', wall: 'north' }
  const door: Opening = { kind: 'door', wall: 'north' }
  expect([openingWidth(door), openingHeight(door), openingWidth(window), openingHeight(window), sillHeight(window)])
    .toEqual([90, 210, 120, 120, 90])
  const check = (...openings: Opening[]) => validate([{ ...room, openings }])
  expect(check({ ...window, height: 280, sill: 0 })).toBe('')
  expect(check({ ...window, height: 201, sill: 80 })).toContain('墙高')
  expect(check({ ...door, width: 49 })).toContain('门宽')
  expect(check({ ...door, height: 99 })).toContain('门高')
  expect(check({ ...door, door_type: 'sliding', direction: 'out' })).toContain('平开门')
  expect(check({ ...door, door_type: 'double', hinge: 'end' })).toContain('铰链')
  expect(check({ ...window, width: 160, offset: 90 }, { ...door, width: 200, offset: 280 })).toBe('')
  expect(check({ ...window, width: 160, offset: 90 }, { ...door, width: 201, offset: 280 })).toContain('10 厘米')
  const narrow = roomAt('b', 0, 0, 151, 280)
  const odd = { ...door, width: 131, door_type: 'double' } as const
  expect(placeOpening(narrow, edges(narrow)[0], odd)).toEqual(odd)
  expect(offsetRange(edges(room)[0], odd)).toEqual({ min: 76, max: 324 })
  const wall = edges(polygonRoom(room, [{ x: 0, y: 0 }, { x: 400, y: 0 }, { x: 0, y: 300 }]))[1]
  const leaves = sweeps(wall, { ...odd, wall: 1, direction: 'out' })
  expect(leaves.map(s => s.radius)).toEqual([65.5, 65.5])
  expect(leaves[0].v).toEqual({ x: .6, y: .8 })
  expect(leaves.flatMap(sweepPoints)).toHaveLength(8)
  expect(sweeps(wall, { ...door, door_type: 'sliding' })).toHaveLength(0)
  const lamp = { ...example('sample').items[2], x: 130, y: 45 }
  room.items = [lamp]
  expect(check({ ...door, width: 160, door_type: 'double' })).toContain('落地灯')
  expect(check({ ...door, width: 160, door_type: 'sliding' })).toBe('')
})

test('跨房间外开门会避让对侧家具、相邻墙和不同半径门扇', () => {
  const a = roomAt('a', -250, 100)
  const b = roomAt('b', 150, 100)
  a.openings = [{ kind: 'door', wall: 'east', direction: 'out', width: 120 }]
  expect(validate([a, b])).toBe('')
  const lamp = { ...example('x').items[2], x: 55, y: 125 }
  expect(validate([a, { ...b, items: [lamp] }])).toContain('相邻房间的落地灯')
  const auto = placeItem(b, lamp, [a, b])!
  expect(auto).not.toEqual(lamp)
  expect(validate([a, { ...b, items: [auto] }])).toBe('')
  expect(validate([a, { ...b, x: 200 }])).toContain('墙体')
  expect(validate([a, { ...b, x: 270 }])).toBe('')
  b.x = 350
  b.openings = [{ kind: 'door', wall: 'west', direction: 'out', width: 80, offset: 170, hinge: 'end' }]
  expect(validate([a, b])).toBe('')
  b.x--
  expect(validate([b, a])).toContain('不同房间')
  const notch = polygonRoom(roomAt('p', 0, 0), [
    [0, 0], [125, 0], [125, 220], [200, 220], [200, 0], [400, 0], [400, 300], [0, 300],
  ].map(([x, y]) => ({ x, y })))
  notch.openings = [{ kind: 'door', wall: 1, direction: 'out' }]
  expect(validate([notch])).toContain('墙体')
})

test('门窗调宽、窗台、双开外开和推拉方向同步到 3D 并经真实 API 保存重开', async ({ page }) => {
  test.setTimeout(60000)
  await page.setViewportSize({ width: 1380, height: 1190 })
  const failures: string[] = []
  page.on('pageerror', e => failures.push(e.message))
  const session = await (await page.request.get('/api/auth/session')).json()
  const data = { username: '本地管理员', password: process.env.SMART_HOME_E2E_PASSWORD }
  const auth = session.setup_required ? 'setup' : 'login'
  expect((await page.request.post('/api/auth/' + auth, { headers, data })).ok()).toBe(true)
  const room = await (await page.request.post('/api/rooms', { headers, data: { name: '庭院客厅', kind: 'living' } })).json()
  try {
    await page.goto('/')
    await click(page, '户型设计')
    await page.getByLabel('待绘制房间').selectOption(room.id)
    await click(page, '放入 4 × 3 m')
    await setMetres(page, '宽度', '5.4')
    await setMetres(page, '进深', '3.6')
    const board = page.locator('.fp-board')
    const preview = page.getByRole('img', { name: '3D 户型预览' })
    const wall = page.getByLabel('选择墙面')
    const alert = page.getByRole('alert')
    await click(page, '门')
    await click(page, '靠终点')
    await click(page, '向外开')
    await click(page, '推拉门')
    await expect(board.locator('[data-leaf]')).toHaveCount(0)
    await expect(page.getByRole('button', { name: '向外开' })).toHaveCount(0)
    await setMetres(page, '门宽', '1.8')
    await setMetres(page, '门高', '2.4')
    await setMetres(page, '门中心距起点', '1.4')
    await expect(preview.locator('canvas,svg')).toBeVisible()
    const before = await preview.screenshot()
    await click(page, '向终点')
    await expect(board.locator('[data-slide=end]')).toHaveCount(1)
    await expect.poll(async () => (await preview.screenshot()).equals(before)).toBe(false)
    await click(page, '窗')
    await setMetres(page, '窗中心距起点', '3.9')
    const grip = (await board.locator('[data-width-handle="1"]').boundingBox())!
    const scale = (await board.locator('.fp-space > rect').boundingBox())!.width / 540
    const x = grip.x + grip.width / 2, y = grip.y + grip.height / 2
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x + scale * 20, y, { steps: 4 })
    await page.mouse.up()
    expect(+await input(page, '窗宽').inputValue()).toBeCloseTo(1.6, 1)
    await click(page, '撤销')
    await expect(input(page, '窗宽')).toHaveValue('1.2')
    await setMetres(page, '窗宽', '1.7')
    await setMetres(page, '窗台高度', '0.6')
    await setMetres(page, '窗高', '1.6')
    await setMetres(page, '窗高', '2.21')
    await expect(alert).toContainText('墙高')
    await expect(input(page, '窗高')).toHaveValue('1.6')
    await wall.selectOption('west')
    await click(page, '门')
    await setMetres(page, '门宽', '1')
    await wall.selectOption('south')
    await click(page, '自定义添加')
    await click(page, '双开门')
    await click(page, '向外开')
    await setMetres(page, '门宽', '1.8')
    await setMetres(page, '门高', '2.35')
    await click(page, '放置门')
    await expect(board.locator('[data-model=double] [data-leaf]')).toHaveCount(2)
    await expect(page.getByRole('button', { name: '靠起点' })).toHaveCount(0)
    await setMetres(page, '门中心距起点', '1.9')
    for (const button of ['添加沙发', '添加木桌', '添加落地灯']) await click(page, button)
    await click(page, '保存并继续编辑')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    const plan: Plan = await (await page.request.get('/api/floor-plan')).json()
    const stored = plan.rooms.find(r => r.room_id === room.id)!
    expect(stored.openings).toEqual([
      { wall: 'north', kind: 'door', offset: 140, width: 180, height: 240, door_type: 'sliding', slide: 'end' },
      { wall: 'north', kind: 'window', offset: 390, width: 170, height: 160, sill: 60 },
      { wall: 'west', kind: 'door', width: 100 },
      { wall: 'south', kind: 'door', offset: 190, width: 180, height: 235, door_type: 'double', direction: 'out' },
    ])
    expect(stored.items).toHaveLength(3)
    await page.reload()
    await click(page, '户型设计')
    await expect(page.getByRole('button', { name: '向终点' })).toHaveAttribute('aria-pressed', 'true')
    await wall.selectOption('south')
    await expect(page.getByRole('button', { name: '向外开' })).toHaveAttribute('aria-pressed', 'true')
    await expect(input(page, '门宽')).toHaveValue('1.8')
    await expect(preview.locator('canvas, svg')).toBeVisible()
    await click(page, '适应画布')
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/door-types.png', fullPage: true })
    await wall.selectOption('north')
    await page.getByLabel('选择门窗').selectOption('1')
    await expect(input(page, '窗台高度')).toHaveValue('0.6')
    for (const width of [320, 375, 740, 1024, 375]) {
      await page.setViewportSize({ width, height: 850 })
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    }
    await page.getByLabel('选择门窗').selectOption('0')
    await page.getByRole('button', { name: '向终点' }).scrollIntoViewIfNeeded()
    await board.scrollIntoViewIfNeeded()
    await page.screenshot({ path: 'test-results/door-types-mobile.png', fullPage: true })
    expect(failures).toEqual([])
  } finally { await page.request.delete('/api/rooms/' + room.id, { headers }) }
})

test('触摸调宽、隔墙碰撞回退、狭窄斜墙自定义添加和无 WebGL 预览', async ({ browser, baseURL }) => {
  const context = await browser.newContext({ baseURL, hasTouch: true, viewport: { width: 390, height: 844 } })
  const page = await context.newPage()
  const a = roomAt('a', -400, 0)
  const b = roomAt('b', 0, 0)
  a.openings = [{ wall: 'east', kind: 'door', width: 120, height: 200 }]
  b.items = [{ ...example('r').items[2], x: 45, y: 125 }]
  const c = polygonRoom(roomAt('c', 0, 0), [
    { x: 20, y: 300 }, { x: 100, y: 360 }, { x: 400, y: 300 }, { x: 400, y: 600 }, { x: 20, y: 600 },
  ])
  const rooms = [a, b, c]
  let plan: Plan = { revision: 1, rooms }
  const names = ['起居室', '茶室', '书房']
  try {
    expect(validate(rooms)).toBe('')
    await page.addInitScript(() => { HTMLCanvasElement.prototype.getContext = () => null })
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname
      if (path === '/api/auth/session') return route.fulfill({ json: {
        setup_required: false, user: { id: '1', username: '管理员', role: 'admin', enabled: true },
      } })
      if (path === '/api/floor-plan') {
        if (route.request().method() === 'PUT') plan = { ...route.request().postDataJSON(), revision: 2 }
        return route.fulfill({ json: plan })
      }
      return route.fulfill({ json: rooms.map((r, i) => ({ id: r.room_id, name: names[i], kind: 'living' })) })
    })
    await page.goto('/')
    await click(page, '户型设计')
    const board = page.locator('.fp-board')
    const wall = page.getByLabel('选择墙面')
    await wall.selectOption('east')
    await click(page, '向外开')
    await expect(page.getByRole('alert')).toContainText('相邻房间的落地灯')
    await expect(page.getByRole('button', { name: '向内开' })).toHaveAttribute('aria-pressed', 'true')
    await click(page, '推拉门')
    await expect(board.locator('[data-slide=start]')).toHaveCount(1)
    await click(page, '向终点')
    await expect(page.getByRole('img', { name: '3D 户型预览' }).locator('svg path').first()).toBeAttached()
    await page.getByLabel('当前房间').selectOption('c')
    await click(page, '门')
    await expect(page.getByRole('alert')).toContainText('过短')
    await click(page, '自定义添加')
    await page.getByLabel('新增门窗类别').selectOption('window')
    await setMetres(page, '窗宽', '0.6')
    await setMetres(page, '窗台高度', '0')
    await setMetres(page, '窗高', '2.8')
    await click(page, '放置窗')
    await expect(board.locator('[data-model=window]')).toHaveCount(1)
    await click(page, '保存户型')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    expect(plan.rooms[0].openings).toEqual([{ wall: 'east', kind: 'door', door_type: 'sliding', width: 120, height: 200, slide: 'end' }])
    expect(plan.rooms[2].openings).toEqual([{ wall: 0, kind: 'window', width: 60, height: 280, sill: 0 }])
    expect(validate(plan.rooms)).toBe('')
    await page.getByLabel('当前房间').selectOption('a')
    await wall.selectOption('east')
    for (let i = 0; i < 3; i++) await click(page, '放大平面图')
    await board.scrollIntoViewIfNeeded()
    const grip = (await board.locator('[data-width-handle="1"]').boundingBox())!
    const p = { x: grip.x + grip.width / 2, y: grip.y + grip.height / 2 }
    const cdp = await context.newCDPSession(page)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [p] })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ ...p, y: p.y + 14 }] })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    expect(+await input(page, '门宽').inputValue()).toBeGreaterThan(1.2)
    await click(page, '撤销')
    await expect(input(page, '门宽')).toHaveValue('1.2')
  } finally { await context.close() }
})
