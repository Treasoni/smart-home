import { request } from './http'
import { blocksSweep, cutsSweep, openingWidth, swing, sweepsOverlap } from './swing'
export { openingWidth } from './swing'
import { twiceArea, contourError, polygonsOverlap, surroundsBox } from './geometry'

export const walls = { north: '北墙', east: '东墙', south: '南墙', west: '西墙' }
export const furniture = {
  sofa: { label: '沙发', width: 200, depth: 85 },
  bed: { label: '双人床', width: 160, depth: 200 },
  table: { label: '木桌', width: 120, depth: 75 },
  lamp: { label: '落地灯', width: 40, depth: 40 },
}
export type ItemKind = keyof typeof furniture
export type Wall = keyof typeof walls | number
export type Point = { x: number; y: number }
export type Item = Point & { kind: ItemKind; rotation: 0 | 90 | 180 | 270; binding_id: string | null }
export type Opening = { wall: Wall; kind: 'door' | 'window'; offset?: number; hinge?: 'start' | 'end' }
export type Edge = { wall: Wall; a: Point; b: Point; length: number; nx: number; ny: number }
// Integer centimetres. Rooms are world-aligned, furniture centres are room-local.
export type PlanRoom = Point & {
  room_id: string; width: number; depth: number; height: number; openings: Opening[]; items: Item[]
  vertices?: Point[]
}
export type Plan = { revision: number; rooms: PlanRoom[] }
export const planApi = {
  load: () => request<Plan>('floor-plan'),
  save: (plan: Plan) => request<Plan>('floor-plan', 'PUT', plan),
}

export function roomAt(room_id: string, x: number, y: number, width = 400, depth = 300): PlanRoom {
  return { room_id, x, y, width, depth, height: 280, openings: [], items: [] }
}

export function example(roomId: string): PlanRoom {
  return { ...roomAt(roomId, 0, 0),
    openings: [{ wall: 'north', kind: 'window' }, { wall: 'west', kind: 'door' }],
    items: [
      { kind: 'sofa', x: 210, y: 65, rotation: 0, binding_id: null },
      { kind: 'table', x: 210, y: 190, rotation: 0, binding_id: null },
      { kind: 'lamp', x: 350, y: 55, rotation: 0, binding_id: null },
    ] }
}

export const clamp = (v: number, min: number, max: number) => Math.max(min, Math.min(v, max))
export const snap = (v: number) => Math.round(v / 10) * 10
export const metres = (cm: number) => +(cm / 100).toFixed(2)
export const squareMetres = (room: PlanRoom) => Math.abs(twiceArea(outline(room))) / 20000
export const area = (room: PlanRoom) => +squareMetres(room).toFixed(2)

export function outline(room: PlanRoom): Point[] {
  return room.vertices ?? [
    { x: 0, y: 0 }, { x: room.width, y: 0 }, { x: room.width, y: room.depth }, { x: 0, y: room.depth },
  ]
}

export function edges(room: PlanRoom): Edge[] {
  const points = outline(room)
  const sign = Math.sign(twiceArea(points))
  const sides = Object.keys(walls) as (keyof typeof walls)[]
  return points.map((a, i) => {
    const b = points[(i + 1) % points.length]
    const dx = b.x - a.x, dy = b.y - a.y
    const length = Math.sqrt(dx * dx + dy * dy)
    return { a, b, wall: room.vertices ? i : sides[i], length, nx: sign * dy / length, ny: -sign * dx / length }
  })
}

export const wallName = (wall: Wall) => typeof wall === 'number' ? '墙 ' + (wall + 1) : walls[wall]
const clearance = 10
export function offsetRange(edge: Edge, kind: Opening['kind']) {
  const min = openingWidth(kind) / 2 + clearance
  return { min, max: Math.floor(edge.length - min) }
}
export function moveOpening(room: PlanRoom, index: number, offset?: number) {
  return { ...room, openings: room.openings.map((o, i) => i === index ? { ...o, offset } : o) }
}

