import { difference, dot } from './furniture'
import { contourError, coversPoint, surroundsBox, twiceArea } from './geometry'
import { edges, polygonRoom, worldPoints, type Edge, type Opening, type PlanRoom, type Point, type Wall } from './plan'
import { remapSurfaces } from './surfaces'
import { openingHeight, openingWidth, sillHeight } from './swing'
import { openPair, overlapSpan, sharedSpans } from './wallSpans'

type Owner = { room_id: string; wall: Wall }
type OpeningRef = { room_id: string; index: number }
type Segment = { a: Point; b: Point }
export type SharedWall = Segment & { sides: Owner[]; openings: OpeningRef[]; virtual: boolean }
export type ConversionIssue = {
  message: string; room_id: string; other_id: string; point: Point
  align?: { wall: Wall; delta: Point }
}

const epsilon = 1e-6
const add = (a: Point, b: Point) => ({ x: a.x + b.x, y: a.y + b.y })
const scale = (p: Point, k: number) => ({ x: p.x * k, y: p.y * k })
const round = (p: Point) => ({ x: Math.round(p.x), y: Math.round(p.y) })
const cross = (a: Point, b: Point) => a.x * b.y - a.y * b.x
const same = (a: Point, b: Point) => a.x === b.x && a.y === b.y
const vector = (s: Segment) => difference(s.b, s.a)
const at = (s: Segment, t: number) => add(s.a, scale(vector(s), t))
const owner = (room: PlanRoom, edge: Edge): Owner => ({ room_id: room.room_id, wall: edge.wall })
const hasSide = (wall: SharedWall, roomId: string) => wall.sides.some(s => s.room_id === roomId)

// The reference edge and the opposite edge may each start well outside the
// actual shared span. Use the reference edge's centimetres for both sides.
type Projected = OpeningRef & { opening: Opening; center: number; sign: number }
function equivalent(a: Projected, b: Projected) {
  const x = a.opening, y = b.opening
  if (Math.abs(a.center - b.center) > epsilon || x.kind !== y.kind ||
    openingWidth(x) !== openingWidth(y) || openingHeight(x) !== openingHeight(y) ||
    sillHeight(x) !== sillHeight(y)) return false
  if (x.kind !== 'door') return true
  const type = x.door_type ?? 'single'
  if (type !== (y.door_type ?? 'single')) return false
  const end = (sign: number, side?: string) => sign * (side === 'end' ? -1 : 1)
  if (type === 'sliding') return end(a.sign, x.slide) === end(b.sign, y.slide)
  // Opposing room normals reverse in/out. The hinge depends on the direction
  // the polygon was traced, independently of that normal.
  return (x.direction ?? 'in') !== (y.direction ?? 'in') &&
    (type === 'double' || end(a.sign, x.hinge) === end(b.sign, y.hinge))
}

function fullyShared(room: PlanRoom, edge: Edge, neighbor: PlanRoom, center: number, radius: number) {
  const spans = sharedSpans(room, edge, [{ room: neighbor, edges: edges(neighbor) }])
  const covered = spans.reduce((length, { from, to }) =>
    length + Math.max(0, Math.min(center + radius, to) - Math.max(center - radius, from)), 0)
  return covered >= 2 * radius - epsilon
}

