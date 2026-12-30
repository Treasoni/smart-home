import { expect, test } from '@playwright/test'
import { alignGap, conversionIssues, moveSharedWall, normalizeOpenings, setVirtual, sharedWalls, splitRoom } from '../src/floorTopology'
import { area, polygonRoom, roomAt, validate, worldPoints, type PlanRoom } from '../src/plan'
import { boundaryError, nearestSegment } from '../src/floorEditing'
import { applyFinish, wallFinish } from '../src/surfaces'

const p = (x: number, y: number) => ({ x, y })
const blank = () => roomAt('living', 0, 0, 700, 600)
function sample(virtual = false) {
  const rooms = splitRoom([blank()], 'living', p(400, 80), p(400, 560), 'dining', virtual)
  return splitRoom(rooms, 'dining', p(690, 300), p(450, 300), 'bed', false)
}
const total = (rooms: PlanRoom[]) => rooms.reduce((sum, room) => sum + area(room), 0)

test('从一张外框划出三间，反向拖动同样延伸到边界，交点分开两段共墙', () => {
  const rooms = sample()
  expect(rooms.map(r => [r.room_id, r.x, r.y, area(r)])).toEqual([
    ['living', 0, 0, 24], ['dining', 400, 0, 9], ['bed', 400, 300, 9],
  ])
  expect(rooms.every(r => !r.vertices)).toBeTruthy()
  expect(validate(rooms)).toBe('')
  const shared = sharedWalls(rooms)
  expect(shared).toHaveLength(3)
  expect(shared.map(s => [s.a, s.b])).toEqual([
    [p(400, 0), p(400, 300)], [p(400, 300), p(400, 600)], [p(700, 300), p(400, 300)],
  ])
  expect(sharedWalls([rooms[1], roomAt('corner', 700, 300)])).toEqual([])
})

test('移动整条竖墙联动两段开口和横墙，门、家具、灯和绑定均保留', () => {
  const rooms = sample()
  rooms[0].openings = [{ wall: 'east', kind: 'door', offset: 150 }]
  rooms[2].openings = [{ wall: 'west', kind: 'passage', width: 90 }]
  rooms[1].items = [{ kind: 'lamp', x: 190, y: 200, rotation: 0, binding_id: 'light-dining' }]
  const before = structuredClone(rooms)
  const moved = moveSharedWall(rooms, sharedWalls(rooms)[1], p(-30, 23))
  expect(rooms).toEqual(before)
  expect(validate(moved)).toEqual('')
  expect(total(moved)).toBe(42)
  expect(moved.map(r => [r.x, r.y, r.width, r.depth])).toEqual([
    [0, 0, 370, 600], [370, 0, 330, 300], [370, 300, 330, 300],
  ])
  expect(moved[1].items).toEqual([{ ...rooms[1].items[0], x: 220 }])
  expect(sharedWalls(moved).map(w => w.openings)).toEqual([
    [{ room_id: 'living', index: 0 }], [{ room_id: 'bed', index: 0 }], [],
  ])
  expect(moveSharedWall(moved, sharedWalls(moved)[0], p(30, 0))).toEqual(before)
})

test('墙线压到沙发时保留原坐标，由同一个布局校验拒绝草稿', () => {
  const rooms = sample()
  rooms[0].items = [{ kind: 'sofa', x: 285, y: 300, rotation: 0, binding_id: null }]
  expect(validate(rooms)).toEqual('')
  const proposed = moveSharedWall(rooms, sharedWalls(rooms)[0], p(-30, 0))
  expect(proposed[0].items[0].x).toBe(285)
  expect(validate(proposed)).toBeTruthy()
  expect(rooms[0].width).toBe(400)
})

test('一次移动横墙越过门窗或门洞时，拒绝把餐厅开口改接卧室', () => {
  for (const kind of ['door', 'passage', 'window'] as const) {
    const rooms = sample()
    rooms[0].openings = [
      { wall: 'north', kind: 'window', offset: 200 },
      { wall: 'east', kind, offset: 235, width: 90 },
      { wall: 'east', kind: 'door', offset: 450 },
    ]
    const before = structuredClone(rooms)
    const horizontal = sharedWalls(rooms)[2]
    expect(() => moveSharedWall(rooms, horizontal, p(0, -120))).toThrow(/相邻的房间/)
    expect(rooms).toEqual(before)
    const safe = moveSharedWall(rooms, horizontal, p(0, -10))
    expect(validate(safe)).toEqual('')
    expect(sharedWalls(safe)[0].openings).toEqual([{ room_id: 'living', index: 1 }])
    expect(sharedWalls(safe)[1].openings).toEqual([{ room_id: 'living', index: 2 }])
  }
})

