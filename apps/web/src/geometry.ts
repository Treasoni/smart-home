import type { Point } from './plan'

export function twiceArea(points: Point[]) {
  return points.reduce((sum, a, i) => {
    const b = points[(i + 1) % points.length]
    return sum + a.x * b.y - b.x * a.y
  }, 0)
}

const cross = (a: Point, b: Point, c: Point) =>
  (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)

function intersects(a: Point, b: Point, c: Point, d: Point, includeTouch: boolean) {
  if (Math.max(a.x, b.x) < Math.min(c.x, d.x) || Math.max(c.x, d.x) < Math.min(a.x, b.x) ||
      Math.max(a.y, b.y) < Math.min(c.y, d.y) || Math.max(c.y, d.y) < Math.min(a.y, b.y)) return false
  const ab = cross(a, b, c) * cross(a, b, d)
  const cd = cross(c, d, a) * cross(c, d, b)
  return includeTouch ? ab <= 0 && cd <= 0 : ab < 0 && cd < 0
}

export function contourError(points: Point[], closed = true) {
  const n = points.length
  if (closed && n < 3) return '至少需要 3 个顶点才能闭合'
  if (n > 32) return '每个房间最多 32 个顶点'
  for (let i = 0; i < (closed ? n : n - 1); i++) {
    const a = points[i], b = points[(i + 1) % n], c = points[(i + 2) % n]
    if ((b.x - a.x) ** 2 + (b.y - a.y) ** 2 < 400) return '相邻顶点至少相距 20 厘米'
    if ((closed || i + 2 < n) && cross(a, b, c) === 0 &&
      (a.x - b.x) * (c.x - b.x) + (a.y - b.y) * (c.y - b.y) > 0) return '墙体不能折返重叠'
    for (let j = i + 2; j < (closed ? n : n - 1); j++) {
      if (i === 0 && j === n - 1) continue
      if (intersects(a, b, points[j], points[(j + 1) % n], true)) return '墙体不能交叉或自接触，请调整顶点'
    }
  }
  if (closed && !twiceArea(points)) return '请画出有面积的房间'
  return ''
}

// Intersections paired by parity form the occupied intervals at this height.
function spans(points: Point[], y: number) {
  const xs = []
  for (let i = 0; i < points.length; i++) {
    const a = points[i], b = points[(i + 1) % points.length]
    if ((a.y > y) !== (b.y > y)) xs.push(a.x + (b.x - a.x) * (y - a.y) / (b.y - a.y))
  }
  return xs.sort((a, b) => a - b)
}

// Place the room name in free floor space, including inside concave rooms.
export function labelPoint(points: Point[], furniture: (Point & { width: number; depth: number })[], unit: number) {
  const blocked = furniture.map(o => ({
    left: o.x - o.width / 2, right: o.x + o.width / 2, top: o.y - o.depth / 2, bottom: o.y + o.depth / 2,
  })).sort((a, b) => a.left - b.left)
  const levels = [...points.map(p => p.y), ...blocked.flatMap(o => [o.top, o.bottom])]
  const ys = [...new Set(levels)].sort((a, b) => a - b)
  let best = { x: 0, y: 0, width: 0, score: 0 }
  for (let i = 1; i < ys.length; i++) {
    const y = (ys[i - 1] + ys[i]) / 2
    const xs = spans(points, y)
    const consider = (left: number, right: number) => {
      const width = right - left
      if (width < 60 * unit) return
      const score = width * Math.min(width, ys[i] - ys[i - 1])
      const x = left + width / 2
      if (score > best.score && surroundsBox(points, { x, y }, Math.min(width - 10 * unit, 95 * unit), 24 * unit)) {
        best = { x, y, width, score }
      }
    }
    for (let j = 0; j < xs.length; j += 2) {
      let left = xs[j]
      for (const box of blocked) {
        if (box.top > y + 12 * unit || box.bottom < y - 12 * unit) continue
        consider(left, Math.min(box.left, xs[j + 1]))
        left = Math.max(left, box.right)
        if (left >= xs[j + 1]) break
      }
      consider(left, xs[j + 1])
    }
  }
  return best
}

export function polygonsOverlap(p: Point[], q: Point[]) {
  // After excluding proper crossings, edge order is constant between vertex
  // heights. One sample per band handles fully nested and coincident outlines.
  if (p.some((a, i) => q.some((c, j) =>
    intersects(a, p[(i + 1) % p.length], c, q[(j + 1) % q.length], false)))) return true
  const ys = [...new Set([...p, ...q].map(v => v.y))].sort((a, b) => a - b)
  for (let k = 1; k < ys.length; k++) {
    const y = (ys[k] + ys[k - 1]) / 2
    const xs = spans(p, y), other = spans(q, y)
    for (let i = 0; i < xs.length; i += 2) {
      for (let j = 0; j < other.length; j += 2) {
        if (Math.min(xs[i + 1], other[j + 1]) - Math.max(xs[i], other[j]) > 1e-8) return true
      }
    }
  }
  return false
}

// Test the open interior of the footprint: even when all four corners fit,
// an inward notch may still cross a table. Contact with the boundary is legal.
export function surroundsBox(points: Point[], centre: Point, width: number, depth: number) {
  const xs = spans(points, centre.y)
  if (xs.filter(x => x < centre.x).length % 2 === 0) return false
  return !points.some((a, i) => cutsBox(a, points[(i + 1) % points.length], centre, width, depth))
}

// A centre on the boundary still belongs to its original partition.
export function coversPoint(points: Point[], p: Point) {
  return points.some((a, i) => {
    const b = points[(i + 1) % points.length]
    return cross(a, b, p) === 0 && (p.x - a.x) * (p.x - b.x) <= 0 && (p.y - a.y) * (p.y - b.y) <= 0
  }) || spans(points, p.y).filter(x => x < p.x).length % 2 === 1
}

export function cutsBox(a: Point, b: Point, centre: Point, width: number, depth: number) {
  let lo = 0, hi = 1
  for (const axis of ['x', 'y'] as const) {
    const half = (axis === 'x' ? width : depth) / 2
    const delta = b[axis] - a[axis], middle = centre[axis] - a[axis]
    if (!delta) {
      if (Math.abs(middle) >= half) return false
    } else {
      const t0 = (middle - half) / delta, t1 = (middle + half) / delta
      lo = Math.max(lo, Math.min(t0, t1))
      hi = Math.min(hi, Math.max(t0, t1))
    }
  }
  return hi - lo > 1e-10
}
