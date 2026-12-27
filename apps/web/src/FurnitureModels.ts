import * as THREE from 'three'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import { appearance, preset, itemSize, type Material } from './furniture'
import type { ExternalModel } from './externalModels'
import type { Item } from './plan'

// SVG creates projected vertices and a path for each visible face.
export const svgTriangleLimit = 20_000
type Surface = THREE.MeshBasicMaterial | THREE.MeshStandardMaterial

const finishes = {
  fabric:  { roughness: .96, metalness: 0,   bump: .32, svg: 1.03 },
  leather: { roughness: .43, metalness: 0,   bump: .24, svg: .78 },
  wood:    { roughness: .58, metalness: 0,   bump: .15, svg: .9 },
  metal:   { roughness: .23, metalness: .34, bump: .04, svg: .67 },
  stone:   { roughness: .35, metalness: 0,   bump: .08, svg: 1.12 },
  matte:   { roughness: .86, metalness: 0,   bump: 0,   svg: 1 },
}

// Local, deterministic greyscale maps modulate any finish colour. Mipmaps
// keep the weave and brushed lines stable on small objects as the view moves.
function grain(kind: Material) {
  const n = 128, data = new Uint8Array(n * n * 4)
  let seed = 1729
  function random() {
    seed = Math.imul(seed, 1664525) + 1013904223
    return (seed >>> 0) / 4294967296
  }
  for (let y = 0; y < n; y++) {
    const row = random()
    for (let x = 0; x < n; x++) {
      const u = x * 2 * Math.PI / n, v = y * 2 * Math.PI / n
      const noise = random()
      let level = 255
      if (kind === 'fabric') {
        const warp = (x >> 2) % 2 === (y >> 2) % 2
        level = 221 + 24 * Math.sin(32 * (warp ? u : v)) + 10 * noise
        if (!(x % 4) || !(y % 4)) level -= 20
      } else if (kind === 'leather') {
        const fold = Math.sin(5 * u + Math.sin(8 * v)) + Math.sin(4 * v + Math.cos(7 * u))
        level = 186 + 43 * noise + 10 * fold - (Math.abs(fold) < .08 ? 29 : 0)
      } else if (kind === 'wood') {
        const phase = 8 * v + .8 * Math.sin(u + 2 * v) + .32 * Math.sin(2 * u - v)
        level = 220 + 18 * Math.sin(phase) - 42 * Math.cos(phase * 2) ** 16 + 14 * noise
      } else if (kind === 'metal') {
        level = 183 + 32 * row + 34 * Math.cos(u + 2 * v) + 6 * noise
      } else if (kind === 'stone') {
        const cloud = .72 * Math.sin(2 * v + Math.cos(3 * u)) + .35 * Math.sin(3 * u + 4 * v)
        const vein = Math.sin(u + v + cloud + .18 * Math.cos(5 * v - 3 * u) + .06 * Math.sin(13 * u - 11 * v))
        level = 228 + 8 * noise + 12 * Math.cos(3 * u - v + cloud) - 94 * Math.exp(-vein * vein * 64)
      }
      const offset = (y * n + x) * 4
      data.fill(Math.min(255, level), offset, offset + 3)
      data[offset + 3] = 255
    }
  }
  const map = new THREE.DataTexture(data, n, n)
  map.wrapS = map.wrapT = THREE.RepeatWrapping
  map.magFilter = THREE.LinearFilter
  map.minFilter = THREE.LinearMipmapLinearFilter
  map.generateMipmaps = true
  map.anisotropy = 4
  map.needsUpdate = true
  return map
}

