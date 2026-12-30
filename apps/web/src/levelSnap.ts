import {
  clamp, polygonRoom, replaceRoom, resizeFixed, snap, validate, worldPoints, type PlanRoom, type Point,
} from './plan'
import { surroundsBox } from './geometry'

export type LevelGuide = { a: Point; b: Point; roomId: string }
type Part = 'north' | 'east' | 'south' | 'west' | { vertex: number } | undefined
type Axis = keyof Point
type Span = { at: number; low: number; high: number }
type Target = { value: number; distance: number; guide: LevelGuide }
type Candidate = { value: Point; distance: number; guides: LevelGuide[] }

// Each vertex provides a point target. A wall parallel to the guide extends
// that target along its actual span, including the recesses of concave rooms.
function spans(points: Point[], axis: Axis, along: Axis): Span[] {
  return points.map((a, i) => {
    const b = points[(i + 1) % points.length]
    const end = a[axis] === b[axis] ? b[along] : a[along]
    return { at: a[axis], low: Math.min(a[along], end), high: Math.max(a[along], end) }
  })
}

function centreLine(points: Point[], axis: Axis, along: Axis): Span {
  const across = points.map(p => p[axis]), span = points.map(p => p[along])
  return { at: (Math.min(...across) + Math.max(...across)) / 2, low: Math.min(...span), high: Math.max(...span) }
}

// The unknown is a translation of the source points, in world centimetres.
// For drawing a single new point the source is (0, 0) and raw is the cursor.
function match(source: Point[], raw: Point, fallback: Point, refs: PlanRoom[], unit: number,
  active: Record<Axis, boolean>, accept: (p: Point) => boolean) {
  const tolerance = clamp(8 * unit, 1, 15)
  const targets: Record<Axis, Target[]> = { x: [], y: [] }
  const candidates: Candidate[] = []
  const outlines = refs.map(room => {
    const points = worldPoints(room)
    const centre = { x: room.x + room.width / 2, y: room.y + room.depth / 2 }
    // A concavity can put the bounding box centre outside the floor.
    const inside = !room.vertices || surroundsBox(points, centre, 1, 1)
    return { points, roomId: room.room_id, centre: inside ? centre : undefined }
  })

  for (const axis of ['x', 'y'] as const) {
    if (!active[axis]) continue
    const along = axis === 'x' ? 'y' : 'x'
    const moving = spans(source, axis, along)
    const middle = centreLine(source, axis, along)
    for (const { points, roomId, centre } of outlines) {
      function offer(from: Span, to: Span) {
        const value = Math.round(to.at - from.at)
        const distance = Math.abs(value - raw[axis])
        if (distance > tolerance) return
        const low = from.low + raw[along], high = from.high + raw[along]
        if (low > to.high + tolerance || high < to.low - tolerance) return
        const point = (t: number) => axis === 'x' ? { x: to.at, y: t } : { x: t, y: to.at }
        const a = point(Math.min(to.low, low) - 10 * unit)
        const b = point(Math.max(to.high, high) + 10 * unit)
        targets[axis].push({ value, distance, guide: { a, b, roomId } })
      }
      for (const to of spans(points, axis, along)) for (const from of moving) offer(from, to)
      // Points snap to an actual centre; rooms can share just a centre line.
      if (source.length === 1 && centre) {
        offer(middle, { at: centre[axis], low: centre[along], high: centre[along] })
      } else if (source.length >= 3) {
        offer(middle, centreLine(points, axis, along))
      }
    }
  }

  // A point projects normally onto a slope. On a single-axis drag use the
  // intersection with the drag line so the other coordinate stays fixed.
  if (source.length !== 2) for (const { points, roomId } of outlines) {
    points.forEach((a, i) => {
      const b = points[(i + 1) % points.length]
      const dx = b.x - a.x, dy = b.y - a.y
      if (!dx || !dy) return
      for (const p of source) {
        const t = !active.x ? (p.x + fallback.x - a.x) / dx
          : !active.y ? (p.y + fallback.y - a.y) / dy
          : ((p.x + raw.x - a.x) * dx + (p.y + raw.y - a.y) * dy) / (dx * dx + dy * dy)
        if (t < 0 || t > 1) continue
        const value = { x: Math.round(a.x + t * dx) - p.x, y: Math.round(a.y + t * dy) - p.y }
        const distance = Math.hypot(value.x - raw.x, value.y - raw.y)
        if (distance <= tolerance) candidates.push({ value, distance, guides: [{ a, b, roomId }] })
      }
    })
  }

  // Bound the number of full same-floor validations on each pointer move.
  function nearest(axis: Axis): (Target | undefined)[] {
    const choices = new Map<number, Target>()
    const along = axis === 'x' ? 'y' : 'x'
    const length = ({ guide }: Target) => guide.b[along] - guide.a[along]
    for (const target of targets[axis].sort((a, b) => a.distance - b.distance || length(b) - length(a))) {
      if (!choices.has(target.value)) choices.set(target.value, target)
      if (choices.size === 3) break
    }
    return [...choices.values(), undefined]
  }
  const xs = nearest('x'), ys = nearest('y')
  for (const x of xs) for (const y of ys) {
    if (!x && !y) continue
    const value = { x: x?.value ?? fallback.x, y: y?.value ?? fallback.y }
    const guides = [x, y].flatMap(t => t ? [t.guide] : [])
    const distance = Math.hypot(x?.distance ?? 0, y?.distance ?? 0)
    candidates.push({ value, guides, distance })
  }
  // A nearby corner takes precedence over its component edges.
  candidates.sort((a, b) => b.guides.length - a.guides.length || a.distance - b.distance)
  const seen = new Set<string>()
  for (const { value, guides } of candidates) {
    const key = value.x + ',' + value.y
    if (seen.has(key)) continue
    if (accept(value)) return { value, guides }
    seen.add(key)
    if (seen.size === 18) break // 3 × 3 pairs, six single axes and three projections
  }
  return { value: fallback, guides: [] }
}

