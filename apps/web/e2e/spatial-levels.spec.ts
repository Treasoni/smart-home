import { expect, test, type Page } from '@playwright/test'
import { example, findSpace, type HousePlan } from '../src/plan'

const api = '/api/floor-plan?version=3'
const headers = { 'X-Smart-Home': '1' }
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const level = (page: Page, name: string) => button(page, '切换到 ' + name)
const read = async (page: Page): Promise<HousePlan> => (await page.request.get('/api/floor-plan?version=2', { failOnStatusCode: true })).json()

test.beforeEach(async ({ page }) => {
  const session = await (await page.request.get('/api/auth/session')).json()
  const data = { username: '本地管理员', password: process.env.SMART_HOME_E2E_PASSWORD }
  const auth = session.setup_required ? 'setup' : 'login'
  await page.request.post('/api/auth/' + auth, { headers, data, failOnStatusCode: true })
})

async function save(page: Page) {
  await button(page, '保存户型').click()
  await expect(page.getByText('已保存', { exact: true })).toBeVisible()
  return read(page)
}

async function cleanup(page: Page, before: HousePlan, rooms: string[] = []) {
  // Room deletion cascades to placements, so any added levels are now empty.
  for (const id of rooms) await page.request.delete('/api/rooms/' + id, { headers, failOnStatusCode: true })
  const { revision, levels } = await read(page)
  const extra = levels.filter(l => !before.levels.some(old => old.id === l.id))
  if (extra.length) await page.request.put(api, {
    headers, failOnStatusCode: true,
    data: { revision, levels: before.levels, removed_level_ids: extra.map(l => l.id) },
  })
  expect((await read(page)).levels).toEqual(before.levels)
}

test('旧户型归入 1F，跨层编辑、撤销和保存互不覆盖，切换只改变当前视图', async ({ page }) => {
  test.setTimeout(60000)
  await page.setViewportSize({ width: 1420, height: 1280 })
  const before = await read(page)
  const ids: string[] = [], errors: string[] = []
  page.on('pageerror', e => errors.push(e.message))
  const click = (name: string) => button(page, name).click()
  const width = page.getByLabel('宽度（米）', { exact: true })
  const current = page.getByLabel('当前房间', { exact: true })
  const waiting = page.getByLabel('待绘制房间', { exact: true })
  const preview = page.getByRole('img', { name: '3D 户型预览' })
  try {
    for (const [name, kind] of [['一层客厅', 'living'], ['二层卧室', 'bedroom']]) {
      const room = await page.request.post('/api/rooms', { headers, data: { name, kind }, failOnStatusCode: true })
      ids.push((await room.json()).id)
    }
    const [living, bedroom] = ids
    const { rooms } = before.levels.find(l => l.id === 'ground')!
    const original = findSpace(rooms, example(living))!
    const converted = (await (await page.request.get(api)).json()).converted
    await page.request.put(converted ? api : '/api/floor-plan', {
      headers, failOnStatusCode: true, data: converted
        ? { revision: before.revision, levels: [{ ...before.levels[0], rooms: [...rooms, original] }] }
        : { revision: before.revision, rooms: [...rooms, original] },
    })
    await page.goto('/')
    await click('户型设计')
    await expect(level(page, '1F')).toHaveAttribute('aria-pressed', 'true')
    await current.selectOption(living)
    await width.fill('4.5')
    await width.press('Enter')
    await expect(preview.locator('canvas, svg')).toBeVisible()
    const first = await preview.screenshot()
    await page.screenshot({ path: 'test-results/levels-1f.png', fullPage: true })
    await click('新增楼层')
    await expect(page.getByLabel('楼层名称')).toHaveValue('2F')
    await expect(page.getByLabel('楼面标高（米）')).toHaveValue(/^3(?:\.0+)?$/)
    await page.screenshot({ path: 'test-results/levels-add.png' })
    await click('创建楼层')
    await expect(level(page, '2F')).toHaveAttribute('aria-pressed', 'true')
    await expect(page.locator('[data-room]')).toHaveCount(0)
    await expect(waiting.locator('option[value="' + living + '"]')).toHaveCount(0)
    await waiting.selectOption(bedroom)
    await click('放入 4 × 3 m')
    await click('添加双人床')
    await expect(page.locator('[data-item=bed]')).toBeVisible()
    await expect.poll(async () => (await preview.screenshot()).equals(first)).toBe(false)
    await page.screenshot({ path: 'test-results/levels-2f.png', fullPage: true })

    await level(page, '1F').click()
    await current.selectOption(living)
    await expect(width).toHaveValue('4.5')
    await expect(page.locator('[data-item=bed]')).toHaveCount(0)
    await expect(page.locator('[data-item=sofa]')).toBeVisible()
    await click('撤销')
    await expect(level(page, '2F')).toHaveAttribute('aria-pressed', 'true')
    await expect(current).toHaveValue(bedroom)
    await expect(page.locator('[data-item=bed]')).toHaveCount(0)
    await click('重做')
    await expect(page.locator('[data-item=bed]')).toBeVisible()
    const stored = await save(page)
    const [ground, upper] = stored.levels
    expect(ground.rooms.find(r => r.room_id === living)).toMatchObject({ width: 450, items: original.items })
    expect(upper).toMatchObject({ name: '2F', elevation: 300, rooms: [
      { room_id: bedroom, x: 0, y: 0, items: [{ kind: 'bed' }] },
    ] })
    expect((await page.request.get('/api/floor-plan')).status()).toBe(409)

    await page.reload()
    await click('户型设计')
    await expect(level(page, '1F')).toHaveAttribute('aria-pressed', 'true')
    await level(page, '2F').click()
    await expect(current).toHaveValue(bedroom)
    await expect(button(page, '保存户型')).toBeDisabled()
    await expect(button(page, '撤销')).toBeDisabled()
    await click('楼层设置')
    await expect(button(page, '删除楼层')).toBeDisabled()
    await page.keyboard.press('Escape')
    await width.fill('5')
    await width.press('Enter')
    const updated = await save(page)
    expect(updated.revision).toBe(stored.revision + 1)
    expect(updated.levels[0]).toEqual(ground)
    expect(updated.levels[1].rooms[0].width).toBe(500)
    // The target already contains the living room at (0, 0). Reposition
    // the bedroom without replacing either layout or losing its contents.
    await page.getByLabel('移动房间到楼层').selectOption('ground')
    await expect(level(page, '1F')).toHaveAttribute('aria-pressed', 'true')
    await expect(current).toHaveValue(bedroom)
    await expect(page.locator('[data-item=bed]')).toBeVisible()
    await expect(page.locator('[data-item=sofa]')).toBeVisible()
    const moved = await save(page)
    expect(moved.levels[1].rooms).toEqual([])
    expect(moved.levels[0].rooms).toEqual([...ground.rooms, { ...updated.levels[1].rooms[0], x: 450 }])
    await click('撤销')
    await expect(level(page, '2F')).toHaveAttribute('aria-pressed', 'true')
    await expect(current).toHaveValue(bedroom)
    expect((await save(page)).levels).toEqual(updated.levels)
    await click('移出图纸')
    await expect(waiting.locator('option[value="' + bedroom + '"]')).toHaveCount(1)
    await click('楼层设置')
    await expect(button(page, '删除楼层')).toBeDisabled()
    await page.keyboard.press('Escape')
    const cleared = await save(page)
    expect(cleared.levels[0]).toEqual(ground)
    expect(cleared.levels[1]).toEqual({ ...upper, rooms: [] })
    await click('楼层设置')
    await expect(button(page, '删除楼层')).toBeEnabled()
    await page.keyboard.press('Escape')
    expect(errors).toEqual([])
  } finally { await cleanup(page, before, ids) }
})

