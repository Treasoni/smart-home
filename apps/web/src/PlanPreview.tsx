import { useEffect, useRef } from 'react'
import { Minus, Plus, Scan } from 'lucide-react'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import { SVGRenderer } from 'three/addons/renderers/SVGRenderer.js'
import { edges, furniture, itemSize, outline, type Edge, type Item, type Opening, type PlanRoom } from './plan'
import { openingHeight, openingWidth, sillHeight, sweepPoints, sweeps, type Sector } from './swing'

type Props = {
  rooms: PlanRoom[]
  selected: string
  selectedOpening?: number
  selectedItem?: number
  lit: string[]
  onLamp?: (roomId: string, index: number) => void
}

// Tile in world units, so resizing the room never stretches the oak boards.
function floorTexture() {
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 512
  const ctx = canvas.getContext('2d')!
  const palette = ['#e1ba93', '#e8c39f', '#e7c09a', '#ebcaa9', '#eac49e']
  ctx.fillStyle = '#c19774'
  ctx.fillRect(0, 0, 512, 512)
  for (let row = 0; row < 16; row++) {
    for (let col = -1; col < 2; col++) {
      const x = col * 256 + (row * 97) % 256
      ctx.fillStyle = palette[(row * 3 + (col + 2) % 2) % palette.length]
      ctx.fillRect(x, 32 * row, 255, 31)
      ctx.fillStyle = '#ac785415'
      for (let i = 0; i < 7; i++) {
        ctx.fillRect(x + row * i % 83, row * 32 + i * 4, 135 + i * 6, 1)
      }
    }
  }
  const map = new THREE.CanvasTexture(canvas)
  map.wrapS = map.wrapT = THREE.RepeatWrapping
  map.colorSpace = THREE.SRGBColorSpace
  map.anisotropy = 4
  return map
}

type Perimeter = { room: PlanRoom; edges: Edge[]; active?: Opening; rank: number }
type Span = { from: number; to: number }

// Split at the exact endpoints of shared boundaries. The adjoining room may
// traverse the same line in either direction and start partway along it.
function wallSections(boundary: Perimeter, edge: Edge, plan: Perimeter[]) {
  const { room } = boundary
  const { a, b, length, nx, ny } = edge
  const dx = b.x - a.x, dy = b.y - a.y
  const shared: Span[] = []
  const gaps: (Span & { opening: Opening; active: boolean })[] = []
  function addGap(opening: Opening, center: number, active: boolean, start = 0, end = length) {
    const radius = openingWidth(opening) / 2
    const from = Math.max(start, center - radius), to = Math.min(end, center + radius)
    if (from < to) gaps.push({ from, to, opening, active })
  }
  const local = room.openings.filter(o => o.wall === edge.wall)
  for (const gap of local) addGap(gap, gap.offset ?? length / 2, gap === boundary.active)
  const doors = local.filter(o => o.kind === 'door')
  for (const { room: next, edges, active, rank } of plan) {
    if (room === next || room.x > next.x + next.width || next.x > room.x + room.width ||
      room.y > next.y + next.depth || next.y > room.y + room.depth) continue
    for (const other of edges) {
      if (nx * other.nx + ny * other.ny >= 0) continue
      const x = next.x + other.a.x - room.x - a.x, y = next.y + other.a.y - room.y - a.y
      const ex = other.b.x - other.a.x, ey = other.b.y - other.a.y
      if (x * dy !== y * dx || ex * dy !== ey * dx) continue
      const start = (x * dx + y * dy) / length
      const sign = Math.sign(ex * dx + ey * dy)
      const end = start + sign * other.length
      const from = Math.max(0, Math.min(start, end)), to = Math.min(length, Math.max(start, end))
      if (to - from < 1e-6) continue
      shared.push({ from, to })
      for (const opposite of next.openings) {
        if (opposite.wall !== other.wall) continue
        const center = start + sign * (opposite.offset ?? other.length / 2)
        addGap(opposite, center, opposite === active, from, to)
        // Draw a shared door once, preferring the selected room's hardware.
        if (opposite.kind === 'door' && rank < boundary.rank) {
          const duplicate = doors.findIndex(o => Math.abs((o.offset ?? length / 2) - center) < 1e-6)
          if (duplicate !== -1) doors.splice(duplicate, 1)
        }
      }
    }
  }
  const cuts = [0, length, ...[...shared, ...gaps].flatMap(s => [s.from, s.to])].sort((a, b) => a - b)
  const sections = cuts.slice(1).flatMap((to, index) => {
    const from = cuts[index], center = (from + to) / 2
    const contains = (span: Span) => span.from < center && center < span.to
    return to - from < 1e-6 ? [] : [{ from, to, shared: shared.some(contains), gap: gaps.find(contains) }]
  })
  return { sections, doors, shared }
}

