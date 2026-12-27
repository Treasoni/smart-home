import { expect, test, type Page } from '@playwright/test'
import { appearance, furniture, itemSize, materials } from '../src/furniture'
import { placeItem, roomAt, validate, type Item, type ItemKind, type Plan } from '../src/plan'

const headers = { 'X-Smart-Home': '1' }
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const click = (page: Page, name: string) => button(page, name).click()
const hex = (page: Page) => page.getByLabel('家具色号')
async function fill(page: Page, name: string, value: string) {
  const field = page.getByLabel(name, { exact: true })
  await field.fill(value)
  await field.press('Enter')
}

test('内置模型与材质可独立组合，保留尺寸、旋转和灯具权限规则', () => {
  const room = roomAt('r', 0, 0)
  expect(Object.keys(furniture)).toHaveLength(16)
  expect(Object.keys(materials)).toHaveLength(6)
  for (const kind of Object.keys(furniture) as ItemKind[]) {
    const item = placeItem(room, { kind, x: 200, y: 150, rotation: 34, binding_id: null })!
    const { material, color, width, depth, height } = furniture[kind]
    expect(appearance(item)).toEqual({ color, material })
    expect(itemSize(item)).toEqual({ width, depth, height })
    expect(appearance({ ...item, color: '#12aBC3' })).toEqual({ color: '#12aBC3', material })
    for (const key of Object.keys(materials) as (keyof typeof materials)[]) {
      const styled = { ...item, material: key, color: '#123456' }
      expect(validate([{ ...room, items: [styled] }])).toBe('')
      expect(itemSize(styled)).toEqual(itemSize(item))
    }
  }
  const sofa: Item = { kind: 'sofa', x: 200, y: 150, rotation: 0, binding_id: null }
  for (const color of ['red', 'url(x)', 'fff', '#abc', '#12GG55', '#11223344']) {
    expect(validate([{ ...room, items: [{ ...sofa, color }] }])).toContain('颜色')
  }
  expect(validate([{ ...room, items: [{ ...sofa, binding_id: 'lamp' }] }])).toContain('落地灯')
})

