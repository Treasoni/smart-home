import { expect, test, type Page } from '@playwright/test'
import { roomAt, validate, type Plan } from '../src/plan'
import { applyFinish, finishColor, textureIds, wallFinish, type Finish } from '../src/surfaces'
import type { LocalTexture } from '../src/textures'

const headers = { 'X-Smart-Home': '1' }
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const click = (page: Page, name: string) => button(page, name).click()
const field = (page: Page, label: string) => page.getByLabel(label, { exact: true })
const library = (page: Page) => click(page, '本地贴图库')
const dialog = (page: Page) => page.getByRole('dialog')
const textures = async (page: Page): Promise<LocalTexture[]> => (await page.request.get('/api/textures')).json()
const saved = async (page: Page): Promise<Plan> => (await page.request.get('/api/floor-plan')).json()
async function enter(page: Page, label: string, value: string) {
  await field(page, label).fill(value)
  await field(page, label).press('Enter')
}
async function save(page: Page, action = '保存户型') {
  await click(page, action)
  await expect(page.getByText('已保存', { exact: true })).toBeVisible()
}

async function start(page: Page, name: string) {
  const session = await (await page.request.get('/api/auth/session')).json()
  const data = { username: '本地管理员', password: process.env.SMART_HOME_E2E_PASSWORD }
  const auth = session.setup_required ? 'setup' : 'login'
  expect((await page.request.post('/api/auth/' + auth, { headers, data })).ok()).toBe(true)
  const room = await (await page.request.post('/api/rooms', { headers, data: { name, kind: 'living' } })).json()
  await page.goto('/')
  await click(page, '户型设计')
  await field(page, '待绘制房间').selectOption(room.id)
  await click(page, '放入 4 × 3 m')
  return room.id as string
}

async function clean(page: Page, id: string) {
  await page.request.delete('/api/rooms/' + id, { headers })
  for (const t of await textures(page)) await page.request.delete('/api/textures/' + t.id, { headers })
}

// Draw a local, non-square tile to test real image decoding and UV aspect ratio.
async function picture(page: Page, format = 'png') {
  const b64 = await page.evaluate(mime => {
    const canvas = document.createElement('canvas')
    canvas.width = 240
    canvas.height = 120
    const ctx = canvas.getContext('2d')!
    ctx.fillStyle = '#f9f0df'
    ctx.fillRect(0, 0, 240, 120)
    for (const x of [0, 120]) {
      ctx.fillStyle = x ? '#a2b9a5' : '#527d72'
      ctx.beginPath()
      ctx.moveTo(x, 120)
      ctx.quadraticCurveTo(x, 0, x + 120, 0)
      ctx.quadraticCurveTo(x + 120, 120, x, 120)
      ctx.fill()
      ctx.fillStyle = '#bb8849'
      ctx.beginPath()
      ctx.arc(x + 18, 18, 11, 0, Math.PI * 2)
      ctx.fill()
    }
    return canvas.toDataURL('image/' + mime).split(',')[1]
  }, format)
  return { name: '山茶叶.' + format, mimeType: 'image/' + format, buffer: Buffer.from(b64, 'base64') }
}

test('装修继承与还原不更改旧户型，拒绝越界墙号、重复覆盖和无效纹理参数', () => {
  const original = roomAt('test', 0, 0)
  const paint: Finish = { material: 'paint', color: '#365043' }
  const base = applyFinish(original, 'walls', 'north', paint)
  const marked = applyFinish(base, 'wall', 'west', { material: 'brick' })
  expect(wallFinish(marked, 'north')).toEqual(paint)
  expect(wallFinish(marked, 'west')).toEqual({ material: 'brick' })
  expect(finishColor(wallFinish(marked, 'north')!)).toBe('#365043')
  expect(applyFinish(marked, 'wall', 'west')).toEqual(base)
  expect(applyFinish(marked, 'walls', 'east', undefined, true)).toEqual(original)
  expect(textureIds([marked]).size).toBe(0)
  expect(validate([marked])).toBe('')
  expect(validate([applyFinish(marked, 'wall', 0, paint)])).toContain('墙')
  const repeat = { wall: 'east' as const, finish: paint }
  expect(validate([{ ...original, surfaces: { overrides: [repeat, repeat] } }])).toContain('墙')
  for (const f of [{ material: 'texture' }, { ...paint, color: '#123' }, { ...paint, scale: 0 },
    { ...paint, scale: 601 }, { ...paint, rotation: 360 }, { ...paint, rotation: 1.5 },
    { ...paint, tile_height: 9 }, { ...paint, tile_height: 601 }, { ...paint, tiling: 'unknown' },
    { ...paint, offset_x: -1001 }, { ...paint, offset_y: 1001 }, { ...paint, offset_x: .5 }, { ...paint, texture_id: 'id' }]) {
    expect(validate([applyFinish(base, 'ceiling', 'north', f as Finish)])).not.toBe('')
  }
})