function topology(rooms: PlanRoom[], issues?: ConversionIssue[], duplicates?: OpeningRef[]) {
  const walls: SharedWall[] = []
  const parts = rooms.map(edges)
  const margin = issues ? 10 : 0
  for (let i = 0; i < rooms.length; i++) for (let j = i + 1; j < rooms.length; j++) {
    const room = rooms[i], other = rooms[j]
    if (room.x > other.x + other.width + margin || other.x > room.x + room.width + margin ||
      room.y > other.y + other.depth + margin || other.y > room.y + room.depth + margin) continue
    for (const edge of parts[i]) for (const opposite of parts[j]) {
      const span = overlapSpan(room, edge, other, opposite)
      const point = (d: number) => round(add(room, at(edge, d / edge.length)))
      if (!span) {
        if (!issues || edge.nx * opposite.nx + edge.ny * opposite.ny >= 0 ||
          cross(vector(edge), vector(opposite))) continue
        const delta = difference(add(other, opposite.a), add(room, edge.a))
        const gap = dot(delta, { x: edge.nx, y: edge.ny })
        if (gap <= epsilon || gap > margin + epsilon) continue
        const start = dot(delta, vector(edge)) / edge.length
        const end = start + dot(vector(opposite), vector(edge)) / edge.length
        const from = Math.max(0, Math.min(start, end)), to = Math.min(edge.length, Math.max(start, end))
        if (to - from < 20) continue
        const [base, peer, side] = edge.length <= opposite.length ? [room, other, edge] : [other, room, opposite]
        const align = side.nx * side.ny === 0 ?
          { wall: side.wall, delta: round({ x: side.nx * gap, y: side.ny * gap }) } : undefined
        issues.push({ room_id: base.room_id, other_id: peer.room_id, point: point((from + to) / 2), align,
          message: '两面墙之间相距 ' + +(gap.toFixed(1)) + ' 厘米，请确认是否相连' })
        continue
      }
      const { from, to, start, sign } = span
      const wall: SharedWall = {
        a: point(from), b: point(to), sides: [owner(room, edge), owner(other, opposite)], openings: [],
        virtual: openPair(room, other),
      }
      const projected: Projected[] = []
      function collect(source: PlanRoom, side: Edge, origin: number, direction: number, neighbor: PlanRoom) {
        source.openings.forEach((opening, index) => {
          if (opening.wall !== side.wall) return
          const local = opening.offset ?? side.length / 2
          const center = origin + direction * local
          const radius = openingWidth(opening) / 2
          if (center + radius <= from + epsilon || center - radius >= to - epsilon) return
          if (center - radius < from - epsilon || center + radius > to + epsilon) {
            if (!fullyShared(source, side, neighbor, local, radius)) {
              issues?.push({ room_id: source.room_id, other_id: neighbor.room_id, point: point(center),
                message: '开口跨过共墙端点，请核对连接的房间' })
              return
            }
            // Redundant vertices on the opposite face are not junctions.
            // Expose the opening once, on the segment containing its centre.
            const along = direction * center
            if (along < Math.min(direction * from, direction * to) - epsilon ||
              along >= Math.max(direction * from, direction * to) - epsilon) return
          }
          const ref = { room_id: source.room_id, index }
          const candidate = { ...ref, opening, center, sign: direction }
          for (const p of projected) {
            if (p.room_id === source.room_id) continue
            if (equivalent(p, candidate)) {
              duplicates?.push(ref)
              return
            }
            if (Math.abs(p.center - center) < openingWidth(p.opening) / 2 + radius + 10 - epsilon) {
              issues?.push({ room_id: source.room_id, other_id: neighbor.room_id, point: point(center),
                message: '共墙两侧的门窗位置、尺寸或开启方向不一致，请核对' })
            }
          }
          projected.push(candidate)
          wall.openings.push(ref)
        })
      }
      collect(room, edge, 0, 1, other)
      collect(other, opposite, start, sign, room)
      walls.push(wall)
    }
  }
  return walls
}

export const sharedWalls = (rooms: PlanRoom[]) => topology(rooms)

export function conversionIssues(rooms: PlanRoom[]) {
  const issues: ConversionIssue[] = []
  const walls = topology(rooms, issues)
  return issues.filter((issue, i) => {
    // A partially shared side cannot move independently to close a gap.
    if (issue.align && walls.some(w => w.sides.some(s =>
      s.room_id === issue.room_id && s.wall === issue.align?.wall))) delete issue.align
    return issues.findIndex(o => o.room_id === issue.room_id && o.message === issue.message &&
      same(o.point, issue.point)) === i
  })
}

function withoutOpenings(rooms: PlanRoom[], refs: OpeningRef[]) {
  if (!refs.length) return rooms
  return rooms.map(room => {
    const indices = new Set(refs.filter(r => r.room_id === room.room_id).map(r => r.index))
    return indices.size ? { ...room, openings: room.openings.filter((_, i) => !indices.has(i)) } : room
  })
}

export function normalizeOpenings(rooms: PlanRoom[]) {
  const duplicates: OpeningRef[] = []
  topology(rooms, undefined, duplicates)
  return withoutOpenings(rooms, duplicates)
}

function link(room: PlanRoom, id: string, active: boolean) {
  if (!!room.open_sides?.includes(id) === active) return room
  const result = { ...room, open_sides: active ? [...(room.open_sides ?? []), id] :
    room.open_sides?.filter(r => r !== id) }
  if (!result.open_sides?.length) delete result.open_sides
  return result
}

