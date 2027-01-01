import { expect, test, type Page } from '@playwright/test'
import { loginAdmin } from './homeSession'
import { area, ground, roomAt, type LoadedPlan } from '../src/plan'

const api = '/api/floor-plan?version=3'
const write = { headers: { 'X-Smart-Home': '1' }, failOnStatusCode: true }
const read = async (page: Page): Promise<LoadedPlan> => (await page.request.get(api, { failOnStatusCode: true })).json()
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
async function point(page: Page, x: number, y: number) {
  const svg = page.locator('.fp-board')
  await svg.scrollIntoViewIfNeeded()
  return svg.evaluate((el: SVGSVGElement, [x, y]) => {
    const p = new DOMPoint(x, y).matrixTransform(el.getScreenCTM()!)
    return { x: p.x, y: p.y }
  }, [x, y])
}
async function drag(page: Page, x: number, y: number, endX: number, endY: number) {
  const a = await point(page, x, y), b = await point(page, endX, endY)
  await page.mouse.move(a.x, a.y)
  await page.mouse.down()
  await page.mouse.move(b.x, b.y, { steps: 5 })
  await page.mouse.up()
}

test('整层画框分三室，改共墙门洞、移墙、失败重试和重开不重复建房', async ({ page }) => {
  test.setTimeout(80000)
  await loginAdmin(page)
  const before = await read(page)
  const initial = await (await page.request.get('/api/rooms')).json()
  const errors: string[] = [], commands: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('request', r => { if (r.url().endsWith('/control')) commands.push(r.url()) })
  const click = (name: string) => button(page, name).click()
  const rename = (name: string) => field(page, '区域名称').fill(name)
  await page.setViewportSize({ width: 1440, height: 1040 })
  expect(before.levels[0].rooms).toEqual([])
  const created = new Set<string>()
  const saves: string[][] = []
  await page.route('**/api/floor-plan?version=3', async route => {
    if (route.request().method() !== 'PUT') return route.continue()
    const ids = (route.request().postDataJSON().new_rooms ?? []).map((r: {id: string}) => r.id)
    saves.push(ids)
    for (const id of ids) created.add(id)
    if (saves.length === 1) return route.fulfill({ status: 503, json: { detail: '模拟临时写入失败' } })
    return route.continue()
  })
  try {
    await page.goto('/')
    await click('户型设计')
    await click('按尺寸生成')
    await rename('一楼客厅')
    await click('画隔墙')
    await drag(page, 400, 45, 400, 565)
    await expect(page.locator('[data-room]')).toHaveCount(2)
    await rename('一楼餐厅')
    await click('画隔墙')
    await field(page, '分割方向').selectOption('horizontal')
    await click('按尺寸划分')
    await rename('一楼卧室')
    await expect(page.locator('[data-shared]')).toHaveCount(3)
    await expect(page.locator('.fp-heading')).toContainText('3 个房间 · 42 m²')
    await expect(page.locator('[data-room]')).toContainText(['24 m²', '9 m²', '9 m²'])
    await field(page, '当前房间').selectOption({ label: '一楼客厅' })
    await click('一楼客厅 ↔ 一楼卧室 · 实墙')
    await click('房门')
    await expect(page.locator('[data-leaf]')).toHaveCount(1)
    const top = await point(page, 400, 140)
    await page.mouse.click(top.x, top.y)
    await expect(button(page, '移除门')).toHaveCount(0)
    await click('房门')
    await expect(page.locator('[data-leaf]')).toHaveCount(2)
    await click('开放门洞')
    await expect(page.locator('[data-model=passage]')).toHaveCount(1)
    await expect(page.locator('[data-leaf]')).toHaveCount(1)
    await field(page, '距楼层左边（米）').fill('3.7')
    await click('移动整条墙线')
    await expect(page.locator('.fp-heading')).toContainText('42 m²')
    await expect(page.locator('[data-room] > rect[width="330"]')).toHaveCount(2)
    await click('撤销')
    await expect(page.locator('[data-room] > rect[width="300"]')).toHaveCount(2)
    await click('重做')
    await expect(page.locator('[data-room] > rect[width="330"]')).toHaveCount(2)
    await click('撤销')
    await page.screenshot({ path: 'test-results/whole-floor-links.png', fullPage: true })
    await click('保存并继续编辑')
    await expect(page.getByRole('alert')).toContainText('模拟临时写入失败')
    expect((await read(page)).revision).toBe(before.revision)
    expect(await (await page.request.get('/api/rooms')).json()).toEqual(initial)
    await click('保存并继续编辑')
    await expect(button(page, '保存户型')).toBeDisabled()
    await expect(page.locator('.fp-actions')).toContainText('已保存')
    const plan = await read(page)
    expect(plan.converted).toBe(true)
    const rooms = plan.levels[0].rooms
    expect(rooms.map(area)).toEqual([24, 9, 9])
    expect(rooms.flatMap(r => r.openings).map(o => o.width)).toEqual([90, 90])
    expect(saves).toEqual([rooms.map(r => r.room_id), rooms.map(r => r.room_id)])
    await page.reload()
    await click('户型设计')
    await click('一楼客厅 ↔ 一楼餐厅 · 开放门洞')
    page.once('dialog', dialog => dialog.accept())
    await click('无墙分区')
    await expect(page.locator('[data-virtual=true]')).toHaveCount(1)
    await expect(page.locator('[data-model=passage]')).toHaveCount(0)
    await expect(page.locator('[data-leaf]')).toHaveCount(1)
    await click('保存户型')
    await expect(page.locator('.fp-actions')).toContainText('已保存')
    const links = (await read(page)).levels[0].rooms
    expect(links.map(r => r.open_sides)).toEqual([[rooms[1].room_id], [rooms[0].room_id], undefined])
    expect(commands).toEqual([])
    expect(errors).toEqual([])
  } finally {
    const plan = await read(page)
    const removed = plan.levels.flatMap(l => l.rooms.map(r => r.room_id)).filter(id => created.has(id))
    if (removed.length) await page.request.put(api, { ...write, data: {
      revision: plan.revision, levels: before.levels, removed_room_ids: removed,
    } })
    for (const id of removed) await page.request.delete('/api/rooms/' + id, write)
  }
})