type OpeningConflict = { opening: number; other?: number; item?: number; message: string }

function doors(room: PlanRoom, parts: Edge[]) {
  return room.openings.flatMap((o, i) => o.kind === 'door'
    ? [{ i, sector: swing(parts.find(e => e.wall === o.wall)!, o) }] : [])
}

// Only compare an opening to its predecessors. The same check can be used
// for an unsaved candidate without changing any existing opening.
function* checkOpening(room: PlanRoom, parts: Edge[], existing: ReturnType<typeof doors>,
  edge: Edge, o: Opening, index: number): Generator<OpeningConflict> {
  const offset = o.offset ?? edge.length / 2
  for (let j = 0; j < index; j++) {
    const other = room.openings[j]
    if (other.wall !== o.wall) continue
    const distance = Math.abs(offset - (other.offset ?? edge.length / 2))
    if (distance < (openingWidth(o.kind) + openingWidth(other.kind)) / 2 + clearance) {
      yield { opening: index, other: j, message: wallName(o.wall) + '相邻门窗之间至少留 10 厘米' }
    }
  }
  if (o.kind !== 'door') return
  const sector = swing(edge, o)
  if (parts.some(e => e.wall !== o.wall && cutsSweep(sector, e.a, e.b))) {
    yield { opening: index, message: '门扇开启时会碰到墙体，请移动门或切换铰链方向' }
  }
  for (const [i, item] of room.items.entries()) {
    if (blocksSweep(sector, item, footprint(item))) {
      yield { opening: index, item: i, message: '门扇开启时会碰到' + furniture[item.kind].label + '，请移开家具或调整门' }
    }
  }
  for (const other of existing) {
    if (other.i < index && room.openings[other.i].wall !== o.wall && sweepsOverlap(sector, other.sector)) {
      yield { opening: index, other: other.i, message: '两扇门的开启范围重叠，请移动门或切换铰链方向' }
    }
  }
}

export function openingConflicts(room: PlanRoom, parts = edges(room)) {
  const existing = doors(room, parts)
  return room.openings.flatMap((o, i) =>
    [...checkOpening(room, parts, existing, parts.find(e => e.wall === o.wall)!, o, i)])
}

export function placeOpening(room: PlanRoom, edge: Edge, kind: Opening['kind']) {
  const { min, max } = offsetRange(edge, kind)
  if (min > max || room.openings.length >= 32) return
  const parts = edges(room), existing = doors(room, parts)
  const middle = edge.length / 2
  function tryAt(offset?: number) {
    const o: Opening = { wall: edge.wall, kind }
    if (offset !== undefined) o.offset = offset
    const free = () => checkOpening(room, parts, existing, edge, o, room.openings.length).next().done
    if (free()) return o
    if (kind === 'door') {
      o.hinge = 'end'
      if (free()) return o
    }
  }
  // Keep automatic centering when possible, including on odd or sloped walls.
  const centered = tryAt()
  if (centered) return centered
  let left = Math.ceil(middle) - 1, right = Math.floor(middle) + 1
  while (left >= min || right <= max) {
    const closer = right > max || (left >= min && middle - left <= right - middle)
    const result = tryAt(closer ? left-- : right++)
    if (result) return result
  }
}

// Input vertices are in world space. Keep existing furniture fixed in world space
// even when a new topmost or leftmost point changes the local origin.
export function polygonRoom(room: PlanRoom, points: Point[]): PlanRoom {
  const x = Math.min(...points.map(p => p.x)), y = Math.min(...points.map(p => p.y))
  const vertices = points.map(p => ({ x: p.x - x, y: p.y - y }))
  const items = room.items.map(it => ({ ...it, x: it.x + room.x - x, y: it.y + room.y - y }))
  return { ...room, x, y, vertices, items,
    width: Math.max(...vertices.map(v => v.x)), depth: Math.max(...vertices.map(v => v.y)) }
}