test('房间装修、贴图导入与复用、天花板、撤销和真实 API 重开及删除保护', async ({ page }) => {
  test.setTimeout(75000)
  await page.setViewportSize({ width: 1420, height: 1320 })
  const errors: string[] = []
  page.on('pageerror', e => errors.push(e.message))
  const id = await start(page, '沐光客厅')
  const image = await picture(page)
  const uploaded: string[] = []
  page.on('request', r => {
    if (r.method() === 'POST' && r.url().endsWith('/textures')) uploaded.push(r.url())
  })
  try {
    await click(page, '窗')
    await click(page, '添加沙发')
    await click(page, '添加木桌')
    await click(page, '添加落地灯')
    await click(page, '空间装修')
    await expect(button(page, '显示天花板')).toHaveAttribute('aria-pressed', 'false')
    await click(page, '微水泥')
    await click(page, '装修色鼠尾草')
    await click(page, '单面墙')
    await field(page, '装修墙面').selectOption('west')
    await click(page, '红砖')
    await enter(page, '装修色号', '#d6a489')
    await enter(page, '平铺宽度（厘米）', '601')
    await expect(page.getByRole('alert')).toContainText('600')
    await enter(page, '平铺宽度（厘米）', '128')
    await click(page, '地板')
    await click(page, '大理石')
    await click(page, '旋转纹理')
    await expect(field(page, '旋转角度（度）')).toHaveValue('90')
    await click(page, '撤销')
    await expect(field(page, '旋转角度（度）')).toHaveValue('0')
    await click(page, '重做')
    await expect(field(page, '旋转角度（度）')).toHaveValue('90')
    await click(page, '天花板')
    await expect(button(page, '显示天花板')).toHaveAttribute('aria-pressed', 'true')
    await click(page, '橡木')
    await click(page, '装修色象牙')
    await click(page, '单面墙')
    await expect(button(page, '显示天花板')).toHaveAttribute('aria-pressed', 'false')
    await library(page)
    const picker = field(page, '选择贴图文件')
    await picker.setInputFiles({ ...image, buffer: Buffer.from('<svg onload="invalid"/>') })
    await expect(dialog(page).getByRole('alert')).toContainText('静态图片')
    await picker.setInputFiles({ ...image, buffer: Buffer.alloc(8 * 1024 * 1024 + 1) })
    await expect(dialog(page).getByRole('alert')).toContainText('8 MiB')
    await picker.setInputFiles(image)
    await expect(page.getByAltText('贴图预览')).toBeVisible()
    await click(page, '取消')
    expect(uploaded).toHaveLength(0)
    await picker.setInputFiles(image)
    await expect(field(page, '贴图名称')).toHaveValue('山茶叶')
    await click(page, '导入并使用')
    await expect(dialog(page)).toHaveCount(0)
    expect(uploaded).toHaveLength(1)
    const [texture] = await textures(page)
    expect(texture).toMatchObject({ name: '山茶叶', width: 240, height: 120, uses: 0 })
    await enter(page, '平铺宽度（厘米）', '84')
    await click(page, '旋转纹理')
    await click(page, '装修色燕麦')
    await click(page, '原色')
    await expect(field(page, '装修色号')).toHaveValue('#FFFFFF')
    const patterns = page.locator('[data-room] pattern:has(image[href^="blob:"])')
    await expect(patterns).toHaveCount(1)
    await expect(patterns.first()).toHaveAttribute('height', '42')
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/surfaces.png', fullPage: true })
    await click(page, '天花板')
    await library(page)
    await expect(button(page, '删除山茶叶')).toBeDisabled()
    await click(page, '重命名山茶叶')
    await field(page, '贴图名称').fill('青叶花砖')
    await click(page, '保存名称')
    await field(page, '搜索贴图').fill('青叶')
    await click(page, '使用贴图青叶花砖')
    await click(page, '装修色象牙')
    await save(page, '保存并继续编辑')
    const room = (await saved(page)).rooms.find(r => r.room_id === id)!
    expect(room.surfaces).toEqual({
      walls: { material: 'concrete', color: '#93ab99' },
      overrides: [{ wall: 'west', finish: { material: 'texture', texture_id: texture.id, scale: 84, rotation: 90 } }],
      floor: { material: 'marble', rotation: 90 },
      ceiling: { material: 'texture', texture_id: texture.id, color: '#f6e9d4' },
    })
    expect((await textures(page))[0].uses).toBe(2)
    await page.screenshot({ path: 'test-results/ceiling.png', fullPage: true })
    const url = '**/api/textures/' + texture.id + '/file'
    await page.route(url, r => r.fulfill({ status: 503 }))
    await page.reload()
    await click(page, '户型设计')
    await expect(button(page, '重试加载贴图')).toBeVisible()
    await page.unroute(url)
    await click(page, '重试加载贴图')
    await expect(patterns).toHaveCount(1)
    await click(page, '空间装修')
    await click(page, '单面墙')
    await field(page, '装修墙面').selectOption('west')
    await expect(field(page, '平铺宽度（厘米）')).toHaveValue('84')
    await click(page, '跟随全部墙面')
    await click(page, '天花板')
    await click(page, '恢复默认')
    await library(page)
    await expect(button(page, '删除青叶花砖')).toBeDisabled()
    await picker.setInputFiles(image)
    await click(page, '导入并使用')
    await expect(dialog(page).getByRole('alert')).toContainText('已导入')
    await click(page, '取消')
    await dialog(page).getByLabel('关闭', { exact: true }).click()
    await save(page)
    await library(page)
    await click(page, '删除青叶花砖')
    await click(page, '确认删除')
    // The confirmation form hides the tile before DELETE has completed.
    await expect(dialog(page)).toHaveAccessibleName('本地贴图库')
    await expect(button(page, '使用贴图青叶花砖')).toHaveCount(0)
    expect(await textures(page)).toHaveLength(0)
    await dialog(page).getByLabel('关闭', { exact: true }).click()
    await expect(button(page, '撤销')).toBeDisabled()
    expect(errors).toEqual([])
  } finally { await clean(page, id) }
})

