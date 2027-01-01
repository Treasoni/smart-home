import { ApiError, request } from './http'
import { surfaceError, type Surfaces } from './surfaces'
import { blocksSweep, cutsSweep, openingWidth, openingHeight, sillHeight, sweeps, sweepsOverlap, type Sector } from './swing'
import { twiceArea, contourError, polygonsOverlap, coversPoint } from './geometry'
import { openPair, physicalEdges, sharedSpans } from './wallSpans'
import { furniture, preset, collide, fits as fitsWalls, footprint, itemError, type Material } from './furniture'
export { furniture, itemSize, collide, footprint } from './furniture'
export { openingWidth } from './swing'

export const walls = { north: '北墙', east: '东墙', south: '南墙', west: '西墙' }
export type ItemKind = keyof typeof furniture
export type Wall = keyof typeof walls | number
export type Point = { x: number; y: number }
export type Segment = { a: Point; b: Point }
export type DeviceLocation = Point & { anchor: 'floor' | 'wall' | 'ceiling' | 'model'; z: number; item?: number }
export type DevicePoint = DeviceLocation & { binding_id: string }
export type Item = Point & {
  kind: ItemKind | 'custom'; rotation: number; binding_id: string | null; model_id?: string
  width?: number; depth?: number; height?: number
  material?: Material; color?: string
}
export type Opening = {
  wall: Wall; kind: 'door' | 'window' | 'passage'; offset?: number; width?: number; height?: number; sill?: number
  door_type?: 'single' | 'double' | 'sliding'; direction?: 'in' | 'out'; hinge?: 'start' | 'end'; slide?: 'start' | 'end'
}
export type Edge = { wall: Wall; a: Point; b: Point; length: number; nx: number; ny: number }
// Integer centimetres. Rooms are world-aligned, furniture centres are room-local.
export type PlanRoom = Point & {
  room_id: string; width: number; depth: number; height: number; openings: Opening[]; items: Item[]
  vertices?: Point[]
  points?: DevicePoint[]
  partitions?: Segment[]
  surfaces?: Surfaces
  open_sides?: string[]
  // Only present in editor history until the first successful save.
  draft_name?: string
}
export type Plan = { revision: number; rooms: PlanRoom[] }
// One connection belongs to the lower level. Coordinates refer to the
// top left of the cutout in centimetres. Member views rebase each floor.
export type Structure = {
  id: string; kind: 'stairs' | 'opening' | 'void'
  upper_level_id: string; lower_room_id: string; upper_room_id: string
  x: number; y: number; width: number; depth: number
  direction?: 'east' | 'south' | 'west' | 'north'
  upper_x?: number; upper_y?: number
}
export type Level = { id: string; name: string; elevation: number; rooms: PlanRoom[]; structures?: Structure[] }
export type HousePlan = { revision: number; levels: Level[] }
export type LoadedPlan = HousePlan & { legacy?: boolean; converted?: boolean; has_backup?: boolean }

const housePath = 'floor-plan?version=2'
const floorPath = 'floor-plan?version=3'
export const ground: Level = { id: 'ground', name: '1F', elevation: 0, rooms: [] }
export const allRooms = (levels: Level[]) => levels.flatMap(level => level.rooms)

