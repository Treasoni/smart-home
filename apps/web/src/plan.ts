import { request } from './http'

export const walls = { north: '北墙', east: '东墙', south: '南墙', west: '西墙' }
export const furniture = {
  sofa: { label: '沙发', width: 200, depth: 85 },
  bed: { label: '双人床', width: 160, depth: 200 },
  table: { label: '木桌', width: 120, depth: 75 },
  lamp: { label: '落地灯', width: 40, depth: 40 },
}
export type ItemKind = keyof typeof furniture
export type Wall = keyof typeof walls
export type Point = { x: number; y: number }
export type Item = Point & { kind: ItemKind; rotation: 0 | 90 | 180 | 270; binding_id: string | null }
export type Opening = { wall: Wall; kind: 'door' | 'window' }
// Integer centimetres. Rooms are world-aligned, furniture centres are room-local.
export type PlanRoom = Point & {
  room_id: string; width: number; depth: number; height: number; openings: Opening[]; items: Item[]
}
export type Plan = { revision: number; rooms: PlanRoom[] }
export const planApi = {
  load: () => request<Plan>('floor-plan'),
  save: (plan: Plan) => request<Plan>('floor-plan', 'PUT', plan),
}

export function roomAt(room_id: string, x: number, y: number, width = 400, depth = 300): PlanRoom {
  return { room_id, x, y, width, depth, height: 280, openings: [], items: [] }
}

export function example(roomId: string): PlanRoom {
  return { ...roomAt(roomId, 0, 0),
    openings: [{ wall: 'north', kind: 'window' }, { wall: 'west', kind: 'door' }],
    items: [
      { kind: 'sofa', x: 210, y: 65, rotation: 0, binding_id: null },
      { kind: 'table', x: 210, y: 190, rotation: 0, binding_id: null },
      { kind: 'lamp', x: 350, y: 55, rotation: 0, binding_id: null },
    ] }
}

export const clamp = (v: number, min: number, max: number) => Math.max(min, Math.min(v, max))
export const snap = (v: number) => Math.round(v / 10) * 10
export const metres = (cm: number) => +(cm / 100).toFixed(2)
export const area = (room: PlanRoom) => +(room.width * room.depth / 10000).toFixed(2)

export function overlaps(a: PlanRoom, b: PlanRoom) {
  return a.x < b.x + b.width && b.x < a.x + a.width &&
    a.y < b.y + b.depth && b.y < a.y + a.depth
}

export function bounds(rooms: PlanRoom[]) {
  const x = Math.min(...rooms.map(r => r.x))
  const y = Math.min(...rooms.map(r => r.y))
  const width = Math.max(...rooms.map(r => r.x + r.width)) - x
  const depth = Math.max(...rooms.map(r => r.y + r.depth)) - y
  return { x, y, width, depth }
}

export function findSpace(rooms: PlanRoom[], room: PlanRoom) {
  if (!rooms.length) return room
  const box = bounds(rooms)
  const positions = [
    { x: box.x + box.width, y: box.y }, { x: box.x, y: box.y + box.depth },
    { x: box.x - room.width, y: box.y }, { x: box.x, y: box.y - room.depth },
  ]
  for (const p of positions) {
    if (Math.abs(p.x) <= 5000 && Math.abs(p.y) <= 5000) return { ...room, ...p }
  }
}

export function footprint(item: Item) {
  const { width, depth } = furniture[item.kind]
  return item.rotation % 180 === 0 ? { width, depth } : { width: depth, depth: width }
}

export function contain(room: PlanRoom, item: Item): Item {
  const { width, depth } = footprint(item)
  const dx = Math.ceil(width / 2)
  const dy = Math.ceil(depth / 2)
  return { ...item, x: clamp(item.x, dx, room.width - dx), y: clamp(item.y, dy, room.depth - dy) }
}

export function validate(rooms: PlanRoom[]) {
  if (rooms.length > 40) return '户型最多包含 40 个房间'
  for (const [index, room] of rooms.entries()) {
    if (Math.abs(room.x) > 5000 || Math.abs(room.y) > 5000) return '房间起点须在原点 50 米以内'
    if (room.width < 150 || room.depth < 150 || room.width > 2000 || room.depth > 2000) return '宽和进深须在 1.5 至 20 米之间'
    if (room.height < 220 || room.height > 450) return '墙高须在 2.2 至 4.5 米之间'
    if (rooms.slice(0, index).some(r => overlaps(r, room))) return '房间不能重叠，请调整位置或尺寸'
    if (room.items.length > 32) return '每个房间最多放置 32 件家具'
    for (const item of room.items) {
      const { width, depth } = footprint(item)
      if (width > room.width || depth > room.depth) return '家具超出房间，请先调整尺寸或移除家具'
    }
  }
  return ''
}

export function resize(room: PlanRoom, change: Partial<Pick<PlanRoom, 'x' | 'y' | 'width' | 'depth' | 'height'>>) {
  const next = { ...room, ...change }
  // Moving the west/north wall should leave furniture in place until the wall reaches it.
  next.items = room.items.map(item => contain(next, {
    ...item, x: item.x + room.x - next.x, y: item.y + room.y - next.y,
  }))
  return next
}

export function replaceRoom(rooms: PlanRoom[], room: PlanRoom) {
  return rooms.map(r => r.room_id === room.room_id ? room : r)
}