test('矩形转异形、拆分和合并墙段保持正确的单墙设置，统一后能撤销', async ({ page }) => {
  const id = await start(page, '手作室')
  const room = async () => (await saved(page)).rooms.find(r => r.room_id === id)!
  try {
    await click(page, '空间装修')
    await click(page, '装修色海盐蓝')
    await click(page, '单面墙')
    await field(page, '装修墙面').selectOption('west')
    await click(page, '瓷砖')
    await field(page, '装修墙面').selectOption('north')
    await click(page, '橡木')
    await click(page, '转为异形房间')
    await click(page, '添加顶点')
    await save(page, '保存并继续编辑')
    const split = await room()
    expect(split.vertices).toHaveLength(5)
    expect(wallFinish(split, 4)?.material).toBe('tile')
    expect(wallFinish(split, 0)?.material).toBe('oak')
    expect(wallFinish(split, 1)?.material).toBe('oak')
    expect(wallFinish(split, 2)?.color).toBe('#87a8bc')
    await click(page, '红砖')
    await click(page, '删除起点')
    await save(page)
    const merged = await room()
    expect(merged.vertices).toHaveLength(4)
    expect(wallFinish(merged, 0)?.material).toBe('oak')
    expect(wallFinish(merged, 3)?.material).toBe('tile')
    await click(page, '全部墙面')
    await click(page, '统一所有墙面')
    await click(page, '撤销')
    await expect(button(page, '统一所有墙面')).toBeVisible()
    await click(page, '重做')
    await click(page, '恢复默认')
    await save(page)
    expect(await room()).not.toHaveProperty('surfaces')
  } finally { await clean(page, id) }
})

