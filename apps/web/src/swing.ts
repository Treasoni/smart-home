import type { Edge, Opening, Point } from './plan'

const radius = 90
const epsilon = 1e-7 // centimetres; touching the boundary is legal
const innerRadius = radius - epsilon
const limit = epsilon - 1e-10 // allow roundoff when projecting an inset edge

export const openingWidth = (kind: Opening['kind']) => kind === 'door' ? radius : 120

// Door-local axes: u along the closed leaf, v along the fully open leaf.
// The inward normal comes from the polygon winding, independent of the hinge.
export function swing(edge: Edge, opening: Opening) {
  const { a, b, length } = edge
  const sign = opening.hinge === 'end' ? -1 : 1
  const x = (b.x - a.x) / length, y = (b.y - a.y) / length
  const offset = (opening.offset ?? length / 2) - sign * radius / 2
  return {
    origin: { x: a.x + offset * x, y: a.y + offset * y },
    u: { x: sign * x, y: sign * y }, v: { x: -edge.nx, y: -edge.ny },
  }
}

type Sector = ReturnType<typeof swing>

function local({ origin, u, v }: Sector, p: Point) {
  const x = p.x - origin.x, y = p.y - origin.y
  return { x: u.x * x + u.y * y, y: v.x * x + v.y * y }
}

// Clip a segment to the open quadrant, then test its closest point against
// the circle. This includes segments that cross the arc with both ends outside.
export function cutsSweep(door: Sector, start: Point, end: Point) {
  const a = local(door, start), b = local(door, end)
  let lo = 0, hi = 1
  for (const axis of ['x', 'y'] as const) {
    const p = a[axis], q = b[axis]
    if (p < limit && q < limit) return false
    if (p < limit) lo = Math.max(lo, (limit - p) / (q - p))
    if (q < limit) hi = Math.min(hi, (limit - p) / (q - p))
  }
  if (lo > hi) return false
  const dx = b.x - a.x, dy = b.y - a.y
  const t = Math.min(hi, Math.max(lo, -(a.x * dx + a.y * dy) / (dx * dx + dy * dy || 1)))
  return (a.x + t * dx) ** 2 + (a.y + t * dy) ** 2 <= (radius - limit) ** 2
}

function interior({ origin, u, v }: Sector, distance: number) {
  return { x: origin.x + distance * (u.x + v.x), y: origin.y + distance * (u.y + v.y) }
}

export function blocksSweep(door: Sector, center: Point, size: { width: number; depth: number }) {
  const dx = size.width / 2, dy = size.depth / 2
  const left = center.x - dx, right = center.x + dx, top = center.y - dy, bottom = center.y + dy
  if (Math.abs(door.origin.x - center.x) >= radius + dx ||
      Math.abs(door.origin.y - center.y) >= radius + dy) return false
  // The rectangle can contain the entire sweep without a crossing.
  const p = interior(door, radius / 2)
  if (p.x > left && p.x < right && p.y > top && p.y < bottom) return true
  const corners = [{ x: left, y: top }, { x: right, y: top }, { x: right, y: bottom }, { x: left, y: bottom }]
  return corners.some((a, i) => cutsSweep(door, a, corners[(i + 1) % 4]))
}

export function sweepsOverlap(a: Sector, b: Sector) {
  const dx = a.origin.x - b.origin.x, dy = a.origin.y - b.origin.y
  if (dx * dx + dy * dy > (2 * (radius - limit)) ** 2) return false
  // For equal radii the midpoint is in both disks. If it is outside one
  // quadrant, the path to any overlap crosses a radial edge inside both
  // disks. Inset these edges slightly to distinguish shared edges from area.
  const mid = { x: b.origin.x + dx / 2, y: b.origin.y + dy / 2 }
  if ([a, b].every(door => {
    const p = local(door, mid)
    return p.x >= limit && p.y >= limit
  })) return true
  function crosses(from: Sector, to: Sector) {
    const start = interior(from, epsilon)
    return [from.u, from.v].some(axis => cutsSweep(to, start, {
      x: start.x + (innerRadius - epsilon) * axis.x,
      y: start.y + (innerRadius - epsilon) * axis.y,
    }))
  }
  return crosses(a, b) || crosses(b, a)
}
