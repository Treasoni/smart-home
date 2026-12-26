import { expect, test, type Page } from '@playwright/test'
import {
  area, collide, contain, edges, example, findSpace, fits, offsetRange, placeItem, polygonRoom,
  resize, roomAt, validate, type Plan,
} from '../src/plan'
import { contourError } from '../src/geometry'

const headers = { 'X-Smart-Home': '1' }
const fixture = 'http://127.0.0.1:18733'
const click = (page: Page, name: string) => page.getByRole('button', { name, exact: true }).click()
const plan = async (page: Page): Promise<Plan> => (await page.request.get('/api/floor-plan')).json()

test('异形轮廓、凹角、斜边和旋转家具都按实际占地校验', () => {
  const shape = (points: number[][]) => polygonRoom(roomAt('p', 0, 0), points.map(([x, y]) => ({ x, y })))
  const points = [[0, 0], [400, 0], [400, 150], [200, 150], [200, 300], [0, 300]]
  const room = shape(points)
  expect(area(room)).toBe(9)
  expect(area(shape([...points].reverse()))).toBe(9)
  expect(validate([room, roomAt('b', 200, 150, 200, 150)])).toBe('')
  expect(validate([room, roomAt('b', 199, 150, 200, 150)])).toContain('重叠')
  expect(contourError([{ x: 0, y: 0 }, { x: 300, y: 300 }, { x: 0, y: 300 }, { x: 300, y: 0 }])).toContain('交叉')
  const slope = shape([[0, 0], [108, 45], [300, 0], [300, 300], [0, 300]])
  expect(offsetRange(edges(slope)[0], 'door')).toEqual({ min: 55, max: 62 })
  const [sofa, table, lamp] = example('a').items
  const notch = shape([[0, 0], [180, 0], [180, 160], [220, 160], [220, 0], [400, 0], [400, 300], [0, 300]])
  expect(fits(notch, { ...table, x: 200, y: 150 })).toBe(false)
  expect(collide(lamp, { ...lamp, x: lamp.x + 40 })).toBe(false)
  expect(collide(lamp, { ...lamp, x: lamp.x + 39 })).toBe(true)
  expect(collide(sofa, { ...table, y: 155 })).toBe(false)
  expect(collide(sofa, { ...table, rotation: 90, y: 155 })).toBe(true)
  const second = placeItem({ ...room, items: [sofa] }, sofa)!
  expect(fits(room, second)).toBe(true)
  expect(collide(sofa, second)).toBe(false)
})

test('厘米坐标、家具旋转、共墙与收窄房间', () => {
  const a = example('a')
  const b = findSpace([a], roomAt('b', 0, 0))!
  expect(validate([a, b])).toBe('')
  expect(validate([a, { ...b, x: 399 }])).toContain('重叠')
  expect(validate([resize(a, { width: 180 })])).toContain('家具')
  expect(resize(a, { width: 300 }).items[2].x).toBe(280)
  expect(resize(a, { width: 450, x: -50 }).items[1].x).toBe(260)
  expect(contain(a, { ...a.items[0], rotation: 90, x: 0, y: 0 })).toMatchObject({ x: 43, y: 100 })
})