test('窄屏可创建地下层，改名、调整负标高、删除空层与撤销', async ({ page }) => {
  const before = await read(page)
  const click = (name: string) => button(page, name).click()
  const name = page.getByLabel('楼层名称')
  const elevation = page.getByLabel('楼面标高（米）')
  try {
    await page.setViewportSize({ width: 320, height: 844 })
    await page.goto('/')
    await click('户型设计')
    await click('楼层设置')
    await expect(elevation).toBeDisabled()
    await expect(button(page, '删除楼层')).toBeDisabled()
    await click('关闭')
    await click('新增楼层')
    await name.fill(' 1f ')
    await click('创建楼层')
    await expect(page.getByRole('alert')).toContainText('楼层名称已存在')
    await name.fill('阁楼')
    await elevation.fill('0')
    await click('创建楼层')
    await expect(page.getByRole('alert')).toContainText('标高已被其他楼层使用')
    await click('新增地下层')
    await expect(page.getByRole('alert')).toHaveCount(0)
    await expect(name).toHaveValue('B1')
    await expect(elevation).toHaveValue('-3')
    for (const width of [320, 390]) {
      await page.setViewportSize({ width, height: 844 })
      const box = (await page.getByRole('dialog').boundingBox())!
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(width)
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    }
    await page.screenshot({ path: 'test-results/levels-mobile.png' })
    await click('创建楼层')
    await expect(level(page, 'B1')).toHaveAttribute('aria-pressed', 'true')
    await click('楼层设置')
    await name.fill('地下车库')
    await elevation.fill('-3.25')
    await click('保存设置')
    const basement = (await save(page)).levels[0]
    expect(basement).toMatchObject({ name: '地下车库', elevation: -325, rooms: [] })
    await click('楼层设置')
    await click('删除楼层')
    await expect(level(page, '地下车库')).toHaveCount(0)
    await click('撤销')
    await expect(level(page, '地下车库')).toBeVisible()
    await click('重做')
    expect((await save(page)).levels).toEqual(before.levels)
  } finally { await cleanup(page, before) }
})
