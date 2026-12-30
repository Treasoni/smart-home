import { expect, test as base, type Page } from '@playwright/test'
import { roomAt, type HousePlan, type Level, type Structure } from '../src/plan'

const api = '/api/floor-plan?version=3'
const write = { headers: { 'X-Smart-Home': '1' }, failOnStatusCode: true }
const read = async (page: Page): Promise<HousePlan> => (await page.request.get('/api/floor-plan?version=2', { failOnStatusCode: true })).json()
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const symbol = (page: Page, kind: Structure['kind']) =>
  page.getByLabel('2D 户型画布').locator('g[data-structure=' + kind + ']')
const field = (page: Page, name: string) => page.getByRole('dialog').getByLabel(name + '（厘米）')

async function save(page: Page) {
  await button(page, '保存户型').click()
  await expect(page.getByText('已保存', { exact: true })).toBeVisible()
  return (await read(page)).levels.filter(l => l.id.startsWith('test-link-'))
}

// Append independent storeys so an existing ground-floor layout need never be replaced.
const test = base.extend<{ floors: Level[] }>({
  floors: async ({ page }, use) => {
    const { request } = page
    const { setup_required } = await (await request.get('/api/auth/session')).json()
    await request.post('/api/auth/' + (setup_required ? 'setup' : 'login'), {
      ...write, data: { username: '本地管理员', password: process.env.SMART_HOME_E2E_PASSWORD },
    })
    const before = await read(page)
    const top = Math.max(...before.levels.map(l => l.elevation))
    const floors: Level[] = [], errors: string[] = []
    page.on('pageerror', e => errors.push(e.message))
    try {
      for (const name of ['下厅', '中厅', '上厅']) {
        const room = await request.post('/api/rooms', { ...write, data: { name: '跨层' + name, kind: 'living' } })
        const n = floors.length + 1
        floors.push({ id: 'test-link-' + n, name, elevation: top + n * 300,
          rooms: [roomAt((await room.json()).id, -120, 80, 800, 600)] })
      }
      await request.put(api, { ...write, data: { revision: before.revision, levels: [...before.levels, ...floors] } })
      await page.goto('/')
      await button(page, '户型设计').click()
      await button(page, '切换到 下厅').click()
      await use(floors)
      expect(errors).toEqual([])
    } finally {
      // The API protects both connected rooms and occupied levels from deletion.
      const current = await read(page)
      const extra = current.levels.filter(l => floors.some(f => f.id === l.id))
      const removed = extra.flatMap(l => l.structures?.map(s => s.id) ?? [])
      if (removed.length) await request.put(api, { ...write, data: {
        revision: current.revision, levels: [...before.levels, ...extra.map(l => ({ ...l, structures: [] }))],
        removed_structure_ids: removed,
      } })
      for (const l of floors) await request.delete('/api/rooms/' + l.rooms[0].room_id, write)
      if (extra.length) await request.put(api, { ...write, data: {
        revision: (await read(page)).revision, levels: before.levels, removed_level_ids: extra.map(l => l.id),
      } })
      expect((await read(page)).levels).toEqual(before.levels)
    }
  },
})