test('绘制户型、实时拖墙、保存灯具位置并重新读取，旧版本不能覆盖', async ({ page, request }) => {
  test.setTimeout(65000)
  const failures: string[] = []
  page.on('pageerror', e => failures.push(e.message))
  const session = await (await page.request.get('/api/auth/session')).json()
  const login = session.setup_required ? 'setup' : 'login'
  const data = { username: '本地管理员', password: process.env.SMART_HOME_E2E_PASSWORD }
  expect((await page.request.post('/api/auth/' + login, { headers, data })).ok()).toBe(true)
  const room = await (await page.request.post('/api/rooms', { headers, data: { name: '会客厅', kind: 'living' } })).json()
  let version: number | undefined
  try {
    await page.goto('/')
    await click(page, '户型设计')
    const width = page.getByLabel('宽度（米）')
    const preview = page.getByRole('img', { name: '3D 户型预览' })
    await expect(preview.locator('canvas, svg')).toBeVisible()
    await page.getByLabel('待绘制房间').selectOption(room.id)
    await page.screenshot({ path: 'test-results/plan-empty.png', fullPage: true })
    await click(page, '使用示例布局')
    await expect(width).toHaveValue('4')
    const before = await preview.screenshot()
    const handle = (await page.locator('[data-wall=east]').boundingBox())!
    const scale = (await page.locator('.fp-space > rect').boundingBox())!.width / 400
    const x = handle.x + handle.width / 2, y = handle.y + handle.height / 2
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x + 50 * scale, y, { steps: 4 })
    await expect(width).toHaveValue('4.5')
    await expect.poll(async () => (await preview.screenshot()).equals(before)).toBe(false)
    await page.mouse.up()
    await click(page, '撤销')
    await expect(width).toHaveValue('4')
    await click(page, '重做')
    await expect(width).toHaveValue('4.5')
    await click(page, '适应画布')
    await page.screenshot({ path: 'test-results/plan.png', fullPage: true })
    await click(page, '放大 3D 视图')
    await click(page, '重置 3D 视角')
    await request.get(fixture + '/mode/normal')
    const connection = await page.request.put('/api/ha', {
      headers, data: { url: fixture, token: process.env.SMART_HOME_E2E_HA_TOKEN },
    })
    expect(connection.status()).toBe(200)
    version = (await connection.json()).config_version
    const binding = await page.request.put('/api/bindings', {
      headers, data: { kind: 'device', target_id: 'floor', previous_id: null, room_id: room.id, config_version: version },
    })
    const id = (await binding.json())[0].id
    const lamp = (await page.locator('[data-item=lamp]').boundingBox())!
    await page.mouse.move(lamp.x + lamp.width / 2, lamp.y + lamp.height / 2)
    await page.mouse.down()
    await page.mouse.move(lamp.x + lamp.width / 2, lamp.y + lamp.height / 2 + 48, { steps: 5 })
    await page.mouse.up()
    await page.getByLabel('关联房间灯具').selectOption(id)
    await click(page, '保存户型')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    const stored = await plan(page)
    expect(stored.rooms[0]).toMatchObject({ width: 450, room_id: room.id })
    expect(stored.rooms[0].items[2].binding_id).toBe(id)
    expect(stored.rooms[0].items[2].y).toBeGreaterThan(55)
    expect(await (await request.get(fixture + '/calls')).json()).toEqual([])
    await page.reload()
    await click(page, '户型设计')
    await page.locator('[data-item=lamp]').click()
    await expect(page.getByLabel('关联房间灯具')).toHaveValue(id)
    const toggle = page.getByRole('switch')
    await expect(toggle).toBeChecked()
    await toggle.click()
    await expect(toggle).not.toBeChecked()
    expect(await (await request.get(fixture + '/calls')).json()).toEqual([{ entity_id: 'light.floor_lamp', service: 'turn_off' }])
    await page.screenshot({ path: 'test-results/plan-light.png', fullPage: true })
    const changed = { ...stored, rooms: [{ ...stored.rooms[0], height: 310 }] }
    expect((await page.request.put('/api/floor-plan', { headers, data: changed })).ok()).toBe(true)
    await width.fill('5.25')
    await width.press('Enter')
    await click(page, '保存户型')
    await expect(page.getByRole('alert')).toContainText('重新加载')
    expect((await plan(page)).rooms).toEqual(changed.rooms)
    page.once('dialog', dialog => dialog.accept())
    await click(page, '重新加载')
    await expect(page.getByLabel('墙高（米）')).toHaveValue('3.1')
    await expect(width).toHaveValue('4.5')
    await click(page, '新建房间')
    await page.getByLabel('房间名称').fill('南卧')
    await page.getByLabel('卧室', { exact: true }).check()
    await click(page, '确认添加')
    await page.getByLabel('待绘制房间').selectOption({ label: '南卧' })
    const extra = await page.getByLabel('待绘制房间').inputValue()
    await click(page, '放入 4 × 3 m')
    await click(page, '添加双人床')
    await click(page, '窗')
    await click(page, '保存户型')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    await expect(page.locator('.fp-space')).toHaveCount(2)
    await expect(page.locator('.notice')).toBeHidden()
    await page.screenshot({ path: 'test-results/plan-multi.png', fullPage: true })
    await page.request.delete('/api/rooms/' + extra, { headers })
    expect(failures).toEqual([])
  } finally {
    if (version !== undefined) await page.request.delete('/api/ha?config_version=' + version, { headers })
    await page.request.delete('/api/rooms/' + room.id, { headers })
  }
})

