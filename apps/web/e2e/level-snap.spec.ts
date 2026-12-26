import { expect, test } from '@playwright/test'
import { snapLevelPoint, snapLevelRoom } from '../src/levelSnap'
import { polygonRoom, resize, roomAt, validate, worldPoints, type Item } from '../src/plan'

const lamp: Item = { x: 120, y: 120, kind: 'lamp', rotation: 0, binding_id: null }

test('绘制点吸附到相邻层的实际厘米坐标，未命中的轴沿用调用方网格', () => {
  const ref = roomAt('lower', -103, 47)
  const corner = snapLevelPoint({ x: -100.2, y: 49 }, { x: -100, y: 50 }, [ref], 1)
  expect(corner.value).toEqual({ x: -103, y: 47 })
  expect(corner.guides.map(g => g.roomId)).toEqual(['lower', 'lower'])
  expect(corner.guides[0].a.x).toBe(-103)
  expect(corner.guides[1].b.y).toBe(47)
  const wall = snapLevelPoint({ x: 299, y: 121 }, { x: 300, y: 117 }, [ref], 1)
  expect(wall.value).toEqual({ x: 297, y: 117 })
  expect(wall.guides).toHaveLength(1)
  const centre = snapLevelPoint({ x: 99, y: 199 }, { x: 100, y: 200 }, [ref], 1)
  expect(centre.value).toEqual({ x: 97, y: 197 })
})

test('缩放影响吸附距离，远处同轴的轮廓和无底图不干扰画点', () => {
  const ref = roomAt('lower', 0, 0)
  const draw = (x: number, y: number, unit: number) => snapLevelPoint({ x, y }, { x: 10, y: 100 }, [ref], unit)
  expect(draw(0.9, 100, .05).value.x).toBe(0)
  expect(draw(1.1, 100, .05).guides).toHaveLength(0)
  expect(draw(6, 100, .5).guides).toHaveLength(0)
  expect(draw(6, 100, 1).value.x).toBe(0)
  expect(draw(15.1, 100, 8).guides).toHaveLength(0)
  expect(draw(1, 800, 2).guides).toHaveLength(0)
  expect(snapLevelPoint({ x: 2, y: 1 }, { x: 0, y: 0 }, [], 1)).toEqual({ value: { x: 0, y: 0 }, guides: [] })
})

test('异形底图识别斜墙垂足和凹角，忽略外接框中不存在的墙角', () => {
  const triangle = polygonRoom(roomAt('lower', 0, 0), [{ x: -113, y: 7 }, { x: 287, y: 7 }, { x: -113, y: 407 }])
  const projected = snapLevelPoint({ x: 41, y: 257 }, { x: 40, y: 260 }, [triangle], 1)
  expect(projected.value).toEqual({ x: 39, y: 255 })
  expect(projected.guides).toEqual([{ a: { x: 287, y: 7 }, b: { x: -113, y: 407 }, roomId: 'lower' }])
  const room = polygonRoom(roomAt('upper', 0, 0), worldPoints(roomAt('upper', 12, 257)))
  const vertex = snapLevelRoom(room, { vertex: 0 }, { x: 29, y: 0 }, [triangle], 1, [room])
  expect(worldPoints(vertex.value)[0]).toEqual({ x: 37, y: 257 })
  expect(snapLevelPoint({ x: 285, y: 404 }, { x: 290, y: 400 }, [triangle], 1).guides).toHaveLength(0)
  const notch = polygonRoom(triangle, [{ x: 0, y: 0 }, { x: 420, y: 0 }, { x: 420, y: 137 },
    { x: 113, y: 137 }, { x: 113, y: 400 }, { x: 0, y: 400 }])
  expect(snapLevelPoint({ x: 111, y: 139 }, { x: 110, y: 140 }, [notch], 1).value).toEqual({ x: 113, y: 137 })
  expect(snapLevelPoint({ x: 212, y: 201 }, { x: 210, y: 200 }, [notch], 1).guides).toHaveLength(0)
})