test('手机触屏和 SVG 预览支持 JPEG、WebP、贴图库、地板与天花板', async ({ browser, baseURL }) => {
  const context = await browser.newContext({ baseURL, hasTouch: true, viewport: { width: 390, height: 844 } })
  const page = await context.newPage()
  const errors: string[] = []
  page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(() => {
    const get = HTMLCanvasElement.prototype.getContext
    Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', {
      value: function(kind: string) { return kind === '2d' ? Reflect.apply(get, this, [kind]) : null },
    })
  })
  const id = await start(page, '小画室')
  try {
    await button(page, '空间装修').tap()
    await button(page, '地板').tap()
    await expect(page.locator('[aria-label="3D 户型预览"] svg')).toBeVisible()
    for (const format of ['jpeg', 'webp']) {
      await library(page)
      await field(page, '选择贴图文件').setInputFiles(await picture(page, format))
      await field(page, '贴图名称').fill('拼花 ' + format)
      await click(page, '导入并使用')
      await expect(dialog(page)).toHaveCount(0)
      await expect(page.locator('[data-room] pattern image[href^="blob:"]')).toHaveCount(1)
    }
    await button(page, '装修色鼠尾草').tap()
    await button(page, '旋转纹理').tap()
    await expect(field(page, '旋转角度（度）')).toHaveValue('90')
    const swatch = page.getByRole('img', { name: '纹理平铺预览' })
    const dx = '水平偏移（厘米）', dy = '垂直偏移（厘米）'
    await field(page, dx).fill('80')
    await swatch.scrollIntoViewIfNeeded()
    const rect = (await swatch.boundingBox())!
    const p = { x: rect.x + 100, y: rect.y + 42 }
    const cdp = await context.newCDPSession(page)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [p] })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: p.x + 40, y: p.y - 20 }] })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await cdp.detach()
    await expect.poll(async () => +(await field(page, dx).inputValue())).toBeGreaterThan(80)
    await expect(field(page, dy)).toHaveValue(/^-\d+$/)
    await enter(page, dx, '-1000')
    await enter(page, dy, '1000')
    for (const width of [320, 360, 390, 520, 760, 761, 820, 981]) {
      await page.setViewportSize({ width, height: 844 })
      expect(await page.locator('.fp-decor').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
      expect(await page.locator('body').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
      expect(await field(page, dx).evaluate(el => el.scrollWidth - el.clientWidth), width + ' px').toBeLessThanOrEqual(1)
    }
    await page.setViewportSize({ width: 390, height: 844 })
    await page.locator('.fp-decor').evaluate(el => el.scrollIntoView({ block: 'end' }))
    await page.screenshot({ path: 'test-results/surfaces-mobile.png' })
    await library(page)
    await expect(dialog(page).locator('.fp-texture-card img')).toHaveCount(2)
    await expect.poll(() => dialog(page).locator('.fp-texture-card img')
      .evaluateAll(images => images.every(img => (img as HTMLImageElement).naturalWidth > 0))).toBe(true)
    for (const width of [320, 390, 600, 800, 390]) {
      await page.setViewportSize({ width, height: 844 })
      expect(await dialog(page).evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
      expect(await dialog(page).locator('.fp-texture-card').evaluateAll(cards =>
        cards.every(card => card.scrollWidth <= card.clientWidth + 1))).toBe(true)
    }
    await page.screenshot({ path: 'test-results/texture-library-mobile.png' })
    await button(page, '使用贴图拼花 jpeg').tap()
    await button(page, '天花板').tap()
    await button(page, '红砖').tap()
    await button(page, '显示天花板').tap()
    await expect(button(page, '显示天花板')).toHaveAttribute('aria-pressed', 'false')
    await save(page, '保存并继续编辑')
    const room = (await saved(page)).rooms.find(r => r.room_id === id)!
    expect(room.surfaces?.ceiling).toEqual({ material: 'brick' })
    expect(room.surfaces?.floor?.texture_id).toBe((await textures(page)).find(t => t.name.endsWith('jpeg'))?.id)
    expect(errors).toEqual([])
  } finally {
    await clean(page, id)
    await context.close()
  }
})

