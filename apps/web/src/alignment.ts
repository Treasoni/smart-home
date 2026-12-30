import { clamp, contain, solidEdges, itemPlacement, metres, snap, type Edge, type Item, type PlanRoom, type Point } from './plan'
import { axes, corners, degrees, difference, dot, footprint, itemSize, reach } from './furniture'

export type Grip = { index: number } & ({ action: 'rotate' } | { action: 'resize'; sx: number; sy: number })
type Guide = { a: Point; b: Point }
type Segment = Pick<Edge, 'a' | 'b' | 'length' | 'nx' | 'ny'>
export type Adjustment = { item: Item; label?: string; guides?: Guide[] }
type Axis = 'x' | 'y'
type Match = { label: string; guide?: Guide; segment?: Segment }
type Target = Match & { value: number; distance: number }
type Candidate = { center: Point; targets: Match[]; rank: number }

// In a concave room the nearest corner can be beyond the end of the wall,
// even when the projection of the full footprint overlaps the wall.
function touchesSegment(item: Item, { a, b, length, nx, ny }: Segment) {
  const normal = { x: nx, y: ny }
  const tangent = { x: (b.x - a.x) / length, y: (b.y - a.y) / length }
  const extent = reach(item, normal)
  const points = corners(item).filter(p => dot(difference(p, item), normal) >= extent - 1e-7)
  const offsets = points.map(p => dot(difference(p, a), tangent))
  return Math.min(...offsets) <= length && Math.max(...offsets) >= 0
}

// Match furniture in the drawing plane. Use the real support distance for sloping
// walls and the projected limits for horizontal/vertical edge guides.
export function alignItem(room: PlanRoom, index: number, raw: Item, unit: number, rooms: PlanRoom[]): Adjustment {
  const tolerance = clamp(7 * unit, 1, 12)
  const targets: Record<Axis, Target[]> = { x: [], y: [] }
  const candidates: Candidate[] = []
  const box = footprint(raw)
  function offer(axis: Axis, value: number, label: string, line = value, segment?: Segment) {
    value = Math.round(value)
    const distance = Math.abs(value - raw[axis])
    if (distance > tolerance) return
    const guide = axis === 'x'
      ? { a: { x: line, y: 0 }, b: { x: line, y: room.depth } }
      : { a: { x: 0, y: line }, b: { x: room.width, y: line } }
    targets[axis].push({ value, label, distance, guide: segment ?? guide, segment })
  }
  function contact(segment: Segment, label: string) {
    const { a, b, nx, ny, length } = segment
    const normal = { x: -nx, y: -ny }
    const d = difference(raw, a)
    const shift = reach(raw, normal) - dot(d, normal)
    if (Math.abs(shift) > tolerance + 1) return
    const tangent = { x: (b.x - a.x) / length, y: (b.y - a.y) / length }
    const along = dot(d, tangent), half = reach(raw, tangent)
    if (along < -half || along > length + half) return
    // Round toward the inside so odd dimensions cannot push an edge into a wall.
    const center = { x: Math.round(raw.x - nx * shift), y: Math.round(raw.y - ny * shift) }
    if (dot(difference(center, a), normal) < reach(raw, normal) - 1e-7) {
      const axis = Math.abs(nx) >= Math.abs(ny) ? 'x' : 'y'
      center[axis] += Math.sign(normal[axis])
    }
    if (!ny) offer('x', center.x, label, a.x, segment)
    else if (!nx) offer('y', center.y, label, a.y, segment)
    else {
      const distance = Math.hypot(center.x - raw.x, center.y - raw.y)
      if (distance <= tolerance) candidates.push({ center, targets: [{ label, guide: segment, segment }], rank: distance })
    }
  }
  for (const wall of solidEdges(room, rooms)) contact(wall, '贴墙')
  offer('x', room.width / 2, '房间居中')
  offer('y', room.depth / 2, '房间居中')
  room.items.forEach((other, i) => {
    if (i === index) return
    // A slanted side can touch the moving piece well before their projected
    // edges coincide. The segment normal points into the stationary furniture.
    if (other.rotation % 90 !== 0) {
      const points = corners(other)
      points.forEach((a, j) => {
        const b = points[(j + 1) % points.length]
        const length = Math.hypot(b.x - a.x, b.y - a.y)
        contact({ a, b, length, nx: (a.y - b.y) / length, ny: (b.x - a.x) / length }, '贴边')
      })
    }
    const span = footprint(other)
    for (const axis of ['x', 'y'] as const) {
      const size = axis === 'x' ? 'width' : 'depth'
      const radius = box[size] / 2, extent = span[size] / 2
      offer(axis, other[axis], '中心对齐')
      for (const side of [-1, 1]) {
        const edge = other[axis] + side * extent
        offer(axis, edge - side * radius, '边缘对齐', edge)
        offer(axis, other[axis] + side * Math.ceil(extent + radius - 1e-7), '边缘对齐', edge)
      }
    }
  })
  function nearest(axis: Axis): (Target | undefined)[] {
    const unique = new Map<number, Target>()
    for (const t of targets[axis].sort((a, b) => a.distance - b.distance)) {
      if (!unique.has(t.value)) unique.set(t.value, t)
      if (unique.size === 3) break
    }
    const value = snap(raw[axis])
    if (!unique.has(value) && Math.abs(value - raw[axis]) <= Math.min(3 * unit, tolerance)) {
      unique.set(value, { value, label: '10 cm 网格', distance: tolerance + 1 })
    }
    return [...unique.values(), undefined]
  }
  const xs = nearest('x'), ys = nearest('y')
  for (const x of xs) for (const y of ys) {
    if (!x && !y) continue
    const pair = [x, y].filter((t): t is Target => !!t)
    // Prefer a pair of guides, then the nearest single guide, then the grid.
    const rank = pair.reduce((sum, t) => sum + t.distance, 0) - (pair.length - 1) * (tolerance + 2)
    candidates.push({ center: { x: x?.value ?? raw.x, y: y?.value ?? raw.y }, targets: pair, rank })
  }
  const free = itemPlacement(room, index, rooms)
  for (const { center, targets } of candidates.sort((a, b) => a.rank - b.rank)) {
    const item = { ...raw, ...center }
    if (targets.some(t => t.segment && !touchesSegment(item, t.segment)) || !free(item)) continue
    const guides = targets.flatMap(t => t.guide ? [t.guide] : [])
    const label = [...new Set(targets.filter(t => !guides.length || t.guide).map(t => t.label))].join(' · ')
    return { item, label, guides }
  }
  return { item: raw }
}