test('碰到离墙 15 厘米的沙发时标出冲突，松手后坐标和历史都不变', async ({ page }) => {
  await loginAdmin(page)
  await page.setViewportSize({ width: 1180, height: 890 })
  const a = roomAt('living', 0, 0, 400, 600)
  a.items.push({ kind: 'sofa', x: 285, y: 300, rotation: 0, binding_id: null })
  const b = roomAt('other', 400, 0, 300, 600)
  await page.route('**/api/rooms', route => route.fulfill({ json: [
    { id: 'living', name: '客厅', kind: 'living', area: null },
    { id: 'other', name: '书房', kind: 'study', area: null },
  ] }))
  const plan = { revision: 9, converted: true, levels: [{ ...ground, rooms: [a, b] }] }
  await page.route('**/api/floor-plan?version=3', route => route.fulfill({ json: plan }))
  await page.goto('/')
  await button(page, '户型设计').click()
  const sofa = page.locator('[data-item=sofa]')
  await expect(sofa).toBeVisible()
  const from = await sofa.getAttribute('transform')
  await drag(page, 400, 155, 370, 155)
  await expect(page.locator('[data-wall-conflict]')).toBeVisible()
  await expect(page.getByRole('alert')).toContainText('沙发')
  await expect(sofa).toHaveAttribute('transform', from!)
  await expect(page.locator('[data-room=living] > rect')).toHaveAttribute('width', '400')
  await expect(button(page, '撤销')).toBeDisabled()
  await expect(button(page, '保存户型')).toBeDisabled()
  await page.screenshot({ path: 'test-results/whole-floor-sofa.png', fullPage: true })
})

