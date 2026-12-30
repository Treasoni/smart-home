import type { Edge, Opening, PlanRoom, Point, Wall } from './plan'
import { openingWidth, sillHeight } from './swing'

// Project the opposite edge into distances along the original directed edge.
// A mere corner contact or a same-facing edge is never a shared wall.
export function overlapSpan(room: Point, edge: Edge, next: Point, other: Edge) {
  const { a, b, length, nx, ny } = edge
  if (nx * other.nx + ny * other.ny >= 0) return
  const dx = b.x - a.x, dy = b.y - a.y
  const x = next.x + other.a.x - room.x - a.x, y = next.y + other.a.y - room.y - a.y
  const ex = other.b.x - other.a.x, ey = other.b.y - other.a.y
  if (x * dy !== y * dx || ex * dy !== ey * dx) return
  const start = (x * dx + y * dy) / length
  const sign = Math.sign(ex * dx + ey * dy)
  const end = start + sign * other.length
  const from = Math.max(0, Math.min(start, end)), to = Math.min(length, Math.max(start, end))
  if (to - from >= 1e-6) return { from, to, start, sign }
}

export const openPair = (room: PlanRoom, next: PlanRoom) =>
  !!room.open_sides?.includes(next.room_id) && !!next.open_sides?.includes(room.room_id)

function solidRuns(length: number, virtual: Span[]) {
  const result: Span[] = []
  let start = 0
  for (const { from, to } of virtual.sort((a, b) => a.from - b.from)) {
    if (from - start >= 1e-6) result.push({ from: start, to: from })
    start = Math.max(start, to)
  }
  if (length - start >= 1e-6) result.push({ from: start, to: length })
  return result
}

type Span = { from: number; to: number }
type Boundary = { room: PlanRoom; edges: Edge[] }
export type Perimeter = Boundary & { active?: Opening; rank: number; inspectingWall?: Wall }

export function sharedSpans<T extends Boundary>(room: PlanRoom, edge: Edge, plan: T[]) {
  const result = []
  for (const peer of plan) {
    const next = peer.room
    if (room.room_id === next.room_id || room.x > next.x + next.width || next.x > room.x + room.width ||
      room.y > next.y + next.depth || next.y > room.y + room.depth) continue
    for (const other of peer.edges) {
      const span = overlapSpan(room, edge, next, other)
      if (span) result.push({ ...span, peer, other })
    }
  }
  return result
}

function slice(edge: Edge, { from, to }: Span) {
  const point = (offset: number) => ({
    x: edge.a.x + (edge.b.x - edge.a.x) * offset / edge.length,
    y: edge.a.y + (edge.b.y - edge.a.y) * offset / edge.length,
  })
  return { ...edge, a: point(from), b: point(to), length: to - from }
}

export function physicalEdges(room: PlanRoom, parts: Edge[], plan: Boundary[]) {
  if (!room.open_sides?.length) return parts
  const peers = plan.filter(p => openPair(room, p.room))
  return parts.flatMap(edge => {
    const gaps = sharedSpans(room, edge, peers)
    if (!gaps.length) return [edge]
    return solidRuns(edge.length, gaps).map(span => slice(edge, span))
  })
}

// Split at the exact endpoints of shared boundaries. The adjoining room may
// traverse the same line in either direction and start partway along it.
export function wallSections(boundary: Perimeter, edge: Edge, plan: Perimeter[]) {
  const { room } = boundary
  const { length } = edge
  const virtual: Span[] = []
  const inspect = boundary.inspectingWall === edge.wall
  const shared: (Span & { inspected: boolean })[] = []
  const gaps: (Span & { opening: Opening; active: boolean })[] = []
  function addGap(opening: Opening, center: number, active: boolean, start = 0, end = length) {
    const radius = openingWidth(opening) / 2
    const from = Math.max(start, center - radius), to = Math.min(end, center + radius)
    if (from < to) gaps.push({ from, to, opening, active })
  }
  const local = room.openings.filter(o => o.wall === edge.wall)
  for (const gap of local) addGap(gap, gap.offset ?? length / 2, gap === boundary.active)
  const doors = local.filter(o => o.kind === 'door')
  for (const { from, to, start, sign, peer, other } of sharedSpans(room, edge, plan)) {
    if (openPair(room, peer.room)) {
      virtual.push({ from, to })
      continue
    }
    shared.push({ from, to, inspected: peer.inspectingWall === other.wall })
    for (const opposite of peer.room.openings) {
      if (opposite.wall !== other.wall) continue
      // A high transom in a taller neighbor may sit entirely above this wall.
      if (inspect && sillHeight(opposite) >= room.height - 8) continue
      const center = start + sign * (opposite.offset ?? other.length / 2)
      addGap(opposite, center, opposite === peer.active, from, to)
      // Draw a shared door once, preferring the selected room's hardware.
      if (opposite.kind === 'door' && peer.rank < boundary.rank) {
        const duplicate = doors.findIndex(o => Math.abs((o.offset ?? length / 2) - center) < 1e-6)
        if (duplicate !== -1) doors.splice(duplicate, 1)
      }
    }
  }
  // Inspect the entire selected face, including any shared spans. A door
  // crossing a neighbor's corner should still receive a single frame.
  const breaks = [...virtual, ...gaps, ...(inspect ? [] : shared)]
  const cuts = [0, length, ...breaks.flatMap(s => [s.from, s.to])].sort((a, b) => a - b)
  const sections = cuts.slice(1).flatMap((to, index) => {
    const from = cuts[index], center = (from + to) / 2
    const contains = (span: Span) => span.from < center && center < span.to
    if (to - from < 1e-6 || virtual.some(contains)) return []
    return [{ from, to, shared: !inspect && shared.some(contains), gap: gaps.find(contains) }]
  })
  return { sections, doors, shared, inspect, solid: solidRuns(length, virtual) }
}

// An unobstructed passage must not leave a dark seam in the immersive floor.
// Closed rooms retain the cheaper whole-contour shadow.
export function wallContacts(boundary: Perimeter, walls: ReturnType<typeof wallSections>[]) {
  if (!boundary.room.open_sides?.length && !walls.some(w => w.sections.some(s => s.gap?.opening.kind === 'passage'))) return
  return walls.flatMap(({ sections }, i) => sections.flatMap(s => {
    if (s.gap && !sillHeight(s.gap.opening)) return []
    return [slice(boundary.edges[i], s)]
  }))
}
