import { expect, test, type Page } from '@playwright/test'
import { example, polygonRoom, roomAt, worldPoints, type HousePlan, type Level, type PlanRoom } from '../src/plan'

const api = '/api/floor-plan?version=3'
const write = { headers: { 'X-Smart-Home': '1' }, failOnStatusCode: true }
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const read = async (page: Page): Promise<HousePlan> => (await page.request.get('/api/floor-plan?version=2', { failOnStatusCode: true })).json()

async function withFloors(page: Page, occupied: boolean, run: (source: Level, bedroom: string) => Promise<PlanRoom>) {
  const { setup_required } = await (await page.request.get('/api/auth/session')).json()
  await page.request.post('/api/auth/' + (setup_required ? 'setup' : 'login'), {
    ...write, data: { username: '本地管理员', password: process.env.SMART_HOME_E2E_PASSWORD },
  })
  const before = await read(page)
  const ids: string[] = []
  async function create(name: string, kind = 'bedroom') {
    const response = await page.request.post('/api/rooms', { ...write, data: { name, kind } })
    const { id } = await response.json()
    ids.push(id)
    return id
  }
  try {
    const living = await create('二层客厅', 'living')
    const bedroom = await create('三层主卧')
    const source = [{ ...example(living), x: 33, y: 27 }]
    const rooms = []
    if (occupied) {
      // The second reference coincides with an occupied area on the current floor.
      source.push(roomAt(await create('二层次卧'), 453, 27, 200, 200))
      rooms.push(roomAt(bedroom, 66, 54, 280, 200), roomAt(await create('三层次卧'), 453, 27, 200, 200))
    }
    const levels = [...before.levels,
      { id: 'lower', name: '2F', elevation: 300, rooms: source },
      { id: 'upper', name: '3F', elevation: 600, rooms },
      { id: 'roof', name: '4F', elevation: 900, rooms: [] },
    ]
    await page.request.put(api, { ...write, data: { revision: before.revision, levels } })
    const original = (await read(page)).levels.find(l => l.id === 'lower')!
    await page.setViewportSize({ width: 1420, height: 1280 })
    await page.goto('/')
    await button(page, '户型设计').click()
    await button(page, '切换到 3F').click()
    const expected = await run(original, bedroom)
    await button(page, '保存户型').click()
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    const saved = await read(page)
    expect(saved.levels.find(l => l.id === 'lower')).toEqual(original)
    expect(saved.levels.find(l => l.id === 'upper')!.rooms[0]).toMatchObject(expected)
  } finally {
    // Delete placements via the room cascade before removing the empty floors.
    for (const id of ids) await page.request.delete('/api/rooms/' + id, write)
    const { revision, levels } = await read(page)
    const extra = levels.filter(l => !before.levels.some(old => old.id === l.id))
    if (extra.length) await page.request.put(api, {
      ...write, data: { revision, levels: before.levels, removed_level_ids: extra.map(l => l.id) },
    })
    expect((await read(page)).levels).toEqual(before.levels)
  }
}

async function screenPoints(page: Page, ...coordinates: number[][]) {
  const board = page.locator('.fp-board')
  await board.scrollIntoViewIfNeeded()
  return board.evaluate((node, points) => points.map(([x, y]) => {
    const p = new DOMPoint(x, y).matrixTransform((node as SVGSVGElement).getScreenCTM()!)
    return { x: p.x, y: p.y }
  }), coordinates)
}

async function drag(page: Page, from: number[], to: number[], mode: 'draw' | 'snap' | 'grid' | 'cancel') {
  const board = page.locator('.fp-board')
  const [start, end] = await screenPoints(page, from, to)
  await page.mouse.move(start.x, start.y)
  await page.mouse.down()
  await page.mouse.move(end.x, end.y, { steps: 4 })
  const lines = board.locator('line[data-level-guide]')
  if (mode === 'grid') await expect(lines).toHaveCount(0)
  else await expect(lines).not.toHaveCount(0)
  if (mode === 'snap') await page.screenshot({ path: 'test-results/reference-snap.png' })
  if (mode === 'cancel') await board.dispatchEvent('pointercancel', { isPrimary: true, pointerId: 1 })
  await page.mouse.up()
  await expect(lines).toHaveCount(0)
}

test('相邻层底图只读，切层自动关闭，可从空层沿底图绘制并保存', async ({ page }) => {
  await withFloors(page, false, async (source, bedroom) => {
    const select = page.getByLabel('参考底图', { exact: true })
    const overlay = page.locator('g[data-reference-level="lower"]')
    await expect(select).toHaveValue('')
    await expect(select.locator('option[value="ground"]')).toHaveCount(0)
    await expect(select.locator('option[value="roof"]')).toBeDisabled()
    await select.selectOption('lower')
    await expect(overlay).toHaveCSS('pointer-events', 'none')
    await expect(overlay.locator('polygon[data-reference-room="' + source.rooms[0].room_id + '"]')).toBeVisible()
    await expect(page.locator('.fp-board [data-room], .fp-board [data-item], .fp-board [data-gap]')).toHaveCount(0)
    const opacity = page.getByLabel('底图不透明度')
    await expect(opacity).toHaveValue('45')
    await opacity.press('ArrowRight')
    await expect(overlay).toHaveAttribute('opacity', '0.5')
    await expect(button(page, '跨层吸附')).toHaveAttribute('aria-pressed', 'true')
    await expect(button(page, '撤销')).toBeDisabled()
    await expect(button(page, '保存户型')).toBeDisabled()
    await opacity.blur()
    await page.screenshot({ path: 'test-results/reference-board.png', fullPage: true })
    await button(page, '切换到 4F').click()
    await expect(select).toHaveValue('')
    await expect(overlay).toHaveCount(0)
    await button(page, '切换到 1F').click()
    await select.selectOption('lower')
    await expect(overlay).toBeVisible()
    await select.selectOption('')
    await expect(overlay).toHaveCount(0)
    await button(page, '切换到 3F').click()
    await expect(select).toHaveValue('')
    await select.selectOption('lower')
    await page.getByLabel('待绘制房间').selectOption(bedroom)
    await button(page, '绘制房间').click()
    await drag(page, [35, 29], [431, 325], 'draw')
    await expect(page.locator('g[data-room="' + bedroom + '"]')).toHaveAttribute('transform', 'translate(33 27)')
    await button(page, '撤销').click()
    await button(page, '绘制房间').click()
    await drag(page, [431, 325], [35, 29], 'draw')
    return roomAt(bedroom, 33, 27)
  })
})