test('触屏从空白绘制、添加门窗家具，深色模式与无 WebGL 的 3D 预览', async ({ browser, baseURL }) => {
  const context = await browser.newContext({ baseURL, hasTouch: true, viewport: { width: 390, height: 844 } })
  const page = await context.newPage()
  try {
    await page.addInitScript(() => {
      HTMLCanvasElement.prototype.getContext = () => null
    })
    let layout: Plan = { revision: 0, rooms: [] }
    const list = [{ id: 'r1', name: '卧室', kind: 'bedroom' }, { id: 'r2', name: '客房', kind: 'bedroom' }]
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname
      if (path === '/api/auth/session') return route.fulfill({ json: {
        setup_required: false, user: { id: '1', username: '管理员', role: 'admin', enabled: true },
      } })
      if (path === '/api/floor-plan') {
        if (route.request().method() === 'PUT') layout = { ...route.request().postDataJSON(), revision: layout.revision + 1 }
        return route.fulfill({ json: layout })
      }
      return route.fulfill({ json: list })
    })
    await page.goto('/')
    await click(page, '户型设计')
    await click(page, '绘制房间')
    const box = (await page.locator('.fp-board').boundingBox())!
    const cdp = await context.newCDPSession(page)
    const point = (x: number, y: number) => [{ x: box.x + x, y: box.y + y }]
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: point(66, 68) })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: point(295, 255) })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await expect(page.locator('[data-room=r1]')).toBeVisible()
    await click(page, '窗')
    await page.getByLabel('选择墙面').selectOption('east')
    await click(page, '门')
    await click(page, '添加双人床')
    await click(page, '旋转 0°')
    await click(page, '保存户型')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    expect(layout.rooms[0].openings).toHaveLength(2)
    expect(layout.rooms[0].items[0].rotation).toBe(90)
    await expect(page.locator('[aria-label="3D 户型预览"] svg path').first()).toBeAttached()
    await click(page, '切换到深色模式')
    await page.screenshot({ path: 'test-results/plan-mobile.png', fullPage: true })
    await click(page, '放入 4 × 3 m')
    await expect(page.locator('.fp-space')).toHaveCount(2)
    await click(page, '移出图纸')
    await expect(page.locator('.fp-space')).toHaveCount(1)
    for (const width of [320, 390, 768, 820, 1024, 1280]) {
      await page.setViewportSize({ width, height: 850 })
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    }
  } finally { await context.close() }
})

