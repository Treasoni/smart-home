import { surroundsBox } from './geometry'
import type { Item, PlanRoom, Point } from './plan'

export const furniture = {
  sofa: { label: '沙发', width: 200, depth: 85, height: 85 },
  bed: { label: '双人床', width: 160, depth: 200, height: 106 },
  table: { label: '木桌', width: 120, depth: 75, height: 77 },
  lamp: { label: '落地灯', width: 40, depth: 40, height: 165 },
}

export function itemSize(item: Item) {
  const defaults = furniture[item.kind]
  return { width: item.width ?? defaults.width, depth: item.depth ?? defaults.depth, height: item.height ?? defaults.height }
}

export const degrees = (angle: number) => ((Math.round(angle) % 360) + 360) % 360
export const dot = (p: Point, q: Point) => p.x * q.x + p.y * q.y
export const difference = (p: Point, q: Point) => ({ x: p.x - q.x, y: p.y - q.y })

const epsilon = 1e-7 // centimetres; permit contact, including along a sloped wall
const directions = Array.from({ length: 360 }, (_, angle) => {
  const radians = angle * Math.PI / 180
  const x = angle % 180 === 90 ? 0 : Math.cos(radians)
  const y = angle % 180 === 0 ? 0 : Math.sin(radians)
  return { u: { x, y }, v: { x: -y, y: x } }
})

export function axes(item: Item) {
  return directions[degrees(item.rotation)]
}

export function localPoint(item: Item, p: Point) {
  const { u, v } = axes(item)
  const d = difference(p, item)
  return { x: dot(d, u), y: dot(d, v) }
}

export function corners(item: Item) {
  const { u, v } = axes(item)
  const { width, depth } = itemSize(item)
  const corner = (x: number, y: number) => ({
    x: item.x + (x * width * u.x + y * depth * v.x) / 2,
    y: item.y + (x * width * u.y + y * depth * v.y) / 2,
  })
  return [corner(-1, -1), corner(1, -1), corner(1, 1), corner(-1, 1)]
}

// The support distance from the centre to the farthest corner along a unit axis.
export function reach(item: Item, axis: Point) {
  const { u, v } = axes(item)
  const { width, depth } = itemSize(item)
  return (Math.abs(dot(u, axis)) * width + Math.abs(dot(v, axis)) * depth) / 2
}

// The axis-aligned envelope is only for clamping, label layout and quick rejection.
export function footprint(item: Item) {
  const { u } = axes(item)
  const { width, depth } = itemSize(item)
  return { width: Math.abs(u.x) * width + Math.abs(u.y) * depth, depth: Math.abs(u.y) * width + Math.abs(u.x) * depth }
}

export function fits(room: PlanRoom, item: Item) {
  const box = footprint(item)
  if (Math.min(item.x, room.width - item.x) < box.width / 2 - epsilon ||
      Math.min(item.y, room.depth - item.y) < box.depth / 2 - epsilon) return false
  if (!room.vertices) return true
  // Transform the room, including any concave notches, into item coordinates.
  const { width, depth } = itemSize(item)
  return surroundsBox(room.vertices.map(p => localPoint(item, p)), { x: 0, y: 0 },
    width - 2 * epsilon, depth - 2 * epsilon)
}

export function collide(a: Item, b: Item) {
  const d = difference(a, b)
  const p = axes(a), q = axes(b)
  for (const axis of [p.u, p.v, q.u, q.v]) {
    if (Math.abs(dot(d, axis)) >= reach(a, axis) + reach(b, axis) - epsilon) return false
  }
  return true
}

export function itemError(room: PlanRoom, it: Item) {
  if (!Number.isInteger(it.rotation) || it.rotation < 0 || it.rotation > 359) return '旋转角度须为 0 至 359 的整数'
  if (!Number.isInteger(it.x) || !Number.isInteger(it.y)) return '家具中心须使用整数厘米'
  for (const n of [it.width, it.depth]) {
    if (n !== undefined && (!Number.isInteger(n) || n < 10 || n > 2000)) return '家具宽度和进深须在 0.1 至 20 米之间'
  }
  if (it.height !== undefined && (!Number.isInteger(it.height) || it.height < 10 || it.height > room.height)) {
    return '家具高度至少 0.1 米，且不能超过墙高'
  }
  return fits(room, it) ? '' : '家具超出房间，请调整位置或尺寸'
}
