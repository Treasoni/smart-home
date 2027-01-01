import { clamp, itemSize, mountableWall, outline, solidEdges, type DeviceLocation, type PlanRoom, type Point } from './plan'
import { coversPoint, labelPoint } from './geometry'

export type Spot = { room_id: string; location: DeviceLocation; binding?: string }
export type Surface = DeviceLocation['anchor']
export type Placement = {
  anchor: Surface
  onModelNames: (labels: Map<string, string>) => void
  spot?: Spot
  pick: (point?: Spot) => void
  locked: boolean
}

export const anchors = { ceiling: '天花板', wall: '墙面', floor: '地面', model: '家具模型' } as const

export function modelPosition(room: PlanRoom, index: number): Spot | undefined {
  const item = room.items[index]
  if (item) return { room_id: room.room_id, location: {
    x: item.x, y: item.y, z: Math.min(room.height, itemSize(item).height), item: index, anchor: 'model',
  } }
}

export function wallPosition(rooms: PlanRoom[], room: PlanRoom, point: Point, height = 150): Spot | undefined {
  const walls = [...solidEdges(room, rooms), ...room.partitions ?? []]
  let best = Infinity, result: Spot | undefined
  for (const { a, b } of walls) {
    const dx = b.x - a.x, dy = b.y - a.y
    const t = clamp(((point.x - a.x) * dx + (point.y - a.y) * dy) / (dx * dx + dy * dy), 0, 1)
    const u = a.x + t * dx, v = a.y + t * dy
    // On a diagonal, ordinary rounding can put the point outside the room.
    // Choose the closest interior centimetre within the 1 cm wall tolerance.
    for (const x of new Set([Math.floor(u), Math.ceil(u)])) for (const y of new Set([Math.floor(v), Math.ceil(v)])) {
      const d = Math.hypot(point.x - x, point.y - y)
      if (d >= best || Math.abs(dx * (y - a.y) - dy * (x - a.x)) > Math.hypot(dx, dy) ||
          !coversPoint(outline(room), { x, y })) continue
      best = d
      result = { room_id: room.room_id, location: { x, y, z: clamp(height, 0, room.height), anchor: 'wall' } }
    }
  }
  return result
}

// The roof is cut away, so taps on the visible plan determine horizontal
// position. Elevation comes from the selected surface, not the furniture below.
export function floorPosition(rooms: PlanRoom[], world: Point, anchor: Surface) {
  for (const room of rooms) {
    const x = Math.round(world.x - room.x), y = Math.round(world.y - room.y)
    if (!coversPoint(outline(room), { x, y })) continue
    if (anchor === 'wall') return wallPosition(rooms, room, { x, y })
    if (anchor !== 'model') return { room_id: room.room_id, location: { x, y, z: anchor === 'floor' ? 0 : room.height, anchor } }
  }
}

export function roomPosition(rooms: PlanRoom[], room: PlanRoom, anchor: Surface): Spot | undefined {
  if (anchor === 'model') return modelPosition(room, 0)
  const center = labelPoint(outline(room), [], 0)
  const x = Math.round(center.x), y = Math.round(center.y)
  if (anchor === 'wall') {
    const nearest = wallPosition(rooms, room, { x, y })
    if (nearest && mountableWall(room, nearest.location, rooms)) return nearest
    // The room picker should suggest a usable position. A deliberate click
    // stays exactly where the user put it and can be corrected in the panel.
    for (const { a, b } of [...solidEdges(room, rooms), ...room.partitions ?? []]) {
      const inset = Math.min(.25, 5 / Math.hypot(b.x - a.x, b.y - a.y))
      for (const t of [.5, .25, .75, inset, 1 - inset]) {
        const point = wallPosition(rooms, room, { x: a.x + t * (b.x - a.x), y: a.y + t * (b.y - a.y) })
        if (point && mountableWall(room, point.location, rooms)) return point
      }
    }
    return nearest
  }
  return { room_id: room.room_id, location: { x, y, z: anchor === 'floor' ? 0 : room.height, anchor } }
}

// An item index is local to its room. Keep positions in lockstep with edits
// and never let deleting a neighbour change which model owns a marker.
export function followModels(room: PlanRoom): PlanRoom {
  if (!room.points?.some(p => p.item !== undefined || p.anchor === 'ceiling')) return room
  let changed = false
  const points = room.points.map(p => {
    if (p.anchor === 'ceiling' && p.z !== room.height) {
      changed = true
      return { ...p, z: room.height }
    }
    const item = p.item === undefined ? undefined : room.items[p.item]
    if (!item) return p
    const z = Math.min(room.height, itemSize(item).height)
    if (p.x === item.x && p.y === item.y && p.z === z) return p
    changed = true
    return { ...p, x: item.x, y: item.y, z }
  })
  return changed ? { ...room, points } : room
}

export function removeModel(room: PlanRoom, index: number): PlanRoom {
  const items = room.items.filter((_, i) => i !== index)
  const points = room.points?.filter(p => p.item !== index).map(p =>
    p.item !== undefined && p.item > index ? { ...p, item: p.item - 1 } : p)
  return { ...room, items, ...(points && { points }) }
}
