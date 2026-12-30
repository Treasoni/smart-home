import { slabDepth } from './building'
import { surroundsBox } from './geometry'
import { collide, edges, peerItems, worldPoints, type Item, type Level, type PlanRoom, type Structure } from './plan'
import { blocksSweep, sweeps } from './swing'

type Box = Pick<Structure, 'x' | 'y' | 'width' | 'depth'>
type Direction = NonNullable<Structure['direction']>
const directions: Direction[] = ['east', 'south', 'west', 'north']
const horizontal = (d?: Direction) => d === 'east' || d === 'west'
const landing = 50
const margin = 10
const limit = 64
const minimumRun = (rise: number) => Math.ceil(rise * 4 / 5)
const validId = (id: string) => typeof id === 'string' && /^[a-zA-Z0-9_-]{1,64}$/.test(id)

// Preserve the actual opening. Only the starting floor needs the approach;
// only the destination floor needs the landing at the opposite end.
export function footprintFor(s: Structure, upper: boolean): Box {
  const x = upper ? s.upper_x ?? s.x : s.x
  const y = upper ? s.upper_y ?? s.y : s.y
  const { width, depth, direction } = s
  if (s.kind !== 'stairs') return { x, y, width, depth }
  if (horizontal(direction)) {
    return { x: x - (upper === (direction === 'west') ? landing : 0), y, width: width + landing, depth }
  }
  return { x, y: y - (upper === (direction === 'north') ? landing : 0), width, depth: depth + landing }
}

// Use the existing rotated furniture and door-sweep geometry with an unrotated
// obstacle. A half-centimetre centre is exact for odd-sized openings.
function obstacle(b: Box, room: PlanRoom): Item {
  return {
    kind: 'custom', x: b.x - room.x + b.width / 2, y: b.y - room.y + b.depth / 2,
    width: b.width, depth: b.depth, rotation: 0, binding_id: null,
  }
}

export function reservedAreas(levels: Level[], room: PlanRoom): Item[] {
  const level = levels.find(l => l.rooms.some(r => r.room_id === room.room_id))
  if (!level) return []
  return onLevel(levels, level).flatMap(({ s, upper, box }) => {
    if (!upper && s.kind !== 'stairs') return []
    const owner = upper ? s.upper_room_id : s.lower_room_id
    return room.open_sides?.length || owner === room.room_id ? [obstacle(box, room)] : []
  })
}

function onLevel(levels: Level[], level: Level) {
  return levels.flatMap(owner => (owner.structures ?? []).flatMap(s => {
    const upper = s.upper_level_id === level.id
    return owner === level || upper ? [{ s, upper, box: footprintFor(s, upper) }] : []
  }))
}

// Compile once for an entire placement search. A neighbour's outward leaf
// can reach this room, even if this side of the wall has no door of its own.
function side(levels: Level[], level: Level, room: PlanRoom, upper: boolean) {
  const outline = room.vertices && worldPoints(room)
  const structures = onLevel(levels, level)
  const items = [...room.items, ...peerItems(room, level.rooms)]
  const doors = level.rooms.flatMap(peer => {
    const walls = edges(peer)
    return peer.openings.flatMap(o => {
      if (peer !== room && !peer.open_sides?.length && o.direction !== 'out') return []
      const wall = walls.find(e => e.wall === o.wall)
      return wall ? sweeps(wall, o).map(leaf => ({
        ...leaf, origin: { x: leaf.origin.x + peer.x - room.x, y: leaf.origin.y + peer.y - room.y },
      })) : []
    })
  })
  return (s: Structure) => {
    const box = footprintFor(s, upper)
    const { x, y, width, depth } = box
    if (x < room.x + margin || y < room.y + margin || x + width > room.x + room.width - margin ||
        y + depth > room.y + room.depth - margin || (outline && !surroundsBox(outline,
          { x: x + width / 2, y: y + depth / 2 }, width + 2 * margin, depth + 2 * margin))) {
      return s.kind === 'stairs' ? '楼梯两端各需 50 厘米落脚区，楼梯和落脚区均需离墙至少 10 厘米'
        : '洞口需完整落在房间内，离墙至少 10 厘米'
    }
    for (const other of structures) {
      if (s === other.s) continue
      const b = other.box
      if (upper !== other.upper && s.kind === 'void' && other.s.kind === 'void' &&
          x === b.x && y === b.y && width === b.width && depth === b.depth) continue
      if (x < b.x + b.width + margin && b.x < x + width + margin &&
          y < b.y + b.depth + margin && b.y < y + depth + margin) return '结构之间须留出至少 10 厘米'
    }
    if (upper || s.kind === 'stairs') {
      const item = obstacle(box, room)
      const label = s.kind === 'stairs' ? '楼梯或落脚区' : '洞口'
      if (items.some(other => collide(item, other))) return label + '与家具重叠，请移开家具或移动结构'
      if (doors.some(door => blocksSweep(door, item))) return label + '挡住了门扇，请调整位置或开门方向'
    }
    return ''
  }
}