export function setVirtual(rooms: PlanRoom[], wall: SharedWall, virtual: boolean) {
  const [a, b] = wall.sides.map(s => s.room_id)
  const source = virtual ? normalizeOpenings(rooms) : rooms
  const spans = sharedWalls(source).filter(w => hasSide(w, a) && hasSide(w, b))
  if (!spans.length) throw new Error('未找到共墙，请重新选择')
  const next = virtual ? withoutOpenings(source, spans.flatMap(w => w.openings)) : source
  return next.map(r => r.room_id === a ? link(r, b, virtual) : r.room_id === b ? link(r, a, virtual) : r)
}

// Keep a source edge on each fragment so a polygon cut can preserve wall
// finishes and openings even when its vertex indices change.
type Fragment = Segment & { source?: Wall }

function fragments(room: PlanRoom, cuts: Point[]): Fragment[] {
  return edges(room).flatMap(edge => {
    const a = add(room, edge.a), b = add(room, edge.b), d = vector(edge)
    const position = (p: Point) => dot(difference(p, a), d)
    const inner = cuts.filter(p => !cross(d, difference(p, a)) && position(p) > 0 &&
      position(p) < dot(d, d)).sort((p, q) => position(p) - position(q))
    const points = [a, ...inner, b]
    return points.slice(1).map((p, i) => ({ a: points[i], b: p, source: edge.wall }))
  })
}

function shape(room: PlanRoom, path: Fragment[], roomId: string): PlanRoom {
  const points = path.map(s => s.a)
  const error = contourError(points)
  if (error) throw new Error(error)
  if (twiceArea(points) * twiceArea(worldPoints(room)) <= 0) throw new Error('隔墙不能越过房间边界')
  const next = polygonRoom({ ...room, room_id: roomId, openings: [] }, points)
  if (path.length === 4 && !room.vertices && path.every(s => s.a.x === s.b.x || s.a.y === s.b.y)) {
    delete next.vertices
  }
  const oldEdges = edges(room), newEdges = edges(next)
  const mapped = path.map(s => ({ source: s.source, edge: newEdges.find(e => same(s.a, add(next, e.a)))! }))
  for (const opening of room.openings) {
    const old = oldEdges.find(e => e.wall === opening.wall)!
    const center = add(room, at(old, (opening.offset ?? old.length / 2) / old.length))
    for (const { source, edge } of mapped) {
      if (source !== opening.wall) continue
      // Project onto the new edge. The normal displacement follows a moved
      // wall, while the centre on a shortened adjoining wall stays fixed.
      const offset = dot(difference(center, add(next, edge.a)), vector(edge)) / edge.length
      const clearance = openingWidth(opening) / 2 + 10
      if (Math.min(offset, edge.length - offset) < clearance - epsilon) continue
      const result = { ...opening, wall: edge.wall }
      if (opening.offset !== undefined || Math.abs(offset - edge.length / 2) > epsilon) {
        result.offset = Math.round(offset)
      }
      next.openings.push(result)
      break
    }
  }
  return remapSurfaces(next, wall => mapped.filter(m => m.source === wall).map(m => m.edge.wall))
}

function checkOpenings(original: PlanRoom, pieces: PlanRoom[]) {
  if (pieces.reduce((n, p) => n + p.openings.length, 0) !== original.openings.length) {
    throw new Error('隔墙与门窗冲突，请在门窗两侧各留 10 厘米')
  }
}

function integerPoint(p: Point) {
  const result = round(p)
  if (Math.abs(p.x - result.x) > epsilon || Math.abs(p.y - result.y) > epsilon) {
    throw new Error('交点落在不足一厘米的位置，请沿斜墙调整隔墙端点')
  }
  return result
}

// Include a corner intersection once. With a concave outline the infinite
// line may meet multiple interior spans, so use the span under the gesture.
function chord(room: PlanRoom, a: Point, b: Point) {
  const d = difference(b, a)
  if (!dot(d, d)) throw new Error('请拖动画出一段隔墙')
  const points = worldPoints(room)
  const hits = new Map<number, Fragment>()
  for (const edge of fragments(room, [])) {
    const v = vector(edge), delta = difference(edge.a, a)
    const determinant = cross(d, v)
    if (!determinant) continue
    const t = cross(delta, d) / determinant
    if (t >= 0 && t <= 1) hits.set(cross(delta, v) / determinant, edge)
  }
  const sorted = [...hits.keys()].sort((l, r) => l - r)
  const spans = sorted.slice(1).flatMap((end, i) => {
    const start = sorted[i]
    if (start >= 1 || end <= 0 || !surroundsBox(points, at({ a, b }, (start + end) / 2), .001, .001)) return []
    return [[start, end]]
  })
  if (spans.length !== 1) throw new Error('请在房间内画一条连续的隔墙，避开外墙和凹角')
  return spans[0].map(t => {
    const side = hits.get(t)!, point = at({ a, b }, t)
    // On a horizontal/vertical boundary the nearest centimetre is still
    // exactly on that boundary. Never round across a sloping exterior.
    return side.a.x === side.b.x || side.a.y === side.b.y ? round(point) : integerPoint(point)
  })
}

