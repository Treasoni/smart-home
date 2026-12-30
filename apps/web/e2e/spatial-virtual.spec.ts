import { expect, test } from '@playwright/test'
import { adjustItem } from '../src/alignment'
import { edges, fits, itemPlacement, placeItem, placeOpening, polygonRoom, resizeFixed, roomAt, solidEdges,
  validate, validateSharedOpenings, type Item, type Level, type Opening, type PlanRoom } from '../src/plan'
import { reservedAreas, structureError } from '../src/structures'
import { openingHeight, openingWidth, sillHeight, sweeps } from '../src/swing'
import { wallContacts, wallSections, type Perimeter } from '../src/wallSpans'
import { loginAdmin } from './homeSession'

const lamp: Item = { kind: 'lamp', x: 300, y: 110, rotation: 0, binding_id: 'lamp-binding' }
const passage: Opening = { kind: 'passage', wall: 'east' }
const scene = (rooms: PlanRoom[]): Perimeter[] => rooms.map((room, rank) => ({ room, edges: edges(room), rank }))
function pair(virtual = true) {
  const a = roomAt('a', -300, -50, 300, 300), b = roomAt('b', 0, -50, 300, 300)
  if (virtual) { a.open_sides = ['b']; b.open_sides = ['a'] }
  return [a, b]
}

test('开放门洞从两侧贯通，反向投影后仍保留开口间距，不产生门扇', () => {
  const [a, b] = pair(false)
  const edge = edges(a)[1]
  expect([openingWidth(passage), openingHeight(passage), sillHeight(passage)]).toEqual([90, 210, 0])
  expect(sweeps(edge, passage)).toHaveLength(0)
  for (const data of [{ width: 49 }, { height: 99 }, { sill: 0 }, { door_type: 'single' },
    { hinge: 'start' }, { direction: 'in' }, { slide: 'end' }] as const) {
    expect(validate([{ ...a, openings: [{ ...passage, ...data }] }])).toBeTruthy()
  }
  a.openings = [{ ...passage, offset: 90, width: 80 }]
  const plan = scene([a, b])
  const near = wallSections(plan[0], edge, plan)
  const far = wallSections(plan[1], edges(b)[3], plan)
  expect(near.doors).toHaveLength(0)
  expect(far.doors).toHaveLength(0)
  expect(near.sections.find(s => s.gap)).toMatchObject({ from: 50, to: 130, shared: true })
  expect(far.sections.find(s => s.gap)).toMatchObject({ from: 170, to: 250, shared: true })
  for (const face of plan) {
    const contact = wallContacts(face, face.edges.map(side => wallSections(face, side, plan)))
    expect(contact?.reduce((total, part) => total + part.length, 0)).toBe(1200 - 80)
  }
  b.openings = [{ wall: 'west', kind: 'window', width: 80, offset: 120 }]
  expect(validate([a, b])).toBe('')
  b.openings[0].offset = 121
  expect(validateSharedOpenings([a, b])).toContain('10 厘米')
  b.openings[0].offset = 210
  expect(validate([b, a])).toContain('共墙')
})

test('T 形交界只移除指定一段墙，查看单墙及自动找门位也遵循同一边界', () => {
  const [a, b] = pair()
  a.depth = 400
  b.depth = 200
  const c = roomAt('c', 0, 150, 300, 200)
  const rooms = [a, b, c], plan = scene(rooms)
  const east = edges(a)[1]
  expect(validate(rooms)).toBe('')
  expect(validateSharedOpenings([{ ...a, open_sides: ['b', 'b'] }, b])).toContain('重复')
  expect(validateSharedOpenings([a, { ...b, open_sides: [] }])).toContain('双向')
  expect(validateSharedOpenings([a, { ...b, y: 350 }])).toContain('共用')
  const solid = [{ from: 200, to: 400 }]
  expect(wallSections(plan[0], east, plan).solid).toEqual(solid)
  expect(wallSections(plan[1], edges(b)[3], plan).sections).toHaveLength(0)
  const walls = wallContacts(plan[1], plan[1].edges.map(side => wallSections(plan[1], side, plan)))
  expect(walls?.map(w => w.wall)).toEqual(['north', 'east', 'south'])
  plan[0].inspectingWall = 'east'
  expect(wallSections(plan[0], east, plan).sections).toMatchObject(solid)
  expect(solidEdges(a, rooms).find(e => e.wall === 'east')).toMatchObject({ a: { y: 200 }, length: 200 })
  expect(placeOpening(a, east, passage, rooms)).toEqual({ ...passage, offset: 245 })
  expect(placeOpening(b, edges(b)[3], 'door', rooms)).toBeUndefined()
  a.openings = [passage]
  expect(validate(rooms)).toContain('虚线')
  delete a.open_sides
  delete b.open_sides
  expect(validate(rooms)).toContain('同一段共墙')
})

