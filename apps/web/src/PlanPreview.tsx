import { useEffect, useRef } from 'react'
import { Minus, Plus, Scan } from 'lucide-react'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import { SVGRenderer } from 'three/addons/renderers/SVGRenderer.js'
import type { Item, PlanRoom, Wall } from './plan'

type Props = {
  rooms: PlanRoom[]
  selected: string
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

// Share geometry and materials over the entire lifetime of the editor, including drags.
function createModel(webgl: boolean) {
  const cube = new THREE.BoxGeometry()
  const cushion = webgl ? new RoundedBoxGeometry(1, 1, 1, 2, .15) : cube
  const rod = new THREE.CylinderGeometry(.5, .5, 1, webgl ? 24 : 8)
  const shade = new THREE.CylinderGeometry(.33, .5, 1, webgl ? 32 : 8)
  const oak = webgl ? floorTexture() : null
  const floor = new THREE.MeshLambertMaterial({ color: oak ? 0xffffff : 0xe7c09a, map: oak })
  const colors = new Map<number, THREE.MeshLambertMaterial>()
  const root = new THREE.Group()
  const sides: { wall: THREE.Group; cut: THREE.Group; dx: number; dz: number }[] = []
  const lamps = new Map<THREE.Object3D, { id: string; index: number }>()
  const floors: THREE.PlaneGeometry[] = []

  function part(parent: THREE.Group, color: number, x: number, y: number, z: number,
    w: number, h: number, d: number, geometry: THREE.BufferGeometry = cube) {
    if (!colors.has(color)) colors.set(color, new THREE.MeshLambertMaterial({ color }))
    const mesh = new THREE.Mesh(geometry, colors.get(color))
    mesh.scale.set(w, h, d)
    mesh.position.set(x, y, z)
    mesh.castShadow = mesh.receiveShadow = true
    parent.add(mesh)
    return mesh
  }

  function furnish(parent: THREE.Group, item: Item, isOn: boolean) {
    const group = new THREE.Group()
    group.position.set(item.x, 0, item.y)
    group.rotation.y = -item.rotation * Math.PI / 180
    parent.add(group)
    const walnut = 0x84573d
    if (item.kind === 'sofa') {
      part(group, walnut, 0, 9, 0, 182, 18, 72)
      part(group, 0x74877d, 0, 25, 0, 200, 23, 85, cushion)
      for (const k of [-1, 1]) {
        part(group, 0x85998d, k * 92, 44, 0, 16, 42, 85, cushion)
        part(group, 0x99ac9e, k * 42, 43, 10, 83, 18, 65, cushion)
        part(group, 0x899e91, k * 42, 59, -30, 84, 51, 22, cushion).rotation.x = -.1
        const pillow = part(group, k > 0 ? 0xce8054 : 0xf5e4cb, k * 61, 66, -4, 38, 36, 13, cushion)
        pillow.rotation.set(-.28, -.25 * k, .16 * k)
      }
    } else if (item.kind === 'bed') {
      part(group, walnut, 0, 16, 0, 158, 32, 198)
      part(group, 0xb68a67, 0, 54, -95, 160, 104, 10, cushion)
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
    return group
  }

  function addWall(parent: THREE.Group, room: PlanRoom, rooms: PlanRoom[], side: Wall, dx: number, dz: number) {
    const { width, depth, height } = room
    const wall = new THREE.Group(), cut = new THREE.Group()
    for (const group of [wall, cut]) {
      group.position.set((width + dx * (width - 8)) / 2, 0, (depth + dz * (depth - 8)) / 2)
      if (dx) group.rotation.y = Math.PI / 2
      parent.add(group)
    }
    // A full-height divider would hide the interior of the room behind it.
    const neighbor = rooms.find(r => dx
      ? (dx > 0 ? r.x === room.x + width : r.x + r.width === room.x) &&
        Math.min(r.y + r.depth, room.y + depth) - Math.max(r.y, room.y) >= depth / 2
      : (dz > 0 ? r.y === room.y + depth : r.y + r.depth === room.y) &&
        Math.min(r.x + r.width, room.x + width) - Math.max(r.x, room.x) >= width / 2)
    if (neighbor) wall.visible = false
    else sides.push({ wall, cut, dx, dz })
    const length = dx ? depth - 16 : width
    const aligned = neighbor && (dx
      ? neighbor.y === room.y && neighbor.depth === depth
      : neighbor.x === room.x && neighbor.width === width)
    const opposite = { north: 'south', south: 'north', east: 'west', west: 'east' }
    const opening = room.openings.find(o => o.wall === side) ??
      (aligned ? neighbor.openings.find(o => o.wall === opposite[side]) : undefined)
    const door = opening?.kind === 'door'
    const span = !opening ? 0 : door ? 90 : 120
    const plaster = 0xf9f1e3, trim = 0xc39b75
    function panel(x: number, w: number) {
      part(wall, plaster, x, height / 2, 0, w, height, 8)
      part(wall, trim, x, 5, 0, w, 10, 10)
      part(cut, plaster, x, 10, 0, w, 20, 8)
    }
    if (!opening) return panel(0, length)
    for (const k of [-1, 1]) {
      panel(k * (length + span) / 4, (length - span) / 2)
      part(wall, trim, k * (span / 2 + 1.8), door ? 106 : 150, 0, 4, door ? 211 : 119, 12)
    }
    part(wall, plaster, 0, 210 + (height - 210) / 2, 0, span, height - 210, 8)
    part(wall, trim, 0, 212, 0, span + 8, 4, 12)
    if (door) {
      part(cut, trim, 0, 1, 0, span, 2, 8)
    } else {
      part(wall, plaster, 0, 45, 0, span, 90, 8)
      part(wall, trim, 0, 88, 0, span + 12, 4, 18)
      part(wall, 0xb9dce2, 0, 150, 0, span, 120, 1)
      part(wall, 0xfffaf0, 0, 150, 0, 4, 120, 6)
      part(cut, 0x8dbfca, 0, 7, 0, span, 14, 8)
    }
  }

  function clear() {
    root.clear()
    for (const geometry of floors) geometry.dispose()
    floors.length = sides.length = 0
    lamps.clear()
  }

  function update({ rooms, selected, lit }: Props) {
    clear()
    const bounds = new THREE.Box3()
    for (const room of rooms) {
      const { x, y, width, depth, height, room_id } = room
      const group = new THREE.Group()
      group.position.set(x, 0, y)
      root.add(group)
      bounds.expandByPoint(new THREE.Vector3(x, -15, y))
      bounds.expandByPoint(new THREE.Vector3(x + width, height, y + depth))
      const base = part(group, selected === room_id ? 0xb26b3e : 0xb1a192,
        width / 2, -8, depth / 2, width, 15, depth)
      const surface = new THREE.PlaneGeometry(width, depth)
      floors.push(surface)
      const uv = surface.attributes.uv
      for (let i = 0; i < uv.count; i++) uv.setXY(i, uv.getX(i) * width / 240, uv.getY(i) * depth / 240)
      const boards = new THREE.Mesh(surface, floor)
      boards.rotation.x = -Math.PI / 2
      boards.position.set(width / 2, 0, depth / 2)
      boards.receiveShadow = true
      group.add(boards)
      base.renderOrder = -3
      boards.renderOrder = -2
      addWall(group, room, rooms, 'north', 0, -1)
      addWall(group, room, rooms, 'south', 0, 1)
      addWall(group, room, rooms, 'east', 1, 0)
      addWall(group, room, rooms, 'west', -1, 0)
      room.items.forEach((item, index) => {
        const object = furnish(group, item, !!item.binding_id && lit.includes(item.binding_id))
        if (item.kind === 'lamp') lamps.set(object, { id: room_id, index })
      })
    }
    root.position.copy(bounds.getCenter(new THREE.Vector3())).negate()
    return bounds.getSize(new THREE.Vector3())
  }

  function cutaway(eye: THREE.Vector3) {
    for (const { wall, cut, dx, dz } of sides) {
      cut.visible = dx * eye.x + dz * eye.z > 0
      wall.visible = !cut.visible
      if (!webgl) {
        for (const child of wall.children) child.renderOrder = -1
        for (const child of cut.children) child.renderOrder = 1
      }
    }
  }

  function dispose() {
    clear()
    for (const resource of new Set([cube, cushion, rod, shade, floor, ...colors.values()])) resource.dispose()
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
      const key = JSON.stringify([props.rooms, props.selected, props.lit])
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