// Share geometry and materials over the entire lifetime of the editor, including drags.
function createModel(webgl: boolean) {
  const cube = new THREE.BoxGeometry()
  const cushion = webgl ? new RoundedBoxGeometry(1, 1, 1, 2, .15) : cube
  const rod = new THREE.CylinderGeometry(.5, .5, 1, webgl ? 24 : 8)
  const shade = new THREE.CylinderGeometry(.33, .5, 1, webgl ? 32 : 8)
  const arc = new THREE.RingGeometry(.977, 1, 24, 1, 0, Math.PI / 2)
  const accent = 0xb36237
  const arcMaterial = new THREE.MeshBasicMaterial({ color: accent, side: THREE.DoubleSide })
  // Close the path explicitly so WebGL and the SVG fallback draw all four sides.
  const footprint = new THREE.BufferGeometry().setFromPoints([
    new THREE.Vector3(-.5, 0, -.5), new THREE.Vector3(.5, 0, -.5),
    new THREE.Vector3(.5, 0, .5), new THREE.Vector3(-.5, 0, .5), new THREE.Vector3(-.5, 0, -.5),
  ])
  const copper = new THREE.LineBasicMaterial({ color: 0x994a25, linewidth: 1.5 })
  const glazing = new THREE.MeshLambertMaterial({
    color: 0x89c4d0, transparent: true, opacity: .55, depthWrite: false,
  })
  const oak = webgl ? floorTexture() : null
  const floor = new THREE.MeshLambertMaterial({ color: oak ? 0xffffff : 0xe7c09a, map: oak })
  const colors = new Map<number, THREE.MeshLambertMaterial>()
  const root = new THREE.Group()
  const bounds = new THREE.Box3()
  const sides: { wall: THREE.Group; cut?: THREE.Group; dx: number; dz: number }[] = []
  const svgStacks: { group: THREE.Group; center: THREE.Vector3; back: THREE.Object3D[] }[] = []
  const lamps = new Map<THREE.Object3D, { id: string; index: number }>()
  const generated: THREE.BufferGeometry[] = []

  function part(parent: THREE.Group, color: number | THREE.MeshLambertMaterial, x: number, y: number, z: number,
    w: number, h: number, d: number, geometry: THREE.BufferGeometry = cube) {
    if (typeof color === 'number' && !colors.has(color)) colors.set(color, new THREE.MeshLambertMaterial({ color }))
    const mesh = new THREE.Mesh(geometry, typeof color === 'number' ? colors.get(color)! : color)
    mesh.scale.set(w, h, d)
    mesh.position.set(x, y, z)
    mesh.castShadow = mesh.receiveShadow = true
    parent.add(mesh)
    return mesh
  }

  function furnish(parent: THREE.Group, item: Item, isOn: boolean, active: boolean) {
    const { width, depth, height } = itemSize(item)
    const base = furniture[item.kind]
    const group = new THREE.Group()
    group.position.set(item.x, 0, item.y)
    // Models sit on the floor, centred at their local origin. Scale the local
    // axes before yaw so the rotated footprint stays aligned with the plan.
    group.scale.set(width / base.width, height / base.height, depth / base.depth)
    group.rotation.y = -item.rotation * Math.PI / 180
    parent.add(group)
    if (active) {
      const line = new THREE.Line(footprint, copper)
      const padding = Math.min(6, width / 10, depth / 10)
      line.position.set(item.x, .5, item.y)
      line.rotation.y = group.rotation.y
      line.scale.set(width + padding, 1, depth + padding)
      line.renderOrder = -1
      line.raycast = () => {} // A floor marker must never toggle a lamp.
      parent.add(line)
    }
    const walnut = 0x84573d
    const back: THREE.Object3D[] = []
    if (item.kind === 'sofa') {
      part(group, walnut, 0, 9, 0, 182, 18, 72)
      part(group, 0x74877d, 0, 25, 0, 200, 23, 85, cushion)
      for (const k of [-1, 1]) {
        part(group, 0x85998d, k * 92, 44, 0, 16, 42, 85, cushion)
        back.push(part(group, 0x899e91, k * 42, 59.5, -31.5, 83, 51, 22, cushion))
        part(group, 0x99ac9e, k * 42, 43, 10, 83, 18, 65, cushion)
        const pillow = part(group, k > 0 ? 0xce8054 : 0xf5e4cb, k * 61, 62, -4, 38, 36, 13, cushion)
        pillow.rotation.set(-.28, -.25 * k, .16 * k)
      }
    } else if (item.kind === 'bed') {
      part(group, walnut, 0, 16, 0, 158, 32, 198)
      back.push(part(group, 0xb68a67, 0, 54, -95, 160, 104, 10, cushion))
      part(group, 0xfff6e7, 0, 43, 5, 158, 27, 188, cushion)
      part(group, 0xadbbc2, 0, 57, 35, 160, 18, 130, cushion)
      part(group, 0x788e98, 0, 66, 65, 160, 5, 32, cushion)
      for (const k of [-1, 1]) part(group, 0xfffaf0, 38 * k, 65, -64, 70, 16, 38, cushion)
    } else if (item.kind === 'table') {
      for (const i of [-1, 1]) for (const j of [-1, 1]) {
        part(group, walnut, i * 51, 36, j * 29, 7, 72, 7, rod)
      }
      part(group, 0xb37a4e, 0, 74, 0, 120, 6, 75, cushion)
    } else {
      part(group, 0x634e3d, 0, 2, 0, 33, 4, 33, rod)
      part(group, 0xa47b49, 0, 74, 0, 3, 146, 3, rod)
      const cover = part(group, isOn ? 0xffc353 : 0xf7e7ca, 0, 147, 0, 40, 36, 40, shade)
      if (isOn) cover.material.emissive.set(0xffba50)
    }
    if (!webgl) svgStacks.push({ group, center: group.position.clone().add(parent.position), back })
    return group
  }

  function addLeaf(parent: THREE.Group, edge: Edge, door: Opening, sector: Sector,
    active: boolean, shared: boolean) {
    const { origin, u, v, radius: width } = sector
    const height = openingHeight(door)
    // Include the whole arc even when deselected, so selection doesn't move the camera.
    for (const p of sweepPoints(sector)) {
      bounds.expandByPoint(new THREE.Vector3(parent.position.x + p.x, 0, parent.position.z + p.y))
    }
    // Local X follows the fully open leaf. The closed position can lie on either side.
    const rotation = -Math.atan2(v.y, v.x)
    function layer() {
      const group = new THREE.Group()
      group.position.set(origin.x, 0, origin.y)
      group.rotation.y = rotation
      parent.add(group)
      return group
    }
    if (active) {
      const rim = new THREE.Mesh(arc, arcMaterial)
      rim.scale.setScalar(width)
      rim.position.set(origin.x, .6, origin.y)
      const side = Math.sign(v.x * u.y - v.y * u.x)
      rim.rotation.set(side * Math.PI / 2, rotation, 0, 'YXZ')
      rim.renderOrder = -1
      parent.add(rim)
    }
    const timber = active ? accent : 0xaa7149
    const leaf = layer()
    // An outward leaf is hidden behind its wall from inside. Keep it full
    // when inspected from outside, even if the wall itself is cut away.
    const inspectOutside = active && door.direction === 'out'
    const cut = shared ? leaf : inspectOutside ? undefined : layer()
    if (cut) part(cut, timber, width / 2, 11, 0, width, 18, 4)
    if (shared) return
    sides.push({ wall: leaf, cut, dx: edge.nx, dz: edge.ny })
    const border = Math.min(10, width * .14)
    const handle = Math.min(99, height / 2)
    part(leaf, timber, width / 2, height / 2, 0, width, height - 4, 4)
    part(leaf, active ? 0xd88757 : 0xd4a77f, width / 2, height / 2, 0, width - 2 * border, height - 26, 4.6)
    part(leaf, 0x72503a, width - 8, handle, 0, 4, 4, 14)
    for (const side of [-1, 1]) part(leaf, 0x72503a, width - 13, handle, side * 7, 14, 3, 3)
  }

  // Two half-width panels stack on separate rails inside the jamb.
  function addSlider(parent: THREE.Group, door: Opening, center: number, inner: number,
    active: boolean, fullHeight?: number) {
    const width = openingWidth(door), panel = width / 2
    const side = door.slide === 'end' ? 1 : -1
    const x = center + side * panel / 2
    const height = fullHeight ?? 20
    const frame = active ? accent : 0x656461
    for (const z of [-2, 2]) {
      part(parent, 0x64544a, center, 2.5, z, width, 1, 2)
      if (fullHeight) part(parent, frame, center, height - 1, z, width, 2, 3)
      for (const end of [-1, 1]) {
        part(parent, frame, x + end * (panel - 3) / 2, (height + 1) / 2, z, 3, height - 5, 3)
      }
      for (const y of [5, height - 4]) part(parent, frame, x, y, z, panel, 4, 3)
      part(parent, glazing, x, (height + 1) / 2, z, panel - 6, height - 13, 1).castShadow = false
    }
    if (fullHeight) part(parent, 0x594032, x - side * (panel / 2 - 6), Math.min(100, height / 2), inner * 4.5, 3, 32, 4)
  }

  function addWall(parent: THREE.Group, boundary: Perimeter, index: number, plan: Perimeter[]) {
    const { room, edges: loop } = boundary
    const edge = loop[index]
    const { height } = room
    const { a, b, nx, ny } = edge
    // Local X follows the directed edge. Place the 8 cm wall inside the outline.
    function layer() {
      const group = new THREE.Group()
      group.position.set(a.x - nx * 4, 0, a.y - ny * 4)
      group.rotation.y = -Math.atan2(b.y - a.y, b.x - a.x)
      parent.add(group)
      return group
    }
    // Meet the neighboring inner face on its angle bisector. Limit acute
    // miters so that the corner can't fold through a nearby opening.
    const inner = Math.sign((b.y - a.y) * nx - (b.x - a.x) * ny)
    function miter(other: Edge) {
      const dot = other.nx * nx + other.ny * ny
      const tangent = ((b.x - a.x) * other.nx + (b.y - a.y) * other.ny) / edge.length
      return THREE.MathUtils.clamp(-8 * tangent / (1 + dot), -16, 16)
    }
    function panel(from: number, to: number) {
      const start = from === 0 ? miter(loop[(index + loop.length - 1) % loop.length]) : 0
      const end = to === edge.length ? miter(loop[(index + 1) % loop.length]) : 0
      if (!start && !end) return cube
      const geometry = cube.clone()
      const p = geometry.attributes.position
      const width = to - from
      const limit = start && end ? .48 : .96
      for (let i = 0; i < p.count; i++) {
        if (p.getZ(i) * inner < 0) continue
        const shift = p.getX(i) < 0 ? start : end
        p.setX(i, p.getX(i) + THREE.MathUtils.clamp(shift / width, -limit, limit))
      }
      geometry.computeVertexNormals()
      generated.push(geometry)
      return geometry
    }

    const wall = layer(), cut = layer()
    sides.push({ wall, cut, dx: nx, dz: ny })
    const plaster = 0xf9f1e3, trim = 0xc39b75
    const { sections, doors, shared: dividers } = wallSections(boundary, edge, plan)
    for (const door of doors) {
      const center = door.offset ?? edge.length / 2
      const shared = dividers.some(s => s.from <= center && center <= s.to)
      const active = door === boundary.active
      if (door.door_type === 'sliding') {
        addSlider(shared ? layer() : cut, door, center, inner, active)
        if (!shared) addSlider(wall, door, center, inner, active, Math.min(openingHeight(door), height - 4))
      } else {
        for (const sector of sweeps(edge, door)) addLeaf(parent, edge, door, sector, active, shared)
      }
    }
    for (const { from, to, shared, gap } of sections) {
      // Low dividers stay visible from both sides. Only outer walls face the camera.
      const low = shared ? layer() : cut
      const x = (from + to) / 2, w = to - from
      if (!gap) {
        const geometry = panel(from, to)
        part(low, plaster, x, 10, 0, w, 20, 8, geometry)
        if (!shared) {
          part(wall, plaster, x, height / 2, 0, w, height, 8, geometry)
          part(wall, trim, x, 5, inner, w, 10, 9, geometry)
        }
        continue
      }
      const door = gap.opening.kind === 'door'
      const frame = gap.active ? accent : trim
      if (door) part(low, frame, x, 1, 0, w, 2, 8)
      else part(low, gap.active ? 0x4094aa : 0x8dbfca, x, 7, 0, w, 14, 8)
      if (shared) continue
      const sill = sillHeight(gap.opening), h = openingHeight(gap.opening)
      const header = Math.min(height, sill + h + 4)
      for (const end of [from - 1.8, to + 1.8]) {
        part(wall, frame, end, sill + h / 2, 0, 4, h, 12)
      }
      if (header < height) part(wall, plaster, x, (height + header) / 2, 0, w, height - header, 8)
      part(wall, frame, x, header - 2, 0, w + 8, 4, 12)
      if (door) {
        part(wall, frame, x, 1, 0, w, 2, 8)
      } else {
        if (sill > 0) {
          part(wall, plaster, x, sill / 2, 0, w, sill, 8)
          const base = Math.min(sill, 10)
          part(wall, trim, x, base / 2, inner, w, base, 9)
        }
        // Full-height windows keep the frame inside the floor and ceiling.
        const bottom = Math.max(4, sill), pane = header - 4 - bottom, middle = bottom + pane / 2
        part(wall, frame, x, bottom - 2, 0, w + 12, 4, 18)
        part(wall, 0xb9dce2, x, middle, 0, w, pane, 1)
        const panes = Math.ceil(w / 100)
        for (let i = 1; i < panes; i++) part(wall, 0xfffaf0, from + w * i / panes, middle, 0, 4, pane, 6)
      }
    }
  }

  function clear() {
    root.clear()
    for (const geometry of generated) geometry.dispose()
    generated.length = sides.length = svgStacks.length = 0
    lamps.clear()
  }

  function update({ rooms, selected, selectedOpening, selectedItem, lit }: Props) {
    clear()
    bounds.makeEmpty()
    const plan = rooms.map((room, index) => ({
      room, edges: edges(room), rank: room.room_id === selected ? -1 : index,
      active: room.room_id === selected && selectedOpening !== undefined ? room.openings[selectedOpening] : undefined,
    }))
    for (const boundary of plan) {
      const { room } = boundary
      const { x, y, width, depth, height, room_id } = room
      const group = new THREE.Group()
      group.position.set(x, 0, y)
      root.add(group)
      bounds.expandByPoint(new THREE.Vector3(x, -15, y))
      bounds.expandByPoint(new THREE.Vector3(x + width, height, y + depth))
      // Triangulate the same contour for the plinth and floor, preserving concavities.
      // Shape XY maps onto world XZ with an upward-facing normal for either winding.
      const shape = new THREE.Shape(outline(room).map(p => new THREE.Vector2(p.x, -p.y)))
      const slab = new THREE.ExtrudeGeometry(shape, { depth: 15, bevelEnabled: false })
      const surface = new THREE.ShapeGeometry(shape)
      generated.push(slab, surface)
      const base = part(group, selected === room_id ? 0xb26b3e : 0xb1a192, 0, -15.5, 0, 1, 1, 1, slab)
      base.rotation.x = -Math.PI / 2
      const uv = surface.attributes.uv
      for (let i = 0; i < uv.count; i++) uv.setXY(i, uv.getX(i) / 240, uv.getY(i) / 240)
      const boards = new THREE.Mesh(surface, floor)
      boards.rotation.x = -Math.PI / 2
      boards.receiveShadow = true
      group.add(boards)
      base.renderOrder = -3
      boards.renderOrder = -2
      boundary.edges.forEach((_, index) => addWall(group, boundary, index, plan))
      room.items.forEach((item, index) => {
        const active = selected === room_id && selectedItem === index
        const object = furnish(group, item, !!item.binding_id && lit.includes(item.binding_id), active)
        if (item.kind === 'lamp') lamps.set(object, { id: room_id, index })
      })
    }
    root.position.copy(bounds.getCenter(new THREE.Vector3())).negate()
    return bounds.getSize(new THREE.Vector3())
  }

  function cutaway(eye: THREE.Vector3) {
    // SVG has no depth buffer. Draw each piece from base to top, putting
    // headboards and backrests last when the camera looks from behind.
    svgStacks.sort((a, b) => a.center.dot(eye) - b.center.dot(eye))
    svgStacks.forEach(({ group, back }, i) => {
      const parts = group.children
      const order = (j: number) => (i + j / (parts.length + 1)) / svgStacks.length
      parts.forEach((part, j) => { part.renderOrder = order(j) })
      const yaw = group.rotation.y
      if (Math.sin(yaw) * eye.x + Math.cos(yaw) * eye.z < 0) {
        for (const panel of back) panel.renderOrder = order(parts.length)
      }
    })
    for (const { wall, cut, dx, dz } of sides) {
      const near = dx * eye.x + dz * eye.z > 0
      if (cut) cut.visible = near
      wall.visible = !cut?.visible
      if (!webgl) {
        for (const child of wall.children) child.renderOrder = near ? 2 : -1
        if (cut) for (const child of cut.children) child.renderOrder = 1
      }
    }
  }

  function dispose() {
    clear()
    for (const resource of new Set([
      cube, cushion, rod, shade, arc, arcMaterial, footprint, copper, glazing, floor, ...colors.values(),
    ])) {
      resource.dispose()
    }
    oak?.dispose()
  }
  return { root, lamps, update, cutaway, dispose }
}

