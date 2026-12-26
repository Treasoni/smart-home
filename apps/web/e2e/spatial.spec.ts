import { expect, test, type Page } from '@playwright/test'
import { contain, example, findSpace, resize, roomAt, validate, type Plan } from '../src/plan'

const headers = { 'X-Smart-Home': '1' }
const fixture = 'http://127.0.0.1:18733'
const click = (page: Page, name: string) => page.getByRole('button', { name, exact: true }).click()
const plan = async (page: Page): Promise<Plan> => (await page.request.get('/api/floor-plan')).json()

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
