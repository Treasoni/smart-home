import { coversPoint, labelPoint } from './geometry'
import { AffectedDevices, setVirtual, sharedWalls, splitPath, splitRoom } from './floorTopology'
import { worldPoints, type PlanRoom, type Point, type Segment } from './plan'

const sub = (p: Point, q: Point) => ({ x: p.x - q.x, y: p.y - q.y })
const cross = (a: Point, b: Point) => a.x * b.y - a.y * b.x
const key = (p: Point) => p.x + ',' + p.y
const midpoint = ({ a, b }: Segment) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 })
const along = ({ a, b }: Segment, p: Point) => (p.x - a.x) * (b.x - a.x) + (p.y - a.y) * (b.y - a.y)
const on = (s: Segment, p: Point) => cross(sub(p, s.a), sub(s.b, s.a)) === 0 &&
  along(s, p) >= 0 && along(s, p) <= along(s, s.b)

function walls(room: PlanRoom) {
  const vertices = worldPoints(room)
  return vertices.map((a, i) => ({ a, b: vertices[(i + 1) % vertices.length] }))
}

function interior(room: PlanRoom): Segment[] {
  const world = (p: Point) => ({ x: room.x + p.x, y: room.y + p.y })
  return room.partitions?.map(s => ({ a: world(s.a), b: world(s.b) })) ?? []
}

function withInterior(room: PlanRoom, lines: Segment[]) {
  const next = { ...room }
  if (lines.length) next.partitions = lines.map(s => ({ a: sub(s.a, room), b: sub(s.b, room) }))
  else delete next.partitions
  return next
}

// Only snap to positions representable on our centimetre grid, including
// diagonal walls. A point rounded off a diagonal would create a tiny gap.
function gcd(a: number, b: number): number { return b ? gcd(b, a % b) : a }
export function snapToWall(rooms: PlanRoom[], raw: Point, fallback: Point, radius: number) {
  let nearest = radius, corner = radius, result = fallback, vertex: Point | undefined
  const consider = (p: Point, endpoint: boolean) => {
    const distance = Math.hypot(raw.x - p.x, raw.y - p.y)
    if (endpoint && distance < corner) { vertex = p; corner = distance }
    if (distance < nearest) { nearest = distance; result = p }
  }
  for (const r of rooms) for (const s of [...walls(r), ...interior(r)]) {
    consider(s.a, true)
    consider(s.b, true)
    const v = sub(s.b, s.a)
    const steps = gcd(Math.abs(v.x), Math.abs(v.y))
    if (!steps) continue
    const i = Math.round(along(s, fallback) / along(s, s.b) * steps)
    if (i > 0 && i < steps) consider({ x: s.a.x + v.x * i / steps, y: s.a.y + v.y * i / steps }, false)
  }
  return vertex ?? result
}

function cut(s: Segment, others: Segment[]) {
  const v = sub(s.b, s.a)
  const points = new Map([[key(s.a), s.a], [key(s.b), s.b]])
  for (const t of others) {
    const w = sub(t.b, t.a), d = sub(t.a, s.a), det = cross(v, w)
    if (!det) {
      for (const p of [t.a, t.b]) if (on(s, p)) points.set(key(p), p)
      continue
    }
    const a = cross(d, w) / det, b = cross(d, v) / det
    if (a < 0 || a > 1 || b < 0 || b > 1) continue
    const x = s.a.x + v.x * a, y = s.a.y + v.y * a
    const p = { x: Math.round(x), y: Math.round(y) }
    if (Math.hypot(p.x - x, p.y - y) > .0001) throw new Error('斜墙交点未落在整厘米，请调整画墙方向')
    points.set(key(p), p)
  }
  const ordered = [...points.values()].sort((a, b) => along(s, a) - along(s, b))
  return ordered.slice(1).map((b, i) => ({ a: ordered[i], b }))
}

// Pending walls form a small planar graph. Keep branches that do not yet
// close a room. When a path connects two edges, consume just that path.
function separator(room: PlanRoom, lines: Segment[]) {
  const perimeter = walls(room)
  const boundary = (p: Point) => perimeter.some(s => on(s, p))
  const graph = new Map<string, { to: Point; edge: Segment }[]>()
  function connect(p: Point, to: Point, edge: Segment) {
    let out = graph.get(key(p))
    if (!out) { out = []; graph.set(key(p), out) }
    out.push({ to, edge })
  }
  for (const edge of lines) {
    connect(edge.a, edge.b, edge)
    connect(edge.b, edge.a, edge)
  }
  for (const start of lines.flatMap(s => [s.a, s.b]).filter(boundary)) {
    const seen = new Set([key(start)])
    const queue: { points: Point[]; used: Segment[] }[] = [{ points: [start], used: [] }]
    for (const { points, used } of queue) {
      const p = points.at(-1)!
      if (used.length && boundary(p)) {
        const path = points.filter((p, i) => !i || i === points.length - 1 ||
          cross(sub(p, points[i - 1]), sub(points[i + 1], p)) !== 0)
        return { path, remaining: lines.filter(s => !used.includes(s)) }
      }
      for (const { to, edge } of graph.get(key(p)) ?? []) {
        if (seen.has(key(to))) continue
        seen.add(key(to))
        queue.push({ points: [...points, to], used: [...used, edge] })
      }
    }
  }
}