test.describe('楼梯与楼板', () => {
  test.use({ viewport: { width: 1420, height: 1160 } })
  test.setTimeout(60000)

  test('直跑楼梯可从上下两端编辑、撤销、保存重开和移除', async ({ page, floors }) => {
    const click = (name: string) => button(page, name).click()
    const stairs = symbol(page, 'stairs')
    await click('跨层结构')
    await expect(page.getByLabel('下层房间')).toHaveValue(floors[0].rooms[0].room_id)
    await expect(page.getByLabel('上层房间')).toHaveValue(floors[1].rooms[0].room_id)
    await click('向右上楼')
    await field(page, '距左墙').fill('10')
    await expect(page.getByRole('alert')).toContainText('落脚区')
    await expect(button(page, '添加结构')).toBeDisabled()
    await click('自动找位置')
    await click('添加结构')
    await expect(stairs).toBeVisible()
    await click('撤销')
    await expect(stairs).toHaveCount(0)
    await click('重做')
    const [first] = await save(page)
    const id = first.structures![0].id
    await click('切换到 中厅')
    await stairs.click()
    await click('向下上楼')
    await field(page, '进深').fill('239')
    await expect(page.getByRole('alert')).toContainText('240 厘米')
    await field(page, '进深').fill('320')
    await click('自动找位置')
    await expect(button(page, '向下上楼')).toHaveAttribute('aria-pressed', 'true')
    await expect(field(page, '进深')).toHaveValue('320')
    await field(page, '距左墙').fill('200')
    await field(page, '距上墙').fill('120')
    await field(page, '进深').fill('321')
    await click('向右上楼')
    await click('向下上楼')
    await expect(field(page, '距左墙')).toHaveValue('200')
    await expect(field(page, '距上墙')).toHaveValue('120')
    await expect(field(page, '进深')).toHaveValue('321')
    await field(page, '进深').fill('320')
    await page.screenshot({ path: 'test-results/structures-stairs.png' })
    await click('应用修改')
    const [lower, middle] = await save(page)
    expect(lower.structures).toMatchObject([{ id, kind: 'stairs', direction: 'south', depth: 320,
      upper_level_id: middle.id, x: 80, y: 200 }])
    expect(middle.structures).toBeUndefined()
    await page.reload()
    await click('户型设计')
    await click('切换到 下厅')
    await stairs.click()
    await expect(button(page, '向下上楼')).toHaveAttribute('aria-pressed', 'true')
    await expect(field(page, '距左墙')).toHaveValue('200')
    await click('移除结构')
    await expect(stairs).toHaveCount(0)
    expect((await save(page))[0].structures).toBeUndefined()
    await click('撤销')
    expect((await save(page))[0]).toEqual(lower)
  })

  test('开洞后阻止房间移出、换层、标高不足及插入夹层，整栋视图保留两端房间', async ({ page, floors }) => {
    const click = (name: string) => button(page, name).click()
    await click('跨层结构')
    await click('楼板开洞')
    await click('添加结构')
    await expect(symbol(page, 'opening')).toBeVisible()
    const saved = await save(page)
    expect(saved[0].structures).toMatchObject([{ kind: 'opening', upper_level_id: floors[1].id }])
    await click('移出图纸')
    await expect(page.getByRole('alert')).toContainText('跨层结构')
    await click('关闭提示')
    await click('切换到 中厅')
    await expect(symbol(page, 'opening')).toBeVisible()
    await page.getByLabel('移动房间到楼层').selectOption(floors[2].id)
    await expect(page.getByRole('alert')).toContainText('跨层结构')
    await click('关闭提示')
    await click('楼层设置')
    await page.getByLabel('楼面标高（米）').fill(String((floors[0].elevation + 290) / 100))
    await click('保存设置')
    await expect(page.getByRole('alert')).toContainText('楼面高差')
    await click('取消')
    await click('新增楼层')
    await page.getByLabel('楼面标高（米）').fill(String((floors[0].elevation + 150) / 100))
    await click('创建楼层')
    await expect(page.getByRole('alert')).toContainText('紧邻')
    await click('取消')
    await expect(button(page, '保存户型')).toBeDisabled()
    await click('进入 3D 家庭控制灯光')
    await click('立体分层')
    await expect(page.getByRole('img', { name: '3D 户型预览' }).locator('canvas, svg')).toBeVisible()
    await click('分层展开')
    await expect(button(page, '分层展开')).toHaveAttribute('aria-pressed', 'true')
    for (const floor of floors.slice(0, 2)) {
      await expect(button(page, '查看跨层' + floor.name + '的设备')).toBeVisible()
    }
    await page.screenshot({ path: 'test-results/structures-building.png', fullPage: true })
  })
})

test.describe('手机上的连续挑空', () => {
  test.use({ hasTouch: true, viewport: { width: 360, height: 844 } })
  test('触屏设置挑空，自动续接上一段并阻止错位重叠', async ({ page, floors }) => {
    test.setTimeout(60000)
    const tap = (name: string) => button(page, name).tap()
    await tap('跨层结构')
    await tap('挑空')
    await field(page, '宽度').fill('99')
    await expect(page.getByRole('alert')).toContainText('至少为 1 米')
    await expect(button(page, '添加结构')).toBeDisabled()
    await field(page, '宽度').fill('180')
    await field(page, '距左墙').fill('160')
    await tap('添加结构')
    await tap('切换到 中厅')
    await tap('跨层结构')
    await tap('挑空')
    await expect(page.getByLabel('连接楼层')).toHaveValue(floors[2].id)
    await expect(field(page, '宽度')).toHaveValue('180')
    await expect(field(page, '距左墙')).toHaveValue('160')
    await field(page, '距左墙').fill('161')
    await expect(page.getByRole('alert')).toContainText('结构之间')
    await expect(button(page, '添加结构')).toBeDisabled()
    await tap('自动找位置')
    const dialog = page.getByRole('dialog', { name: '跨层结构' })
    await expect(dialog).toBeVisible()
    expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
    await page.screenshot({ path: 'test-results/structures-mobile.png' })
    await tap('添加结构')
    await expect(symbol(page, 'void')).toHaveCount(2)
    const [lower, middle] = await save(page)
    const { x, y, width, depth } = lower.structures![0]
    expect(middle.structures).toMatchObject([{ kind: 'void', x, y, width, depth, upper_level_id: floors[2].id }])
    await tap('切换到 上厅')
    await expect(symbol(page, 'void')).toHaveCount(1)
  })
})