test('斜向共墙允许门洞跨同一邻居的共线顶点，虚线两边的实体墙均消失', () => {
  const [a, b] = pair(false)
  const left = polygonRoom(a, [{ x: 0, y: 0 }, { x: 400, y: 0 }, { x: 0, y: 300 }])
  const right = polygonRoom(b, [{ x: 400, y: 0 }, { x: 400, y: 300 }, { x: 0, y: 300 }, { x: 200, y: 150 }])
  left.openings = [{ ...passage, wall: 1 }]
  expect(validate([left, right])).toBe('')
  const plan = scene([left, right])
  const widths = (parts: ReturnType<typeof wallSections>[]) =>
    parts.flatMap(p => p.sections).reduce((n, s) => s.gap ? n + s.to - s.from : n, 0)
  for (const face of plan) expect(widths(face.edges.map(e => wallSections(face, e, plan)))).toBeCloseTo(90)
  left.openings = []
  left.open_sides = ['b']
  right.open_sides = ['a']
  left.items = [{ ...lamp, x: 200, y: 150, rotation: 37 }]
  expect(validate([left, right])).toBe('')
  for (const r of [left, right]) expect(solidEdges(r, [left, right])).toHaveLength(2)
  left.items[0].x++
  expect(validate([left, right])).toContain('中心')
})

test('家具可拖过虚线，中心保留在原分区，跨区重叠和穿过相邻实体墙会被拒绝', () => {
  const [a, b] = pair()
  const table: Item = { kind: 'table', x: 210, y: 110, width: 120, depth: 60, rotation: 0, binding_id: null }
  a.items = [table]
  const drag = adjustItem(a, 0, table, { x: 60, y: 0 }, 1, true, [a, b])
  expect(drag.item.x).toBe(270)
  expect(drag.label ?? '').not.toContain('贴墙')
  a.items = [drag.item]
  b.items = [{ ...lamp, x: 50 }]
  expect(validate([a, b])).toBe('')
  expect(itemPlacement(a, 0, [a, b])(drag.item)).toBe(true)
  expect(fits(a, drag.item, [a, b])).toBe(true)
  b.items[0].x--
  expect(validate([a, b])).toContain('重叠')
  expect(itemPlacement(a, 0, [a, b])(drag.item)).toBe(false)
  b.items = []
  a.items = []
  expect(placeItem(a, lamp, [a, b])).toEqual(lamp)
  a.items = [{ ...lamp, x: 301 }]
  expect(validate([a, b])).toContain('中心')
  a.items = [{ ...table, x: 300, y: 150, width: 600 }]
  expect(validate([a, b])).toBe('')
  a.items[0].width = 601
  expect(validate([a, b])).toContain('实体墙')
  a.items = [{ ...table, x: 290, y: 150, rotation: 30 }]
  b.depth = 150
  expect(validate([a, b])).toContain('实体墙')
})

test('门扇可以跨虚线，仍会碰到邻居的灯具、另一扇门及改回的实体隔墙', () => {
  const [a, b] = pair()
  a.width = 150
  a.x = -150
  a.openings = [{ kind: 'door', wall: 'west', width: 200 }]
  expect(validate([a, b])).toBe('')
  b.items = [{ ...lamp, x: 20, y: 210 }]
  expect(validate([a, b])).toContain('相邻房间的落地灯')
  expect(itemPlacement(b, -1, [a, b])(b.items[0])).toBe(false)
  b.items = []
  b.openings = [{ kind: 'door', wall: 'south', width: 100, offset: 240 }]
  expect(validate([a, b])).toContain('门扇')
  b.openings = []
  delete a.open_sides
  delete b.open_sides
  expect(validate([a, b])).toContain('墙体')
})