function makeRenderer() {
  const canvas = document.createElement('canvas')
  try {
    const context = canvas.getContext('webgl2', { antialias: true, alpha: true })
    if (context) {
      const renderer = new THREE.WebGLRenderer({ canvas, context, antialias: true, alpha: true })
      renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
      renderer.shadowMap.enabled = true
      renderer.shadowMap.type = THREE.PCFSoftShadowMap
      return renderer
    }
  } catch { /* A browser may prohibit GPU acceleration. Keep the same scene in SVG. */ }
  const renderer = new SVGRenderer()
  renderer.setClearColor(new THREE.Color(0xf4f0e8), 1)
  renderer.setPrecision(2)
  return renderer
}

function createView(host: HTMLDivElement) {
  const renderer = makeRenderer()
  const webgl = renderer instanceof THREE.WebGLRenderer
  const model = createModel(webgl)
  const scene = new THREE.Scene()
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 1, 100000)
  const sun = new THREE.DirectionalLight(0xfff7e8, webgl ? 2.15 : .57)
  const ambient = webgl ? new THREE.HemisphereLight(0xfffbf6, 0xf3d7bb, 1.96)
    : new THREE.AmbientLight(0xbfbab7)
  scene.add(model.root, ambient, sun)
  sun.castShadow = true
  sun.shadow.mapSize.set(1024, 1024)
  sun.shadow.normalBias = .65
  sun.shadow.bias = -.0003
  const element = renderer.domElement
  host.appendChild(element)
  element.style.display = 'block'
  if (webgl) element.style.filter = 'drop-shadow(0 10px 10px #62401a26)'
  camera.position.set(.6, 1, 1).setLength(35000)
  const controls = new OrbitControls(camera, host)
  controls.minPolarAngle = .04
  controls.maxPolarAngle = Math.PI * .45
  controls.minZoom = .5
  controls.maxZoom = 8
  controls.rotateSpeed = .65
  controls.saveState()

  let size = new THREE.Vector3()
  let frame = 0
  let width = host.clientWidth, height = host.clientHeight
  let pending: Props | undefined
  let lastKey = ''
  function render() {
    frame = 0
    if (!width || !height) return
    if (pending) {
      size = model.update(pending)
      pending = undefined
      const r = Math.max(100, size.length() * .56)
      sun.position.set(-.5, 1.8, .7).multiplyScalar(r)
      Object.assign(sun.shadow.camera, { left: -r, right: r, bottom: -r, top: r, near: 1, far: r * 4 })
      sun.shadow.camera.updateProjectionMatrix()
    }
    const eye = camera.position.clone().sub(controls.target)
    model.cutaway(eye)
    // Fit the projection of the full bounding box. Retain the user's optical zoom and pan.
    const right = new THREE.Vector3(1, 0, 0).applyQuaternion(camera.quaternion)
    const up = new THREE.Vector3(0, 1, 0).applyQuaternion(camera.quaternion)
    const span = (axis: THREE.Vector3) =>
      Math.abs(axis.x) * size.x + Math.abs(axis.y) * size.y + Math.abs(axis.z) * size.z
    const scale = Math.max(span(right) / width, span(up) / height, .001) * .61
    camera.right = width * scale
    camera.left = -camera.right
    camera.top = height * scale
    camera.bottom = -camera.top
    camera.updateProjectionMatrix()
    renderer.render(scene, camera)
  }
  function invalidate() {
    if (!frame) frame = requestAnimationFrame(render)
  }
  function resize() {
    width = host.clientWidth
    height = host.clientHeight
    renderer.setSize(width, height)
    invalidate()
  }
  const observer = new ResizeObserver(resize)
  observer.observe(host)
  resize()
  controls.addEventListener('change', invalidate)
  element.addEventListener('webglcontextrestored', invalidate)

  let start: THREE.Vector2 | undefined
  let onLamp: Props['onLamp']
  function down(e: PointerEvent) {
    start = e.isPrimary && e.button === 0 ? new THREE.Vector2(e.clientX, e.clientY) : undefined
  }
  function up(e: PointerEvent) {
    if (!onLamp || !start || start.distanceTo(new THREE.Vector2(e.clientX, e.clientY)) > 4) return
    const rect = host.getBoundingClientRect()
    const ray = new THREE.Raycaster()
    ray.setFromCamera(new THREE.Vector2((e.clientX - rect.left) * 2 / rect.width - 1,
      1 - (e.clientY - rect.top) * 2 / rect.height), camera)
    // Raycaster also returns hidden meshes behind the cutaway.
    const hit = ray.intersectObject(model.root).find(h => h.object.parent?.visible)
    const lamp = hit?.object.parent && model.lamps.get(hit.object.parent)
    if (lamp) onLamp(lamp.id, lamp.index)
  }
  host.addEventListener('pointerdown', down)
  host.addEventListener('pointerup', up)

  return {
    update(props: Props) {
      onLamp = props.onLamp
      const key = JSON.stringify([props.rooms, props.selected, props.selectedOpening, props.selectedItem, props.lit])
      if (key === lastKey) return
      lastKey = key
      pending = props
      invalidate()
    },
    zoom(factor: number) {
      camera.zoom = THREE.MathUtils.clamp(camera.zoom * factor, controls.minZoom, controls.maxZoom)
      invalidate()
    },
    reset() {
      controls.reset()
      invalidate()
    },
    dispose() {
      observer.disconnect()
      host.removeEventListener('pointerdown', down)
      host.removeEventListener('pointerup', up)
      controls.removeEventListener('change', invalidate)
      element.removeEventListener('webglcontextrestored', invalidate)
      controls.dispose()
      cancelAnimationFrame(frame)
      model.dispose()
      sun.dispose()
      if (renderer instanceof THREE.WebGLRenderer) renderer.dispose()
      element.remove()
    },
  }
}

export default function PlanPreview(props: Props) {
  const host = useRef<HTMLDivElement>(null)
  const view = useRef<ReturnType<typeof createView> | null>(null)
  useEffect(() => {
    view.current = createView(host.current!)
    return () => { view.current?.dispose(); view.current = null }
  }, [])
  useEffect(() => { view.current?.update(props) }, [props])

  return <div style={{ position: 'absolute', inset: 0, overflow: 'hidden', background: '#f4f0e8' }}>
    <div ref={host} aria-label="3D 户型预览" role="img"
      style={{ width: '100%', height: '100%', cursor: 'grab' }} />
    <span className="fp-grid-label">拖动旋转 · 双指或滚轮缩放</span>
    <div className="fp-zoom">
      <button aria-label="缩小 3D 视图" title="缩小" onClick={() => view.current?.zoom(.8)}><Minus /></button>
      <button aria-label="重置 3D 视角" title="重置视角" onClick={() => view.current?.reset()}><Scan /></button>
      <button aria-label="放大 3D 视图" title="放大" onClick={() => view.current?.zoom(1.25)}><Plus /></button>
    </div>
  </div>
}