export const planApi = {
  async load(): Promise<LoadedPlan> {
    const data = await request<LoadedPlan | Plan>(floorPath).catch(error => {
      if (!(error instanceof ApiError) || error.status !== 422) throw error
      return request<HousePlan | Plan>(housePath)
    })
    // A server from before the upgrade ignores the version parameter.
    if ('levels' in data) return data
    return { revision: data.revision, levels: [{ ...ground, rooms: data.rooms }], legacy: true }
  },
  restore: (revision: number) => request<LoadedPlan>('floor-plan/restore', 'POST', { revision }),
  async save(saved: LoadedPlan, levels: Level[], fromEditor = false): Promise<LoadedPlan> {
    const { revision } = saved
    // A light association must never opt an old plan into the new format.
    const upgrade = saved.converted || (fromEditor && saved.converted === false)
    const drafts = allRooms(levels).filter(r => r.draft_name !== undefined)
    if (!upgrade && allRooms(levels).some(r => r.draft_name !== undefined || r.open_sides?.length ||
      r.openings.some(o => o.kind === 'passage'))) throw new ApiError(422, '请升级本地服务后保存整层户型')
    if (saved.legacy) {
      if (levels.length !== 1 || levels[0].id !== ground.id) throw new Error('请升级本地服务')
      const result = await request<Plan>('floor-plan', 'PUT', { revision, rooms: levels[0].rooms })
      return { ...saved, revision: result.revision, levels }
    }
    // Moving a room between levels retains its ID and isn't a removal.
    const placed = new Set(allRooms(levels).map(r => r.room_id))
    const markers = new Set(allRooms(levels).flatMap(r => r.points?.map(p => p.binding_id) ?? []))
    const removedPoints = allRooms(saved.levels).flatMap(r => r.points?.map(p => p.binding_id) ?? [])
      .filter(id => !markers.has(id))
    const connections = new Set(levels.flatMap(l => l.structures?.map(s => s.id) ?? []))
    const removed = saved.levels.flatMap(l => l.structures?.filter(s => !connections.has(s.id)).map(s => s.id) ?? [])
    return request<LoadedPlan>(upgrade ? floorPath : housePath, 'PUT', {
      revision, levels: drafts.length ? levels.map(l => ({
        ...l, rooms: l.rooms.map(({ draft_name, ...room }) => room),
      })) : levels,
      ...(drafts.length ? { new_rooms: drafts.map(r => ({ id: r.room_id, name: r.draft_name!.trim() })) } : {}),
      ...(removed.length ? { removed_structure_ids: removed } : {}),
      ...(removedPoints.length ? { removed_point_ids: removedPoints } : {}),
      removed_level_ids: saved.levels.filter(l => !levels.some(next => next.id === l.id)).map(l => l.id),
      removed_room_ids: allRooms(saved.levels).filter(r => !placed.has(r.room_id)).map(r => r.room_id),
    })
  },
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
export function offsetRange(edge: Edge, opening: Opening | Opening['kind']) {
  const min = openingWidth(opening) / 2 + clearance
  return { min: Math.ceil(min), max: Math.floor(edge.length - min) }
}

export function openingError(room: PlanRoom, edge: Edge, o: Opening) {
  const valid = (n: number, min: number, max: number) => Number.isInteger(n) && n >= min && n <= max
  if (Object.values(o).some(value => value === null)) return '门窗参数不能留空'
  const door = o.kind === 'door'
  const passage = o.kind === 'passage'
  if (passage && [o.sill, o.door_type, o.slide, o.direction, o.hinge].some(v => v !== undefined)) {
    return '开放门洞不能设置窗台或门扇参数'
  }
  const type = o.door_type ?? 'single'
  if (door && (o.sill !== undefined || !['single', 'double', 'sliding'].includes(type))) return '门型或窗台设置无效'
  if (!door && o.door_type !== undefined) return '窗户不能设置门型'
  if (o.hinge !== undefined && (!door || type !== 'single' || !['start', 'end'].includes(o.hinge))) return '只有单开门可设置铰链位置'
  if (o.direction !== undefined && (!door || type === 'sliding' || !['in', 'out'].includes(o.direction))) return '只有平开门可设置内外开'
  if (o.slide !== undefined && (!door || type !== 'sliding' || !['start', 'end'].includes(o.slide))) return '只有推拉门可设置收拢方向'
  const width = openingWidth(o), height = openingHeight(o), sill = sillHeight(o)
  if (!valid(width, door || passage ? 50 : 20, 600)) return door || passage ? '门宽须在 0.5 至 6 米之间' : '窗宽须在 0.2 至 6 米之间'
  if (!valid(height, door || passage ? 100 : 20, 450)) return door || passage ? '门高须在 1 至 4.5 米之间' : '窗高须在 0.2 至 4.5 米之间'
  if (!valid(sill, 0, 450)) return '窗台高度须在 0 至 4.5 米之间'
  if (sill + height > room.height) return door || passage ? '门高不能超过墙高' : '窗台高度与窗高之和不能超过墙高'
  if (width + 2 * clearance > edge.length) return wallName(edge.wall) + '过短，门窗两侧需各留 10 厘米'
  const { min, max } = offsetRange(edge, o)
  if (o.offset !== undefined && !valid(o.offset, min, max)) return wallName(edge.wall) + '的门窗超出范围，请先调整位置'
  return ''
}

export function moveOpening(room: PlanRoom, index: number, offset?: number) {
  return { ...room, openings: room.openings.map((o, i) => i === index ? { ...o, offset } : o) }
}

const perimeters = (rooms: PlanRoom[]) => rooms.map(room => ({ room, edges: edges(room) }))

export function mountableWall(room: PlanRoom, p: Point & { z: number }, rooms: PlanRoom[]) {
  for (const owner of rooms) {
    const x = room.x + p.x - owner.x, y = room.y + p.y - owner.y
    if (!owner.openings.length || x < 0 || y < 0 || x > owner.width || y > owner.depth) continue
    const sides = edges(owner)
    for (const gap of owner.openings) {
      const bottom = sillHeight(gap)
      if (p.z < bottom || p.z > bottom + openingHeight(gap)) continue
      const side = sides.find(edge => edge.wall === gap.wall)
      if (!side) continue
      const { a, b, length } = side
      const dx = b.x - a.x, dy = b.y - a.y
      if (Math.abs((x - a.x) * dy - (y - a.y) * dx) > length) continue
      const offset = ((x - a.x) * dx + (y - a.y) * dy) / length
      if (Math.abs(offset - (gap.offset ?? length / 2)) < openingWidth(gap) / 2) return false
    }
  }
  return [...solidEdges(room, rooms), ...room.partitions ?? []].some(({ a, b }) =>
    Math.abs((b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x)) <= Math.hypot(b.x - a.x, b.y - a.y) &&
    p.x >= Math.min(a.x, b.x) && p.x <= Math.max(a.x, b.x) && p.y >= Math.min(a.y, b.y) && p.y <= Math.max(a.y, b.y))
}

export function solidEdges(room: PlanRoom, rooms: PlanRoom[], parts = edges(room)) {
  return room.open_sides?.length ? physicalEdges(room, parts, perimeters(rooms)) : parts
}

// A straight shared wall may contain redundant vertices on the opposite face.
// Count the total length covered by that one neighbour, not just the first piece.
function sharedOpeningError(room: PlanRoom, edge: Edge, o: Opening, spans: ReturnType<typeof sharedSpans>) {
  const center = o.offset ?? edge.length / 2, radius = openingWidth(o) / 2
  const left = center - radius, right = center + radius
  let covered = 0, neighbor: PlanRoom | undefined
  for (const { from, to, peer } of spans) {
    const length = Math.min(right, to) - Math.max(left, from)
    if (length <= 1e-7) continue
    if (room.open_sides?.includes(peer.room.room_id)) return '虚线分区没有实体墙，不能放置门窗或门洞'
    if (!neighbor) neighbor = peer.room
    if (neighbor === peer.room) covered += length
  }
  if (!neighbor) return ''
  if (covered < 2 * radius - 1e-7) return '开口须完整落在同一段共墙上，请调整位置或宽度'
  for (const { peer, other, start, sign } of spans) {
    if (peer.room !== neighbor) continue
    for (const opposite of neighbor.openings) {
      if (opposite.wall !== other.wall) continue
      const offset = start + sign * (opposite.offset ?? other.length / 2)
      if (Math.abs(offset - center) < radius + openingWidth(opposite) / 2 + clearance - 1e-7) {
        return '共墙开口只需设置一次，不同开口之间至少留 10 厘米'
      }
    }
  }
  return ''
}

export function validateSharedOpenings(rooms: PlanRoom[]): string {
  const plan = perimeters(rooms)
  for (const { room, edges } of plan) {
    const links = room.open_sides ?? []
    if (new Set(links).size !== links.length) return '同一开放分区不能重复连接'
    const missing = new Set(links)
    for (const edge of edges) {
      const openings = room.openings.filter(o => o.wall === edge.wall)
      if (!openings.length && !missing.size) continue
      const spans = sharedSpans(room, edge, plan)
      for (const { peer } of spans) {
        if (openPair(room, peer.room)) missing.delete(peer.room.room_id)
      }
      for (const o of openings) {
        const issue = sharedOpeningError(room, edge, o, spans)
        if (issue) return issue
      }
    }
    if (missing.size) return '虚线只能连接同一楼层共用一段边界的房间，且须双向连接'
  }
  return ''
}

type OpeningConflict = { opening: number; other?: number; item?: number; message: string }

function doors(room: PlanRoom, parts: Edge[]) {
  return room.openings.flatMap((o, i) =>
    sweeps(parts.find(e => e.wall === o.wall)!, o).map(sector => ({ i, sector, outward: o.direction === 'out' })))
}

function roomGeometry(rooms: PlanRoom[]) {
  const plan = perimeters(rooms)
  return plan.map(({ room, edges }) => ({
    room, edges, parts: [...physicalEdges(room, edges, plan), ...room.partitions ?? []], leaves: doors(room, edges),
  }))
}

type RoomGeometry = ReturnType<typeof roomGeometry>[number]

function translated(sector: Sector, from: Point, to: Point) {
  const { x, y } = sector.origin
  return { ...sector, origin: { x: x + from.x - to.x, y: y + from.y - to.y } }
}

function near({ origin: p, radius: r }: Sector, room: PlanRoom) {
  return p.x + r > 0 && p.y + r > 0 && p.x - r < room.width && p.y - r < room.depth
}

// Compare in the other room's local coordinates. The coincident wall lies
// on the closed axis, so an unobstructed shared doorway remains possible.
function peerConflict(room: PlanRoom, sector: Sector, outward: boolean, peers: RoomGeometry[]) {
  for (const peer of peers) {
    if (peer.room.room_id === room.room_id) continue
    const leaf = translated(sector, room, peer.room)
    const reaches = outward || room.open_sides?.length
    if (reaches && (peer.room.open_sides?.length || near(leaf, peer.room))) {
      const label = outward ? '外开门' : '门扇'
      if (peer.parts.some(e => cutsSweep(leaf, e.a, e.b))) return label + '会碰到相邻房间的墙体'
      for (const it of peer.room.items) {
        if (blocksSweep(leaf, it)) return label + '会碰到相邻房间的' + preset(it).label
      }
    }
    // Two exterior leaves can meet between rooms, outside both footprints.
    if (peer.leaves.some(other => (reaches || other.outward || peer.room.open_sides?.length) && sweepsOverlap(leaf, other.sector))) {
      return '不同房间的门扇开启范围重叠，请调整门的位置或方向'
    }
  }
  return ''
}

// Only compare an opening to its predecessors. The same check can be used
// for an unsaved candidate without changing any existing opening.
function* checkOpening(room: PlanRoom, parts: Edge[], existing: ReturnType<typeof doors>,
  edge: Edge, o: Opening, index: number, peers?: RoomGeometry[]): Generator<OpeningConflict> {
  const offset = o.offset ?? edge.length / 2
  for (let j = 0; j < index; j++) {
    const other = room.openings[j]
    if (other.wall !== o.wall) continue
    const distance = Math.abs(offset - (other.offset ?? edge.length / 2))
    if (distance < (openingWidth(o) + openingWidth(other)) / 2 + clearance) {
      yield { opening: index, other: j, message: wallName(o.wall) + '相邻门窗之间至少留 10 厘米' }
    }
  }
  for (const sector of sweeps(edge, o)) {
    if (parts.some(e => e.wall !== o.wall && cutsSweep(sector, e.a, e.b))) {
      yield { opening: index, message: '门扇开启时会碰到墙体，请调整位置、门宽或方向' }
    }
    for (const [i, item] of room.items.entries()) {
      if (blocksSweep(sector, item)) {
        yield { opening: index, item: i, message: '门扇开启时会碰到' + preset(item).label + '，请移开家具或调整门' }
      }
    }
    for (const other of existing) {
      if (other.i < index && room.openings[other.i].wall !== o.wall && sweepsOverlap(sector, other.sector)) {
        yield { opening: index, other: other.i, message: '两扇门的开启范围重叠，请移动门或切换开启方向' }
      }
    }
    if (peers) {
      const message = peerConflict(room, sector, o.direction === 'out', peers)
      if (message) yield { opening: index, message }
    }
  }
}

export function openingConflicts(room: PlanRoom, parts = edges(room), rooms: PlanRoom[] = []) {
  const existing = doors(room, parts)
  const walls = solidEdges(room, rooms, parts)
  // A single object can obstruct both leaves of a double door.
  const issues = new Map<string, OpeningConflict>()
  room.openings.forEach((o, i) => {
    const edge = parts.find(e => e.wall === o.wall)!
    for (const issue of checkOpening(room, walls, existing, edge, o, i)) {
      issues.set([i, issue.other, issue.item, issue.message].join(':'), issue)
    }
  })
  return [...issues.values()]
}

export function placeOpening(room: PlanRoom, edge: Edge, input: Opening['kind'] | Opening, rooms: PlanRoom[] = []) {
  const base: Opening = typeof input === 'string' ? { wall: edge.wall, kind: input } : { ...input, wall: edge.wall }
  if (openingError(room, edge, base) || room.openings.length >= 32) return
  const { min, max } = offsetRange(edge, base)
  const parts = solidEdges(room, rooms), existing = doors(room, edges(room))
  const peers = roomGeometry(rooms)
  const spans = sharedSpans(room, edge, peers)
  const middle = edge.length / 2
  function tryAt(offset?: number) {
    const o = { ...base }
    if (offset !== undefined) o.offset = offset
    if (sharedOpeningError(room, edge, o, spans)) return
    const free = () => checkOpening(room, parts, existing, edge, o, room.openings.length, peers).next().done
    if (free()) return o
    if (o.kind === 'door' && (o.door_type ?? 'single') === 'single' && o.hinge === undefined) {
      o.hinge = 'end'
      if (free()) return o
    }
  }
  if (base.offset !== undefined) return tryAt(base.offset)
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
function localFeatures(room: PlanRoom, x: number, y: number) {
  const local = <T extends Point>(p: T) => ({ ...p, x: p.x + room.x - x, y: p.y + room.y - y })
  return {
    ...(room.points?.length && { points: room.points.map(local) }),
    ...(room.partitions?.length && { partitions: room.partitions.map(s => ({ a: local(s.a), b: local(s.b) })) }),
  }
}

export function polygonRoom(room: PlanRoom, points: Point[]): PlanRoom {
  const x = Math.min(...points.map(p => p.x)), y = Math.min(...points.map(p => p.y))
  const vertices = points.map(p => ({ x: p.x - x, y: p.y - y }))
  const items = room.items.map(it => ({ ...it, x: it.x + room.x - x, y: it.y + room.y - y }))
  return { ...room, ...localFeatures(room, x, y), x, y, vertices, items,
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

export function contain(room: PlanRoom, item: Item): Item {
  if (room.open_sides?.length) return { ...item, x: clamp(item.x, 0, room.width), y: clamp(item.y, 0, room.depth) }
  const { width, depth } = footprint(item)
  const dx = Math.ceil(width / 2 - 1e-7)
  const dy = Math.ceil(depth / 2 - 1e-7)
  return { ...item, x: clamp(item.x, dx, room.width - dx), y: clamp(item.y, dy, room.depth - dy) }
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

// Translate the whole layer into the owner's coordinate system. Furniture can
// span several open boundaries and still meet a solid wall in a third room.
function floorWalls(room: PlanRoom, rooms: PlanRoom[]) {
  if (!room.open_sides?.length && !room.partitions?.length) return
  const plan = perimeters([room, ...rooms.filter(p => p.room_id !== room.room_id)])
  return plan.flatMap(({ room: peer, edges }) => {
    const local = (p: Point) => ({ x: p.x + peer.x - room.x, y: p.y + peer.y - room.y })
    return [...physicalEdges(peer, edges, plan), ...peer.partitions ?? []].map(({ a, b }) => ({ a: local(a), b: local(b) }))
  })
}

export function fits(room: PlanRoom, item: Item, rooms?: PlanRoom[]) {
  return fitsWalls(room, item, rooms && floorWalls(room, rooms))
}

export function peerItems(room: PlanRoom, rooms: PlanRoom[]) {
  return rooms.flatMap(peer => {
    if (peer.room_id === room.room_id || !(room.open_sides?.length || peer.open_sides?.length)) return []
    return peer.items.map(it => ({ ...it, x: it.x + peer.x - room.x, y: it.y + peer.y - room.y }))
  })
}

// Precompute the leaves that can reach this room once per search or drag step.
export function itemPlacement(room: PlanRoom, index: number, rooms: PlanRoom[]) {
  const walls = floorWalls(room, rooms)
  const neighbors = peerItems(room, rooms)
  const sectors = doors(room, edges(room)).map(d => d.sector)
  for (const peer of rooms) {
    if (peer.room_id === room.room_id) continue
    for (const leaf of doors(peer, edges(peer))) {
      if (!leaf.outward && !peer.open_sides?.length) continue
      const sector = translated(leaf.sector, peer, room)
      if (walls || near(sector, room)) sectors.push(sector)
    }
  }
  return (it: Item) => fitsWalls(room, it, walls) && !room.items.some((o, i) => i !== index && collide(o, it)) &&
    !neighbors.some(other => collide(other, it)) &&
    !sectors.some(sector => blocksSweep(sector, it))
}

// Prefer the intended position. Search the 10 cm drawing grid and boundary
// contacts for the closest free place, trying a quarter turn for narrow rooms.
export function placeItem(room: PlanRoom, item: Item, rooms: PlanRoom[] = [], reserved: Item[] = []) {
  const occupied = reserved.length ? { ...room, items: [...room.items, ...reserved] } : room
  const free = itemPlacement(occupied, -1, rooms)
  for (const rotation of [item.rotation, (item.rotation + 90) % 360]) {
    const target = contain(room, { ...item, rotation })
    if (free(target)) return target
    const { width, depth } = footprint(target)
    if (!room.open_sides?.length && (width > room.width || depth > room.depth)) continue
    function positions(axis: 'x' | 'y', size: 'width' | 'depth', span: number) {
      const min = room.open_sides?.length ? 0 : Math.ceil(span / 2), max = room[size] - min
      const values = new Set([min, max, target[axis]])
      for (let v = Math.ceil(min / 10) * 10; v <= max; v += 10) values.add(v)
      for (const other of occupied.items) {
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
  const open = rooms.some(r => r.open_sides?.length)
  if (open || rooms.some(r => r.openings.some(o => o.kind === 'passage'))) {
    const issue = validateSharedOpenings(rooms)
    if (issue) return issue
  }
  for (const [index, room] of rooms.entries()) {
    if (room.vertices) {
      const issue = contourError(room.vertices)
      if (issue) return issue
    }
    if (Math.abs(room.x) > 5000 || Math.abs(room.y) > 5000) return '房间起点须在原点 50 米以内'
    if (room.width < 50 || room.depth < 50 || room.width > 5000 || room.depth > 5000) return '宽和进深须在 0.5 至 50 米之间'
    if ((room.partitions?.length ?? 0) > 96) return '每个房间最多 96 段短墙'
    for (const { a, b } of room.partitions ?? []) {
      const shape = outline(room)
      if (Math.hypot(a.x - b.x, a.y - b.y) < 20 || !coversPoint(shape, a) || !coversPoint(shape, b) ||
        !coversPoint(shape, { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 })) return '短墙须留在房间内，长度至少 20 厘米'
    }
    for (const p of room.points ?? []) {
      if (!coversPoint(outline(room), p) || p.z > room.height) return '调整墙体会移出设备点位，请先在 3D 家庭中核对位置'
      if (p.anchor === 'model' && (p.item === undefined || room.items[p.item]?.x !== p.x ||
        room.items[p.item]?.y !== p.y)) return '设备所在模型已变更，请先在 3D 家庭中重新选择'
      if (p.anchor === 'wall' && !mountableWall(room, p, rooms)) {
        return '改墙会使设备离开墙面，请先在 3D 家庭中移动设备'
      }
    }
    if (room.height < 220 || room.height > 450) return '墙高须在 2.2 至 4.5 米之间'
    if (rooms.slice(0, index).some(r => overlaps(r, room))) return '房间不能重叠，请调整位置或尺寸'
    if (room.openings.length > 32) return '每个房间最多放置 32 个门窗'
    const outlineEdges = edges(room)
    if (room.surfaces !== undefined) {
      const error = surfaceError(room.surfaces, outlineEdges)
      if (error) return error
    }
    for (const o of room.openings) {
      const e = outlineEdges.find(e => e.wall === o.wall)
      if (!e) return '请选择有效的墙面'
      const issue = openingError(room, e, o)
      if (issue) return issue
    }
    if (room.items.length > 32) return '每个房间最多放置 32 件家具'
    const physical = room.items.length ? floorWalls(room, rooms) : undefined
    const neighbors = open && room.items.length ? peerItems(room, rooms.slice(0, index)) : []
    for (const it of room.items) {
      const issue = itemError(room, it, physical)
      if (issue) return issue
      if (neighbors.some(other => collide(other, it))) return '不同分区的家具不能重叠'
    }
    // Pre-upgrade rooms may already contain overlaps. Only untouched pairs
    // can remain while they are being repaired. A save always checks all pairs.
    const prior = previous.find(p => p.room_id === room.room_id)
    for (const issue of openingConflicts(room, outlineEdges, rooms)) {
      if (!prior || prior.width !== room.width || prior.depth !== room.depth || prior.vertices !== room.vertices ||
          !prior.openings.includes(room.openings[issue.opening]) ||
          (issue.other != null && !prior.openings.includes(room.openings[issue.other])) ||
          (issue.item != null && !prior.items.includes(room.items[issue.item]))) return issue.message
    }
    for (const [i, j] of collisionPairs(room)) {
      const a = room.items[i], b = room.items[j]
      if (!prior?.items.includes(a) || !prior.items.includes(b)) {
        return '家具重叠：' + preset(a).label + '与' + preset(b).label + '占用了同一位置'
      }
    }
  }
  if (rooms.length > 1 && (open || rooms.some(r => r.openings.some(o => o.direction === 'out')))) {
    const scene = roomGeometry(rooms)
    for (const { room, leaves } of scene) {
      for (const leaf of leaves) {
        if (!leaf.outward && !room.open_sides?.length) continue
        const message = peerConflict(room, leaf.sector, leaf.outward, scene)
        if (message) return message
      }
    }
  }
  return ''
}

type RoomSize = Partial<Pick<PlanRoom, 'x' | 'y' | 'width' | 'depth' | 'height'>>

export function resizeFixed(room: PlanRoom, change: RoomSize) {
  const next = { ...room, ...localFeatures(room, change.x ?? room.x, change.y ?? room.y), ...change }
  if (next.points && change.height) next.points = next.points.map(p =>
    p.anchor === 'ceiling' ? { ...p, z: next.height } : p)
  if (room.vertices) {
    next.vertices = room.vertices.map(p => ({
      x: Math.round(p.x * next.width / room.width), y: Math.round(p.y * next.depth / room.depth),
    }))
  }
  // Preserve world coordinates. Validation rejects a wall that would hit an item.
  next.items = room.items.map(item => ({
    ...item, x: item.x + room.x - next.x, y: item.y + room.y - next.y,
  }))
  return next
}

export function resize(room: PlanRoom, change: RoomSize) {
  const next = resizeFixed(room, change)
  next.items = next.items.map(item => contain(next, item))
  return next
}

export function replaceRoom(rooms: PlanRoom[], room: PlanRoom) {
  return rooms.map(r => r.room_id === room.room_id ? room : r)
}