test('绘制的最近候选不合法时尝试单轴，再交还网格结果', () => {
  const refs = [roomAt('ref', 13, 27)]
  const raw = { x: 15, y: 29 }, grid = { x: 20, y: 30 }
  const one = snapLevelPoint(raw, grid, refs, 1, p => p.y >= 30)
  expect(one.value).toEqual({ x: 13, y: 30 })
  expect(one.guides).toHaveLength(1)
  expect(snapLevelPoint(raw, grid, refs, 1, () => false)).toEqual({ value: grid, guides: [] })
})

test('平移保持未拖动轴不变，支持不同尺寸的房间中心对齐', () => {
  const room = roomAt('upper', 100, 100)
  const refs = [roomAt('lower', -103, 105)]
  const move = snapLevelRoom(room, undefined, { x: -199, y: 0 }, refs, 1, [room])
  expect(move.value).toMatchObject({ x: -103, y: 100 })
  expect(move.guides).toHaveLength(1)
  expect(snapLevelRoom(room, undefined, { x: 0, y: 0 }, refs, 1, [room]).value).toBe(room)
  const smaller = roomAt('smaller', 131, 111, 260, 210)
  const axial = snapLevelRoom(room, undefined, { x: -36, y: 0 }, [smaller], 1, [room])
  expect(axial.value).toMatchObject({ x: 61, y: 100 })
  const centred = snapLevelRoom(room, undefined, { x: -36, y: -29 }, [smaller], 1, [room])
  expect(centred.value).toMatchObject({ x: 61, y: 66 })
  expect(centred.guides).toHaveLength(2)
  expect(snapLevelRoom(room, undefined, { x: -199, y: 12 }, [], 1, [room]).value).toMatchObject({ x: -100, y: 110 })
})

test('拖矩形墙只沿法线吸附，移动西墙和北墙保持家具世界位置', () => {
  const room = { ...roomAt('upper', 0, 0), items: [lamp] }
  const refs = [roomAt('lower', -37, -23, 468, 350)]
  const drag = (wall: 'north' | 'south' | 'west' | 'east', x: number, y: number) =>
    snapLevelRoom(room, wall, { x, y }, refs, 1, [room]).value
  expect(drag('west', -35, 25)).toEqual(resize(room, { x: -37, width: 437 }))
  expect(drag('north', -35, -22)).toEqual(resize(room, { y: -23, depth: 323 }))
  expect(drag('east', 30, -22)).toEqual(resize(room, { width: 431 }))
  expect(drag('south', 30, 25)).toEqual(resize(room, { depth: 327 }))
  expect(drag('north', -35, 0)).toBe(room)
})

test('拖异形顶点只重算当前房间，保持其余顶点与家具世界位置', () => {
  const ref = roomAt('lower', -17, -13)
  const original = roomAt('upper', 20, 10)
  const room = { ...polygonRoom(original, worldPoints(original)), items: [lamp] }
  const snapshot = structuredClone([room, ref])
  const { value } = snapLevelRoom(room, { vertex: 0 }, { x: -34, y: -22 }, [ref], 1, [room])
  expect(worldPoints(value)).toEqual([{ x: -17, y: -13 }, ...worldPoints(room).slice(1)])
  expect(value.items[0]).toMatchObject({ x: 157, y: 143 })
  expect([room, ref]).toEqual(snapshot)
})

test('跨层允许重合，同层碰撞优先尝试较远的合法目标，均被拒时回退网格', () => {
  const room = roomAt('upper', 0, 0), peer = roomAt('peer', 500, 0)
  const blocked = roomAt('blocked', 503, 0), allowed = roomAt('allowed', 147, 0, 350)
  const rooms = [room, peer]
  const move = (refs: typeof rooms) => snapLevelRoom(room, undefined, { x: 102, y: 0 }, refs, 1, rooms)
  const adjusted = move([blocked, allowed])
  expect(adjusted.value.x).toBe(97)
  expect(adjusted.guides[0].roomId).toBe('allowed')
  expect(validate([adjusted.value, peer])).toBe('')
  expect(move([blocked])).toEqual({ value: { ...room, x: 100 }, guides: [] })
})
