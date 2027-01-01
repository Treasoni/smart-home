import { useEffect, useRef, useState } from 'react'
import { CircleHelp, Cpu, Layers3, Lightbulb, LoaderCircle, MapPin, Minus, Plus, Scan, Thermometer } from 'lucide-react'
import { useTap } from './useTap'
import { floorPosition, modelPosition, wallPosition, type Placement } from './devicePosition'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { createImmersiveMaterials, roomLights } from './immersiveMaterials'
import { createImmersiveCamera } from './immersiveCamera'
import { SVGRenderer } from 'three/addons/renderers/SVGRenderer.js'
import { createFurnitureModels, svgTriangleLimit } from './FurnitureModels'
import type { ExternalModel } from './externalModels'
import { edges, itemSize, outline, type Edge, type Item, type Level, type Opening, type PlanRoom, type Wall } from './plan'
import { openingHeight, openingWidth, sillHeight, sweepPoints, sweeps, type Sector } from './swing'
import { wallContacts, wallSections, type Perimeter } from './wallSpans'
import { labelPoint } from './geometry'
import { slabDepth, type Layer } from './building'
import { roomShape, structureCuts, structureGeometry } from './structureModels'
import { defaultFinish, wallFinish } from './surfaces'
import { createSurfaceMaterials } from './surfaceMaterials'
import { LightingPresets, type Lighting } from './LightingControls'
import { createLightAccents, createPreviewLighting, lampOn, lightLimit, type Bulb } from './previewLighting'

export type LampAction = { entity: string; name: string; feedback: string; uncertain: boolean; toggle: () => void }

export type PointDisplay = { name: string; entity?: string; status: string; select: () => void }

type Props = {
  focusRoom?: boolean
  placement?: Placement
  pointDisplay?: (id: string, binding: string) => PointDisplay
  levelId: string
  layers?: Layer[]
  structureLevels?: Level[]
  hideMarkers?: boolean
  rooms: PlanRoom[]
  selected: string
  selectedOpening?: number
  selectedItem?: number
  inspectingWall?: Wall
  customModels?: ReadonlyMap<string, ExternalModel>
  textures: ReadonlyMap<string, HTMLImageElement>
  showCeiling: boolean
  onCeilingChange: (show: boolean) => void
  lit: string[]
  lighting: Lighting
  onLightingChange: (lighting: Lighting) => void
  onRenderer: (webgl: boolean) => void
  onItem?: (roomId: string, index: number) => void
  lampAction?: (roomId: string, bindingId: string) => LampAction | undefined
  daily?: boolean
  immersive?: boolean
  onEmpty?: () => void
  onRoom?: (id: string) => void
  roomNames?: Map<string, string>
  roomStatus?: Map<string, { text: string; marker?: string; tone: 'on' | 'neutral' | 'offline'; empty?: boolean }>
}

