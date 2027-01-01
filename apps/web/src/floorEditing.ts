import { edges, openingWidth, replaceRoom, type Level, type Opening, type PlanRoom, type Point } from './plan'
import { setVirtual, sharedWalls, type SharedWall } from './floorTopology'

export type Partition = { id: string; virtual: boolean; continuous?: boolean; from?: Point; enclosing?: boolean }
export type LinkType = 'door' | 'passage' | 'solid' | 'virtual'
export const linkLabels = { solid: '实墙', door: '房门', passage: '开放门洞', virtual: '无墙分区' }

// randomUUID is unavailable on HTTP in a home network.
export function draftId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  return Array.from(bytes, (n, i) => ([4, 6, 8, 10].includes(i) ? '-' : '') + n.toString(16).padStart(2, '0')).join('')
}

export function draftName(names: Map<string, string>) {
  const used = new Set(names.values())
  let n = 1
  while (used.has('区域 ' + n)) n++
  return '区域 ' + n
}

// Linking a draft must update the references held on the adjacent floor too.
export function linkDraft(levels: Level[], from: string, to: string): Level[] {
  const replace = (id: string) => id === from ? to : id
  return levels.map(l => ({
    ...l,
    rooms: l.rooms.map(r => {
      const next = r.open_sides?.includes(from) ? { ...r, open_sides: r.open_sides.map(replace) } : r
      if (r.room_id !== from) return next
      const { draft_name, ...room } = next
      return { ...room, room_id: to }
    }),
    structures: l.structures?.map(s => ({
      ...s, lower_room_id: replace(s.lower_room_id), upper_room_id: replace(s.upper_room_id),
    })),
  }))
}

export const wallKey = (w: SharedWall) => w.sides.map(s => s.room_id + '/' + s.wall).sort().join('|')
export const middleOf = (w: SharedWall) => ({ x: (w.a.x + w.b.x) / 2, y: (w.a.y + w.b.y) / 2 })
export function entrances(rooms: PlanRoom[], w: SharedWall) {
  return w.openings.flatMap(({ room_id, index }) => {
    const room = rooms.find(r => r.room_id === room_id)!
    const opening = room.openings[index]
    return opening && opening.kind !== 'window' ? [{ room, opening, index }] : []
  })
}

export function linkLabel(rooms: PlanRoom[], w: SharedWall) {
  if (w.virtual) return linkLabels.virtual
  return entrances(rooms, w).map(({ opening }) => opening.kind === 'door' ? '房门' : '开放门洞').join('、') || '实墙'
}

// The owner is the side on which the leaf opens. A passage keeps the
// same owner, wall coordinate, width and height when the leaf is removed.
export function editLink(rooms: PlanRoom[], w: SharedWall, kind: LinkType, owner: string,
  index: number, at?: Point) {
  const existing = entrances(rooms, w)
  const entry = existing.find(e => e.room.room_id === owner && e.index === index) ?? existing[0]
  if (kind === 'virtual') return setVirtual(rooms, w, true)
  const solid = w.virtual ? setVirtual(rooms, w, false) : rooms
  if (kind === 'solid') {
    return solid.map(room => ({ ...room, openings: room.openings.filter((_, i) =>
      !w.openings.some(o => o.room_id === room.room_id && o.index === i)) }))
  }
  if (entry) {
    const { room, opening } = entry
    if (opening.kind === kind) return rooms
    const { wall, offset, height, width } = opening
    return replaceRoom(rooms, { ...room, openings: room.openings.map(o =>
      o === opening ? { kind, wall, offset, height, width } : o) })
  }
  const side = w.sides.find(s => s.room_id === owner) ?? w.sides[0]
  const room = solid.find(r => r.room_id === side.room_id)!
  const edge = edges(room).find(e => e.wall === side.wall)!
  const distance = (p: Point) => ((p.x - room.x - edge.a.x) * (edge.b.x - edge.a.x) +
    (p.y - room.y - edge.a.y) * (edge.b.y - edge.a.y)) / edge.length
  const opening: Opening = { wall: side.wall, kind, width: 90 }
  const margin = openingWidth(opening) / 2 + 10
  const min = Math.ceil(Math.min(distance(w.a), distance(w.b)) + margin - 1e-6)
  const max = Math.floor(Math.max(distance(w.a), distance(w.b)) - margin + 1e-6)
  if (max < min) throw new Error('这段隔墙放不下 90 厘米宽的开口，请自定义宽度')
  opening.offset = Math.max(min, Math.min(max, Math.round(distance(at ?? middleOf(w)))))
  return replaceRoom(solid, { ...room, openings: [...room.openings, opening] })
}

// A local vertex/size edit cannot pull an existing common wall away from
// its other face. Whole-wall moves update more than one room in one step.
export function boundaryError(before: PlanRoom[], after: PlanRoom[], walls: SharedWall[]) {
  if (before.length !== after.length || !walls.length) return ''
  const changed = after.filter((r, i) => {
    const old = before[i]
    return r.x !== old.x || r.y !== old.y || r.width !== old.width || r.depth !== old.depth ||
      r.vertices !== old.vertices
  })
  if (changed.length !== 1) return ''
  const room = changed[0]
  const touching = walls.filter(w => w.sides.some(s => s.room_id === room.room_id))
  if (!touching.length) return ''
  const updated = sharedWalls(after)
  for (const w of touching) {
    const dx = w.b.x - w.a.x, dy = w.b.y - w.a.y
    const lengthSquared = dx * dx + dy * dy
    const along = (p: Point) => (p.x - w.a.x) * dx + (p.y - w.a.y) * dy
    const aligned = (p: Point) => (p.x - w.a.x) * dy === (p.y - w.a.y) * dx
    let covered = 0
    for (const next of updated) {
      if (!aligned(next.a) || !aligned(next.b) ||
        !w.sides.every(s => next.sides.some(o => o.room_id === s.room_id))) continue
      const a = along(next.a), b = along(next.b)
      covered += Math.max(0, Math.min(lengthSquared, Math.max(a, b)) - Math.max(0, Math.min(a, b)))
    }
    if (covered < lengthSquared) return '无法单独拉开共墙，请在图上拖动隔墙，让两侧一起调整'
  }
  return ''
}

export function nearestSegment(segments: SharedWall[], selected: SharedWall, room: PlanRoom, item: Point) {
  const x = room.x + item.x, y = room.y + item.y
  const dx = selected.b.x - selected.a.x, dy = selected.b.y - selected.a.y
  const collinear = (p: Point) => (p.x - selected.a.x) * dy === (p.y - selected.a.y) * dx
  function distance({ a, b }: SharedWall) {
    const u = b.x - a.x, v = b.y - a.y
    const t = Math.max(0, Math.min(1, ((x - a.x) * u + (y - a.y) * v) / (u * u + v * v)))
    return Math.hypot(a.x + t * u - x, a.y + t * v - y)
  }
  return segments.filter(s => collinear(s.a) && collinear(s.b) && s.sides.some(o => o.room_id === room.room_id))
    .sort((a, b) => distance(a) - distance(b))[0] ?? selected
}