test('只切换选中两室的虚线，切开原虚线邻房后同步两侧关系', () => {
  const open = sample(true)
  expect(open.map(r => r.open_sides)).toEqual([['dining', 'bed'], ['living'], ['living']])
  const solid = setVirtual(open, sharedWalls(open)[0], false)
  expect(solid.map(r => r.open_sides)).toEqual([['bed'], undefined, ['living']])
  solid[0].openings = [{ wall: 'east', kind: 'door', offset: 160 }, { wall: 'north', kind: 'window' }]
  solid[2].openings = [{ wall: 'north', kind: 'passage' }]
  const converted = setVirtual(solid, sharedWalls(solid)[0], true)
  expect(converted[0].openings).toEqual([{ wall: 'north', kind: 'window' }])
  expect(converted[2].openings).toEqual(solid[2].openings)
  expect(sharedWalls(converted).map(w => w.virtual)).toEqual([true, true, false])
})

test('旧图精确镜像的门合为一扇，单侧门不变，物理方向或尺寸冲突原样标记', () => {
  const rooms = [roomAt('a', 0, 0), roomAt('b', 400, 0)]
  rooms[0].openings = [{ wall: 'east', kind: 'door', offset: 120, hinge: 'start' }]
  expect(normalizeOpenings(rooms)).toEqual(rooms)
  rooms[1].openings = [{ wall: 'west', kind: 'door', offset: 180, hinge: 'end', direction: 'out' }]
  const before = structuredClone(rooms)
  const result = normalizeOpenings(rooms)
  expect(result[1].openings).toEqual([])
  expect(rooms).toEqual(before)
  expect(normalizeOpenings(result)).toEqual(result)
  expect(conversionIssues(rooms)).toEqual([])
  for (const change of [{ width: 100 }, { offset: 170 }, { direction: 'in' as const }, { hinge: 'start' as const }]) {
    rooms[1].openings[0] = { ...before[1].openings[0], ...change }
    expect(normalizeOpenings(rooms)).toEqual(rooms)
    expect(conversionIssues(rooms)[0].message).toContain('共墙两侧')
  }
})

test('五厘米间隙只提示，确认对齐后再形成共墙，跨两室的门不猜归属', () => {
  const rooms = [roomAt('left', -150, 70, 400, 500), roomAt('right', 255, 70)]
  rooms[1].items.push({ kind: 'table', x: 120, y: 80, rotation: 0, binding_id: null })
  const [issue] = conversionIssues(rooms)
  expect(issue.message).toContain('5 厘米')
  expect(sharedWalls(rooms)).toHaveLength(0)
  const aligned = alignGap(rooms, issue)
  expect(sharedWalls(aligned)).toHaveLength(1)
  expect(rooms[1].x).toBe(255)
  expect(aligned[1].x).toBe(250)
  expect(aligned[1].items[0].x).toBe(125)
  const crossed = sample()
  crossed[0].openings = [{ wall: 'east', kind: 'door' }]
  expect(conversionIssues(crossed)).toHaveLength(1)
  expect(sharedWalls(crossed).flatMap(w => w.openings)).toHaveLength(0)
})

