import type { Edge, Opening, Point } from './plan'

const epsilon = 1e-7 // centimetres; touching the boundary is legal
const limit = epsilon - 1e-10 // allow roundoff when projecting an inset edge

export function openingWidth(o: Opening | Opening['kind']) {
  if (typeof o !== 'string' && o.width !== undefined) return o.width
  return (typeof o === 'string' ? o : o.kind) === 'door' ? 90 : 120
}
export const openingHeight = (o: Opening) => o.height ?? (o.kind === 'door' ? 210 : 120)
export const sillHeight = (o: Opening) => o.kind === 'window' ? o.sill ?? 90 : 0

export type Sector = { origin: Point; u: Point; v: Point; radius: number }

// u points from the hinge to the latch. v follows the fully opened leaf.
// The wall normal already accounts for either polygon winding.
export function sweeps(edge: Edge, o: Opening): Sector[] {
  if (o.kind !== 'door' || o.door_type === 'sliding') return []
  const { a, b, length } = edge
  const width = openingWidth(o)
  const radius = o.door_type === 'double' ? width / 2 : width
  const x = (b.x - a.x) / length, y = (b.y - a.y) / length
  const direction = o.direction === 'out' ? 1 : -1
  const v = { x: direction * edge.nx, y: direction * edge.ny }
  const signs = o.door_type === 'double' ? [1, -1] : [o.hinge === 'end' ? -1 : 1]
  return signs.map(sign => {
    const offset = (o.offset ?? length / 2) - sign * width / 2
    return { origin: { x: a.x + offset * x, y: a.y + offset * y }, u: { x: sign * x, y: sign * y }, v, radius }
  })
}

// Include axis extrema on oblique walls so an exterior arc fits both views.
export function sweepPoints({ origin, u, v, radius }: Sector): Point[] {
  const directions = [u, v]
  for (const sign of [-1, 1]) {
    if (sign * u.x > 0 && sign * v.x > 0) directions.push({ x: sign, y: 0 })
    if (sign * u.y > 0 && sign * v.y > 0) directions.push({ x: 0, y: sign })
  }
  return [origin, ...directions.map(d => ({ x: origin.x + radius * d.x, y: origin.y + radius * d.y }))]
}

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
  return (a.x + t * dx) ** 2 + (a.y + t * dy) ** 2 <= (door.radius - limit) ** 2
}

function interior({ origin, u, v }: Sector, distance: number) {
  return { x: origin.x + distance * (u.x + v.x), y: origin.y + distance * (u.y + v.y) }
}

export function blocksSweep(door: Sector, center: Point, size: { width: number; depth: number }) {
  const { radius } = door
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
  const combined = a.radius + b.radius - 2 * limit
  if (dx * dx + dy * dy > combined ** 2) return false
  // The point dividing the centre line in proportion to the two radii
  // lies inside both disks. If a quadrant excludes it, any remaining
  // overlap must cross a radial edge within both disks.
  const ratio = (b.radius - limit) / combined
  const mid = { x: b.origin.x + dx * ratio, y: b.origin.y + dy * ratio }
  if ([a, b].every(door => {
    const p = local(door, mid)
    return p.x >= limit && p.y >= limit
  })) return true
  function crosses(from: Sector, to: Sector) {
    const start = interior(from, epsilon)
    return [from.u, from.v].some(axis => cutsSweep(to, start, {
      x: start.x + (from.radius - 2 * epsilon) * axis.x,
      y: start.y + (from.radius - 2 * epsilon) * axis.y,
    }))
  }
  return crosses(a, b) || crosses(b, a)
}
