import { test, expect } from '@playwright/test'
import { area, roomAt, validate, type PlanRoom } from '../src/plan'
import { drawWall } from '../src/wallDrawing'

test('折墙和半截墙连续绘制，贯穿多个房间时一次识别各个闭合区域', () => {
  let count = 0
  let rooms: PlanRoom[] = [roomAt('hall', 0, 0, 900, 600)]
  function stroke(x: number, y: number, u: number, v: number) {
    rooms = drawWall(rooms, { x, y }, { x: u, y: v }, () => 'zone' + ++count)
    expect(validate(rooms)).toBe('')
    expect(rooms.reduce((sum, r) => sum + area(r), 0)).toBe(54)
  }
  stroke(300, 0, 300, 200)
  expect(rooms[0].partitions).toHaveLength(1)
  stroke(300, 200, 450, 200)
  expect(rooms).toHaveLength(1)
  stroke(450, 200, 450, 600)
  expect(rooms.map(area).sort()).toEqual([24, 30])
  expect(rooms.some(r => r.partitions?.length)).toBe(false)
  stroke(0, 480, 900, 480)
  expect(rooms).toHaveLength(4)
  expect(rooms.filter(r => r.depth === 120)).toHaveLength(2)
})

test('丁字墙一笔穿过未闭合的支线，余段产生的房间没有丢失', () => {
  let count = 0
  const issue = () => 'zone-' + (++count)
  let layout = [roomAt('hall', 75, 50, 800, 600)]
  layout = drawWall(layout, { x: 425, y: 50 }, { x: 425, y: 500 }, issue)
  layout = drawWall(layout, { x: 10, y: 350 }, { x: 900, y: 350 }, issue)
  expect(layout.map(area).sort()).toEqual([10.5, 13.5, 24])
  expect(layout.flatMap(r => r.partitions ?? [])).toHaveLength(1)
  layout = drawWall(layout, { x: 425, y: 500 }, { x: 425, y: 650 }, issue)
  expect(layout.map(area).sort()).toEqual([10.5, 10.5, 13.5, 13.5])
  expect(validate(layout)).toBe('')
})

test('导入模型的点位跟随移动，删除别的家具不会把绑定挪给下一件', async () => {
  const { followModels, removeModel } = await import('../src/devicePosition')
  const room: PlanRoom = { ...roomAt('studio', 0, 0),
    items: [
      { kind: 'lamp', x: 50, y: 50, rotation: 0, binding_id: null },
      { kind: 'custom', model_id: 'fan', width: 100, depth: 60, height: 145, x: 235, y: 210, rotation: 0, binding_id: null },
    ], points: [{ x: 235, y: 210, z: 145, anchor: 'model', binding_id: 'fan.binding', item: 1 }] }
  const raised = followModels({ ...room, height: 320, points: [
    { x: 115, y: 220, z: 280, anchor: 'ceiling', binding_id: 'light.ceiling' },
    { x: 115, y: 0, z: 230, anchor: 'wall', binding_id: 'light.wall' },
  ] })
  expect(raised.points?.map(p => p.z)).toEqual([320, 230])
  const moved = followModels({ ...room, items: room.items.map(it => ({ ...it, x: it.x + 35, y: it.y + 25 })) })
  expect(moved.points?.[0]).toMatchObject({ x: 270, y: 235, z: 145 })
  const deleted = removeModel(moved, 0)
  expect(deleted.points?.[0]).toMatchObject({ item: 0, binding_id: 'fan.binding' })
  expect(removeModel(deleted, 0).points).toEqual([])
  expect(room.points?.[0]).toMatchObject({ x: 235, y: 210, item: 1 })
})

test('布置时虚线不能挂设备，外墙、半截墙和地面可分别定位', async () => {
  const { floorPosition } = await import('../src/devicePosition')
  const a = roomAt('a', 100, 150, 300, 300)
  const b = roomAt('b', 400, 150, 300, 300)
  a.open_sides = ['b']
  b.open_sides = ['a']
  a.partitions = [{ a: { x: 180, y: 0 }, b: { x: 180, y: 100 } }]
  expect(floorPosition([a,b], { x: 399, y: 230 }, 'wall')?.location.x).not.toBe(300)
  expect(floorPosition([a,b], { x: 272, y: 213 }, 'wall')?.location).toMatchObject({ x: 180, y: 63, z: 150 })
  expect(floorPosition([a,b], { x: 101, y: 210 }, 'wall')?.location).toMatchObject({ x: 0, y: 60 })
  expect(floorPosition([a,b], { x: 272, y: 213 }, 'floor')?.location).toMatchObject({ x: 172, y: 63, z: 0 })
  expect(floorPosition([a,b], { x: 280, y: 120 }, 'ceiling')).toBeUndefined()
})

test('独立闭合的卫生间可单独命名，外侧两片保持相通，四面墙均为实墙', async () => {
  const { sharedWalls } = await import('../src/floorTopology')
  let serial = 0
  let plan: PlanRoom[] = [roomAt('outer', 0, 0, 800, 600)]
  const corners = [[260, 180], [460, 180], [460, 360], [260, 360], [260, 180]]
  for (let i = 1; i < corners.length; i++) {
    const [x, y] = corners[i - 1], [u, v] = corners[i]
    plan = drawWall(plan, { x, y }, { x: u, y: v }, () => 'zone-' + (++serial))
    expect(validate(plan)).toBe('')
  }
  const bath = plan.find(r => r.x === 260 && r.y === 180)
  expect(bath).toMatchObject({ width: 200, depth: 180 })
  expect(bath?.open_sides?.length ?? 0).toBe(0)
  const walls = sharedWalls(plan)
  expect(walls.filter(s => s.virtual)).toHaveLength(2)
  expect(walls.filter(s => !s.virtual)).toHaveLength(4)
  expect(plan.flatMap(r => r.partitions ?? [])).toEqual([])
  expect(plan.reduce((sum, room) => sum + area(room), 0)).toBe(48)
})

test('共墙另一侧有窗，壁挂设备只可放在窗台以下或窗框上方', async () => {
  const { mountableWall } = await import('../src/plan')
  const a = roomAt('a', 0, 0, 500, 400), b = roomAt('b', 500, 0, 400, 400)
  b.openings = [{ kind: 'window', wall: 'west' }]
  const canHang = (z: number) => mountableWall(a, { x: 500, y: 200, z }, [a, b])
  expect(canHang(40)).toBe(true)
  expect(canHang(150)).toBe(false)
  expect(canHang(222)).toBe(true)
  const { roomPosition } = await import('../src/devicePosition')
  a.openings = [{ kind: 'window', wall: 'north' }]
  const suggestion = roomPosition([a, b], a, 'wall')
  expect(suggestion?.location.z).toBe(150)
  expect(mountableWall(a, suggestion!.location, [a, b])).toBe(true)
})