test('旧图 5 厘米缝提示核对，退出无写入，明确对齐后才提交转换并可恢复', async ({ page }) => {
  await loginAdmin(page)
  const a = roomAt('a', 0, 0), b = roomAt('b', 405, 0)
  a.openings = [{ kind: 'door', wall: 'east' }]
  const original = [{ ...ground, rooms: [a, b] }]
  let plan: LoadedPlan = { revision: 7, converted: false, levels: original }
  const writes: string[] = []
  await page.route('**/api/floor-plan*', route => {
    const req = route.request()
    if (req.method() === 'PUT') {
      writes.push(req.method())
      plan = { ...plan, converted: true, has_backup: true, revision: 8, levels: req.postDataJSON().levels }
    }
    return route.fulfill({ json: plan })
  })
  await page.route('**/api/floor-plan/restore', route => {
    writes.push(route.request().method())
    plan = { ...plan, revision: 9, levels: original }
    return route.fulfill({ json: plan })
  })
  const click = (name: string) => button(page, name).click()
  await page.goto('/')
  await click('户型设计')
  await expect(page.locator('.review')).toContainText('5 厘米')
  await expect(page.locator('[data-shared]')).toHaveCount(0)
  await click('保留间隙')
  await click('3D 家庭')
  await click('户型设计')
  await expect(page.locator('.review')).toContainText('待确认')
  expect(writes).toEqual([])
  await click('对齐墙线')
  await expect(page.locator('[data-shared]')).toHaveCount(1)
  await expect(page.locator('[data-leaf]')).toHaveCount(1)
  await click('保存户型')
  await expect(button(page, '恢复原图')).toBeVisible()
  page.once('dialog', dialog => dialog.accept())
  await click('恢复原图')
  await expect(page.locator('[data-shared]')).toHaveCount(0)
  expect(writes).toEqual(['PUT', 'POST'])
})

test.describe('触屏整层编辑', () => {
  test.use({ hasTouch: true })
  for (const [width, height] of [[390, 844], [1024, 768]]) {
    test(width + 'px 逐点闭合、关联旧房、取消手势、触控分区和撤销均不提交草稿', async ({ page }) => {
      await loginAdmin(page)
      const writes: string[] = []
      await page.setViewportSize({ width, height })
      await page.route('**/api/rooms', route => route.fulfill({ json: [
        { id: 'existing', name: '已有客厅', kind: 'living', area: null },
      ] }))
      await page.route('**/api/floor-plan?version=3', route => route.fulfill({ json: {
        revision: 0, levels: [ground], converted: false, has_backup: false,
      } }))
      page.on('request', req => { if (req.method() !== 'GET') writes.push(req.method()) })
      const tap = (name: string) => button(page, name).tap()
      await page.goto('/')
      await tap('去户型设计')
      await tap('逐点画外框')
      for (const [x, y] of [[0, 0], [400, 0], [400, 300], [0, 300], [0, 0]]) {
        const p = await point(page, x, y)
        await page.touchscreen.tap(p.x, p.y)
      }
      await field(page, '关联已有房间').selectOption('existing')
      await expect(page.locator('[data-room=existing]')).toHaveCount(1)
      await tap('画无墙分区')
      const cdp = await page.context().newCDPSession(page)
      const touch = (type: 'touchStart' | 'touchMove' | 'touchCancel' | 'touchEnd',
        ...touchPoints: {x: number; y: number}[]) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints })
      const a = await point(page, 200, 55), b = await point(page, 200, 245)
      await touch('touchStart', a)
      await touch('touchMove', b)
      await touch('touchCancel')
      await expect(page.locator('[data-room]')).toHaveCount(1)
      await touch('touchStart', a, b)
      await touch('touchMove', { ...a, y: a.y - 12 }, { ...b, y: b.y + 12 })
      await touch('touchEnd')
      await expect(page.locator('[data-room]')).toHaveCount(1)
      await tap('适应画布')
      await touch('touchStart', await point(page, 200, 45))
      await touch('touchMove', await point(page, 200, 255))
      await touch('touchEnd')
      await expect(page.locator('[data-virtual=true]')).toHaveCount(1)
      await expect(page.locator('[data-room]')).toHaveCount(2)
      await expect(page.locator('[data-room=existing]')).toContainText('已有客厅')
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
      await page.screenshot({ path: 'test-results/whole-floor-' + width + '.png', fullPage: true })
      await tap('撤销')
      await expect(page.locator('[data-room]')).toHaveCount(1)
      page.once('dialog', dialog => dialog.accept())
      await tap('3D 家庭')
      await expect(button(page, '去户型设计')).toBeVisible()
      expect(writes).toEqual([])
    })
  }
})

