import { expect, test } from '@playwright/test'
import { polygonRoom, roomAt, type Level, type Structure } from '../src/plan'
import { findStructure, footprintFor, reservedAreas, structureError } from '../src/structures'

const stairs: Structure = {
  id: 'one', kind: 'stairs', upper_level_id: 'upper', lower_room_id: 'a', upper_room_id: 'b',
  x: 60, y: 100, width: 240, depth: 90, direction: 'east',
}
const opening: Structure = {
  id: 'cut', kind: 'opening', upper_level_id: 'upper', lower_room_id: 'a', upper_room_id: 'b',
  x: 50, y: 60, width: 100, depth: 100,
}
function floor(id: string, elevation: number, room: string, ...structures: Structure[]): Level {
  return { id, name: id, elevation, rooms: [roomAt(room, 0, 0)], structures }
}

test('楼梯沿指定方向上行，起点与终点各自保留落脚区，成员坐标按本层平移', () => {
  expect(footprintFor(stairs, false)).toEqual({ x: 10, y: 100, width: 290, depth: 90 })
  expect(footprintFor(stairs, true)).toEqual({ x: 60, y: 100, width: 290, depth: 90 })
  expect(footprintFor({ ...stairs, direction: 'west' }, true)).toEqual(footprintFor(stairs, false))
  expect(footprintFor({ ...stairs, direction: 'south' }, false)).toEqual({ x: 60, y: 50, width: 240, depth: 140 })
  expect(footprintFor({ ...stairs, direction: 'north', upper_x: 300, upper_y: 200 }, true))
    .toEqual({ x: 300, y: 150, width: 240, depth: 140 })
  const low = floor('ground', 0, 'a', stairs), high = floor('upper', 300, 'b')
  expect(structureError([high, low])).toBe('')
  expect(structureError([{ ...low, structures: [{ ...stairs, x: 59 }] }, high])).toContain('落脚区')
  expect(structureError([low, { ...high, elevation: 301 }])).toContain('241')
  expect(structureError([low, { ...high, elevation: 294 }])).toContain('楼面高差')
  expect(structureError([low, { ...high, elevation: 601 }])).toContain('楼面高差')
  expect(structureError([low, { ...high, rooms: [] }])).toContain('房间')
  expect(structureError([low, floor('new', 100, 'c'), high])).toContain('紧邻')
  expect(structureError([low])).toContain('紧邻')
})

test('凹角穿过开洞时即使四角都在房内也不可用，家具可放在挑空下方', () => {
  const low = floor('ground', 0, 'a', opening), high = floor('upper', 300, 'b')
  high.rooms[0] = polygonRoom(high.rooms[0], [
    [0, 0], [90, 0], [90, 100], [110, 100], [110, 0], [400, 0], [400, 300], [0, 300],
  ].map(([x, y]) => ({ x, y })))
  expect(structureError([low, high])).toContain('洞口')
  const recommended = findStructure([low, high].map(l => ({ ...l, structures: [] })), 'ground', 'a', 'b', 'void')!
  expect(recommended.kind).toBe('void')
  low.structures = [recommended]
  const item = { kind: 'lamp' as const, rotation: 43, binding_id: null,
    x: recommended.x + 50, y: recommended.y + 50 }
  low.rooms[0].items.push(item)
  expect(structureError([low, high])).toBe('')
  expect(reservedAreas([low, high], low.rooms[0])).toEqual([])
  expect(reservedAreas([low, high], high.rooms[0])).toHaveLength(1)
  high.rooms[0].items.push(item)
  expect(structureError([low, high])).toContain('家具')
})

test('家具与门扇检查覆盖两端落脚区、相邻房间外开门和上层洞口', () => {
  const low = floor('ground', 0, 'a', stairs), high = floor('upper', 300, 'b')
  const levels = [low, high]
  const lamp = { kind: 'lamp' as const, x: 30, y: 145, binding_id: null, rotation: 0 }
  low.rooms[0].items.push(lamp)
  expect(structureError(levels)).toContain('家具')
  low.rooms[0].items = []
  high.rooms[0].items.push({ ...lamp, x: 370 })
  expect(structureError(levels)).toBe('')
  high.rooms[0].items[0].rotation = 45
  expect(structureError(levels)).toContain('家具')
  high.rooms[0].items = []
  const neighbor = roomAt('neighbor', 400, 0)
  neighbor.openings.push({ kind: 'door', wall: 'west', direction: 'out' })
  high.rooms.push(neighbor)
  expect(structureError(levels)).toContain('门扇')
  neighbor.openings[0].door_type = 'sliding'
  expect(structureError(levels)).toBe('')
  low.structures = [opening]
  high.rooms[0].openings = [{ kind: 'door', wall: 'north', offset: 100 }]
  expect(structureError(levels)).toContain('门扇')
})