function sizesError(s: Structure, rise: number) {
  const { x, y, width, depth, direction } = s
  if (![x, y, width, depth].every(Number.isInteger) || Math.min(x, y) < -5000 || Math.max(x, y) > 7000 ||
      Math.min(width, depth) < 30 || Math.max(width, depth) > 2000) return '请用整数厘米设置位置，宽和进深须为 30 至 2000 厘米'
  if (s.kind === 'stairs') {
    if (!direction || !directions.includes(direction)) return '请选择楼梯上行方向'
    const run = minimumRun(rise)
    if ((horizontal(direction) ? depth : width) < 70) return '楼梯净宽至少 70 厘米'
    if ((horizontal(direction) ? width : depth) < run) return '按当前层高，楼梯沿上行方向至少需要 ' + run + ' 厘米'
  } else {
    if (direction !== undefined) return '只有楼梯可以设置上行方向'
    if (s.kind === 'void' && Math.min(width, depth) < 100) return '挑空的宽和进深至少为 1 米'
  }
  return ''
}

const sorted = (levels: Level[]) => levels.slice().sort((a, b) => a.elevation - b.elevation)
const structureCount = (levels: Level[]) => levels.reduce((n, l) => n + (l.structures?.length ?? 0), 0)

export function structureError(levels: Level[]): string {
  if (structureCount(levels) > limit) return '全屋最多设置 64 个跨层结构'
  const ordered = sorted(levels)
  const ids = new Set<string>()
  for (const [i, lower] of ordered.entries()) {
    for (const s of lower.structures ?? []) {
      if (!validId(s.id) || ids.has(s.id)) return '跨层结构编号无效或重复'
      ids.add(s.id)
      if (!['stairs', 'opening', 'void'].includes(s.kind)) return '请检查跨层结构类型'
      const upper = ordered[i + 1]
      if (!upper || !validId(s.upper_level_id) || s.upper_level_id !== upper.id) {
        return lower.name + ' 的结构须连接紧邻的上一层，请先调整或移除结构'
      }
      const from = lower.rooms.find(r => r.room_id === s.lower_room_id)
      const to = upper.rooms.find(r => r.room_id === s.upper_room_id)
      const pair = lower.name + ' → ' + upper.name + ' · '
      if (!from || !to) return pair + '房间仍有关联的跨层结构，请先移除结构再移动或移除房间'
      const rise = upper.elevation - lower.elevation
      if (rise < from.height + slabDepth || rise > 600) return pair + '楼面高差须为 ' + (from.height + slabDepth) + ' 至 600 厘米（含楼板）'
      const issue = sizesError(s, rise)
      if (issue) return pair + issue
      const low = side(levels, lower, from, false)(s)
      if (low) return lower.name + ' · ' + low
      const high = side(levels, upper, to, true)(s)
      if (high) return upper.name + ' · ' + high
    }
  }
  return ''
}