// A freestanding closed loop has no path to the exterior. Search the
// remaining graph for a simple cycle without consuming any hanging branches.
function enclosed(lines: Segment[]) {
  const seen = new Set<string>()
  const path: Point[] = [], used: Segment[] = []
  function visit(p: Point): { loop: Point[]; remaining: Segment[] } | undefined {
    if (seen.has(key(p))) {
      const start = path.findIndex(q => key(q) === key(p))
      if (start < 0) return
      const cycle = used.slice(start)
      return { loop: path.slice(start), remaining: lines.filter(s => !cycle.includes(s)) }
    }
    seen.add(key(p))
    path.push(p)
    for (const line of lines) {
      if (line === used.at(-1)) continue
      const next = key(line.a) === key(p) ? line.b : key(line.b) === key(p) ? line.a : undefined
      if (!next) continue
      used.push(line)
      const found = visit(next)
      if (found) return found
      used.pop()
    }
    path.pop()
  }
  if (lines.length < 3) return
  for (const line of lines) {
    const result = visit(line.a)
    if (result) return result
  }
}

// The editor stores simple contours. Represent the open area around an
// interior room as two connected areas. Only the extensions are dashed.
function island(rooms: PlanRoom[], room: PlanRoom, loop: Point[], remaining: Segment[], newId: () => string) {
  if (rooms.length > 38) throw new Error('独立房间与外围分区需要两个空位，全屋最多 40 个房间')
  const one = newId(), two = newId()
  const ids = [room.room_id, one, two]
  const bare = rooms.map(r => r === room ? withInterior(r, []) : r)
  const inside = labelPoint(loop, [], 0)
  let conflict: AffectedDevices | undefined
  for (let i = 0; i < loop.length; i++) {
    const around = [...loop.slice(i), ...loop.slice(0, i)]
    const a = around[0], b = around.at(-1)!
    const side = (p: Point) => Math.sign(cross(sub(b, a), sub(p, a)))
    if (around.slice(1, -1).some(p => side(p) !== side(inside))) continue
    if (remaining.some(s => side(s.a) * side(s.b) < 0)) continue
    try {
      const halves = splitRoom(bare, room.room_id, a, b, one, true)
      const host = halves.find(r => ids.includes(r.room_id) && coversPoint(worldPoints(r), inside))
      if (!host) continue
      let result = splitPath(halves, host, around, two, false)
      const inner = result.find(r => ids.includes(r.room_id) && coversPoint(worldPoints(r), inside))
      if (!inner) continue
      for (const wall of sharedWalls(result)) {
        if (wall.virtual && wall.sides.some(s => s.room_id === inner.room_id)) result = setVirtual(result, wall, false)
      }
      result = result.map(r => ids.includes(r.room_id) ?
        withInterior(r, remaining.filter(s => coversPoint(worldPoints(r), midpoint(s)))) : r)
      return { result, ids }
    } catch (e) {
      if (e instanceof AffectedDevices) conflict = e
      // A different direction may avoid a door or a short corner.
    }
  }
  throw conflict ?? new Error('请把独立房间的一段墙连接到外框后再闭合，避开门窗和短墙')
}

export function drawWall(rooms: PlanRoom[], a: Point, b: Point, newId: () => string,
  onEnclosure?: () => void): PlanRoom[] {
  if (Math.hypot(b.x - a.x, b.y - a.y) < 20) throw new Error('墙段至少需要 20 厘米')
  const stroke = { a, b }
  let updated = rooms, changed = false
  for (const room of rooms) {
    const perimeter = walls(room), existing = interior(room)
    const outline = worldPoints(room)
    const pieces = cut(stroke, [...perimeter, ...existing]).filter(s => {
      const p = midpoint(s)
      return coversPoint(outline, p) && ![...perimeter, ...existing].some(edge => on(edge, p))
    })
    if (!pieces.length) continue
    changed = true
    const lines = [...existing.flatMap(s => cut(s, pieces)), ...pieces]
    if (lines.some(s => Math.hypot(s.a.x - s.b.x, s.a.y - s.b.y) < 20)) {
      throw new Error('交点离墙角太近，请至少留出 20 厘米')
    }
    const pending = [room.room_id]
    updated = updated.map(r => r.room_id === room.room_id ? withInterior(r, lines) : r)
    for (const id of pending) {
      const current = updated.find(r => r.room_id === id)!
      const segments = interior(current)
      const split = separator(current, segments)
      if (!split) {
        const cycle = enclosed(segments)
        if (cycle) {
          const { result, ids } = island(updated, current, cycle.loop, cycle.remaining, newId)
          updated = result
          pending.push(...ids)
          onEnclosure?.()
        }
        continue
      }
      if (updated.length >= 40) throw new Error('户型最多包含 40 个房间')
      const next = newId()
      updated = splitPath(updated, current, split.path, next, false).map(r => {
        if (r.room_id !== next && r.room_id !== id) return r
        const polygon = worldPoints(r)
        return withInterior(r, split.remaining.filter(s => coversPoint(polygon, midpoint(s))))
      })
      pending.push(id, next)
    }
  }
  if (!changed) throw new Error('请在外框内画墙，避开已有墙线')
  return updated
}