export function splitRoom(rooms: PlanRoom[], roomId: string, a: Point, b: Point, newId: string, virtual: boolean) {
  const room = rooms.find(r => r.room_id === roomId)
  if (!room || rooms.some(r => r.room_id === newId)) throw new Error('请重新选择要划分的区域')
  if (room.partitions?.length) throw new Error('请使用连续画墙连接已有短墙，或先移除短墙')
  return splitPath(rooms, room, chord(room, a, b), newId, virtual)
}

// A boundary-to-boundary path can include bends. Both resulting contours
// share the same cut in opposite directions, preserving every original edge.
export class AffectedDevices extends Error {
  constructor(readonly ids: string[], message: string) { super(message) }
}

export function splitPath(rooms: PlanRoom[], room: PlanRoom, points: Point[], newId: string, virtual: boolean) {
  const roomId = room.room_id
  const ends = [points[0], points.at(-1)!]
  const path = fragments(room, ends)
  const [i, j] = ends.map(p => path.findIndex(s => same(s.a, p))).sort((x, y) => x - y)
  if (i < 0 || i === j) throw new Error('隔墙需连接到两侧边界')
  const forward = same(points[0], path[i].a) ? points : [...points].reverse()
  const pieces = (line: Point[]) => line.slice(1).map((b, k) => ({ a: line[k], b }))
  const first = [...path.slice(i, j), ...pieces([...forward].reverse())]
  const second = [...path.slice(j), ...path.slice(0, i), ...pieces(forward)]
  // Keep the left/top region's identity regardless of the drawing direction.
  const [p, q] = [path[i].a, path[j].a]
  const vertical = Math.abs(p.y - q.y) >= Math.abs(p.x - q.x)
  const retainFirst = (vertical ? p.y - q.y : q.x - p.x) * twiceArea(worldPoints(room)) > 0
  let kept = shape(room, retainFirst ? first : second, roomId)
  let fresh = shape(room, retainFirst ? second : first, newId)
  checkOpenings(room, [kept, fresh])
  const region = worldPoints(fresh)
  const intoNew = room.items.map(item => surroundsBox(region, add(room, item), .001, .001))
  const lamps = room.items.flatMap((item, index) => intoNew[index] && item.binding_id ? [item.binding_id] : [])
  const affected = room.points?.filter(point => !coversPoint(worldPoints(kept), add(room, point)) ||
    (point.item !== undefined && intoNew[point.item])) ?? []
  if (lamps.length || affected.length) {
    throw new AffectedDevices([...lamps, ...affected.map(p => p.binding_id)], lamps.length ?
      '隔墙会改变已关联灯具的房间，请先核对灯具位置' : '隔墙会改变设备点位的房间，请核对位置')
  }
  if (room.points?.length) {
    kept.points = kept.points?.map(p => p.item === undefined ? p :
      { ...p, item: p.item - intoNew.slice(0, p.item).filter(Boolean).length })
    delete fresh.points
  }
  kept.items = kept.items.filter((_, index) => !intoNew[index])
  fresh.items = fresh.items.filter((_, index) => intoNew[index])
  kept = link(kept, newId, virtual)
  fresh = link(fresh, roomId, virtual)
  let result = rooms.flatMap(r => r === room ? [kept, fresh] : [r])
  // Existing virtual borders are inherited only where the neighbouring
  // region still touches that fragment. Update the reciprocal reference too.
  if (room.open_sides?.length) {
    const shared = sharedWalls(result)
    for (const id of room.open_sides) for (const part of [roomId, newId]) {
      const touches = shared.some(w => hasSide(w, id) && hasSide(w, part))
      result = result.map(r => r.room_id === id ? link(r, part, touches) :
        r.room_id === part ? link(r, id, touches) : r)
    }
  }
  return result
}