test('切开有单墙材质的既有房间，门窗沿原墙固定，只在新房间调整家具局部坐标', () => {
  const room = applyFinish(blank(), 'wall', 'north', { material: 'brick' })
  room.openings = [{ wall: 'north', kind: 'window', offset: 585 }, { wall: 'west', kind: 'door' }]
  room.items = [{ kind: 'bed', x: 550, y: 200, rotation: 0, binding_id: null }]
  const cut = () => splitRoom([room], 'living', p(400, 600), p(400, 0), 'new', false)
  const [left, right] = cut()
  expect(left.openings).toEqual([{ wall: 'west', kind: 'door' }])
  expect(right.openings).toEqual([{ wall: 'north', kind: 'window', offset: 185 }])
  expect([left, right].map(r => wallFinish(r, 'north')?.material)).toEqual(['brick', 'brick'])
  expect(right.items).toEqual([{ ...room.items[0], x: 150 }])
  expect(left.items).toEqual([])
  room.items = [{ kind: 'lamp', x: 550, y: 200, rotation: 0, binding_id: 'existing' }]
  expect(cut).toThrow(/灯具/)
  room.openings[0].offset = 410
  expect(cut).toThrow(/门窗/)
})

test('斜切和逆序轮廓识别同一段墙，凹形切分只延长到所在的连续区间', () => {
  const diagonal = splitRoom([blank()], 'living', p(200, 0), p(500, 600), 'new', false)
  expect(total(diagonal)).toBe(42)
  const opposite = polygonRoom(diagonal[1], worldPoints(diagonal[1]).reverse())
  const pair = [diagonal[0], opposite]
  const [shared] = sharedWalls(pair)
  expect([shared.a, shared.b]).toEqual([p(200, 0), p(500, 600)])
  const changed = moveSharedWall(pair, shared, p(30, 0))
  expect(total(changed)).toBe(42)
  expect(sharedWalls(changed)[0].b).toEqual(p(530, 600))
  const c = polygonRoom(blank(), [p(0, 0), p(700, 0), p(700, 200), p(220, 200),
    p(220, 400), p(700, 400), p(700, 600), p(0, 600)])
  const pieces = splitRoom([c], 'living', p(400, 80), p(400, 170), 'new', false)
  expect(total(pieces)).toBe(area(c))
  expect(area(pieces[1])).toBe(6)
  expect(() => splitRoom([c], 'living', p(400, 0), p(400, 600), 'new', false)).toThrow(/连续/)
})

test('局部共边移动保留外轮廓，同一直线隔空的独立共墙不动', () => {
  const rooms = [roomAt('a', 0, 0, 400, 500), roomAt('b', 400, 0), roomAt('c', 0, 800), roomAt('d', 400, 800)]
  const moved = moveSharedWall(rooms, sharedWalls(rooms)[0], p(-30, 0))
  expect(validate(moved)).toEqual('')
  expect(total(moved)).toBe(total(rooms))
  expect(worldPoints(moved[0])).toContainEqual(p(400, 500))
  expect(moved.slice(2)).toEqual(rooms.slice(2))
})

test('邻居的同一面墙有冗余顶点，经过顶点的门洞只记一次', () => {
  const a = roomAt('a', 0, 0)
  const b = polygonRoom(roomAt('b', 400, 0), [p(400, 0), p(700, 0), p(700, 300), p(400, 300), p(400, 150)])
  a.openings = [{ wall: 'east', kind: 'passage' }]
  for (const rooms of [[a, b], [b, a]]) {
    expect(conversionIssues(rooms)).toEqual([])
    expect(sharedWalls(rooms).flatMap(w => w.openings)).toEqual([{ room_id: 'a', index: 0 }])
  }
})

test('手势斜切取整到外框上的厘米坐标，不改变总面积', () => {
  const rooms = splitRoom([blank()], 'living', p(200, 20), p(450, 550), 'new', false)
  expect(total(rooms)).toBe(42)
  expect(validate(rooms)).toEqual('')
  expect(sharedWalls(rooms)[0]).toMatchObject({ a: p(191, 0), b: p(474, 600) })
})

test('单独改异形顶点不能拆开共墙，冲突定位到家具所在墙段', () => {
  const rooms = sample()
  const walls = sharedWalls(rooms)
  const deformed = polygonRoom(rooms[0], [p(0, 0), p(370, 0), p(400, 600), p(0, 600)])
  expect(boundaryError(rooms, [deformed, ...rooms.slice(1)], walls)).toContain('共墙')
  expect(boundaryError(rooms, [{ ...rooms[0], height: 300 }, ...rooms.slice(1)], walls)).toBe('')
  expect(nearestSegment(walls, walls[0], rooms[0], p(285, 450))).toBe(walls[1])
})