test('相邻层挑空可精确贯通，其他同层结构需保留间距', () => {
  const shaft: Structure = { ...opening, kind: 'void' }
  const low = floor('ground', 0, 'a', shaft), middle = floor('upper', 300, 'b'), top = floor('top', 600, 'c')
  const levels = [top, low, middle]
  const next = findStructure(levels, 'upper', 'b', 'c', 'void')!
  expect(next).toMatchObject({ x: shaft.x, y: shaft.y, width: shaft.width, depth: shaft.depth })
  middle.structures = [next]
  expect(structureError(levels)).toBe('')
  middle.structures = [{ ...next, x: 51 }]
  expect(structureError(levels)).toContain('结构之间')
  middle.structures = [{ ...next, kind: 'opening' }]
  expect(structureError(levels)).toContain('结构之间')
  middle.structures = [{ ...next, x: 159 }]
  expect(structureError(levels)).toContain('结构之间')
  middle.structures = [{ ...next, x: 160 }]
  expect(structureError(levels)).toBe('')
  middle.structures = [{ ...next, x: 160, id: shaft.id }]
  expect(structureError(levels)).toContain('编号')
})

test('自动选址可找到偏移后的最小可用位置，方向不适合时不更改图纸', () => {
  const low = floor('basement', -300, 'a'), high = floor('upper', 0, 'b')
  low.rooms = [roomAt('a', -213, -207, 310, 150)]
  high.rooms = [roomAt('b', -163, -147, 310, 150)]
  const levels = [low, high]
  const before = structuredClone(levels)
  expect(findStructure(levels, 'basement', 'a', 'b', 'stairs', 'west')).toBeUndefined()
  const s = findStructure(levels, 'basement', 'a', 'b', 'stairs')!
  expect(s).toMatchObject({ x: -153, y: -137, width: 240, depth: 70, direction: 'east' })
  expect(levels).toEqual(before)
  low.structures = [s]
  expect(structureError(levels)).toBe('')
  expect(reservedAreas(levels, high.rooms[0])[0]).toMatchObject({ x: 155, y: 45, width: 290, depth: 70 })
  expect(findStructure(levels, 'basement', 'a', 'b', 'opening')).toBeUndefined()
})

test('结构数量全屋共享，尺寸和方向须符合各自类型', () => {
  const low = floor('ground', 0, 'a'), high = floor('upper', 300, 'b')
  const issue = (s: Structure) => structureError([{ ...low, structures: [s] }, high])
  expect(issue({ ...stairs, direction: undefined })).toContain('方向')
  expect(issue({ ...stairs, depth: 69 })).toContain('净宽')
  expect(issue({ ...opening, direction: 'west' })).toContain('方向')
  expect(issue({ ...opening, width: 29 })).toContain('整数厘米')
  expect(issue({ ...opening, kind: 'void', depth: 99 })).toContain('挑空')
  expect(issue({ ...opening, y: 10.5 })).toContain('整数厘米')
  low.rooms[0].depth = high.rooms[0].depth = 400
  low.structures = Array.from({ length: 64 }, (_, i) => ({
    ...opening, id: 'slot-' + i, x: 10 + i % 8 * 40, y: 10 + Math.floor(i / 8) * 40, width: 30, depth: 30,
  }))
  expect(structureError([low, high])).toBe('')
  expect(findStructure([low, high], 'ground', 'a', 'b', 'opening')).toBeUndefined()
  low.structures.push({ ...opening, x: 330, width: 30 })
  expect(structureError([low, high])).toContain('64')
  // A default candidate may overlap an existing cut. Moving it cannot solve the cap.
  low.structures[64] = { ...low.structures[0], id: 'slot-64' }
  expect(structureError([low, high])).toContain('64')
})