export function snapLevelPoint(raw: Point, fallback: Point, refs: PlanRoom[], unit: number, accept = (_p: Point) => true) {
  return match([{ x: 0, y: 0 }], raw, fallback, refs, unit, { x: true, y: true }, accept)
}

export function snapLevelRoom(room: PlanRoom, part: Part, delta: Point, refs: PlanRoom[], unit: number, rooms: PlanRoom[]) {
  const points = worldPoints(room)
  function adjust({ x, y }: Point) {
    if (!x && !y) return room
    if (typeof part === 'object') {
      const copy = points.slice()
      const p = copy[part.vertex]
      copy[part.vertex] = { x: p.x + x, y: p.y + y }
      return polygonRoom(room, copy)
    }
    if (part === 'east') return resizeFixed(room, { width: room.width + x })
    if (part === 'south') return resizeFixed(room, { depth: room.depth + y })
    if (part === 'west') return resizeFixed(room, { x: room.x + x, width: room.width - x })
    if (part === 'north') return resizeFixed(room, { y: room.y + y, depth: room.depth - y })
    return { ...room, x: room.x + x, y: room.y + y }
  }
  const raw = { x: part === 'north' || part === 'south' ? 0 : delta.x,
    y: part === 'east' || part === 'west' ? 0 : delta.y }
  const fallback = { x: snap(raw.x), y: snap(raw.y) }
  const active = { x: Math.abs(raw.x) >= unit / 2, y: Math.abs(raw.y) >= unit / 2 }
  if (!refs.length || (!active.x && !active.y)) return { value: adjust(fallback), guides: [] }
  let source = points
  if (typeof part === 'object') source = [points[part.vertex]]
  else if (part) {
    const index = { north: 0, east: 1, south: 2, west: 3 }[part]
    source = [points[index], points[(index + 1) % 4]]
  }
  const { value, guides } = match(source, raw, fallback, refs, unit, active,
    p => !validate(replaceRoom(rooms, adjust(p)), rooms))
  return { value: adjust(value), guides }
}
