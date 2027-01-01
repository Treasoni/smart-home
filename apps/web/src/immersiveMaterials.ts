import * as THREE from 'three'
import { itemSize, outline, type Edge, type PlanRoom } from './plan'

type Light = { id: string; on: boolean; x: number; y: number; height: number }

// Keep dormant bindings in the layout so their first switch-on never has to
// subdivide an existing wall. Coordinates are local to this room, in cm.
export function roomLights(room: PlanRoom, lit: string[]): Light[] {
  const lamps = room.items.flatMap(item => item.kind === 'lamp' && item.binding_id
    ? [{ id: item.binding_id, on: lit.includes(item.binding_id), x: item.x, y: item.y,
      height: itemSize(item).height * 147 / 165 }] : [])
  for (const p of room.points ?? []) {
    lamps.push({ id: p.binding_id, on: lit.includes(p.binding_id), x: p.x, y: p.y, height: Math.max(15, p.z - 8) })
  }
  return lamps
}

function contactShadows(ctx: CanvasRenderingContext2D, room: PlanRoom, scale: number, walls?: Edge[]) {
  const { width, depth } = room
  const shift = 2 * (width + depth)
  ctx.save()
  ctx.scale(ctx.canvas.width / width, ctx.canvas.height / depth)
  // Project disconnected walls from outside the canvas so that only their
  // shadows appear, even around a narrow recess or an opening on a slope.
  ctx.beginPath()
  if (walls) {
    ctx.shadowOffsetX = shift * ctx.canvas.width / width
    ctx.lineWidth = 30
    for (const { a, b, nx, ny } of walls) {
      ctx.moveTo(a.x - shift + nx * 15, a.y + ny * 15)
      ctx.lineTo(b.x - shift + nx * 15, b.y + ny * 15)
    }
  } else {
    for (const { x, y } of outline(room)) ctx.lineTo(x, y)
    ctx.closePath()
    ctx.rect(-120, -120, width + 240, depth + 240)
    ctx.fillStyle = '#070c1a'
  }
  ctx.shadowColor = '#070c1adc'
  for (const blur of [53, 9]) {
    ctx.shadowBlur = blur * scale
    if (walls) ctx.stroke()
    else ctx.fill('evenodd')
  }
  // Project only the blurred shadow back onto the floor. An opaque rectangle
  // under a table would fill the open space between the legs.
  ctx.shadowOffsetX = shift * ctx.canvas.width / width
  for (const item of room.items) {
    const { width: w, depth: d, height: h } = itemSize(item)
    const blur = Math.min(h * .21, 28, w * .38, d * .38)
    ctx.save()
    ctx.translate(item.x - shift, item.y)
    ctx.rotate(item.rotation * Math.PI / 180)
    const round = item.kind === 'lamp' || item.kind === 'ottoman'
    const x = w * .46, y = d * .46
    ctx.beginPath()
    if (round) ctx.ellipse(0, 0, x, y, 0, 0, Math.PI * 2)
    else if (ctx.roundRect) ctx.roundRect(-x, -y, x * 2, y * 2, 6)
    else ctx.rect(-x, -y, x * 2, y * 2)
    ctx.fillStyle = '#000'
    ctx.shadowColor = '#03081685'
    ctx.shadowBlur = 1.8 * blur * scale
    ctx.shadowOffsetY = blur * scale * .35
    ctx.fill()
    ctx.shadowColor = '#03081660'
    ctx.shadowBlur = blur * scale * .76
    ctx.shadowOffsetY = 0
    ctx.fill()
    ctx.restore()
  }
  ctx.restore()
}

// Keep the slow blurred silhouette and furniture shadows on a transparent
// layer only in rooms whose illumination can change. The triangulated floor
// clips the composited map at the original contour and any slab openings.
function floorMap(room: PlanRoom, lights: Light[], walls?: Edge[]) {
  const { width, depth } = room
  const canvas = document.createElement('canvas')
  const scale = Math.min(1.25, 320 / Math.max(width, depth))
  canvas.width = Math.ceil(width * scale)
  canvas.height = Math.ceil(depth * scale)
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  const shadows = lights.length ? document.createElement('canvas').getContext('2d') : null
  if (shadows) {
    shadows.canvas.width = canvas.width
    shadows.canvas.height = canvas.height
    contactShadows(shadows, room, scale, walls)
  }
  const base = ctx.createLinearGradient(0, 0, width * .65, depth)
  base.addColorStop(0, '#6d7482')
  base.addColorStop(1, '#454d5c')
  const pools = lights.map(({ x, y, height }) => {
    const radius = THREE.MathUtils.clamp(height * 2.15, 70, 380)
    const pool = ctx.createRadialGradient(x, y, 0, x, y, radius)
    pool.addColorStop(0, '#fff4e3cd')
    pool.addColorStop(.26, '#ffe0b4a0')
    pool.addColorStop(.62, '#ffd9aa44')
    pool.addColorStop(1, '#ffdbb000')
    return { x, y, radius, pool, on: false }
  })
  const map = new THREE.CanvasTexture(canvas)
  map.colorSpace = THREE.SRGBColorSpace
  map.anisotropy = 2
  let painted = false
  const draw = (next: Light[]) => {
    // The layout key includes the items in order. Only their on/off bits
    // can change while the gradients and shadow layer are being reused.
    if (painted && next.every((light, i) => pools[i].on === light.on)) return
    painted = true
    ctx.save()
    ctx.scale(canvas.width / width, canvas.height / depth)
    ctx.fillStyle = base
    ctx.fillRect(0, 0, width, depth)
    for (let i = 0; i < next.length; i++) {
      pools[i].on = next[i].on
      if (!next[i].on) continue
      const { x, y, radius, pool } = pools[i]
      ctx.fillStyle = pool
      ctx.fillRect(x - radius, y - radius, radius * 2, radius * 2)
    }
    ctx.restore()
    if (shadows) ctx.drawImage(shadows.canvas, 0, 0)
    else contactShadows(ctx, room, scale, walls)
    map.needsUpdate = true
  }
  return { map, draw }
}