test('跨层拖动可关闭或按 Alt 暂停，对齐避开同层冲突并支持撤销重做', async ({ page }) => {
  await withFloors(page, true, async (source, bedroom) => {
    const click = (name: string) => button(page, name).click()
    const room = page.locator('g[data-room="' + bedroom + '"]')
    const at = (x: number, y: number) => expect(room).toHaveAttribute('transform', `translate(${x} ${y})`)
    await page.getByLabel('参考底图', { exact: true }).selectOption('lower')
    await page.getByLabel('当前房间').selectOption(bedroom)
    await drag(page, [146, 134], [115, 105], 'cancel')
    await at(66, 54)
    await expect(button(page, '撤销')).toBeDisabled()
    await click('跨层吸附')
    await expect(button(page, '吸附对齐')).toHaveAttribute('aria-pressed', 'true')
    for (const alt of [false, true]) {
      if (alt) {
        await click('跨层吸附')
        await page.keyboard.down('Alt')
      }
      await drag(page, [146, 134], [115, 105], 'grid')
      if (alt) await page.keyboard.up('Alt')
      await at(36, 24)
      await click('撤销')
      await at(66, 54)
    }
    await drag(page, [146, 134], [115, 105], 'snap')
    await at(33, 27)
    await click('对齐房间')
    const target = page.getByLabel('参考房间', { exact: true })
    await expect(target).toHaveValue(source.rooms[0].room_id)
    await click('左上对齐')
    await expect(button(page, '应用对齐')).toBeDisabled()
    await target.selectOption(source.rooms[1].room_id)
    await click('左上对齐')
    await expect(button(page, '应用对齐')).toBeDisabled()
    await target.selectOption(source.rooms[0].room_id)
    await click('中心对齐')
    await click('水平')
    await expect(page.getByRole('dialog').getByText('向右 60 cm', { exact: true })).toBeVisible()
    await click('垂直')
    await expect(page.getByRole('dialog').getByText('向下 50 cm', { exact: true })).toBeVisible()
    await click('双轴')
    await expect(button(page, '应用对齐')).toBeEnabled()
    await page.screenshot({ path: 'test-results/reference-align.png' })
    for (const width of [320, 390]) {
      await page.setViewportSize({ width, height: 844 })
      const box = (await page.getByRole('dialog').boundingBox())!
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(width)
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    }
    await page.screenshot({ path: 'test-results/reference-mobile.png' })
    await click('应用对齐')
    await at(93, 77)
    await click('撤销')
    await at(33, 27)
    await click('重做')
    await at(93, 77)
    return roomAt(bedroom, 93, 77, 280, 200)
  })
})

test('只吸附矩形起点时，远端仍落在原来的网格上', async ({ page }) => {
  await withFloors(page, false, async (_, bedroom) => {
    await page.getByLabel('参考底图', { exact: true }).selectOption('lower')
    await page.getByLabel('待绘制房间').selectOption(bedroom)
    await button(page, '绘制房间').click()
    await drag(page, [32, 26], [282, 236], 'draw')
    // Start snaps to (33, 27) while the opposite corner stays at (280, 240).
    return roomAt(bedroom, 33, 27, 247, 213)
  })
})

test('标高改变后清除失效底图，撤销后可重新选择并沿参考层绘制异形房间', async ({ page }) => {
  await withFloors(page, false, async (source, bedroom) => {
    const select = page.getByLabel('参考底图', { exact: true })
    const click = (name: string) => button(page, name).click()
    await select.selectOption('lower')
    await click('楼层设置')
    await page.getByLabel('楼面标高（米）').fill('12')
    await click('保存设置')
    await expect(select).toHaveValue('')
    await expect(select.locator('option[value="lower"]')).toHaveCount(0)
    await expect(page.locator('[data-reference-level]')).toHaveCount(0)
    await click('撤销')
    await expect(select).toHaveValue('')
    await select.selectOption('lower')
    await page.getByLabel('待绘制房间').selectOption(bedroom)
    await click('绘制异形房间')
    const corners = await screenPoints(page, [35, 29], [431, 29], [35, 325])
    for (const p of [...corners, corners[0]]) await page.mouse.click(p.x, p.y)
    await expect(page.locator('.fp-board [data-vertex]')).toHaveCount(3)
    await expect(page.locator('[data-level-guide]')).toHaveCount(0)
    const [a, b, , c] = worldPoints(source.rooms[0])
    return polygonRoom(roomAt(bedroom, 0, 0), [a, b, c])
  })
})