function alignAngle(room: PlanRoom, index: number, raw: Item, rooms: PlanRoom[]): Adjustment {
  const options = [{ angle: Math.round(raw.rotation / 15) * 15, label: '角度吸附' }]
  function parallel(angle: number, label: string) {
    options.push({ angle: degrees(angle + Math.round((raw.rotation - angle) / 90) * 90), label })
  }
  for (const { a, b } of solidEdges(room, rooms)) parallel(Math.atan2(b.y - a.y, b.x - a.x) * 180 / Math.PI, '沿墙对齐')
  room.items.forEach((it, i) => { if (i !== index) parallel(it.rotation, '家具对齐') })
  const distance = (angle: number) => Math.abs(degrees(angle - raw.rotation + 180) - 180)
  const free = itemPlacement(room, index, rooms)
  for (const { angle, label } of options.sort((a, b) => distance(a.angle) - distance(b.angle))) {
    if (distance(angle) > 3) break
    const item = { ...raw, rotation: degrees(angle) }
    if (free(item)) return { item, label }
  }
  return { item: raw }
}

export function adjustItem(room: PlanRoom, part: number | Grip, start: Point, delta: Point,
  unit: number, snapping: boolean, rooms: PlanRoom[]): Adjustment {
  const index = typeof part === 'number' ? part : part.index
  const prev = room.items[index]
  if (typeof part === 'number') {
    const raw = contain(room, { ...prev, x: prev.x + Math.round(delta.x), y: prev.y + Math.round(delta.y) })
    return snapping ? alignItem(room, index, raw, unit, rooms) : { item: raw }
  }
  if (part.action === 'rotate') {
    const from = difference(difference(start, room), prev)
    const to = { x: from.x + delta.x, y: from.y + delta.y }
    if (Math.hypot(to.x, to.y) < unit * 3) return { item: prev }
    const turn = Math.atan2(from.x * to.y - from.y * to.x, dot(from, to))
    const raw = { ...prev, rotation: degrees(prev.rotation + turn * 180 / Math.PI) }
    return snapping ? alignAngle(room, index, raw, rooms) : { item: raw }
  }
  const { u, v } = axes(prev)
  const { width, depth } = itemSize(prev)
  const item = { ...prev }
  if (part.sx) item.width = Math.max(10, Math.round(width + 2 * part.sx * dot(delta, u)))
  if (part.sy) item.depth = Math.max(10, Math.round(depth + 2 * part.sy * dot(delta, v)))
  return { item }
}

export function adjustmentText({ item, label }: Adjustment, part: number | Grip) {
  const { width, depth } = itemSize(item)
  const value = typeof part === 'number' ? `X ${metres(item.x)} · Y ${metres(item.y)} m` :
    part.action === 'rotate' ? item.rotation + '°' : `${metres(width)} × ${metres(depth)} m`
  return label ? label + '  ·  ' + value : value
}