export const worldPoints = (room: PlanRoom) =>
  outline(room).map(p => ({ x: room.x + p.x, y: room.y + p.y }))

export function overlaps(a: PlanRoom, b: PlanRoom) {
  if (a.x >= b.x + b.width || b.x >= a.x + a.width ||
    a.y >= b.y + b.depth || b.y >= a.y + a.depth) return false
  return (!a.vertices && !b.vertices) || polygonsOverlap(worldPoints(a), worldPoints(b))
}

export function bounds(rooms: PlanRoom[]) {
  const x = Math.min(...rooms.map(r => r.x))
  const y = Math.min(...rooms.map(r => r.y))
  const width = Math.max(...rooms.map(r => r.x + r.width)) - x
  const depth = Math.max(...rooms.map(r => r.y + r.depth)) - y
  return { x, y, width, depth }
}

export function findSpace(rooms: PlanRoom[], room: PlanRoom) {
  if (!rooms.length) return room
  const box = bounds(rooms)
  const positions = [
    { x: box.x + box.width, y: box.y }, { x: box.x, y: box.y + box.depth },
    { x: box.x - room.width, y: box.y }, { x: box.x, y: box.y - room.depth },
  ]
  for (const p of positions) {
    if (Math.abs(p.x) <= 5000 && Math.abs(p.y) <= 5000) return { ...room, ...p }
  }
}

export function footprint(item: Item) {
  const { width, depth } = furniture[item.kind]
  return item.rotation % 180 === 0 ? { width, depth } : { width: depth, depth: width }
}

export function contain(room: PlanRoom, item: Item): Item {
  const { width, depth } = footprint(item)
  const dx = Math.ceil(width / 2)
  const dy = Math.ceil(depth / 2)
  return { ...item, x: clamp(item.x, dx, room.width - dx), y: clamp(item.y, dy, room.depth - dy) }
}

export function fits(room: PlanRoom, item: Item) {
  const { width, depth } = footprint(item)
  return item.x >= width / 2 && item.y >= depth / 2 &&
    item.x <= room.width - width / 2 && item.y <= room.depth - depth / 2 &&
    (!room.vertices || surroundsBox(room.vertices, item, width, depth))
}

export function collide(a: Item, b: Item) {
  const p = footprint(a), q = footprint(b)
  return 2 * Math.abs(a.x - b.x) < p.width + q.width && 2 * Math.abs(a.y - b.y) < p.depth + q.depth
}

export function collisionPairs(room: PlanRoom) {
  const pairs: [number, number][] = []
  room.items.forEach((a, i) => {
    for (let j = i + 1; j < room.items.length; j++) {
      if (collide(a, room.items[j])) pairs.push([i, j])
    }
  })
  return pairs
}

// Prefer the intended position. Search the 10 cm drawing grid and boundary
// contacts for the closest free place, trying a quarter turn for narrow rooms.
export function placeItem(room: PlanRoom, item: Item) {
  const existing = doors(room, edges(room))
  for (const rotation of [0, 90] as const) {
    const target = contain(room, { ...item, rotation })
    const free = (it: Item) => fits(room, it) && !room.items.some(o => collide(o, it)) &&
      !existing.some(({ sector }) => blocksSweep(sector, it, footprint(it)))
    if (free(target)) return target
    const { width, depth } = footprint(target)
    if (width > room.width || depth > room.depth) continue
    function positions(axis: 'x' | 'y', size: 'width' | 'depth', span: number) {
      const min = Math.ceil(span / 2), max = room[size] - min
      const values = new Set([min, max, target[axis]])
      for (let v = Math.ceil(min / 10) * 10; v <= max; v += 10) values.add(v)
      for (const other of room.items) {
        const gap = Math.ceil((footprint(other)[size] + span) / 2)
        for (const v of [other[axis] - gap, other[axis] + gap]) if (v >= min && v <= max) values.add(v)
      }
      return [...values].sort((a, b) => Math.abs(a - target[axis]) - Math.abs(b - target[axis]))
    }
    const xs = positions('x', 'width', width)
    let best: Item | undefined, distance = Infinity
    for (const y of positions('y', 'depth', depth)) {
      if ((y - target.y) ** 2 >= distance) break
      for (const x of xs) {
        const d = (x - target.x) ** 2 + (y - target.y) ** 2
        if (d >= distance) break
        const it = { ...target, x, y }
        if (free(it)) { best = it; distance = d; break }
      }
    }
    if (best) return best
  }
}