// Tile in world units, so resizing the room never stretches the oak boards.
function floorTexture() {
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 512
  const ctx = canvas.getContext('2d')
  if (!ctx) return null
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

// Share geometry and materials over the entire lifetime of the editor, including drags.
function createModel(webgl: boolean, reportLimit: (limited: boolean) => void, immersive: boolean) {
  const style = immersive ? createImmersiveMaterials(webgl) : undefined
  const cube = new THREE.BoxGeometry()
  const models = createFurnitureModels(webgl, immersive)
  const finishes = createSurfaceMaterials(webgl)
  const accents = webgl ? createLightAccents(immersive) : undefined
  const arc = new THREE.RingGeometry(.977, 1, 24, 1, 0, Math.PI / 2)
  const accent = 0xb36237
  const arcMaterial = new THREE.MeshBasicMaterial({ color: accent, side: THREE.DoubleSide })
  // Close the path explicitly so WebGL and the SVG fallback draw all four sides.
  const footprint = new THREE.BufferGeometry().setFromPoints([
    new THREE.Vector3(-.5, 0, -.5), new THREE.Vector3(.5, 0, -.5),
    new THREE.Vector3(.5, 0, .5), new THREE.Vector3(-.5, 0, .5), new THREE.Vector3(-.5, 0, -.5),
  ])
  const copper = new THREE.LineBasicMaterial({ color: style ? 0xffdc83 : 0x994a25, linewidth: 1.5 })
  const selection = new THREE.Line(footprint, copper)
  selection.raycast = () => {}
  const roomGroups = new Map<string, THREE.Group>()
  const caps: { room: string; mesh: THREE.Mesh }[] = []
  const glazing = new THREE.MeshLambertMaterial({
    color: 0x89c4d0, transparent: true, opacity: .55, depthWrite: false,
  })
  const oak = webgl && !style ? floorTexture() : null
  const floor = new THREE.MeshLambertMaterial({ color: style ? 0x484f5a : oak ? 0xffffff : 0xe7c09a, map: oak })
  const colors = new Map<number, THREE.MeshLambertMaterial>()
  const root = new THREE.Group()
  const floors: { group: THREE.Group; height: number; bottom: number }[] = []
  const fixtures: {
    room: PlanRoom; item: Pick<Item, 'binding_id'>; bulb: Bulb; on: boolean; set: (on: boolean) => void
  }[] = []
  const structureFinish = new THREE.MeshLambertMaterial({ vertexColors: true })
  const slabs: THREE.Mesh[] = []
  const bulbs: Bulb[] = []
  // Cutaways are a camera aid. Keep the physical wall in the shadow pass even
  // when the viewer sees only its low edge. It never writes colour or depth.
  const shadowOnly = new THREE.MeshBasicMaterial({ colorWrite: false, depthWrite: false })
  const masked = new WeakMap<THREE.Mesh, THREE.Material | THREE.Material[]>()
  const bounds = new THREE.Box3()
  const sides: { wall: THREE.Group; cut?: THREE.Group; dx: number; dz: number }[] = []
  const svgStacks: { group: THREE.Group; center: THREE.Vector3 }[] = []
  const pickable = new Map<THREE.Object3D, { id: string; index?: number }>()
  const panels = new Map<THREE.Mesh, string>()
  const generated: THREE.BufferGeometry[] = []

  function part(parent: THREE.Group, color: number | THREE.Material, x: number, y: number, z: number,
    w: number, h: number, d: number, geometry: THREE.BufferGeometry = cube) {
    if (typeof color === 'number' && !colors.has(color)) colors.set(color, new THREE.MeshLambertMaterial({ color }))
    const mesh = new THREE.Mesh(geometry, typeof color === 'number' ? colors.get(color)! : color)
    mesh.scale.set(w, h, d)
    mesh.position.set(x, y, z)
    mesh.castShadow = mesh.receiveShadow = true
    parent.add(mesh)
    return mesh
  }

  function furnish(parent: THREE.Group, room: PlanRoom, item: Item, on: boolean, source?: ExternalModel) {
    const group = models.build(item, source)
    style?.furnish(group)
    group.position.set(item.x, 0, item.y)
    group.rotation.y = -item.rotation * Math.PI / 180
    parent.add(group)
    const size = itemSize(item)
    const halo = accents?.add(parent, item, size)
    if (item.kind === 'lamp') {
      const shade = models.lampSwitch(group)
      const set = (value: boolean) => {
        shade(value)
        if (halo) halo.visible = value
      }
      const bulb = { x: room.x + item.x, y: room.y + item.y, height: size.height,
        floor: floors.length - 1, priority: 0 }
      fixtures.push({ room, item, on, bulb, set })
      if (on) bulbs.push(bulb)
      set(on)
    }
    if (!webgl) svgStacks.push({ group, center: group.position.clone().add(parent.position) })
    return group
  }

  function select({ rooms, selected, selectedItem }: Props) {
    // A tap can focus a lamp at the same time as its state changes.
    selection.removeFromParent()
    const item = selectedItem === undefined ? undefined :
      rooms.find(r => r.room_id === selected)?.items[selectedItem]
    const parent = roomGroups.get(selected)
    if (item && parent) {
      const { width, depth } = itemSize(item)
      const padding = Math.min(6, width / 10, depth / 10)
      selection.position.set(item.x, .5, item.y)
      selection.rotation.y = -item.rotation * Math.PI / 180
      selection.scale.set(width + padding, 1, depth + padding)
      selection.renderOrder = parent.renderOrder - 1
      parent.add(selection)
    }
    if (style) for (const { room, mesh } of caps) {
      const focused = room === selected
      mesh.material = focused ? style.active : style.rim
      mesh.scale.z = focused ? 5.5 : 3
      mesh.renderOrder = mesh.parent!.renderOrder + (focused ? 4 : 3)
    }
    for (const { bulb, room, item } of fixtures) {
      bulb.priority = (item.binding_id ? 2 : 0) + (room.room_id === selected ? 1 : 0)
    }
  }

  function updateLights({ lit, daily, lighting }: Props) {
    const changed = new Set<PlanRoom>()
    const active = new Set(lit)
    for (const fixture of fixtures) {
      const id = fixture.item.binding_id
      const on = id ? active.has(id) : !daily && lighting.simulate
      if (on === fixture.on) continue
      fixture.on = on
      fixture.set(on)
      changed.add(fixture.room)
    }
    if (!changed.size) return false
    if (style) for (const room of changed) style.updateLights(room, roomLights(room, lit))
    bulbs.length = 0
    for (const fixture of fixtures) if (fixture.on) bulbs.push(fixture.bulb)
    return true
  }

  function addLeaf(parent: THREE.Group, edge: Edge, door: Opening, sector: Sector,
    active: boolean, display: 'low' | 'full' | 'cutaway') {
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
    const timber = style?.rim ?? (active ? accent : 0xaa7149)
    const leaf = layer()
    // An outward leaf is hidden behind its wall from inside. Keep it full
    // when inspected from outside, even if the wall itself is cut away.
    const inspectOutside = active && door.direction === 'out'
    const cut = display === 'low' ? leaf : display === 'full' || inspectOutside ? undefined : layer()
    if (cut) {
      const panel = part(cut, timber, width / 2, 11, 0, width, 18, 4)
      if (style) {
        panel.castShadow = false
        panel.raycast = () => {}
      }
    }
    if (display === 'low') return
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

  function addWall(parent: THREE.Group, boundary: Perimeter, index: number, walls: ReturnType<typeof wallSections>[],
    textures: Props['textures'], lights: ReturnType<typeof roomLights>) {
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
      // An adjacent open boundary has no panel to meet at the corner.
      const prev = (index + loop.length - 1) % loop.length, next = (index + 1) % loop.length
      const start = from === 0 && walls[prev].solid.at(-1)?.to === loop[prev].length ? miter(loop[prev]) : 0
      const end = to === edge.length && walls[next].solid[0]?.from === 0 ? miter(loop[next]) : 0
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

    const { sections, doors, shared: dividers, inspect, solid } = walls[index]
    if (!solid.length) return
    if (style) {
      // Leave the wall tops at their measured height and preserve openings.
      // Transparent walls are visual guides and never intercept a tap.
      const shell = layer()
      shell.position.set(a.x, 0, a.y)
      for (const { from, to } of solid) {
        const cap = part(shell, style.rim, (from + to) / 2, height - 1, 0, to - from, 1.5, 3)
        caps.push({ room: room.room_id, mesh: cap })
      }
      // Reuse the cutaway leaves so the household view and the editor show
      // the same hinge and sliding direction, including in the SVG fallback.
      for (const door of doors) {
        if (door.door_type === 'sliding') addSlider(shell, door, door.offset ?? edge.length / 2, inner, false)
        else for (const sector of sweeps(edge, door)) addLeaf(parent, edge, door, sector, false, 'low')
      }
      for (const { from, to, gap, shared } of sections) {
        const bottom = gap ? Math.min(height, sillHeight(gap.opening)) : height
        const top = gap ? Math.min(height, bottom + openingHeight(gap.opening)) : height
        const pane = (low: number, high: number) => {
          const mesh = style.wall(edge, from, to, low, high, height, lights, shared)
          generated.push(mesh.geometry)
          panels.set(mesh, room.room_id)
          shell.add(mesh)
        }
        if (bottom) pane(0, bottom)
        if (top < height) pane(top, height)
        if (gap && gap.opening.kind !== 'passage' && top > bottom && webgl) {
          for (const end of [from, to]) {
            part(shell, style.trim, end, (top + bottom) / 2, 0, 2.5, top - bottom, 3)
          }
          if (bottom) part(shell, style.trim, (from + to) / 2, bottom, 0, to - from, 3, 6)
          part(shell, style.trim, (from + to) / 2, top, 0, to - from, 2.5, 3)
        }
      }
      for (const child of shell.children) {
        if (child instanceof THREE.Mesh && !(child.geometry instanceof THREE.PlaneGeometry)) child.castShadow = false
        child.raycast = () => {}
      }
      return
    }
    const wall = layer(), cut = inspect ? undefined : layer()
    sides.push({ wall, cut, dx: nx, dz: ny })
    const trim = 0xc39b75
    const finish = wallFinish(room, edge.wall)
    const plaster = finish && finishes.surface(finish, 'wall', textures)
    for (const door of doors) {
      const center = door.offset ?? edge.length / 2
      // The door can be owned by the other room on a shared span.
      const shared = dividers.find(s => s.from <= center && center <= s.to)
      const display = inspect || shared?.inspected ? 'full' : shared ? 'low' : 'cutaway'
      const active = door === boundary.active
      if (door.door_type === 'sliding') {
        if (display === 'low') addSlider(layer(), door, center, inner, active)
        else {
          if (display === 'cutaway' && cut) addSlider(cut, door, center, inner, active)
          const tracks = shared?.inspected ? layer() : wall
          addSlider(tracks, door, center, inner, active, Math.min(openingHeight(door), height - 4))
        }
      } else {
        for (const sector of sweeps(edge, door)) addLeaf(parent, edge, door, sector, active, display)
      }
    }
    for (const { from, to, shared, gap } of sections) {
      // Low dividers stay visible from both sides. Only outer walls face the camera.
      const low = shared ? layer() : cut
      const x = (from + to) / 2, w = to - from
      function section(layer: THREE.Group, y: number, h: number, geometry: THREE.BufferGeometry = cube) {
        if (plaster?.project) {
          geometry = geometry.clone()
          generated.push(geometry)
          plaster.project(geometry, { x, top: height - y - h / 2, width: w, height: h, thickness: 8 })
        }
        part(layer, plaster?.material ?? 0xf9f1e3, x, y, 0, w, h, 8, geometry)
      }
      if (shared && webgl) {
        const sill = gap ? Math.min(height, sillHeight(gap.opening)) : 0
        const top = gap ? Math.min(height, sill + openingHeight(gap.opening)) : 0
        if (sill) part(wall, shadowOnly, x, sill / 2, 0, w, sill, 8)
        if (top < height) part(wall, shadowOnly, x, (height + top) / 2, 0, w, height - top, 8)
      }
      if (!gap) {
        const geometry = panel(from, to)
        if (low) section(low, 10, 20, geometry)
        if (!shared) {
          section(wall, height / 2, height, geometry)
          part(wall, trim, x, 5, inner, w, 10, 9, geometry)
        }
        continue
      }
      if (gap.opening.kind === 'passage') {
        const top = openingHeight(gap.opening)
        if (!shared && top < height) section(wall, (height + top) / 2, height - top)
        continue
      }
      const door = gap.opening.kind === 'door'
      const frame = gap.active ? accent : trim
      if (low) {
        if (door) part(low, frame, x, 1, 0, w, 2, 8)
        else part(low, gap.active ? 0x4094aa : 0x8dbfca, x, 7, 0, w, 14, 8).castShadow = false
      }
      if (shared) continue
      const sill = sillHeight(gap.opening), h = Math.min(openingHeight(gap.opening), height - sill)
      const header = Math.min(height, sill + h + 4)
      for (const end of [from - 1.8, to + 1.8]) {
        part(wall, frame, end, sill + h / 2, 0, 4, h, 12)
      }
      if (header < height) section(wall, (height + header) / 2, height - header)
      part(wall, frame, x, header - 2, 0, w + 8, 4, 12)
      if (door) {
        part(wall, frame, x, 1, 0, w, 2, 8)
      } else {
        if (sill > 0) {
          section(wall, sill / 2, sill)
          const base = Math.min(sill, 10)
          part(wall, trim, x, base / 2, inner, w, base, 9)
        }
        // Full-height windows keep the frame inside the floor and ceiling.
        const bottom = Math.max(4, sill), pane = header - 4 - bottom, middle = bottom + pane / 2
        part(wall, frame, x, bottom - 2, 0, w + 12, 4, 18)
        part(wall, glazing, x, middle, 0, w, pane, 1).castShadow = false
        const panes = Math.ceil(w / 100)
        for (let i = 1; i < panes; i++) part(wall, 0xfffaf0, from + w * i / panes, middle, 0, 4, pane, 6)
      }
    }
  }

  function clear() {
    selection.removeFromParent()
    roomGroups.clear()
    fixtures.length = caps.length = 0
    root.clear()
    for (const geometry of generated) geometry.dispose()
    slabs.length = floors.length = generated.length = sides.length = svgStacks.length = 0
    bulbs.length = 0
    pickable.clear()
    panels.clear()
  }

  function update({ rooms, selected, selectedOpening, inspectingWall, lit,
    customModels, textures, showCeiling, lighting, daily, layers, structureLevels }: Props) {
    clear()
    bounds.makeEmpty()
    const cuts = structureCuts(structureLevels ?? [], rooms)
    // Keep the editor responsive even if a large asset is placed many times.
    let faces = webgl ? 2_000_000 : svgTriangleLimit
    let meshes = 4096, limited = false
    // Shared walls, openings and their cutaways only exist within the same storey.
    const plans = (layers?.map(l => l.level.rooms) ?? [rooms]).map(rooms => rooms.map((room, index) => ({
      room, edges: edges(room), rank: room.room_id === selected ? -1 : index,
      inspectingWall: room.room_id === selected ? inspectingWall : undefined,
      active: room.room_id === selected && selectedOpening !== undefined ? room.openings[selectedOpening] : undefined,
    })))
    for (const plan of plans) {
      const floor = { group: new THREE.Group(), height: 0, bottom: -slabDepth - .5 }
      floors.push(floor)
      root.add(floor.group)
      for (const boundary of plan) addRoom(boundary, plan, floor)
      // SVG is painter-ordered. Keep an upper slab above the lower furnishings.
      if (!webgl && floors.length > 1) floor.group.traverse(node => { node.renderOrder += (floors.length - 1) * 8 })
    }
    function addRoom(boundary: Perimeter, plan: Perimeter[], storey: typeof floors[number]) {
      const { room } = boundary
      const { x, y, width, depth, height, room_id } = room
      const group = new THREE.Group()
      group.position.set(x, 0, y)
      roomGroups.set(room_id, group)
      if (daily) pickable.set(group, { id: room_id })
      storey.group.add(group)
      storey.height = Math.max(storey.height, height)
      bounds.expandByPoint(new THREE.Vector3(x, -slabDepth, y))
      bounds.expandByPoint(new THREE.Vector3(x + width, height, y + depth))
      // Triangulate the same contour for the plinth and floor, preserving concavities.
      // Shape XY maps onto world XZ with an upward-facing normal for either winding.
      const holes = cuts.get(room_id)
      const shape = roomShape(room, holes?.floor)
      const slab = new THREE.ExtrudeGeometry(shape, { depth: slabDepth, bevelEnabled: false })
      const surface = new THREE.ShapeGeometry(shape)
      generated.push(slab, surface)
      const base = part(group, style ? 0x313948 : selected === room_id ? 0xb26b3e : 0xb1a192,
        0, -slabDepth - .5, 0, 1, 1, 1, slab)
      if (layers) slabs.push(base)
      base.rotation.x = -Math.PI / 2
      const finish = style ? undefined : room.surfaces?.floor
      const flooring = finish && finishes.surface(finish, 'floor', textures)
      if (flooring) flooring.project?.(surface)
      else {
        const uv = surface.attributes.uv
        for (let i = 0; i < uv.count; i++) uv.setXY(i, uv.getX(i) / 240, uv.getY(i) / 240)
      }
      const lights = style ? roomLights(room, lit) : []
      const walls = boundary.edges.map(edge => wallSections(boundary, edge, plan))
      const boards = new THREE.Mesh(surface, style?.floor(room, lights, surface, wallContacts(boundary, walls)) ??
        flooring?.material ?? floor)
      boards.rotation.x = -Math.PI / 2
      boards.receiveShadow = true
      group.add(boards)
      base.renderOrder = -3
      boards.renderOrder = -2
      if (showCeiling) {
        const top = finishes.surface(room.surfaces?.ceiling ?? defaultFinish('ceiling'), 'ceiling', textures)
        // An incoming stair cuts this floor, not this room's ceiling.
        const geometry = new THREE.ShapeGeometry(roomShape(room, holes?.ceiling))
        generated.push(geometry)
        top.project?.(geometry)
        const ceiling = new THREE.Mesh(geometry, top.material)
        ceiling.rotation.x = -Math.PI / 2
        ceiling.position.y = height + .1
        ceiling.renderOrder = 3
        ceiling.raycast = () => {} // A translucent ceiling never blocks furniture selection.
        group.add(ceiling)
      }
      if (holes) for (const upper of [true, false]) {
        for (const cut of upper ? holes.floor : holes.ceiling) {
          const overhead = !upper && cut.kind !== 'stairs'
          // Outline the ceiling opening in the editor even with the lid off.
          // In a household view its actual upper slab already shows the cut.
          if (overhead && daily) continue
          const geometry = structureGeometry(cube, cut, upper, immersive)
          generated.push(geometry)
          const mesh = part(group, structureFinish, 0, overhead ? height : 0, 0, 1, 1, 1, geometry)
          if (overhead) {
            mesh.castShadow = false
            mesh.raycast = () => {}
            mesh.renderOrder = 4
          }
          geometry.computeBoundingBox()
          storey.bottom = Math.min(storey.bottom, geometry.boundingBox!.min.y + mesh.position.y)
          storey.height = Math.max(storey.height, geometry.boundingBox!.max.y + mesh.position.y)
        }
      }
      walls.forEach((_, index) => addWall(group, boundary, index, walls, textures, lights))
      for (const { a, b } of room.partitions ?? []) {
        const shell = new THREE.Group()
        const dx = b.x - a.x, dy = b.y - a.y, length = Math.hypot(dx, dy)
        shell.position.set(a.x, 0, a.y)
        shell.rotation.y = -Math.atan2(dy, dx)
        group.add(shell)
        if (style) {
          const edge: Edge = { a, b, length, nx: dy / length, ny: -dx / length, wall: -1 }
          const panel = style.wall(edge, 0, length, 0, height, height, lights, true)
          generated.push(panel.geometry)
          panels.set(panel, room_id)
          shell.add(panel)
          part(shell, style.rim, length / 2, height - 1, 0, length, 1.5, 3)
          shell.traverse(child => { child.raycast = () => {} })
        } else part(shell, 0xe9decb, length / 2, height / 2, 0, length, height, 8)
      }
      for (const point of room.points ?? []) {
        const on = lit.includes(point.binding_id)
        const bulb = { x: room.x + point.x, y: room.y + point.y, height: Math.max(15, point.z - 8),
          floor: floors.length - 1, priority: 0 }
        fixtures.push({ room, item: point, bulb, on, set: () => {} })
        if (on) bulbs.push(bulb)
      }
      room.items.forEach((item, index) => {
        let source = item.kind === 'custom' && item.model_id ? customModels?.get(item.model_id) : undefined
        if (source) {
          if (source.triangles > faces || source.meshes > meshes) {
            limited = true
            source = undefined
          } else {
            faces -= source.triangles
            meshes -= source.meshes
          }
        }
        const on = lampOn(item, lit, !daily && lighting.simulate)
        const object = furnish(group, room, item, on, source)
        pickable.set(object, { id: room_id, index })
      })
    }
    // Camera-dependent substitutes must never enter the cached shadow map.
    // The full walls and door leaves already cast their physical shadows.
    for (const { cut } of sides) {
      if (cut) for (const child of cut.children) child.castShadow = false
    }
    style?.prune()
    models.prune()
    finishes.prune()
    reportLimit(limited)
  }

  // Moving floors does not rebuild any geometry, model or texture. The local
  // room coordinates used by the editor, furniture and wall code stay intact.
  function position(layers?: Layer[]) {
    bounds.min.y = Infinity
    bounds.max.y = -Infinity
    floors.forEach(({ group, height, bottom }, index) => {
      const base = layers?.[index].base ?? 0
      group.position.y = base
      bounds.min.y = Math.min(bounds.min.y, base + bottom)
      bounds.max.y = Math.max(bounds.max.y, base + height)
    })
    for (const { bulb } of fixtures) bulb.base = layers?.[bulb.floor!].base ?? 0
    root.position.copy(bounds.getCenter(new THREE.Vector3())).negate()
    return bounds.getSize(new THREE.Vector3())
  }

  function cutaway(eye: THREE.Vector3) {
    style?.orient(eye)
    svgStacks.sort((a, b) => a.center.dot(eye) - b.center.dot(eye))
    svgStacks.forEach(({ group }, i) => {
      const order = group.parent!.renderOrder
      models.orderSVG(group, eye, order + i / svgStacks.length, order + (i + 1) / svgStacks.length)
    })
    for (const { wall, cut, dx, dz } of sides) {
      const near = dx * eye.x + dz * eye.z > 0
      if (cut) cut.visible = near
      if (webgl && cut) {
        for (const mesh of wall.children) {
          if (!(mesh instanceof THREE.Mesh)) continue
          if (near && mesh.material !== shadowOnly) {
            masked.set(mesh, mesh.material)
            mesh.material = shadowOnly
          } else if (!near && masked.has(mesh)) {
            mesh.material = masked.get(mesh)!
            masked.delete(mesh)
          }
        }
      } else if (!webgl) {
        wall.visible = !cut?.visible
        for (const child of wall.children) child.renderOrder = wall.renderOrder + (near ? 2 : -1)
        if (cut) for (const child of cut.children) child.renderOrder = cut.renderOrder + 1
      }
    }
  }

  function dispose() {
    clear()
    models.dispose()
    style?.dispose()
    finishes.dispose()
    accents?.dispose()
    for (const resource of new Set([
      cube, arc, arcMaterial, footprint, copper, glazing, shadowOnly, floor, structureFinish, ...colors.values(),
    ])) {
      resource.dispose()
    }
    oak?.dispose()
  }
  // Cutaway walls normally pass taps through to the room or furniture.
  // During wall placement, intersect the actual solid panels at their
  // rendered heights, excluding openings, trim and virtual boundaries.
  function wallHit(ray: THREE.Raycaster, rooms: PlanRoom[], base: number) {
    const hits: THREE.Intersection<THREE.Mesh>[] = []
    for (const panel of panels.keys()) THREE.Mesh.prototype.raycast.call(panel, ray, hits)
    const hit = hits.sort((a, b) => a.distance - b.distance)[0]
    if (!hit) return
    const room = rooms.find(r => r.room_id === panels.get(hit.object))
    if (!room) return
    const position = hit.point.sub(root.position)
    return wallPosition(rooms, room, { x: position.x - room.x, y: position.z - room.y }, Math.round(position.y - base))
  }

  return { root, bulbs, slabs, shadowOnly, accents, pickable, wallHit, update, updateLights, select, position, cutaway, dispose }
}

function makeRenderer() {
  const canvas = document.createElement('canvas')
  try {
    const context = canvas.getContext('webgl2', { antialias: true, alpha: true })
    if (context) {
      const renderer = new THREE.WebGLRenderer({ canvas, context, antialias: true, alpha: true })
      renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
      renderer.shadowMap.enabled = true
      renderer.shadowMap.type = THREE.PCFShadowMap
      return renderer
    }
  } catch { /* A browser may prohibit GPU acceleration. Keep the same scene in SVG. */ }
  const renderer = new SVGRenderer()
  renderer.setClearColor(new THREE.Color(0xf4f0e8), 1)
  renderer.setPrecision(2)
  return renderer
}

type ScenePins = Map<HTMLElement, THREE.Vector3>
const pinOffsets = [[0, 0], ...[16, 32, 48].flatMap(d => [
  [0, d], [0, -d], [d, 0], [-d, 0], [d, d], [d, -d], [-d, d], [-d, -d],
])]

// Keep real buttons outside the renderer so they remain focusable in both WebGL and SVG.
function SceneMarkers({ pins, rooms, roomNames, roomStatus, selected, selectedItem, lit, onItem, onRoom, layers, immersive, structureLevels, lampAction, placement, pointDisplay }:
  Props & { pins: ScenePins }) {
  const tap = useTap()
  const floors = new Map(layers?.flatMap(l => l.level.rooms.map(r => [r.room_id, l] as const)))
  const cuts = structureCuts(structureLevels ?? [], rooms)
  function anchorAt(point: THREE.Vector3) {
    return (node: HTMLElement | null) => {
      if (!node) return
      pins.set(node, point)
      return () => { pins.delete(node) }
    }
  }

  return <>
    {!immersive && layers?.map(({ level, base, height }) => <span key={'storey-' + level.id} className="fp-storey" aria-hidden="true"
      ref={anchorAt(new THREE.Vector3(0, base + height * .35, 0))}>{level.name}</span>)}
    {rooms.flatMap(room => {
      const id = room.room_id
      const base = floors.get(id)?.base ?? 0
      const preview = placement?.spot?.room_id === id ? placement.spot.location : undefined
      const entries = room.points?.map(p => ({ location: p, binding: p.binding_id })) ?? []
      if (preview) entries.unshift({ location: { ...preview, binding_id: '' }, binding: '' })
      return entries.map(({ location, binding }) => {
        const info = binding && pointDisplay?.(id, binding)
        const action = !placement && binding ? lampAction?.(id, binding) : undefined
        const title = info ? info.name : binding ? '已布置设备' : '待确认位置'
        const state = binding && lit.includes(binding) ? 'on' : 'linked'
        const name = (action ? '切换' : placement ? '' : '查看') + title
        const text = action?.feedback || (info ? info.status : '')
        const Icon = !binding ? MapPin : action || (info && info.entity?.startsWith('light.')) ? Lightbulb :
          info && info.entity?.startsWith('sensor.') ? Thermometer : Cpu
        const point = new THREE.Vector3(room.x + location.x, base + location.z, room.y + location.y)
        const key = JSON.stringify([id, binding, action?.entity, state, action?.feedback, !!placement])
        return <button key={binding || 'draft'} type="button" className="fp-lamp-pin fp-device-pin"
          data-point={binding ? 'bound' : 'draft'} data-switch={action ? 'true' : undefined} data-state={state}
          data-base={base} aria-label={name} aria-description={text} title={[title, text].filter(Boolean).join(' · ')}
          aria-pressed={action ? state === 'on' : undefined} aria-disabled={!!placement || !!action?.feedback}
          disabled={!!placement} ref={anchorAt(point)}
          {...tap(key, () => {
            if (placement || action?.feedback) return
            if (action) action.toggle()
            else if (info) info.select()
          })}>
          <span>{action?.uncertain ? <CircleHelp size={18} /> : action?.feedback ?
            <LoaderCircle size={18} className="rotating" /> : <Icon size={18} />}</span>
        </button>
      })
    })}
    {!placement && rooms.flatMap(room => {
      let number = 0
      return room.items.map((item, index) => {
        if (item.kind !== 'lamp') return null
        const label = (roomNames?.get(room.room_id) ?? '房间') + '的落地灯' + ++number
        if (!item.binding_id && (immersive || (pointDisplay && room.points?.some(p => p.item === index)))) return null
        const action = item.binding_id ? lampAction?.(room.room_id, item.binding_id) : undefined
        const name = (action ? '切换' : '选择') + label
        const state = lampOn(item, lit, false) ? 'on' : item.binding_id ? 'linked' : 'unlinked'
        const hint = action ? action.name + ' · ' + (action.feedback || (state === 'on' ? '点击关闭' : '点击开启')) :
          item.binding_id ? '查看设备' : '尚未关联设备'
        const uncertain = action?.uncertain
        const key = JSON.stringify([room.room_id, index, item.binding_id, action?.entity, action && state, action?.feedback])
        const layer = floors.get(room.room_id)
        const point = new THREE.Vector3(room.x + item.x, (layer?.base ?? 0) + itemSize(item).height, room.y + item.y)
        return <button className="fp-lamp-pin" key={room.room_id + '-' + index} type="button"
          aria-label={name} aria-description={hint} aria-pressed={action ? state === 'on' : selected === room.room_id && selectedItem === index}
          aria-busy={action && !!action.feedback && !uncertain} aria-disabled={action && !!action.feedback}
          data-state={state} data-base={layer?.base} data-switch={action ? 'true' : undefined}
          title={(layer ? layer.level.name + ' · ' : '') + label + ' · ' + hint}
          ref={anchorAt(point)} {...tap(key, () => {
            if (!action) onItem?.(room.room_id, index)
            else if (!action.feedback) action.toggle()
          })}>
          <span>{uncertain ? <CircleHelp size={18} /> : action?.feedback ?
            <LoaderCircle size={18} className="rotating" /> : <Lightbulb size={18} />}</span>
        </button>
      })
    })}
    {!placement && roomStatus && rooms.map(room => {
      const id = room.room_id, name = roomNames?.get(id) ?? '房间'
      if (immersive && !roomStatus.has(id)) return null
      const status = roomStatus.get(id) ?? { text: '读取中…', tone: 'neutral' }
      // The widest usable band stays inside a concave room even if its centre falls in a recess.
      const holes = cuts.get(id)
      const avoid = holes ? [...holes.floor, ...holes.ceiling.filter(s => s.kind === 'stairs')] : []
      const anchor = labelPoint(outline(room), avoid.map(s => ({
        x: s.x + s.width / 2, y: s.y + s.depth / 2, width: s.width, depth: s.depth,
      })), 0)
      const layer = floors.get(id)
      const point = new THREE.Vector3(room.x + anchor.x, layer?.base ?? 0, room.y + anchor.y)
      return <button key={id} className="fp-room-pin" type="button" data-room-marker={id} data-tone={status.tone}
        data-base={layer?.base} data-compact={layer && status.empty}
        aria-label={'查看' + name + '的设备'} aria-description={status.text} aria-pressed={selected === id}
        title={(layer ? layer.level.name + ' · ' : '') + name + ' · ' + status.text}
        ref={anchorAt(point)} {...tap(id, () => onRoom?.(id))}>
        <strong><i /><span>{name}</span></strong>
        <small>{status.marker || status.text}</small>
      </button>
    })}
  </>
}

// Work in screen pixels after projection. Keep touch targets available on top of
// the model without DOM measurements or a React render on every camera movement.
function placeMarkers(pins: ScenePins, camera: THREE.Camera, offset: THREE.Vector3, width: number, height: number,
  slabs: THREE.Mesh[]) {
  const stacked = slabs.length > 0
  const ray = new THREE.Raycaster()
  const pixel = new THREE.Vector2()
  const point = new THREE.Vector3()
  const occupied: { x: number; y: number; w: number; h: number }[] = []
  const formats = [['full', width < 440 ? 84 : 98, 44], ['short', stacked ? 72 : 60, 32], ['dot', 26, 26]] as const
  // Storey captions follow the model's vertical centreline, even on offset plans.
  let lastY = Infinity
  for (const [node, anchor] of pins) {
    if (!node.classList.contains('fp-storey')) continue
    point.set(0, anchor.y + offset.y, 0).project(camera)
    const y = Math.round((1 - point.y) * height / 2)
    const visible = y >= 16 && y < height - 50 && Math.abs(lastY - y) >= 30
    node.style.visibility = visible ? 'visible' : 'hidden'
    if (visible) {
      node.style.transform = 'translateY(' + (y - 13) + 'px)'
      occupied.push({ x: 34, y, w: 68, h: 26 })
      lastY = y
    }
  }
  // Reserve space for lamps first. Occluded rooms are still in the device list.
  for (const room of [false, true]) for (const [button, anchor] of pins) {
    if (!(button instanceof HTMLButtonElement) || button.hasAttribute('data-room-marker') !== room) continue
    point.copy(anchor).add(offset).project(camera)
    const x = (1 + point.x) * width / 2, y = (1 - point.y) * height / 2
    // Avoid anchoring a downstairs control on an upstairs bed. Test only
    // the actual floor slabs (including concave outlines), not every mesh.
    const base = Number(button.dataset.base)
    function covered(cx: number, cy: number) {
      if (!stacked) return false
      ray.setFromCamera(pixel.set(cx * 2 / width - 1, 1 - cy * 2 / height), camera)
      return slabs.some(slab => slab.parent!.parent!.position.y > base && ray.intersectObject(slab, false).length > 0)
    }
    function place(cx: number, cy: number, w: number, h: number, format?: string) {
      const left = Math.round(THREE.MathUtils.clamp(cx - w / 2, 5, width - w - 5))
      const top = Math.round(THREE.MathUtils.clamp(cy - h / 2, 5, height - h - 58))
      const x = left + w / 2, y = top + h / 2
      if (occupied.some(box => Math.abs(box.x - x) < (w + box.w) / 2 + 2 &&
        Math.abs(box.y - y) < (h + box.h) / 2 + 2)) return false
      if (covered(x, y)) return false
      occupied.push({ x, y, w, h })
      if (format) {
        button.dataset.size = format
        button.style.width = w + 'px'
        button.style.height = h + 'px'
      }
      button.style.transform = `translate(${left}px, ${top}px)`
      return true
    }
    function lamp() {
      if (button.hasAttribute('data-point')) {
        return pinOffsets.some(([dx, dy]) => place(x + dx, y + dy, 44, 44))
      }
      // Single-floor detail also mixes original lamp controls with new
      // channel markers. Keep both touch targets clear of each other.
      if (!stacked) return pinOffsets.some(([dx, dy]) => place(x + dx, y - 22 + dy, 44, 44))
      // Slide down the projected lamp stem as far as its foot. When the
      // entire lamp is hidden, the device list remains available.
      point.copy(anchor).setY(base).add(offset).project(camera)
      const foot = (1 - point.y) * height / 2
      for (let dy = 0; dy <= foot - y + .01; dy += 10) {
        if (place(x, y + dy, 44, 44)) return true
      }
      return false
    }
    const inside = x >= 0 && x <= width && y >= 0 && y <= height
    const visible = inside && (room
      ? !covered(x, y) && formats.some(([format, w, h]) => !(button.dataset.compact && format === 'full') &&
        pinOffsets.some(([dx, dy]) => place(x + dx, y + dy, w, h, format)))
      : lamp())
    button.style.visibility = visible ? 'visible' : 'hidden'
  }
}

function createView(host: HTMLDivElement, pins: ScenePins, stacked: boolean, immersive: boolean,
  reportLimit: (limited: boolean) => void, reportLamps: (limited: boolean) => void) {
  const renderer = makeRenderer()
  const webgl = renderer instanceof THREE.WebGLRenderer
  let model = createModel(webgl, reportLimit, immersive)
  const scene = new THREE.Scene()
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 1, stacked ? 200000 : 100000)
  let lights = createPreviewLighting(scene, renderer, immersive)
  scene.add(model.root)
  const element = renderer.domElement
  host.appendChild(element)
  element.style.display = 'block'
  // Leave room for the entire supported elevation range plus 31 exploded gaps.
  camera.position.set(.6, stacked ? .52 : 1, 1).setLength(stacked ? 100000 : 35000)
  const controls = new OrbitControls(camera, host)
  controls.minPolarAngle = .04
  controls.maxPolarAngle = Math.PI * .45
  controls.minZoom = .5
  controls.maxZoom = 8
  controls.rotateSpeed = .65
  controls.saveState()
  const motion = immersive ? createImmersiveCamera(host, camera, controls) : undefined

  let size = new THREE.Vector3()
  let frame = 0
  let width = host.clientWidth, height = host.clientHeight
  let suspended = false
  let latest: Props | undefined
  let rebuild = false
  let relight = false
  let refocus = false
  let project = true
  let builds = 0, lightUpdates = 0
  host.dataset.lightUpdates = '0'
  let reposition = false
  let layerKey = ''
  let lastKey = ''
  let lastModels: Props['customModels']
  let lastTextures: Props['textures'] | undefined
  let focused = ''
  let overview: { id: string; target: THREE.Vector3; zoom: number } | undefined
  function fit(extent = size) {
    // Fit the projection of the full bounding box. Retain the user's optical zoom and pan.
    const right = new THREE.Vector3(1, 0, 0).applyQuaternion(camera.quaternion)
    const up = new THREE.Vector3(0, 1, 0).applyQuaternion(camera.quaternion)
    const span = (axis: THREE.Vector3) =>
      Math.abs(axis.x) * extent.x + Math.abs(axis.y) * extent.y + Math.abs(axis.z) * extent.z
    return Math.max(span(right) / width, span(up) / height, .001) * (immersive ? .555 : .61)
  }
  function render(now: number) {
    frame = 0
    if (suspended || !width || !height || !latest) return
    if (rebuild) {
      model.update(latest)
      host.dataset.modelBuilds = String(++builds)
    }
    if (rebuild || refocus) model.select(latest)
    const changed = !rebuild && relight && model.updateLights(latest)
    if (changed) host.dataset.lightUpdates = String(++lightUpdates)
    if (rebuild || reposition) {
      size = model.position(latest.layers)
      if (latest.layers) motion?.layout(latest.layers, model.root.position, width * fit())
    }
    if (motion && latest.focusRoom && latest.selected !== focused) {
      const layer = latest.layers?.length === 1 ? latest.layers[0] : undefined
      const room = layer && latest.rooms.find(r => r.room_id === latest!.selected)
      if (layer && room && latest.rooms.length > 1) {
        overview ??= { id: layer.level.id, target: controls.target.clone(), zoom: camera.zoom }
        const center = new THREE.Vector3(room.x + room.width / 2, layer.base + room.height * .42, room.y + room.depth / 2)
        const ratio = fit() / fit(new THREE.Vector3(room.width, room.height + slabDepth, room.depth))
        motion.focus(center.add(model.root.position), THREE.MathUtils.clamp(ratio * .95, 1, 4))
      } else {
        if (overview && overview.id === layer?.level.id) motion.focus(overview.target, overview.zoom)
        overview = undefined
      }
      focused = latest.selected
    }
    if (rebuild || changed) reportLamps(model.bulbs.length > lightLimit)
    if (model.accents) model.accents.contact.visible = latest.lighting.shadows
    lights.update(latest.lighting, size, model.root.position, model.bulbs, rebuild || reposition, changed || refocus)
    rebuild = reposition = relight = refocus = false
    const moving = motion?.step(now)
    // A changed lamp does not move the walls or the projected touch targets.
    if (project) {
      model.cutaway(camera.position.clone().sub(controls.target))
      const scale = fit()
      camera.right = width * scale
      camera.left = -camera.right
      camera.top = height * scale
      camera.bottom = -camera.top
      camera.updateProjectionMatrix()
    }
    lights.render(camera, model.root.children)
    if (project && pins.size) placeMarkers(pins, camera, model.root.position, width, height, model.slabs)
    project = false
    if (moving) invalidate()
  }
  function invalidate(projection = true) {
    project ||= projection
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
  function orbit() {
    motion?.interrupt()
    invalidate()
  }
  controls.addEventListener('change', orbit)
  // Detach GPU resources while the old context is lost. Disposing them after
  // restoration would try to delete old buffers in a different GL context.
  function releaseScene() {
    if (suspended) return
    suspended = true
    motion?.interrupt()
    for (const button of pins.keys()) button.style.visibility = 'hidden'
    scene.clear()
    model.dispose()
    lights.dispose()
    if (webgl) lastModels?.forEach(asset => asset.releaseGPU())
  }
  function restore() {
    if (!suspended) return
    model = createModel(webgl, reportLimit, immersive)
    lights = createPreviewLighting(scene, renderer, immersive)
    scene.add(model.root)
    rebuild = true
    suspended = false
    invalidate()
  }
  element.addEventListener('webglcontextlost', releaseScene)
  element.addEventListener('webglcontextrestored', restore)

  let start: THREE.Vector2 | undefined
  function down(e: PointerEvent) {
    start = e.isPrimary && e.button === 0 ? new THREE.Vector2(e.clientX, e.clientY) : undefined
  }
  function move(e: PointerEvent) {
    if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > 4) start = undefined
  }
  function cancel() { start = undefined }
  function otherPointer(e: PointerEvent) {
    if (!e.isPrimary || !host.contains(e.target as Node)) cancel()
  }
  function up(e: PointerEvent) {
    const origin = start
    cancel()
    if (!e.isPrimary || !latest || suspended || !origin || origin.distanceTo(new THREE.Vector2(e.clientX, e.clientY)) > 4) return
    if (motion && (rebuild || reposition)) return // The next floor has not been drawn yet.
    if (!latest.onItem && !latest.onRoom && !latest.onEmpty) return
    const rect = host.getBoundingClientRect()
    const ray = new THREE.Raycaster()
    ray.setFromCamera(new THREE.Vector2((e.clientX - rect.left) * 2 / rect.width - 1,
      1 - (e.clientY - rect.top) * 2 / rect.height), camera)
    const placement = latest.placement
    if (placement?.locked) return
    if (placement && placement.anchor !== 'model') {
      const base = latest.layers?.[0]?.base ?? 0
      if (placement.anchor === 'wall') {
        const point = model.wallHit(ray, latest.rooms, base)
        if (point) return placement.pick(point)
      }
      const plane = new THREE.Plane(new THREE.Vector3(0, 1, 0), -(model.root.position.y + base))
      const world = ray.ray.intersectPlane(plane, new THREE.Vector3())?.sub(model.root.position)
      placement.pick(world ? floorPosition(latest.rooms, { x: world.x, y: world.z }, placement.anchor) : undefined)
      return
    }
    // Imported meshes can be nested. Ignore hidden ancestors in the cutaway,
    // but never select through the first visible wall or piece of furniture.
    for (const hit of ray.intersectObject(model.root)) {
      if (hit.object instanceof THREE.Mesh && hit.object.material === model.shadowOnly) continue
      let node: THREE.Object3D | null = hit.object
      let target: { id: string; index?: number } | undefined
      while (node?.visible) {
        target ??= model.pickable.get(node)
        node = node.parent
      }
      if (node) continue
      if (placement) {
        const room = latest.rooms.find(r => r.room_id === target?.id)
        placement.pick(room && target?.index != null ? modelPosition(room, target.index) : undefined)
        return
      }
      if (target) {
        if (target.index === undefined || !latest.onItem) latest.onRoom?.(target.id)
        else latest.onItem(target.id, target.index)
      }
      return
    }
    if (placement) placement.pick()
    else latest.onEmpty?.()
  }
  window.addEventListener('pointerdown', otherPointer, true)
  host.addEventListener('pointerdown', down)
  host.addEventListener('pointermove', move)
  host.addEventListener('pointercancel', cancel)
  host.addEventListener('pointerup', up)

  return {
    webgl,
    update(props: Props) {
      if (latest && latest.levelId !== props.levelId) {
        cancel()
        if (!motion) controls.reset()
      }
      const positions = JSON.stringify(props.layers?.map(l => l.base))
      if (props.layers && positions !== layerKey) {
        if (latest && !motion) {
          // Refit a newly isolated or expanded floor without losing the rotation.
          cancel()
          camera.position.sub(controls.target)
          controls.target.set(0, 0, 0)
          camera.zoom = 1
          controls.update()
        }
        layerKey = positions
        reposition = true
        invalidate()
      }
      if (latest?.lighting !== props.lighting || !!latest?.roomStatus !== !!props.roomStatus ||
        (immersive && props.rooms.some(r => latest?.roomStatus?.has(r.room_id) !== props.roomStatus?.has(r.room_id))) ||
        (props.layers && props.rooms.some(r => latest?.roomStatus?.get(r.room_id)?.empty !== props.roomStatus?.get(r.room_id)?.empty)) ||
        latest?.placement !== props.placement || latest?.hideMarkers !== props.hideMarkers) invalidate()
      if (latest?.selected !== props.selected || latest?.selectedItem !== props.selectedItem) {
        refocus = true
        invalidate()
      }
      if (latest?.lighting.simulate !== props.lighting.simulate || latest?.lit.length !== props.lit.length ||
          props.lit.some((id, i) => latest?.lit[i] !== id)) {
        relight = true
        invalidate(false)
      }
      const previous = latest
      latest = props
      // Ordinary device updates reuse immutable room objects, even if the
      // layer picker produced a new array. Avoid serializing the whole plan.
      const sameAssets = lastModels === props.customModels && lastTextures === props.textures
      if (previous && sameAssets && previous.structureLevels === props.structureLevels &&
          previous.rooms.length === props.rooms.length && props.rooms.every((r, i) => previous.rooms[i] === r) &&
          previous.layers?.length === props.layers?.length &&
          !props.layers?.some((l, i) => previous.layers?.[i].level !== l.level) &&
          (immersive || previous.selected === props.selected) && previous.selectedOpening === props.selectedOpening &&
          previous.showCeiling === props.showCeiling && previous.inspectingWall === props.inspectingWall &&
          previous.daily === props.daily) return
      // A member's periodic plan refresh can return new objects with the same geometry.
      const key = JSON.stringify([props.rooms, immersive ? undefined : props.selected, props.selectedOpening,
        props.showCeiling, props.inspectingWall, props.daily,
        props.structureLevels?.map(l => [l.id, l.elevation, l.structures]),
        props.layers?.map(l => [l.level.id, l.level.rooms.length])])
      if (key === lastKey && sameAssets) return
      lastKey = key
      lastModels = props.customModels
      lastTextures = props.textures
      rebuild = true
      invalidate()
    },
    zoom(factor: number) {
      motion?.interrupt()
      camera.zoom = THREE.MathUtils.clamp(camera.zoom * factor, controls.minZoom, controls.maxZoom)
      invalidate()
    },
    reset() {
      if (motion) motion.reset()
      else controls.reset()
      invalidate()
    },
    dispose() {
      observer.disconnect()
      window.removeEventListener('pointerdown', otherPointer, true)
      host.removeEventListener('pointerdown', down)
      host.removeEventListener('pointermove', move)
      host.removeEventListener('pointercancel', cancel)
      host.removeEventListener('pointerup', up)
      controls.removeEventListener('change', orbit)
      element.removeEventListener('webglcontextlost', releaseScene)
      element.removeEventListener('webglcontextrestored', restore)
      controls.dispose()
      cancelAnimationFrame(frame)
      releaseScene()
      motion?.clear()
      if (renderer instanceof THREE.WebGLRenderer) renderer.dispose()
      element.remove()
    },
  }
}

export default function PlanPreview(props: Props) {
  const [limited, setLimited] = useState(false)
  const [lampsLimited, setLampsLimited] = useState(false)
  const host = useRef<HTMLDivElement>(null)
  const pins = useRef<ScenePins>(new Map())
  const view = useRef<ReturnType<typeof createView> | null>(null)
  useEffect(() => {
    view.current = createView(host.current!, pins.current, !!props.layers, !!props.immersive, setLimited, setLampsLimited)
    props.onRenderer(view.current.webgl)
    return () => { view.current?.dispose(); view.current = null }
  }, [props.immersive])
  useEffect(() => { view.current?.update(props) }, [props])

  return <div className={'fp-preview ' + props.lighting.time}>
    <div ref={host} aria-label="3D 户型预览" role="img"
      style={{ width: '100%', height: '100%', cursor: 'grab' }} />
    {props.daily ? !props.hideMarkers && <SceneMarkers {...props} pins={pins.current} /> :
      <LightingPresets value={props.lighting} change={props.onLightingChange} />}
    <span className="fp-grid-label">{props.placement ? '布置中 · 拖动旋转，不会控制设备' : limited ? '部分复杂模型以方块显示' :
      lampsLimited ? (props.immersive ? '实时投影上限为 ' + lightLimit + ' 盏灯' : '仅 ' + lightLimit + ' 盏灯照亮周围') :
      props.immersive && !props.hideMarkers && props.rooms.some(r => r.items.some(i => i.kind === 'lamp' &&
        i.binding_id && props.lampAction?.(r.room_id, i.binding_id))) ? '轻点灯泡开关 · 拖动旋转' : '拖动旋转 · 双指或滚轮缩放'}</span>
    {!props.daily && <button type="button" aria-label="显示天花板" aria-pressed={props.showCeiling}
      title={props.showCeiling ? '隐藏天花板' : '显示天花板'} onClick={() => props.onCeilingChange(!props.showCeiling)}>
      <Layers3 size={15} />天花板 · {props.showCeiling ? '开' : '关'}
    </button>}
    <div className="fp-zoom">
      <button aria-label="缩小 3D 视图" title="缩小" onClick={() => view.current?.zoom(.8)}><Minus /></button>
      <button aria-label="重置 3D 视角" title="重置视角" onClick={() => view.current?.reset()}><Scan /></button>
      <button aria-label="放大 3D 视图" title="放大" onClick={() => view.current?.zoom(1.25)}><Plus /></button>
    </div>
  </div>
}
