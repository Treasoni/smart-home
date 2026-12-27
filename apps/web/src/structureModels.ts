import * as THREE from 'three'
import { outline, type Level, type PlanRoom, type Structure } from './plan'

// x and y are local to the room being rendered. The two ends of an authorized
// link can have different origins in a member's per-floor projection.
type Cut = Pick<Structure, 'kind' | 'direction' | 'width' | 'depth' | 'x' | 'y'> & {
  rise: number
  descending?: boolean
}
type RoomCuts = { floor: Cut[]; ceiling: Cut[] }

export function structureCuts(levels: Level[], rooms: PlanRoom[]) {
  const visible = new Map(rooms.map(room => [room.room_id, room]))
  const cuts = new Map<string, RoomCuts>()
  function forRoom(room: PlanRoom) {
    if (!cuts.has(room.room_id)) cuts.set(room.room_id, { floor: [], ceiling: [] })
    return cuts.get(room.room_id)!
  }
  for (const lower of levels) for (const s of lower.structures ?? []) {
    const upper = levels.find(level => level.id === s.upper_level_id)
    if (!upper?.rooms.some(r => r.room_id === s.upper_room_id) ||
        !lower.rooms.some(r => r.room_id === s.lower_room_id)) continue
    const from = visible.get(s.lower_room_id), to = visible.get(s.upper_room_id)
    // Use the real level difference, never the gap added by exploded view.
    const cut = { kind: s.kind, direction: s.direction, width: s.width, depth: s.depth,
      rise: upper.elevation - lower.elevation }
    if (from) forRoom(from).ceiling.push({ ...cut, x: s.x - from.x, y: s.y - from.y })
    if (to) forRoom(to).floor.push({ ...cut, descending: !from,
      x: (s.upper_x ?? s.x) - to.x, y: (s.upper_y ?? s.y) - to.y })
  }
  return cuts
}

// Both the surface and the extruded slab must have the same holes. Passing the
// paths to the triangulator keeps texture coordinates and pick rays continuous.
export function roomShape(room: PlanRoom, holes: Cut[] = []) {
  const shape = new THREE.Shape(outline(room).map(p => new THREE.Vector2(p.x, -p.y)))
  for (const { x, y, width, depth } of holes) {
    const path = new THREE.Path()
    path.moveTo(x, -y)
    path.lineTo(x, -y - depth)
    path.lineTo(x + width, -y - depth)
    path.lineTo(x + width, -y)
    path.closePath()
    shape.holes.push(path)
  }
  return shape
}

// Bake the boards and rails into one indexed mesh per opening. The source box
// and vertex-colour material belong to the view. Only the output needs disposal.
export function structureGeometry(cube: THREE.BoxGeometry, cut: Cut, upper: boolean, immersive: boolean) {
  const { kind, direction, width, depth, rise } = cut
  const alongZ = direction === 'north' || direction === 'south'
  const run = alongZ ? depth : width, span = alongZ ? width : depth
  const timber = new THREE.Color(immersive ? 0xced5e0 : 0xd5a16f)
  const edge = new THREE.Color(immersive ? 0x8898ad : 0x966441)
  const frame = new THREE.Color(immersive ? 0x566279 : 0x514b47)
  const cap = new THREE.Color(immersive ? 0xecd39d : 0xad7244)
  const vertices: number[] = [], normals: number[] = [], colors: number[] = [], indices: number[] = []
  const { position, normal } = cube.attributes
  // Local +X always points uphill. Only the two sloping members need a tilt.
  function bar(color: THREE.Color, x: number, y: number, z: number, w: number, h: number, d: number, tilt = 0) {
    const c = Math.cos(tilt), s = Math.sin(tilt)
    const offset = vertices.length / 3
    for (let i = 0; i < position.count; i++) {
      const u = position.getX(i) * w, v = position.getY(i) * h
      vertices.push(x + u * c - v * s, y + v * c + u * s, z + position.getZ(i) * d)
      const nx = normal.getX(i), ny = normal.getY(i)
      normals.push(nx * c - ny * s, ny * c + nx * s, normal.getZ(i))
      colors.push(color.r, color.g, color.b)
    }
    for (const index of cube.index!.array) indices.push(offset + index)
  }

  // Frame the opening on the floor, without covering the top step. Voids
  // have continuous guards. A stair guard leaves the uphill end open.
  if (upper || kind !== 'stairs') {
    const rail = upper && kind !== 'opening'
    for (const sign of [-1, 1]) {
      const x = sign * (run / 2 + 1.5), z = sign * (span / 2 + 1.5)
      bar(edge, 0, .7, z, run + 6, 1.4, 3)
      bar(edge, x, .7, 0, 3, 1.4, span)
      if (!rail) continue
      const count = Math.ceil(run / 95)
      for (let i = 0; i <= count; i++) {
        bar(frame, (run + 3) * (i / count - .5), 45, z, 3, 90, 3)
      }
      bar(cap, 0, 90, z, run + 7, 4, 4)
      bar(frame, 0, 42, z, run + 3, 2, 2)
      if (kind === 'stairs' && sign > 0) continue
      const across = Math.ceil(span / 95)
      for (let i = 1; i < across; i++) bar(frame, x, 45, span * (i / across - .5), 3, 90, 3)
      bar(cap, x, 90, 0, 4, 4, span)
      bar(frame, x, 42, 0, 2, 2, span)
    }
  }

  if (kind === 'stairs' && (!upper || cut.descending)) {
    const count = Math.ceil(rise / 18)
    const pitch = run / count, step = rise / count
    // With the lower floor hidden, reveal the last steps inside the opening.
    // In a stack the lower flight already reaches the landing at full scale.
    const first = upper ? Math.max(0, count - 5) : 0
    const start = upper ? -rise : 0
    const centre = (i: number) => (i + .5) * pitch - run / 2
    const height = (i: number) => start + (i + 1) * step
    for (let i = first; i < count; i++) {
      bar(timber, centre(i), height(i) - 2, 0, pitch, 4, span)
      bar(edge, centre(i) - pitch / 2 + 2, height(i) - step / 2 - 2, 0, 2, step - 4, span - 2)
    }
    const length = Math.hypot(pitch, step) * (count - 1 - first)
    const tilt = Math.atan2(step, pitch)
    const mid = (first + count - 1) / 2
    const posts = Math.ceil(length / 85)
    for (const sign of [-1, 1]) {
      const z = sign * (span / 2 - 6)
      bar(frame, centre(mid), height(mid) - 8, z, length, 9, 6, tilt)
      bar(cap, centre(mid), height(mid) + 86, z, length + 3, 4, 4, tilt)
      for (let i = 0; i <= posts; i++) {
        const j = first + Math.round(i * (count - 1 - first) / posts)
        bar(frame, centre(j), height(j) + 43, z, 3, 86, 3)
      }
    }
  }

  const geometry = new THREE.BufferGeometry()
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3))
  geometry.setAttribute('normal', new THREE.Float32BufferAttribute(normals, 3))
  geometry.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3))
  geometry.setIndex(indices)
  const yaw = direction === 'north' ? Math.PI / 2 : direction === 'south' ? -Math.PI / 2
    : direction === 'west' ? Math.PI : 0
  return geometry.rotateY(yaw).translate(cut.x + width / 2, 0, cut.y + depth / 2)
}