export function validate(rooms: PlanRoom[], previous: PlanRoom[] = []) {
  if (rooms.length > 40) return '户型最多包含 40 个房间'
  for (const [index, room] of rooms.entries()) {
    if (room.vertices) {
      const issue = contourError(room.vertices)
      if (issue) return issue
    }
    if (Math.abs(room.x) > 5000 || Math.abs(room.y) > 5000) return '房间起点须在原点 50 米以内'
    if (room.width < 150 || room.depth < 150 || room.width > 2000 || room.depth > 2000) return '宽和进深须在 1.5 至 20 米之间'
    if (room.height < 220 || room.height > 450) return '墙高须在 2.2 至 4.5 米之间'
    if (rooms.slice(0, index).some(r => overlaps(r, room))) return '房间不能重叠，请调整位置或尺寸'
    if (room.openings.length > 32) return '每个房间最多放置 32 个门窗'
    const outlineEdges = edges(room)
    for (const o of room.openings) {
      if (o.hinge !== undefined && (o.kind !== 'door' || !['start', 'end'].includes(o.hinge))) return '门扇铰链方向无效'
      const e = outlineEdges.find(e => e.wall === o.wall)
      if (!e) return '请选择有效的墙面'
      const { min, max } = offsetRange(e, o.kind)
      if (max < min) return wallName(e.wall) + '过短，门窗两侧需各留 10 厘米'
      if (o.offset != null && (!Number.isInteger(o.offset) || o.offset < min || o.offset > max)) return wallName(e.wall) + '的门窗超出范围，请先调整位置'
    }
    if (room.items.length > 32) return '每个房间最多放置 32 件家具'
    if (room.items.some(it => !fits(room, it))) return '家具超出房间，请调整位置或尺寸'
    // Pre-upgrade rooms may already contain overlaps. Only untouched pairs
    // can remain while they are being repaired. A save always checks all pairs.
    const prior = previous.find(p => p.room_id === room.room_id)
    for (const issue of openingConflicts(room, outlineEdges)) {
      if (!prior || prior.width !== room.width || prior.depth !== room.depth || prior.vertices !== room.vertices ||
          !prior.openings.includes(room.openings[issue.opening]) ||
          (issue.other != null && !prior.openings.includes(room.openings[issue.other])) ||
          (issue.item != null && !prior.items.includes(room.items[issue.item]))) return issue.message
    }
    for (const [i, j] of collisionPairs(room)) {
      const a = room.items[i], b = room.items[j]
      if (!prior?.items.includes(a) || !prior.items.includes(b)) {
        return '家具重叠：' + furniture[a.kind].label + '与' + furniture[b.kind].label + '占用了同一位置'
      }
    }
  }
  return ''
}

export function resize(room: PlanRoom, change: Partial<Pick<PlanRoom, 'x' | 'y' | 'width' | 'depth' | 'height'>>) {
  const next = { ...room, ...change }
  if (room.vertices) {
    next.vertices = room.vertices.map(p => ({
      x: Math.round(p.x * next.width / room.width), y: Math.round(p.y * next.depth / room.depth),
    }))
  }
  // Moving the west/north wall should leave furniture in place until the wall reaches it.
  next.items = room.items.map(item => contain(next, {
    ...item, x: item.x + room.x - next.x, y: item.y + room.y - next.y,
  }))
  return next
}

export function replaceRoom(rooms: PlanRoom[], room: PlanRoom) {
  return rooms.map(r => r.room_id === room.room_id ? room : r)
}