const cool = new THREE.Color(0xaab7cd)
const warm = new THREE.Color(0xffcf92)

// A saved binding occurs only once in the house. Each affected panel
// registers with the lamps that can reach it, including currently dark lamps.
type WallLight = Light & { panels: Set<() => void> }

function panel(edge: Edge, from: number, to: number, bottom: number, top: number, height: number,
  lights: Light[], shared: boolean, bindings: Map<string, WallLight>) {
  const ux = (edge.b.x - edge.a.x) / edge.length, uy = (edge.b.y - edge.a.y) / edge.length
  const nearby: WallLight[] = []
  for (const light of lights) {
    const dx = light.x - edge.a.x, dy = light.y - edge.a.y
    const s = THREE.MathUtils.clamp(dx * ux + dy * uy, from, to)
    const dz = light.height - THREE.MathUtils.clamp(light.height, bottom, top)
    if ((dx - ux * s) ** 2 + (dy - uy * s) ** 2 + dz * dz >= 90000) continue
    let source = bindings.get(light.id)
    if (!source) {
      source = { ...light, panels: new Set() }
      bindings.set(light.id, source)
    }
    nearby.push(source)
  }
  const segments = (length: number) => nearby.length ? Math.min(18, Math.ceil(length / 35)) : 1
  const geometry = new THREE.PlaneGeometry(to - from, top - bottom, segments(to - from), Math.max(4, segments(top - bottom)))
  const points = geometry.attributes.position
  const colors = new THREE.BufferAttribute(new Float32Array(points.count * 4), 4)
  const tint = new THREE.Color()
  function paint() {
    for (let i = 0; i < points.count; i++) {
      const distance = points.getX(i) + (from + to) / 2
      const x = edge.a.x + ux * distance, y = edge.a.y + uy * distance
      const z = points.getY(i) + (bottom + top) / 2
      const t = z / height
      let bounce = 0
      for (const light of nearby) {
        if (!light.on) continue
        const d2 = (x - light.x) ** 2 + (y - light.y) ** 2 + (z - light.height) ** 2
        bounce += Math.max(0, 1 - d2 / 90000) ** 4
      }
      bounce = Math.min(1, bounce)
      tint.copy(cool).multiplyScalar(.25 + .47 * t).lerp(warm, bounce)
      const alpha = (.64 + .36 * (2 * t - 1) ** 2 + bounce * .8) * (shared ? .55 : 1)
      colors.setXYZW(i, tint.r, tint.g, tint.b, alpha)
    }
    colors.needsUpdate = true
  }
  if (nearby.length) {
    colors.setUsage(THREE.DynamicDrawUsage)
    for (const light of nearby) light.panels.add(paint)
    geometry.addEventListener('dispose', () => {
      for (const light of nearby) {
        light.panels.delete(paint)
        if (!light.panels.size && bindings.get(light.id) === light) bindings.delete(light.id)
      }
    })
  }
  paint()
  geometry.setAttribute('color', colors)
  return geometry
}

type Surface = THREE.MeshStandardMaterial | THREE.MeshBasicMaterial