test('模型库搜索、材质和自定义色号、换款、撤销及真实 API 重开', async ({ page }) => {
  test.setTimeout(65000)
  await page.setViewportSize({ width: 1420, height: 1260 })
  const errors: string[] = []
  page.on('pageerror', e => errors.push(e.message))
  const session = await (await page.request.get('/api/auth/session')).json()
  const data = { username: '本地管理员', password: process.env.SMART_HOME_E2E_PASSWORD }
  const auth = session.setup_required ? 'setup' : 'login'
  expect((await page.request.post('/api/auth/' + auth, { headers, data })).ok()).toBe(true)
  const room = await (await page.request.post('/api/rooms', { headers, data: { name: '阅览室', kind: 'living' } })).json()
  try {
    await page.goto('/')
    await click(page, '户型设计')
    await page.getByLabel('待绘制房间').selectOption(room.id)
    await click(page, '放入 4 × 3 m')
    await fill(page, '宽度（米）', '5.2')
    await fill(page, '进深（米）', '3.8')
    await click(page, '窗')
    await click(page, '适应画布')
    await click(page, '家具模型库')
    const modal = page.getByRole('dialog')
    await expect(modal).toHaveAccessibleName('家具模型库')
    await expect(modal.locator('[data-model-kind]')).toHaveCount(16)
    const images = modal.locator('.fp-model-image img')
    await expect(images).toHaveCount(16, { timeout: 15000 })
    await expect.poll(() => images.evaluateAll(nodes => nodes.every(node => (node as HTMLImageElement).naturalWidth > 0))).toBe(true)
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/library.png' })
    await click(page, '收纳')
    await expect(images).toHaveCount(5)
    await page.getByLabel('搜索家具').fill('书架')
    await expect(images).toHaveCount(1)
    await page.getByLabel('搜索家具').fill('不存在')
    await click(page, '查看全部模型')
    await click(page, '添加书柜')
    await expect(modal).toHaveCount(0)
    await expect(page.getByLabel('家具高（米）')).toHaveValue('1.8')
    await fill(page, '水平位置（米）', '0.7')
    await click(page, '家具模型库')
    await modal.getByRole('button', { name: '添加沙发', exact: true }).click()
    await click(page, '湖蓝')
    await click(page, '皮革')
    await expect(hex(page)).toHaveValue('#51818C')
    const sofa = page.locator('[data-item=sofa] .fp-symbol')
    await expect(sofa).toHaveAttribute('data-material', 'leather')
    await expect(sofa).toHaveAttribute('data-color', '#51818c')
    await click(page, '添加落地灯')
    await click(page, '家具模型库')
    await click(page, '添加茶几')
    const view = page.getByRole('img', { name: '3D 户型预览' })
    await expect(view.locator('canvas,svg')).toBeVisible()
    await fill(page, '垂直位置（米）', '2.05')
    await fill(page, '旋转角度（度）', '18')
    const before = await view.screenshot()
    await click(page, '木纹')
    await expect.poll(async () => (await view.screenshot()).equals(before)).toBe(false)
    await fill(page, '家具色号', '9a5D36')
    await expect(hex(page)).toHaveValue('#9A5D36')
    await fill(page, '家具色号', '#12X')
    await expect(page.getByRole('alert')).toContainText('十六进制')
    await expect(hex(page)).toHaveValue('#9A5D36')
    await click(page, '恢复默认外观')
    await expect(button(page, '石材')).toHaveAttribute('aria-pressed', 'true')
    await click(page, '撤销')
    await expect(button(page, '木纹')).toHaveAttribute('aria-pressed', 'true')
    await expect(hex(page)).toHaveValue('#9A5D36')
    await click(page, '更换模型')
    await click(page, '更换为双人床')
    await expect(modal.getByRole('alert')).toBeVisible()
    await expect(page.locator('[data-item=coffee_table]')).toHaveCount(1)
    await click(page, '更换为长凳')
    await expect(page.locator('[data-item=bench]')).toHaveCount(1)
    await expect(fieldWidth(page)).toHaveValue('1.2')
    await expect(hex(page)).toHaveValue('#9A5D36')
    await click(page, '撤销')
    await expect(fieldWidth(page)).toHaveValue('1')
    await click(page, '重做')
    await expect(fieldWidth(page)).toHaveValue('1.2')
    await click(page, '撤销')
    await click(page, '家具模型库')
    await click(page, '添加单人沙发')
    await fill(page, '水平位置（米）', '4.35')
    await fill(page, '垂直位置（米）', '2.45')
    await fill(page, '旋转角度（度）', '32')
    await click(page, '赤陶')
    await expect(sofa).toHaveAttribute('data-color', '#51818c')
    await click(page, '保存并继续编辑')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    const plan: Plan = await (await page.request.get('/api/floor-plan')).json()
    const items = plan.rooms.find(r => r.room_id === room.id)!.items
    expect(items[0]).toMatchObject({ kind: 'bookcase', x: 70 })
    expect(items[0]).not.toHaveProperty('material')
    expect(items[0]).not.toHaveProperty('color')
    expect(items[1]).toMatchObject({ kind: 'sofa', material: 'leather', color: '#51818c' })
    expect(items[3]).toMatchObject({ kind: 'coffee_table', material: 'wood', color: '#9a5D36', rotation: 18 })
    expect(items[4]).toMatchObject({ kind: 'armchair', color: '#b35e49', rotation: 32 })
    await page.reload()
    await click(page, '户型设计')
    await expect(view.locator('canvas,svg')).toBeVisible()
    // Click the seat in the default camera projection, without using the 2D list.
    const box = (await view.boundingBox())!
    await view.click({ position: { x: box.width * .46, y: box.height * .5 } })
    await expect(hex(page)).toHaveValue('#51818C')
    await expect(button(page, '皮革')).toHaveAttribute('aria-pressed', 'true')
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/finishes.png', fullPage: true })
    expect(errors).toEqual([])
  } finally { await page.request.delete('/api/rooms/' + room.id, { headers }) }
})

function fieldWidth(page: Page) { return page.getByLabel('家具宽（米）') }