// A scene or thumbnail renderer owns one library. Imported instances borrow
// their geometry and original materials from the caller's model registry.
export function createFurnitureModels(webgl: boolean, immersive = false) {
  const cube = new THREE.BoxGeometry()
  const cushion = webgl ? new RoundedBoxGeometry(1, 1, 1, 2, .15) : cube
  const slab = webgl ? new RoundedBoxGeometry(1, 1, 1, 1, .045) : cube
  const rod = new THREE.CylinderGeometry(.5, .5, 1, webgl ? 24 : 16)
  const foot = new THREE.CylinderGeometry(.5, .34, 1, webgl ? 16 : 8)
  const shade = new THREE.CylinderGeometry(.33, .5, 1, webgl ? 32 : 12)
  const detailed = webgl && immersive
  const pillow = detailed ? new RoundedBoxGeometry(1, 1, 1, 2, .34) : cushion
  // A hollow shade with turned hems, so a high camera can see the diffuser.
  const linen = detailed ? new THREE.LatheGeometry([
    [.48, -.5], [.5, -.49], [.5, -.46], [.34, .46], [.34, .49], [.33, .5],
    [.31, .5], [.31, .46], [.48, -.46], [.48, -.5],
  ].map(([r, y]) => new THREE.Vector2(r, y)), 24) : shade
  const pouf = webgl ? new THREE.LatheGeometry([
    [0, -.5], [.4, -.5], [.48, -.46], [.5, -.34], [.5, .18], [.49, .32],
    [.48, .44], [.42, .5], [.18, .49], [0, .46],
  ].map(([r, y]) => new THREE.Vector2(r, y)), 32) : rod
  const maps = new Map<Material, THREE.Texture>()
  const paints = new Map<string, THREE.MeshStandardMaterial>()
  const overrides = new Map<string, Surface>()
  const used = new Set<THREE.Material>()
  const bevels = new Map<string, THREE.BufferGeometry>()
  const lamps = new WeakMap<THREE.Group, { parts: THREE.Mesh[]; lit: THREE.MeshStandardMaterial }>()
  let detailCount = 0

  // Round in centimetres before normalizing. A unit cube stretched into a
  // drawer or mattress would otherwise smear its bevel along the long edge.
  // Only catalog dimensions enter this cache. User sizes scale the parent.
  function beveled(w: number, h: number, d: number, soft: boolean) {
    const key = [w, h, d, soft].join(':')
    let geometry = bevels.get(key)
    if (!geometry) {
      const radius = Math.min(soft ? 6 : 1, .4 * Math.min(w, h, d))
      geometry = new RoundedBoxGeometry(w, h, d, soft ? 2 : 1, radius)
      geometry.scale(1 / w, 1 / h, 1 / d)
      bevels.set(key, geometry)
    }
    return geometry
  }

  function paint(kind: Material, color: string | number, tone = 1, lit = false) {
    const key = [kind, color, tone, lit].join(':')
    let result = paints.get(key)
    if (!result) {
      const { roughness, metalness, bump, svg } = finishes[kind]
      if (webgl && bump && !maps.has(kind)) maps.set(kind, grain(kind))
      const map = maps.get(kind) ?? null
      const tint = new THREE.Color(color).multiplyScalar(tone * (webgl ? 1 : svg))
      result = new THREE.MeshStandardMaterial({
        color: tint, roughness, metalness, map, bumpMap: map, bumpScale: bump,
        emissive: lit ? 0xffba50 : 0, emissiveIntensity: .85,
      })
      paints.set(key, result)
    }
    used.add(result)
    return result
  }

  function imported(item: Item, model: ExternalModel) {
    const group = model.instance(itemSize(item))
    group.userData.imported = true
    if (!item.material && !item.color) return group
    function override(source: Surface, flat: boolean) {
      const key = [source.uuid, item.material, item.color, flat].join(':')
      let result = overrides.get(key)
      if (!result) {
        if (item.material) {
          const coating = paint(item.material, item.color ?? source.color.getHex()).clone()
          coating.flatShading = flat
          coating.side = source.side
          coating.transparent = source.transparent
          coating.opacity = source.opacity
          coating.alphaTest = source.alphaTest
          coating.depthWrite = source.depthWrite
          coating.vertexColors = source.vertexColors && !item.color
          result = coating
        } else {
          // A tint alone keeps the source's maps, surface and unlit behaviour.
          result = source.clone()
          result.color.set(item.color!)
        }
        overrides.set(key, result)
      }
      used.add(result)
      return result
    }
    group.traverse(node => {
      if (!(node instanceof THREE.Mesh)) return
      const flat = !node.geometry.hasAttribute('normal')
      node.material = Array.isArray(node.material)
        ? node.material.map(m => override(m, flat))
        : override(node.material, flat)
    })
    return group
  }

  function build(item: Item, model?: ExternalModel) {
    if (item.kind === 'custom' && model) return imported(item, model)
    // Bound extra draw calls in large buildings, resetting with each rebuild.
    const detail = detailed && item.kind !== 'custom' && detailCount++ < 96
    const group = new THREE.Group()
    const { width: w, depth: d, height: h } = preset(item)
    const size = itemSize(item)
    // Reference models sit on the floor at (0,0,0). Scale in local axes
    // before the plan applies its clockwise rotation and translation.
    group.scale.set(size.width / w, size.height / h, size.depth / d)
    const { material, color } = appearance(item)
    const body = paint(material, color)
    const tone = (value: number) => paint(material, color, value)
    const walnut = paint('wood', 0x885b40)
    const brass = paint('metal', 0xe1b37a)
    const dark = 0x45403c

    function part(finish: THREE.MeshStandardMaterial | number, x: number, y: number, z: number,
      width: number, height: number, depth: number, geometry: THREE.BufferGeometry = cube) {
      if (detail && (geometry === cushion || geometry === slab)) {
        geometry = beveled(width, height, depth, geometry === cushion)
      }
      const mesh = new THREE.Mesh(geometry, typeof finish === 'number' ? paint('matte', finish) : finish)
      mesh.position.set(x, y, z)
      mesh.scale.set(width, height, depth)
      mesh.castShadow = mesh.receiveShadow = true
      group.add(mesh)
      return mesh
    }

    function legs(x: number, z: number, height: number, diameter: number, geometry = foot) {
      for (const i of [-1, 1]) for (const j of [-1, 1]) {
        part(walnut, i * x, height / 2, j * z, diameter, height, diameter, geometry)
      }
    }

    function drawer(x: number, y: number, z: number, width: number, height: number) {
      part(body, x, y, z, width, detail ? height - 1 : height, 2, slab)
      part(brass, x, y + height * .12, z + 2, Math.min(18, width * .3), 2.2, 2, slab)
    }

    switch (item.kind) {
      case 'custom':
        // Maintain the saved footprint and pick target while an asset loads.
        part(body, 0, h / 2, 0, w, h, d, slab)
        break
      case 'sofa':
        part(walnut, 0, 9, 0, 182, 18, 72)
        part(tone(.73), 0, 25, 0, w, 23, d, cushion)
        for (const k of [-1, 1]) {
          part(body, k * 92, 44, 0, 16, 42, d, cushion)
          part(body, k * 42, 59.5, -31.5, 83, 51, 22, cushion).userData.back = true
          part(tone(1.22), k * 42, 43, 10, detail ? 81 : 83, 18, 65, cushion)
          const throwPillow = part(k > 0 ? 0xce8054 : 0xf5e4cb, k * 61, 62, -4, 38, 36, 13, pillow)
          throwPillow.rotation.set(-.28, -.25 * k, .16 * k)
        }
        break
      case 'armchair':
        legs(30, 28, 17, 7)
        part(tone(.76), 0, 23, 0, w, 18, d, cushion)
        part(body, 0, 53, -30, 77, 58, 22, cushion).userData.back = true
        part(tone(1.17), 0, 37, 10, 62, 17, 62, cushion)
        for (const k of [-1, 1]) part(body, k * 36, 42, 0, 13, 40, 80, cushion)
        part(0xf4ddbc, 0, 55, -10, 42, 23, 14, pillow).rotation.x = -.2
        break
      case 'ottoman':
        part(walnut, 0, 3, 0, 45, 6, 45, rod)
        part(brass, 0, 6, 0, 49, 3, 49, rod)
        part(body, 0, 24.5, 0, w, 35, d, pouf)
        if (webgl) part(tone(.65), 0, 34, 0, w, 1.3, d, rod)
        part(tone(.7), 0, webgl ? 41 : 41.7, 0, 4, .6, 4, rod)
        break
      case 'bench':
        for (const k of [-1, 1]) part(tone(.78), k * 46, 19, 0, 7, 38, 34, slab)
        part(walnut, 0, 15, 0, 92, 6, 5)
        part(tone(.62), 0, 38, 0, 105, 4, 34)
        for (const k of [-1, 0, 1]) part(body, 0, 42.5, k * 13.5, w, 5, 13, slab)
        break
      case 'chair':
        legs(18, 19, 41, 5)
        part(walnut, 0, 40, 0, 47, 5, 48, slab)
        for (const k of [-1, 1]) part(walnut, k * 18, 60, -23, 5, 42, 5, rod)
        if (detail) {
          part(walnut, 0, 73, -23, w, 22, 6, cushion)
          part(body, 0, 73, -19, w - 6, 18, 6, cushion)
        } else part(body, 0, 73, -22, w, 22, 8, cushion).userData.back = true
        part(body, 0, 45, 3, w, 8, 46, cushion)
        break
      case 'bed':
      case 'single_bed':
        if (detail) {
          part(dark, 0, 5, 0, w - 22, 10, d - 24)
          part(walnut, 0, 21, 0, w - 2, 22, d - 2, slab)
          // Padded headboard, folded sheet and contrasting edge of the throw.
          for (const x of [-w / 4, w / 4]) part(tone(.68), x, h - 25, -87, w / 2 - 3, 46, 7, cushion)
          part(0xf4efea, 0, 65, -16, w - 3, 9, 27, cushion)
          part(tone(.27), 0, 69, 74, w - 4, 2, 4, slab)
        } else part(walnut, 0, 16, 0, w - 2, 32, d - 2)
        part(0xb68a67, 0, h / 2 + 1, -95, w, h - 2, 10, cushion).userData.back = true
        part(0xfff6e7, 0, 43, 5, w - 2, 27, 188, cushion)
        part(body, 0, 57, 35, w, 18, 130, cushion)
        part(tone(.52), 0, 66, 65, w, 5, 32, cushion)
        for (const x of item.kind === 'bed' ? [-38, 38] : [0]) {
          const rest = part(0xfffaf0, x, 65, -64, 70, 16, 38, pillow)
          if (detail) rest.rotation.x = .23
        }
        break
      case 'table':
        legs(51, 29, 72, 7, rod)
        if (detail) part(tone(.58), 0, 66, 0, 107, 10, 63, slab)
        part(body, 0, 74, 0, w, 6, d, cushion)
        break
      case 'coffee_table':
        for (const x of [-32, 32]) for (const z of [-12, 12]) part(dark, x, 18, z, 4, 36, 4, rod)
        part(walnut, 0, 12, 0, 86, 3, 48, rod)
        if (detail) part(brass, 0, 34.5, 0, w - 4, 2, d - 4, rod)
        part(body, 0, 37.5, 0, w, 5, d, rod)
        break
      case 'desk':
        for (const z of [-25, 25]) part(dark, -62, 35, z, 5, 70, 5)
        part(dark, -62, 2, 0, 5, 4, 54)
        part(tone(.65), -16, 61, -26, 94, 20, 4)
        part(tone(.52), 43, 4, -2, 40, 8, 50)
        part(tone(.76), 43, 39, -3, 46, 62, 57).userData.back = true
        for (const y of [19, 39, 59]) drawer(43, y, 26.5, 43, 18.5)
        part(body, 0, 72.5, 0, w, 5, d, slab)
        break
      case 'nightstand':
        legs(18, 13, 12, 5)
        part(tone(.65), 0, 30, -2, w - 2, 38, 36).userData.back = true
        for (const y of [21, 39]) drawer(0, y, 17, 45, 16)
        part(body, 0, 50, 0, w, 4, d, slab)
        break
      case 'dresser':
        legs(41, 16, 13, 6)
        part(tone(.6), 0, 47, -2, 99, 70, 41).userData.back = true
        for (const y of [22, 39, 56]) drawer(0, y, 19.5, 96, 15.5)
        for (const x of [-24.5, 24.5]) drawer(x, 73, 19.5, 47, 15)
        part(body, 0, 83, 0, w, 4, d, slab)
        break
      case 'wardrobe':
        part(tone(.5), 0, 4, -1, w - 8, 8, d - 8)
        part(tone(.64), 0, 107, -2, w, 198, d - 4).userData.back = true
        for (const k of [-1, 1]) {
          if (detail) {
            part(tone(.45), k * 39.5, 107, 26.5, 77, 195, 1)
            part(body, k * 39.5, 107, 27.5, 74, 192, 1, slab)
            part(brass, k * 7, 101, 29, 3, 68, 2, slab)
          } else {
            part(body, k * 39.5, 107, 27, 77.5, 195, 2)
            part(walnut, k * 6, 101, 29, 3, 68, 2, slab)
          }
        }
        part(body, 0, 208, 0, w, 4, d)
        break
      case 'bookcase': {
        part(tone(.47), 0, 90, -16, w, h, 3).userData.back = true
        for (const x of [-43, 43]) part(body, x, 90, 0, 4, h, d).userData.side = Math.sign(x)
        const shelf = (y: number) => part(body, 0, y, 0, 82, 4, d)
        shelf(2)
        part(0xbeb5a5, -18, 14, 0, 40, 20, 30, slab)
        part(0x725f4d, -18, 15, 15.5, 12, 3, 1)
        const rows = [
          [[-34, 0xb86d4b, 26], [-24, 0xf6e4bc, 28], [-14, 0x72897e, 22]],
          [[22, 0x628180, 28], [32, 0xd39b5b, 26]],
          [[-20, 0xe9c387, 23], [-10, 0x738091, 27], [0, 0xc47454, 25]],
        ]
        rows.forEach((books, i) => {
          const y = 37 + i * 35
          shelf(y)
          for (const [x, tint, height] of books) part(tint, x, y + 2 + height / 2, 0, 9, height, 24)
        })
        shelf(142)
        part(0x76978a, 11, 157, 0, 23, 26, 23, shade)
        shelf(178)
        break
      }
      case 'tv_console':
        legs(78, 14, 12, 5)
        part(tone(.47), 0, 29, -18, w, 34, 4).userData.back = true
        for (const x of [-59, 59]) {
          part(body, x, 29, -1, 62, 34, d - 2).userData.back = true
          part(dark, x, 40, 20, 25, 2, 2)
        }
        for (const y of [14, 29]) part(tone(.8), 0, y, 0, 56, 4, d)
        part(dark, 0, 35, 1, 43, 8, 31, slab)
        part(body, 0, 48, 0, w, 4, d, slab)
        break
      case 'lamp': {
        part(0x634e3d, 0, 2, 0, 33, 4, 33, rod)
        // Keep the thin pole off the beam axis in every shadow pass. The
        // silhouette then stays constant for the sun and neighbouring lamps.
        part(brass, 0, 74, 0, 3, 146, 3, rod).castShadow = false
        if (detail) part(brass, 0, 5, 0, 27, 2, 27, rod)
        const parts = [part(body, 0, 147, 0, w, 36, d, detail ? linen : shade)]
        if (detail) parts.push(part(tone(.42), 0, 151, 0, 30, 2, 30, rod))
        lamps.set(group, { parts, lit: paint(material, color, 1, true) })
        break
      }
    }
    return group
  }

  // Capture the unlit finishes after the immersive palette has been applied.
  // Swapping references leaves other fixtures sharing the same paint alone.
  function lampSwitch(group: THREE.Group) {
    const { parts, lit } = lamps.get(group)!
    const off = parts.map(mesh => mesh.material)
    return (on: boolean) => {
      parts.forEach((mesh, i) => { mesh.material = on ? lit : off[i] })
    }
  }

  // SVG paints triangles in order without a depth buffer. Preserve the stack
  // of cushions and drawers, drawing the panel closest to the camera last.
  function orderSVG(group: THREE.Group, eye: THREE.Vector3, start = 0, end = 1) {
    if (group.userData.imported) {
      group.traverse(node => { node.renderOrder = start })
      return
    }
    const yaw = group.rotation.y
    const rear = Math.sin(yaw) * eye.x + Math.cos(yaw) * eye.z < 0
    const side = Math.sign(Math.cos(yaw) * eye.x - Math.sin(yaw) * eye.z)
    const count = group.children.length
    group.children.forEach((part, i) => {
      const last = (rear && part.userData.back) || part.userData.side === side
      part.renderOrder = start + (end - start) * (last ? count : i) / (count + 1)
    })
  }

  // Discard colours no longer present after a scene rebuild. While dragging
  // or changing colours the same meshes' geometry and maps remain shared.
  function prune() {
    detailCount = 0
    for (const cache of [paints, overrides]) for (const [key, material] of cache) {
      if (!used.has(material)) {
        material.dispose()
        cache.delete(key)
      }
    }
    used.clear()
  }

  function dispose() {
    for (const geometry of new Set([cube, cushion, slab, rod, foot, shade, pouf, pillow, linen])) geometry.dispose()
    for (const geometry of bevels.values()) geometry.dispose()
    bevels.clear()
    for (const map of maps.values()) map.dispose()
    maps.clear()
    used.clear()
    prune()
  }
  return { build, lampSwitch, orderSVG, prune, dispose }
}