test('逐点闭合、修改斜墙、沿墙移动门窗、拒绝家具碰撞并重开真实 API 户型', async ({ page }) => {
  const failure: string[] = []
  page.on('pageerror', e => failure.push(e.message))
  await page.setViewportSize({ width: 1320, height: 990 })
  const session = await (await page.request.get('/api/auth/session')).json()
  const login = session.setup_required ? 'setup' : 'login'
  const data = { username: '本地管理员', password: process.env.SMART_HOME_E2E_PASSWORD }
  expect((await page.request.post('/api/auth/' + login, { headers, data })).ok()).toBe(true)
  const room = await (await page.request.post('/api/rooms', { headers, data: { name: '阳光客厅', kind: 'living' } })).json()
  try {
    await page.goto('/')
    await click(page, '户型设计')
    await page.getByLabel('待绘制房间').selectOption(room.id)
    await click(page, '绘制异形房间')
    await click(page, '缩小平面图')
    const board = page.locator('.fp-board')
    const px = (x: number, y: number) => board.evaluate((node, [x, y]) => {
      const p = new DOMPoint(x, y).matrixTransform((node as SVGSVGElement).getScreenCTM()!)
      return { x: p.x, y: p.y }
    }, [x, y])
    async function point(x: number, y: number) {
      const p = await px(x, y)
      await page.mouse.click(p.x, p.y)
    }
    async function drag(x: number, y: number, x2: number, y2: number) {
      const a = await px(x, y), b = await px(x2, y2)
      await page.mouse.move(a.x, a.y)
      await page.mouse.down()
      await page.mouse.move(b.x, b.y, { steps: 4 })
      await page.mouse.up()
    }
    await point(0, 0)
    await point(440, 0)
    await point(420, 150)
    await click(page, '退回一点')
    for (const [x, y] of [[490, 160], [320, 160], [320, 330], [0, 330]]) await point(x, y)
    await expect(page.getByText('草稿 · 12.88 m²')).toBeVisible()
    await point(0, 0)
    await expect(board.locator('[data-vertex]')).toHaveCount(6)
    await click(page, '适应画布')
    await drag(490, 160, 510, 160)
    await expect(page.getByLabel('宽度（米）')).toHaveValue('5.1')
    await click(page, '撤销')
    await expect(page.getByLabel('宽度（米）')).toHaveValue('4.9')
    await page.getByLabel('选择墙面').selectOption('0')
    await click(page, '窗')
    const position = page.getByLabel('窗中心距起点（米）')
    await expect(position).toHaveValue('2.2')
    const view = page.getByRole('img', { name: '3D 户型预览' })
    const centered = await view.screenshot()
    await drag(220, 0, 140, 0)
    expect(+await position.inputValue()).toBeCloseTo(1.4, 1)
    await expect.poll(async () => (await view.screenshot()).equals(centered)).toBe(false)
    await click(page, '居中')
    await expect(position).toHaveValue('2.2')
    await position.fill('0.2')
    await position.press('Enter')
    await expect(page.getByRole('alert')).toContainText('超出范围')
    await position.fill('1.45')
    await position.press('Enter')
    await page.getByLabel('选择墙面').selectOption('5')
    await click(page, '门')
    await page.getByLabel('门中心距起点（米）').fill('1.1')
    await page.getByLabel('门中心距起点（米）').press('Enter')
    await click(page, '添加沙发')
    await click(page, '添加木桌')
    await click(page, '添加落地灯')
    await click(page, '保存户型')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    const stored = (await plan(page)).rooms.find(r => r.room_id === room.id)!
    expect(stored.vertices).toHaveLength(6)
    expect(stored.openings).toEqual([{ wall: 0, kind: 'window', offset: 145 }, { wall: 5, kind: 'door', offset: 110 }])
    const [sofa, , lamp] = stored.items
    await drag(lamp.x, lamp.y, sofa.x, sofa.y)
    await expect(page.getByRole('alert')).toContainText('家具重叠')
    await expect(page.getByRole('button', { name: '保存户型' })).toBeDisabled()
    await page.reload()
    await click(page, '户型设计')
    await expect(board.locator('[data-vertex]')).toHaveCount(6)
    await expect(position).toHaveValue('1.45')
    await expect(view.locator('canvas, svg')).toBeVisible()
    await page.screenshot({ path: 'test-results/polygon.png', fullPage: true })
    await page.getByLabel('选择墙面').selectOption('2')
    await click(page, '添加顶点')
    await expect(board.locator('[data-vertex]')).toHaveCount(7)
    await click(page, '删除起点')
    await expect(board.locator('[data-vertex]')).toHaveCount(6)
    await page.setViewportSize({ width: 390, height: 844 })
    await page.getByLabel('选择墙面').selectOption('0')
    await page.screenshot({ path: 'test-results/polygon-mobile.png', fullPage: true })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
    expect(failure).toEqual([])
  } finally { await page.request.delete('/api/rooms/' + room.id, { headers }) }
})