test('T-38 连续画墙可跨区，折墙闭合自动分房，保留半截墙和走廊', async ({ page }) => {
  await loginAdmin(page)
  await page.setViewportSize({ width: 1440, height: 1024 })
  const before = await read(page)
  const click = (label: string) => button(page, label).click({ timeout: 4500 })
  try {
    await page.goto('/')
    await click('户型设计')
    await click('按尺寸生成')
    await click('连续画墙')
    await drag(page, 300, 0, 300, 200)
    await expect(page.locator('[data-short-wall]')).toHaveCount(1)
    for (const [x, y] of [[450, 200], [450, 600]]) {
      const p = await point(page, x, y)
      await page.mouse.click(p.x, p.y)
    }
    await expect(page.locator('[data-room]')).toHaveCount(2)
    await drag(page, 0, 480, 700, 480)
    await expect(page.locator('[data-room]')).toHaveCount(4)
    await drag(page, 550, 0, 550, 200)
    await click('结束画墙')
    await click('整层命名')
    for (const [i, name] of ['客厅', '餐厅', '过道', '玄关'].entries()) {
      await field(page, '第 ' + (i + 1) + ' 区名称').fill(name)
    }
    await click('完成命名')
    await page.screenshot({ path: 'test-results/t38-drawing.png', fullPage: true })
    await click('保存并继续编辑')
    await expect(page.locator('.fp-actions')).toContainText('已保存')
    const rooms = (await read(page)).levels[0].rooms
    expect(rooms.filter(r => r.depth === 120)).toHaveLength(2)
    const labels = (await (await page.request.get('/api/rooms')).json()).map((r: { name: string }) => r.name)
    expect(labels).toEqual(expect.arrayContaining(['客厅', '餐厅', '过道', '玄关']))
    expect(rooms.flatMap(r => r.partitions ?? [])).toHaveLength(1)
    await page.reload()
    await click('户型设计')
    await expect(page.locator('[data-short-wall]')).toHaveCount(1)
  } finally {
    const plan = await read(page)
    const removed = plan.levels.flatMap(l => l.rooms.map(r => r.room_id))
    if (removed.length) await page.request.put(api, { ...write, data: {
      revision: plan.revision, levels: before.levels, removed_room_ids: removed,
    } })
    for (const id of removed) await page.request.delete('/api/rooms/' + id, write)
  }
})