test('移动西北墙保持家具的世界坐标、旋转及灯具绑定，碰撞结果交由编辑器回退', () => {
  const room = roomAt('a', -500, 60)
  room.items = [{ ...lamp, x: 100, y: 100, rotation: 90 }]
  const moved = resizeFixed(room, { x: -420, y: 140, width: 320, depth: 220 })
  expect(moved.items).toEqual([{ ...room.items[0], x: 20, y: 20 }])
  expect(validate([moved])).toBe('')
  const conflict = resizeFixed(moved, { x: -419, width: 319 })
  expect(conflict.items[0].x + conflict.x).toBe(-400)
  expect(validate([conflict])).toContain('家具')
  expect(moved.items[0].x).toBe(20)
})

test('楼板洞口也会避让隔着虚线伸入的家具和门扇', () => {
  const [a, b] = pair()
  const levels: Level[] = [
    { id: 'ground', name: '1F', elevation: 0, rooms: [roomAt('c', 0, -50)], structures: [{
      id: 'hole', kind: 'opening', lower_room_id: 'c', upper_room_id: 'b', upper_level_id: 'upper',
      x: 12, y: 120, width: 50, depth: 60,
    }] },
    { id: 'upper', name: '2F', elevation: 300, rooms: [a, b] },
  ]
  expect(structureError(levels)).toBe('')
  const item = { ...lamp, y: 200 }
  expect(placeItem(a, item, [a, b], reservedAreas(levels, a))).not.toEqual(item)
  a.items = [item]
  expect(structureError(levels)).toContain('与家具重叠')
  a.items = []
  a.x = -150
  a.width = 150
  a.openings = [{ kind: 'door', wall: 'west', width: 200 }]
  expect(structureError(levels)).toContain('门扇')
})

test('3D 家庭 SVG 备用图按共墙、开放门洞、房门、无墙分区生成不同几何', async ({ page }) => {
  test.setTimeout(45000)
  await loginAdmin(page)
  await page.addInitScript(() => { HTMLCanvasElement.prototype.getContext = () => null })
  const errors: string[] = []
  page.on('pageerror', e => errors.push(e.message))
  const [a, b] = pair(false)
  await page.route('**/api/rooms', route => route.fulfill({ json: [
    { id: 'a', name: '客厅', kind: 'living', area: null }, { id: 'b', name: '餐厅', kind: 'dining', area: null },
  ] }))
  await page.route('**/api/room-devices?*', route => route.fulfill({ json: {} }))
  await page.route('**/api/floor-plan?version=3', route => route.fulfill({ json: {
    revision: 1, converted: true, levels: [{ id: 'ground', name: '1F', elevation: 0, rooms: [a, b] }],
  } }))
  const view = page.getByRole('img', { name: '3D 户型预览' }).locator('svg')
  async function triangles() {
    await page.goto('/')
    await page.getByRole('button', { name: '详细视图', exact: true }).click()
    await expect(view).toBeVisible()
    await expect(view.locator('path').first()).toBeAttached()
    // SVGRenderer batches adjacent triangles with matching styles into a single path.
    return view.locator('path').evaluateAll(paths =>
      paths.reduce((sum, p) => sum + (p.getAttribute('d')?.match(/M/g)?.length ?? 0), 0))
  }
  const solid = await triangles()
  a.openings = [passage]
  const gap = await triangles()
  a.openings = [{ wall: 'east', kind: 'door' }]
  const door = await triangles()
  a.openings = []
  a.open_sides = ['b']
  b.open_sides = ['a']
  const virtual = await triangles()
  expect(virtual).toBeLessThan(solid)
  expect(solid).toBeLessThan(gap)
  expect(gap).toBeLessThan(door)
  expect(errors).toEqual([])
})