test('旧矩形中的重叠家具可逐项修复，转为异形保留门窗和家具', async ({ page }) => {
  const old = example('r')
  const [sofa, table, lamp] = old.items
  old.items = [sofa, table, lamp, { ...lamp }, { ...table }]
  let layout: Plan = { revision: 4, rooms: [old] }
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    if (path === '/api/auth/session') return route.fulfill({ json: {
      setup_required: false, user: { id: '1', username: '管理员', role: 'admin', enabled: true },
    } })
    if (path === '/api/floor-plan') {
      if (route.request().method() === 'PUT') layout = { ...route.request().postDataJSON(), revision: 5 }
      return route.fulfill({ json: layout })
    }
    if (path.endsWith('/devices')) return route.fulfill({ json: { stale: false, devices: [] } })
    return route.fulfill({ json: [{ id: 'r', name: '旧客厅', kind: 'living' }] })
  })
  await page.goto('/')
  await click(page, '户型设计')
  const alert = page.getByRole('alert')
  const save = page.getByRole('button', { name: '保存户型' })
  await expect(alert).toContainText('还剩 2 处')
  await click(page, '定位冲突')
  await click(page, '移除家具')
  await expect(alert).toContainText('还剩 1 处')
  await expect(save).toBeDisabled()
  await click(page, '定位冲突')
  await click(page, '移除家具')
  await expect(alert).toHaveCount(0)
  await page.getByLabel('选择家具').selectOption('0')
  await click(page, '旋转 0°')
  await expect(alert).toContainText('家具重叠')
  await expect(page.getByRole('button', { name: '旋转 0°' })).toBeVisible()
  await click(page, '转为异形房间')
  await expect(page.locator('[data-vertex]')).toHaveCount(4)
  await save.click()
  await expect(page.getByText('已保存', { exact: true })).toBeVisible()
  expect(layout.rooms[0].openings).toEqual([{ wall: 0, kind: 'window' }, { wall: 3, kind: 'door' }])
  expect(layout.rooms[0].items).toEqual([sofa, lamp, table])
})

test('触屏绘制三角形，顺着斜墙拖动门直到边界', async ({ browser, baseURL }) => {
  const context = await browser.newContext({ baseURL, hasTouch: true, viewport: { width: 390, height: 844 } })
  const page = await context.newPage()
  try {
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname
      if (path === '/api/auth/session') return route.fulfill({ json: {
        setup_required: false, user: { id: '1', username: '管理员', role: 'admin', enabled: true },
      } })
      if (path === '/api/floor-plan') return route.fulfill({ json: { revision: 0, rooms: [] } })
      return route.fulfill({ json: [{ id: 'r', name: '书房', kind: 'study' }] })
    })
    await page.goto('/')
    await click(page, '户型设计')
    await click(page, '绘制异形房间')
    const board = page.locator('.fp-board')
    const toScreen = (x: number, y: number) => board.evaluate((node, [x, y]) => {
      const p = new DOMPoint(x, y).matrixTransform((node as SVGSVGElement).getScreenCTM()!)
      return { x: p.x, y: p.y }
    }, [x, y])
    for (const [x, y] of [[0, 0], [400, 0], [0, 300]]) {
      const p = await toScreen(x, y)
      await page.touchscreen.tap(p.x, p.y)
    }
    await click(page, '完成绘制')
    await page.getByLabel('选择墙面').selectOption('1')
    await click(page, '门')
    await board.scrollIntoViewIfNeeded()
    const cdp = await context.newCDPSession(page)
    const origin = await toScreen(200, 150), target = await toScreen(10, 290)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [origin] })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [target] })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await expect(page.getByLabel('门中心距起点（米）')).toHaveValue('4.45')
    await click(page, '撤销')
    await expect(page.getByLabel('门中心距起点（米）')).toHaveValue('2.5')
  } finally { await context.close() }
})