test('用真实贴图调节尺寸、旋转、镜像与偏移，撤销和重置只影响当前表面', async ({ page }) => {
  test.setTimeout(65000)
  await page.setViewportSize({ width: 1420, height: 1620 })
  const errors: string[] = []
  page.on('pageerror', e => errors.push(e.message))
  const id = await start(page, '花砖试铺')
  const width = '平铺宽度（厘米）', height = '平铺高度（厘米）'
  const angle = '旋转角度（度）', x = '水平偏移（厘米）', y = '垂直偏移（厘米）'
  const swatch = page.getByRole('img', { name: '纹理平铺预览' })
  const pattern = page.locator('[data-room] > defs > pattern').first()
  try {
    await click(page, '空间装修')
    await click(page, '地板')
    await library(page)
    await field(page, '选择贴图文件').setInputFiles(await picture(page))
    await click(page, '导入并使用')
    await expect(swatch.locator('image')).toBeAttached()
    await expect(field(page, height)).toBeDisabled()
    await expect(field(page, height)).toHaveValue('50')
    const [tile] = await textures(page)
    const preview = page.locator('[aria-label="3D 户型预览"] canvas')
    const webgl = (await preview.count()) > 0
    const original = webgl && await preview.screenshot()

    // Sample both sides of a real mirror seam. The right leaf is lighter in
    // the original image. A missing or unflipped SVG copy fails this check.
    await field(page, '平铺方式').selectOption('mirror')
    await expect(pattern.locator('use')).toHaveCount(3)
    await expect(pattern).toHaveAttribute('width', '200')
    await expect(pattern).toHaveAttribute('height', '100')
    const screenshot = await swatch.screenshot()
    const pixels = await page.evaluate(async data => {
      const img = new Image()
      img.src = 'data:image/png;base64,' + data
      await img.decode()
      const ctx = document.createElement('canvas').getContext('2d')!
      ctx.canvas.width = img.width
      ctx.canvas.height = img.height
      ctx.drawImage(img, 0, 0)
      const factor = Math.max(img.width / 320, img.height / 180)
      return [[25, 25], [75, 25], [125, 25], [175, 25], [175, 75]].map(([u, v]) =>
        ctx.getImageData(u * factor, v * factor, 1, 1).data[0])
    }, screenshot.toString('base64'))
    expect(pixels[1] - pixels[0]).toBeGreaterThan(30)
    expect(Math.abs(pixels[1] - pixels[2])).toBeLessThan(12)
    expect(Math.abs(pixels[0] - pixels[3])).toBeLessThan(12)
    expect(Math.abs(pixels[0] - pixels[4])).toBeLessThan(12)

    const slider = field(page, '纹理缩放')
    const track = (await slider.boundingBox())!
    await page.mouse.move(track.x + track.width * .35, track.y + track.height / 2)
    await page.mouse.down()
    await page.mouse.move(track.x + track.width * .65, track.y + track.height / 2, { steps: 5 })
    await page.mouse.up()
    expect(+(await field(page, width).inputValue())).toBeGreaterThan(300)
    await click(page, '撤销')
    await expect(field(page, width)).toHaveValue('100')
    await expect(field(page, '平铺方式')).toHaveValue('mirror')
    await enter(page, width, '128')
    await expect(field(page, height)).toHaveValue('64')
    await click(page, '锁定纹理比例')
    for (const [name, invalid, previous] of [[height, '9', '64'], [angle, '360', '0'], [x, '-1001', '0'], [y, '2.5', '0']]) {
      await enter(page, name, invalid)
      await expect(page.getByRole('alert')).toContainText('整数')
      await expect(field(page, name)).toHaveValue(previous)
    }
    await enter(page, height, '72')
    await enter(page, angle, '359')
    await click(page, '旋转纹理')
    await expect(field(page, angle)).toHaveValue('89')
    await enter(page, angle, '37')
    await click(page, '装修色象牙')
    await expect(page.getByRole('alert')).toHaveCount(0)
    // Start dragging straight out of a focused field, without hitting Enter.
    await field(page, x).fill('80')
    const box = (await swatch.boundingBox())!
    await page.mouse.move(box.x + 96, box.y + 40)
    await page.mouse.down()
    await page.mouse.move(box.x + 60, box.y + 60, { steps: 6 })
    await page.mouse.up()
    const unit = Math.min(320 / box.width, 180 / box.height)
    await expect(field(page, x)).toHaveValue(String(80 + Math.round(-36 * unit)))
    await expect(field(page, y)).toHaveValue(String(Math.round(20 * unit)))
    await click(page, '撤销')
    await expect(field(page, x)).toHaveValue('80')
    await expect(field(page, y)).toHaveValue('0')
    await expect(field(page, angle)).toHaveValue('37')
    await enter(page, x, '-23')
    await enter(page, y, '11')
    await expect(pattern).toHaveAttribute('patternTransform', 'translate(-23 11) rotate(37)')
    await expect(pattern).toHaveAttribute('width', '256')
    await expect(pattern).toHaveAttribute('height', '144')
    if (original) expect((await preview.screenshot()).equals(original)).toBe(false)
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/texture-transform.png', fullPage: true })
    await click(page, '单面墙')
    await field(page, '装修墙面').selectOption('east')
    await library(page)
    await click(page, '使用贴图山茶叶')
    await field(page, '平铺方式').selectOption('mirror-x')
    await enter(page, x, '42')
    const east = page.locator('[data-room] pattern[id$="-east"]')
    await expect(east).toHaveAttribute('patternTransform', 'translate(400 0) rotate(90) translate(42 0) rotate(0)')
    await expect(east).toHaveAttribute('height', '50')
    await click(page, '天花板')
    await click(page, '橡木')
    await field(page, '平铺方式').selectOption('mirror-y')
    await enter(page, y, '-35')
    await save(page, '保存并继续编辑')
    const plan = async () => (await saved(page)).rooms.find(r => r.room_id === id)!.surfaces
    const base = { material: 'texture', texture_id: tile.id }
    const expected = {
      floor: { ...base, scale: 128, tile_height: 72, color: '#f6e9d4', rotation: 37, tiling: 'mirror', offset_x: -23, offset_y: 11 },
      overrides: [{ wall: 'east', finish: { ...base, tiling: 'mirror-x', offset_x: 42 } }],
      ceiling: { material: 'oak', tiling: 'mirror-y', offset_y: -35 },
    }
    expect(await plan()).toEqual(expected)
    await page.reload()
    await click(page, '户型设计')
    await click(page, '空间装修')
    await click(page, '地板')
    await expect(swatch.locator('use')).toHaveCount(3)
    await expect(field(page, x)).toHaveValue('-23')
    await expect(field(page, height)).toHaveValue('72')
    await click(page, '锁定纹理比例')
    await expect(field(page, height)).toHaveValue('64')
    await click(page, '重置纹理')
    await expect(field(page, width)).toHaveValue('100')
    await expect(field(page, '平铺方式')).toHaveValue('repeat')
    await expect(field(page, '装修色号')).toHaveValue('#F6E9D4')
    await click(page, '撤销')
    await expect(field(page, angle)).toHaveValue('37')
    await click(page, '重做')
    await save(page)
    expect(await plan()).toEqual({ ...expected, floor: { ...base, color: '#f6e9d4' } })
    expect(errors).toEqual([])
  } finally { await clean(page, id) }
})
