import * as THREE from 'three'
import { itemSize, outline, type Edge, type PlanRoom } from './plan'

type Light = { x: number; y: number; height: number }

// Local centimetres, measured at the centre of the lampshade. Use only the
// bindings in this room, including lamps outside the real-time shadow budget.
export function roomLights(room: PlanRoom, lit: string[]): Light[] {
  return room.items.flatMap(item => item.kind === 'lamp' && item.binding_id && lit.includes(item.binding_id)
    ? [{ x: item.x, y: item.y, height: itemSize(item).height * 147 / 165 }] : [])
}

// Bake the diffuse pool and contact shadows onto the existing triangulated
// floor. Its contour clips the image, even on an L-shaped room or at a party wall.
function floorMap(room: PlanRoom, lights: Light[]) {
  const { width, depth } = room
  const canvas = document.createElement('canvas')
  const scale = Math.min(1.25, 320 / Math.max(width, depth))
  canvas.width = Math.ceil(width * scale)
  canvas.height = Math.ceil(depth * scale)
  const ctx = canvas.getContext('2d')
  if (!ctx) return null
  ctx.scale(canvas.width / width, canvas.height / depth)
  const base = ctx.createLinearGradient(0, 0, width * .65, depth)
  base.addColorStop(0, '#6d7482')
  base.addColorStop(1, '#454d5c')
  ctx.fillStyle = base
  ctx.fillRect(0, 0, width, depth)
  for (const { x, y, height } of lights) {
    const radius = THREE.MathUtils.clamp(height * 2.15, 70, 380)
    const pool = ctx.createRadialGradient(x, y, 0, x, y, radius)
    pool.addColorStop(0, '#fff4e3cd')
    pool.addColorStop(.26, '#ffe0b4a0')
    pool.addColorStop(.62, '#ffd9aa44')
    pool.addColorStop(1, '#ffdbb000')
    ctx.fillStyle = pool
    ctx.fillRect(x - radius, y - radius, radius * 2, radius * 2)
  }
  // The inverted silhouette casts a continuous inward shadow along all edges,
  // including concave corners. Canvas shadow radii are in pixels, not cm.
  ctx.beginPath()
  for (const { x, y } of outline(room)) ctx.lineTo(x, y)
  ctx.closePath()
  ctx.rect(-120, -120, width + 240, depth + 240)
  ctx.fillStyle = '#070c1a'
  ctx.shadowColor = '#070c1adc'
  ctx.shadowBlur = 53 * scale
  ctx.fill('evenodd')
  ctx.shadowBlur = 9 * scale
  ctx.fill('evenodd')
  // Project only the blurred shadow back onto the floor. An opaque rectangle
  // under a table would fill the open space between the legs.
  const shift = 2 * (width + depth)
  ctx.shadowOffsetX = shift * canvas.width / width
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
  const map = new THREE.CanvasTexture(canvas)
  map.colorSpace = THREE.SRGBColorSpace
  map.anisotropy = 2
  return map
}

const cool = new THREE.Color(0xaab7cd)
const warm = new THREE.Color(0xffcf92)

// A single panel faces both ways. Height softens its base and highlights its
// top. Only subdivide panels near lit lamps, for their reflected warm glow.
function panel(edge: Edge, from: number, to: number, bottom: number, top: number, height: number,
  lights: Light[], shared: boolean) {
  const ux = (edge.b.x - edge.a.x) / edge.length, uy = (edge.b.y - edge.a.y) / edge.length
  const nearby = lights.filter(light =>
    Math.abs((light.x - edge.a.x) * edge.nx + (light.y - edge.a.y) * edge.ny) < 300)
  const segments = (length: number) => nearby.length ? Math.min(18, Math.ceil(length / 35)) : 1
  const geometry = new THREE.PlaneGeometry(to - from, top - bottom, segments(to - from), Math.max(4, segments(top - bottom)))
  const points = geometry.attributes.position
  const colors: number[] = []
  const tint = new THREE.Color()
  for (let i = 0; i < points.count; i++) {
    const distance = points.getX(i) + (from + to) / 2
    const x = edge.a.x + ux * distance, y = edge.a.y + uy * distance
    const z = points.getY(i) + (bottom + top) / 2
    const t = z / height
    let bounce = 0
    for (const light of nearby) {
      const d2 = (x - light.x) ** 2 + (y - light.y) ** 2 + (z - light.height) ** 2
      bounce += Math.max(0, 1 - d2 / 90000) ** 4
    }
    bounce = Math.min(1, bounce)
    tint.copy(cool).multiplyScalar(.25 + .47 * t).lerp(warm, bounce)
    const alpha = (.64 + .36 * (2 * t - 1) ** 2 + bounce * .8) * (shared ? .55 : 1)
    colors.push(tint.r, tint.g, tint.b, alpha)
  }
  geometry.setAttribute('color', new THREE.Float32BufferAttribute(colors, 4))
  return geometry
}

type Surface = THREE.MeshStandardMaterial | THREE.MeshBasicMaterial

export function createImmersiveMaterials(webgl: boolean) {
  const rim = new THREE.MeshBasicMaterial({ color: 0xd4dce9 })
  const active = new THREE.MeshBasicMaterial({ color: 0xffde86 })
  const trim = new THREE.MeshBasicMaterial({ color: 0xadbcd4, transparent: true, opacity: .14, depthWrite: false })
  const walls = new Map<string, { nx: number; ny: number; material: THREE.MeshBasicMaterial }>()
  const floors = new Map<string, { key: string; material: THREE.MeshLambertMaterial }>()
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
    floor(room: PlanRoom, lights: Light[], surface: THREE.ShapeGeometry) {
      if (!webgl) return
      const { width, depth, room_id: id } = room
      const key = JSON.stringify([width, depth, room.vertices, room.items, lights])
      let entry = floors.get(id)
      if (!entry || entry.key !== key) {
        entry?.material.map?.dispose()
        entry?.material.dispose()
        const map = floorMap(room, lights)
        entry = { key, material: new THREE.MeshLambertMaterial({ map, color: map ? 0xffffff : 0x545d6a }) }
        floors.set(id, entry)
      }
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
      const geometry = webgl ? panel(edge, from, to, bottom, top, height, lights, shared)
        : new THREE.PlaneGeometry(to - from, top - bottom)
      const mesh = new THREE.Mesh(geometry, entry.material)
      mesh.position.set((from + to) / 2, (bottom + top) / 2, 0)
      mesh.castShadow = webgl
      return mesh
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
      used.clear()
      prune()
      for (const m of [rim, active, trim]) m.dispose()
    },
  }
}