// Search integer origins in blocks. When every placement in a block contains
// an obstructed core, discard that block without visiting individual centimetres.
function locate(s: Structure, invalid: (s: Structure) => string,
  left: number, top: number, right: number, bottom: number): Structure | undefined {
  if (left > right || top > bottom) return
  const x = Math.floor((left + right) / 2), y = Math.floor((top + bottom) / 2)
  const candidate = { ...s, x, y }
  if (!invalid(candidate)) return candidate
  const dx = right - left, dy = bottom - top
  if (!dx && !dy) return
  if (dx < s.width && dy < s.depth &&
      invalid({ ...s, x: right, y: bottom, width: s.width - dx, depth: s.depth - dy })) return
  if (dx >= dy) return locate(s, invalid, left, top, x, bottom) ?? locate(s, invalid, x + 1, top, right, bottom)
  return locate(s, invalid, left, top, right, y) ?? locate(s, invalid, left, y + 1, right, bottom)
}

export function findStructure(levels: Level[], lowerId: string, lowerRoomId: string, upperRoomId: string,
  kind: Structure['kind'], direction?: Structure['direction'], preferred?: Pick<Structure, 'width' | 'depth'>): Structure | undefined {
  const ordered = sorted(levels)
  const i = ordered.findIndex(l => l.id === lowerId)
  const lower = ordered[i], upper = ordered[i + 1]
  const from = lower?.rooms.find(r => r.room_id === lowerRoomId)
  const to = upper?.rooms.find(r => r.room_id === upperRoomId)
  if (!from || !to || structureCount(levels) >= limit) return
  const rise = upper.elevation - lower.elevation
  if (rise < from.height + slabDepth || rise > 600) return
  const low = side(levels, lower, from, false), high = side(levels, upper, to, true)
  const invalid = (s: Structure) => low(s) || high(s)
  const base: Structure = {
    id: 'structure-' + crypto.getRandomValues(new Uint32Array(4)).join('-'), kind,
    lower_room_id: lowerRoomId, upper_level_id: upper.id, upper_room_id: upperRoomId,
    x: 0, y: 0, width: 0, depth: 0,
  }
  // Exact vertical continuations are the sole exception to the clearance rule.
  if (kind === 'void') {
    for (const other of [...onLevel(levels, lower).filter(o => o.upper), ...onLevel(levels, upper).filter(o => !o.upper)]) {
      const candidate = { ...base, ...other.box }
      if (other.s.kind === 'void' && !invalid(candidate)) return candidate
    }
  }
  const search = (u: number, v: number, d?: Direction, exact = false) => {
    const s = d ? { ...base, direction: d } : base
    const a = footprintFor(s, false), b = footprintFor(s, true)
    const left = Math.max(from.x - a.x, to.x - b.x) + margin
    const top = Math.max(from.y - a.y, to.y - b.y) + margin
    const right = Math.min(from.x + from.width - a.x - a.width, to.x + to.width - b.x - b.width) - margin
    const bottom = Math.min(from.y + from.depth - a.y - a.depth, to.y + to.depth - b.y - b.depth) - margin
    const width = exact ? u : Math.min(right - left, d && !horizontal(d) ? v : u)
    const depth = exact ? v : Math.min(bottom - top, d && !horizontal(d) ? u : v)
    const trial = { ...s, width, depth }
    if (sizesError(trial, rise)) return
    return locate(trial, invalid, left, top, right - width, bottom - depth)
  }
  if (preferred) {
    const result = search(preferred.width, preferred.depth, direction, true)
    if (result) return result
  }
  const options = kind !== 'stairs' ? [undefined] : direction ? [direction] : directions
  const minRun = minimumRun(rise)
  const sizes = kind === 'stairs' ? [[Math.ceil(rise * 1.2), 100], [minRun, 90], [minRun, 70]]
    : kind === 'void' ? [[240, 200], [150, 150], [100, 100]] : [[100, 100], [60, 60], [30, 30]]
  for (const [u, v] of sizes) for (const d of options) {
    const result = search(u, v, d)
    if (result) return result
  }
}