test('手机和 SVG 回退可选款调色，保留灯具绑定，不发送设备指令', async ({ browser, baseURL }) => {
  const context = await browser.newContext({ baseURL, hasTouch: true, viewport: { width: 390, height: 864 } })
  const page = await context.newPage()
  const errors: string[] = []
  page.on('pageerror', e => errors.push(e.message))
  try {
    const room = roomAt('reading', 0, 0, 450, 350)
    room.items.push({ kind: 'lamp', x: 375, y: 42, rotation: 17, width: 48, binding_id: 'fixture' })
    let plan: Plan = { rooms: [room], revision: 1 }
    const unexpected: string[] = []
    await page.addInitScript(() => { HTMLCanvasElement.prototype.getContext = () => null })
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname
      if (path === '/api/auth/session') return route.fulfill({ json: {
        setup_required: false, user: { id: '1', username: '管理员', role: 'admin', enabled: true },
      } })
      if (path === '/api/floor-plan') {
        if (route.request().method() === 'PUT') plan = { ...route.request().postDataJSON(), revision: plan.revision + 1 }
        return route.fulfill({ json: plan })
      }
      if (route.request().method() !== 'GET') unexpected.push(path)
      if (path === '/api/rooms/reading/devices') return route.fulfill({ json: { devices: [], stale: false } })
      return route.fulfill({ json: [{ id: room.room_id, name: '阅读角', kind: 'study' }] })
    })
    await page.goto('/')
    await click(page, '户型设计')
    await page.getByLabel('选择家具').selectOption('0')
    await expect(button(page, '更换模型')).toBeDisabled()
    const svg = page.locator('[aria-label="3D 户型预览"] svg')
    await expect(svg).toBeVisible()
    await button(page, '金属').tap()
    const picker = page.getByLabel('自定义颜色')
    await picker.focus()
    await picker.fill('#8b6644')
    await picker.fill('#987654')
    await expect(hex(page)).toHaveValue('#987654')
    await click(page, '撤销')
    await expect(hex(page)).toHaveValue('#F7E7CA')
    await expect(button(page, '金属')).toHaveAttribute('aria-pressed', 'true')
    await click(page, '重做')
    await button(page, '家具模型库').tap()
    const modal = page.getByRole('dialog')
    const images = modal.locator('.fp-model-image img')
    await expect(images).toHaveCount(16)
    await expect.poll(() => images.evaluateAll(nodes => nodes.every(node => (node as HTMLImageElement).naturalWidth > 0))).toBe(true)
    const sizes = [320, 360, 520, 561, 761, 820, 960, 1024, 1280, 390]
    for (const width of sizes) {
      await page.setViewportSize({ width, height: 864 })
      expect(await modal.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
      expect(await modal.locator('.fp-model-grid').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
    }
    await page.screenshot({ path: 'test-results/library-mobile.png' })
    await button(page, '床具').tap()
    await button(page, '添加单人床').tap()
    await expect(fieldWidth(page)).toHaveValue('1')
    const before = await svg.innerHTML()
    await button(page, '苔绿').tap()
    await expect.poll(() => svg.innerHTML()).not.toBe(before)
    await button(page, '皮革').tap()
    await fill(page, '家具宽（米）', '1.2')
    await click(page, '恢复默认尺寸')
    await expect(hex(page)).toHaveValue('#768D77')
    await expect(button(page, '皮革')).toHaveAttribute('aria-pressed', 'true')
    await click(page, '保存户型')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    expect(plan.rooms[0].items[0]).toEqual({ ...room.items[0], material: 'metal', color: '#987654' })
    expect(plan.rooms[0].items[1]).toMatchObject({ kind: 'single_bed', material: 'leather', color: '#768d77' })
    expect(plan.rooms[0].items[1]).not.toHaveProperty('width')
    await click(page, '切换到深色模式')
    for (const width of sizes) {
      await page.setViewportSize({ width, height: 864 })
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
      for (const name of ['.fp-palette', '.fp-finish', '.fp-picked']) {
        expect(await page.locator(name).evaluate(el => el.scrollWidth - el.clientWidth), name + ' at ' + width).toBeLessThanOrEqual(1)
      }
    }
    await click(page, '适应画布')
    await page.screenshot({ path: 'test-results/finishes-mobile.png', fullPage: true })
    await click(page, '恢复默认外观')
    await click(page, '保存户型')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    expect(plan.rooms[0].items[1]).not.toHaveProperty('material')
    expect(plan.rooms[0].items[1]).not.toHaveProperty('color')
    await click(page, '添加落地灯')
    await click(page, '雾粉')
    await click(page, '哑光')
    const lamps = page.locator('[data-item=lamp] .fp-symbol')
    await expect(lamps.nth(0)).toHaveAttribute('data-material', 'metal')
    await expect(lamps.nth(0)).toHaveAttribute('data-color', '#987654')
    await expect(lamps.nth(1)).toHaveAttribute('data-color', '#daa79d')
    await click(page, '保存户型')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    expect(plan.rooms[0].items[0].binding_id).toBe('fixture')
    expect(plan.rooms[0].items[2]).toMatchObject({ kind: 'lamp', binding_id: null, color: '#daa79d', material: 'matte' })
    expect(unexpected).toEqual([])
    expect(errors).toEqual([])
  } finally { await context.close() }
})