function contiguous(walls: SharedWall[], selected: SharedWall): Segment {
  const d = vector(selected)
  const collinear = (p: Point) => cross(difference(p, selected.a), d) === 0
  const axis = (p: Point) => dot(difference(p, selected.a), d)
  const spans = walls.filter(w => collinear(w.a) && collinear(w.b))
    .map(w => axis(w.a) < axis(w.b) ? w : { ...w, a: w.b, b: w.a })
    .sort((x, y) => axis(x.a) - axis(y.a))
  const runs: Segment[] = []
  for (const span of spans) {
    const last = runs[runs.length - 1]
    if (!last || axis(span.a) > axis(last.b)) runs.push({ a: span.a, b: span.b })
    else if (axis(span.b) > axis(last.b)) last.b = span.b
  }
  const run = runs.find(s => axis(s.a) <= 0 && axis(s.b) >= axis(selected.b))
  if (run) return run
  throw new Error('共墙位置已变化，请重新选择')
}

const areaSum = (rooms: PlanRoom[]) => rooms.reduce((s, room) => s + Math.abs(twiceArea(worldPoints(room))), 0)

function slide(rooms: PlanRoom[], line: Segment, delta: Point) {
  const d = vector(line)
  const distance = cross(d, delta)
  if (!distance) return rooms
  const shift = scale({ x: -d.y, y: d.x }, distance / dot(d, d))
  function moving(s: Segment) {
    if (cross(d, vector(s)) || cross(d, difference(s.a, line.a))) return false
    const t = dot(d, difference(at(s, .5), line.a))
    return t > 0 && t < dot(d, d)
  }
  // A shared corner slides *along* its adjoining wall. On a partially
  // shared edge a short return preserves the original exterior outline.
  function endpoint(point: Point, self: Segment, adjacent: Segment) {
    if (!moving(self) && !moving(adjacent)) return point
    const support = vector(moving(self) ? adjacent : self)
    const det = cross(d, support)
    if (det) return integerPoint(add(point, scale(support, distance / det)))
    return moving(self) ? integerPoint(add(point, shift)) : point
  }
  return rooms.map(room => {
    const path = fragments(room, [line.a, line.b])
    if (!path.some(moving)) return room
    const moved = path.map((s, index) => ({
      source: s.source,
      a: endpoint(s.a, s, path[(index + path.length - 1) % path.length]),
      b: endpoint(s.b, s, path[(index + 1) % path.length]),
    }))
    const joined = moved.flatMap((s, index): Fragment[] => {
      const following = moved[(index + 1) % moved.length]
      return same(s.b, following.a) ? [s] : [s, { a: s.b, b: following.a }]
    })
    const result = shape(room, joined, room.room_id)
    checkOpenings(room, [result])
    return result
  })
}

// shape visits openings in their original order and checkOpenings rejects
// a slide that drops any. The same room and index therefore identify a
// single opening even when its edge number changes at a partial boundary.
function openingNeighbors(walls: SharedWall[]) {
  const neighbors = new Map<string, string>()
  for (const { sides, openings } of walls) {
    for (const { room_id, index } of openings) {
      const peer = sides[0].room_id === room_id ? sides[1] : sides[0]
      neighbors.set(room_id + '/' + index, peer.room_id)
    }
  }
  return neighbors
}

export function moveSharedWall(rooms: PlanRoom[], wall: SharedWall, delta: Point) {
  const walls = sharedWalls(rooms)
  const result = slide(rooms, contiguous(walls, wall), delta)
  if (result === rooms) return rooms
  if (areaSum(result) !== areaSum(rooms)) throw new Error('移动会改变外轮廓，请调整隔墙端点')
  // A large drag or numeric edit can pass a T junction in one step. Its
  // final position can be valid geometrically but open onto a different room.
  if (rooms.some(r => r.openings.length)) {
    const before = openingNeighbors(walls), after = openingNeighbors(sharedWalls(result))
    if (before.size !== after.size || [...before].some(([key, peer]) => after.get(key) !== peer)) {
      throw new Error('移动会改变门窗或门洞相邻的房间，请先调整开口位置')
    }
  }
  return result
}

export function alignGap(rooms: PlanRoom[], issue: ConversionIssue) {
  const room = rooms.find(r => r.room_id === issue.room_id)
  const line = room && fragments(room, []).find(s => s.source === issue.align?.wall)
  if (!issue.align || !line || !room) throw new Error('此处需要手动核对墙体位置')
  const [aligned] = slide([room], line, issue.align.delta)
  return rooms.map(r => r === room ? aligned : r)
}