test('T-38 手机按毫米校准两点，底图可描墙且不提交图纸', async ({ page }) => {
  await loginAdmin(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await button(page, '户型设计').click()
  const image = await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 800
    canvas.height = 600
    const c = canvas.getContext('2d')!
    c.fillStyle = 'white'
    c.fillRect(0, 0, 800, 600)
    c.lineWidth = 6
    c.strokeRect(100, 80, 600, 440)
    c.strokeRect(100, 80, 320, 220)
    return { png: canvas.toDataURL().split(',')[1], jpg: canvas.toDataURL('image/jpeg').split(',')[1] }
  })
  const writes: string[] = []
  page.on('request', r => { if (['PUT', 'POST'].includes(r.method())) writes.push(r.url()) })
  await button(page, '导入底图').click({ timeout: 4500 })
  const dialog = page.getByRole('dialog')
  const input = dialog.locator('input[type=file]')
  await input.setInputFiles({ name: 'fake.png', mimeType: 'image/png', buffer: Buffer.from('not an image') })
  await expect(dialog.getByRole('alert')).toBeVisible()
  const ruler = dialog.getByRole('img', { name: '比例尺校准' })
  await input.setInputFiles({ name: 'plan.jpg', mimeType: 'image/jpeg', buffer: Buffer.from(image.jpg, 'base64') })
  await expect(ruler).toBeVisible()
  await field(page, '实际长度').fill('4')
  await expect(dialog).toContainText('8 × 6 米')
  const left = await ruler.locator('circle').first().boundingBox()
  await page.mouse.move(left!.x + left!.width / 2, left!.y + left!.height / 2)
  await page.mouse.down()
  await page.mouse.move(left!.x - 34, left!.y - 24, { steps: 5 })
  await page.mouse.up()
  await expect(dialog).not.toContainText('8 × 6 米')
  await input.setInputFiles({ name: 'apartment.png', mimeType: 'image/png', buffer: Buffer.from(image.png, 'base64') })
  await expect(field(page, '实际长度')).toHaveValue('')
  await expect(ruler).toBeVisible()
  await field(page, '长度单位').selectOption('mm')
  await field(page, '实际长度').fill('4000')
  await page.screenshot({ path: 'test-results/t38-ruler.png', fullPage: true })
  await button(page, '应用底图').click()
  const overlay = page.locator('.fp-board image[data-underlay]')
  await expect(overlay).toHaveAttribute('width', '800')
  await button(page, '逐点画外框').click()
  for (const [x, y] of [[100, 80], [700, 80], [700, 520], [100, 520], [100, 80]]) {
    const p = await point(page, x, y)
    await page.mouse.click(p.x, p.y)
  }
  await expect(page.locator('.fp-heading')).toContainText('26.4 m²')
  await expect(overlay).toBeVisible()
  await overlay.evaluate(async (element: SVGImageElement) => {
    const img = new Image()
    img.src = element.href.baseVal
    await img.decode()
  })
  await page.locator('.fp-board').screenshot({ path: 'test-results/t38-board.png' })
  await page.screenshot({ path: 'test-results/t38-underlay.png', fullPage: true })
  await button(page, '移除底图').click()
  await expect(overlay).toHaveCount(0)
  await expect(page.locator('[data-room]')).toHaveCount(1)
  expect(writes).toEqual([])
})

test('T-38 独立房间四墙闭合后保留外围开敞，整层可重开', async ({ page }) => {
  await loginAdmin(page)
  const before = await read(page)
  const existing = new Set(before.levels.flatMap(l => l.rooms.map(r => r.room_id)))
  const click = (name: string) => button(page, name).click({ timeout: 6500 })
  try {
    await page.goto('/')
    await click('户型设计')
    await click('按尺寸生成')
    await click('连续画墙')
    for (const [x, y] of [[200, 200], [400, 200], [400, 400], [200, 400], [200, 200]]) {
      const p = await point(page, x, y)
      await page.mouse.click(p.x, p.y)
    }
    await expect(page.locator('.fp-pen')).toContainText('独立房间已闭合')
    await click('结束画墙')
    await expect(page.locator('.fp-space')).toHaveCount(3)
    await page.screenshot({ path: 'test-results/t38-interior.png', fullPage: true })
    await click('保存并继续编辑')
    await expect(page.locator('.fp-actions')).toContainText('已保存')
    const plan = (await read(page)).levels[0]
    expect(plan.rooms.filter(r => r.open_sides?.length)).toHaveLength(2)
    expect(plan.rooms.find(r => !r.open_sides?.length)).toMatchObject({ width: 200, depth: 200, x: 200, y: 200 })
    await page.reload()
    await expect(page.locator('[data-room-marker]')).toHaveCount(3)
  } finally {
    const plan = await read(page)
    const removed = plan.levels.flatMap(l => l.rooms.map(r => r.room_id)).filter(id => !existing.has(id))
    if (removed.length) await page.request.put(api, { ...write, data: {
      revision: plan.revision, levels: before.levels, removed_room_ids: removed,
    } })
    for (const id of removed) await page.request.delete('/api/rooms/' + id, write)
  }
})