export function createImmersiveMaterials(webgl: boolean) {
  const rim = new THREE.MeshBasicMaterial({ color: 0xd4dce9 })
  const active = new THREE.MeshBasicMaterial({ color: 0xffde86 })
  const trim = new THREE.MeshBasicMaterial({ color: 0xadbcd4, transparent: true, opacity: .14, depthWrite: false })
  const walls = new Map<string, { nx: number; ny: number; material: THREE.MeshBasicMaterial }>()
  const bindings = new Map<string, WallLight>()
  const floors = new Map<string, {
    key: string; material: THREE.MeshLambertMaterial; texture: ReturnType<typeof floorMap>
  }>()
  const finishes = new Map<string, THREE.MeshStandardMaterial>()
  const used = new Set<THREE.Material>()

  // Keep the miniature neutral while retaining the weave, grain and metal
  // response of built-in pieces. Borrow maps, never modify the original assets.
  function neutral(source: Surface, imported: boolean) {
    const standard = source instanceof THREE.MeshStandardMaterial ? source : undefined
    if (standard?.emissive.getHex()) return source
    const { r, g, b } = source.color
    const tone = Math.round(24 * Math.sqrt(THREE.MathUtils.clamp(.213 * r + .715 * g + .072 * b, 0, 1)))
    const roughness = standard?.roughness ?? .8
    const metalness = standard?.metalness ?? 0
    const map = !imported && webgl ? standard?.map ?? null : null
    const key = [tone, roughness, metalness, map?.uuid, source.side].join(':')
    let result = finishes.get(key)
    if (!result) {
      const color = new THREE.Color(0x232c3b).lerp(new THREE.Color(0xd1d5dd), (tone / 24) ** 1.65)
      result = new THREE.MeshStandardMaterial({
        color, roughness, metalness, side: source.side, map, bumpMap: map, bumpScale: standard?.bumpScale ?? 0,
      })
      finishes.set(key, result)
    }
    used.add(result)
    return result
  }

  function prune() {
    for (const [id, { material }] of floors) if (!used.has(material)) {
      material.map?.dispose()
      material.dispose()
      floors.delete(id)
    }
    for (const [id, { material }] of walls) if (!used.has(material)) {
      material.dispose()
      walls.delete(id)
    }
    for (const [id, material] of finishes) if (!used.has(material)) {
      material.dispose()
      finishes.delete(id)
    }
    used.clear()
  }

  return {
    rim, active, trim, prune,
    floor(room: PlanRoom, lights: Light[], surface: THREE.ShapeGeometry, contacts?: Edge[]) {
      if (!webgl) return
      const { width, depth, room_id: id } = room
      const key = JSON.stringify([width, depth, room.vertices, room.items, room.points, contacts])
      let entry = floors.get(id)
      if (!entry || entry.key !== key) {
        entry?.material.map?.dispose()
        entry?.material.dispose()
        const texture = floorMap(room, lights, contacts)
        const material = new THREE.MeshLambertMaterial({ map: texture?.map ?? null, color: texture ? 0xffffff : 0x545d6a })
        entry = { key, material, texture }
        floors.set(id, entry)
      }
      entry.texture?.draw(lights)
      const uv = surface.attributes.uv, p = surface.attributes.position
      for (let i = 0; i < p.count; i++) uv.setXY(i, p.getX(i) / width, 1 + p.getY(i) / depth)
      used.add(entry.material)
      return entry.material
    },
    wall(edge: Edge, from: number, to: number, bottom: number, top: number, height: number,
      lights: Light[], shared: boolean) {
      const { nx, ny } = edge
      const key = nx + ':' + ny
      let entry = walls.get(key)
      if (!entry) {
        const material = new THREE.MeshBasicMaterial({
          color: webgl ? 0xffffff : 0x8795aa, vertexColors: webgl, side: THREE.DoubleSide,
          transparent: true, depthWrite: false, forceSinglePass: true,
        })
        entry = { nx, ny, material }
        walls.set(key, entry)
      }
      used.add(entry.material)
      const geometry = webgl ? panel(edge, from, to, bottom, top, height, lights, shared, bindings)
        : new THREE.PlaneGeometry(to - from, top - bottom)
      const mesh = new THREE.Mesh(geometry, entry.material)
      mesh.position.set((from + to) / 2, (bottom + top) / 2, 0)
      mesh.castShadow = webgl
      return mesh
    },
    updateLights(room: PlanRoom, lights: Light[]) {
      if (!webgl) return
      floors.get(room.room_id)?.texture?.draw(lights)
      const dirty = new Set<() => void>()
      for (const light of lights) {
        const source = bindings.get(light.id)
        if (!source || light.on === source.on) continue
        source.on = light.on
        for (const paint of source.panels) dirty.add(paint)
      }
      // A panel reached by more than one changed lamp is repainted once.
      for (const paint of dirty) paint()
    },
    orient(eye: THREE.Vector3) {
      const length = eye.length() || 1
      for (const { material, nx, ny } of walls.values()) {
        const dot = (nx * eye.x + ny * eye.z) / length
        material.opacity = .085 + .36 * THREE.MathUtils.smoothstep(-dot, -.42, .62)
      }
    },
    furnish(group: THREE.Group) {
      const tint = (m: Surface) => neutral(m, group.userData.imported)
      group.traverse(node => {
        if (node instanceof THREE.Mesh) node.material = Array.isArray(node.material) ? node.material.map(tint) : tint(node.material)
      })
    },
    dispose() {
      bindings.clear()
      used.clear()
      prune()
      for (const m of [rim, active, trim]) m.dispose()
    },
  }
}
