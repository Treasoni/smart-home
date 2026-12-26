import * as THREE from 'three'
import { finishColor, tileLayout, type Finish } from './surfaces'
import { patternCanvas } from './surfacePatterns'

type Source = HTMLCanvasElement | HTMLImageElement
type Layout = ReturnType<typeof tileLayout>
type Layer = 'floor' | 'wall' | 'ceiling'
type Panel = { x: number; top: number; width: number; height: number; thickness: number }
const properties = {
  paint: { roughness: .91, bump: 0 },
  oak: { roughness: .61, bump: .16 },
  tile: { roughness: .36, bump: .12 },
  marble: { roughness: .28, bump: .025 },
  concrete: { roughness: .95, bump: .22 },
  brick: { roughness: .87, bump: .38 },
  texture: { roughness: .76, bump: 0 },
}

// Transparent pixels show the tint, never a black patch or a hole through
// the wall. Limit the extra CPU and GPU copies of large user images.
function opaqueImage(source: Source) {
  if (!('naturalWidth' in source)) return source
  const canvas = document.createElement('canvas')
  const scale = Math.min(1, 2048 / Math.max(source.naturalWidth, source.naturalHeight))
  canvas.width = Math.max(1, Math.round(source.naturalWidth * scale))
  canvas.height = Math.max(1, Math.round(source.naturalHeight * scale))
  const context = canvas.getContext('2d', { alpha: false })
  if (!context) return source
  context.fillStyle = '#fff'
  context.fillRect(0, 0, canvas.width, canvas.height)
  context.drawImage(source, 0, 0, canvas.width, canvas.height)
  return canvas
}

// Sample in cm from the top left of the room or the top of the directed
// wall. Use actual mitered vertices, not a separate UV rectangle per panel.
function project(geometry: THREE.BufferGeometry, layout: Layout, panel?: Panel) {
  const { position, normal, uv } = geometry.attributes
  const { width, height, offsetX, offsetY, rotation } = layout
  const angle = rotation * Math.PI / 180
  const cos = Math.cos(angle), sin = Math.sin(angle)
  for (let i = 0; i < position.count; i++) {
    let x = position.getX(i), y = -position.getY(i)
    if (panel) {
      x = panel.x + x * panel.width
      y = panel.top + (y + .5) * panel.height
      // Unfold the 8 cm reveals and cutaway caps instead of stretching a pixel across them.
      const z = position.getZ(i) * panel.thickness
      if (normal.getX(i)) x += z
      if (normal.getY(i)) y += z
    }
    // Undo the surface-space offset, then clockwise rotation. Flip Y for Three.
    x -= offsetX
    y -= offsetY
    uv.setXY(i, (x * cos + y * sin) / width, 1 - (y * cos - x * sin) / height)
  }
}

export function createSurfaceMaterials(webgl: boolean) {
  const maps = new Map<Source, { pixels: Source; variants: Map<string, THREE.Texture> }>()
  const materials = new Map<string, THREE.MeshStandardMaterial>()
  const used = new Set<THREE.Material | THREE.Texture>()

  // Wrapping belongs to the GPU sampler. Share the opaque pixels across all
  // four modes and keep size, rotation and offsets entirely in the geometry.
  function texture(source: Source, layout: Layout) {
    let cache = maps.get(source)
    if (!cache) {
      cache = { pixels: opaqueImage(source), variants: new Map() }
      maps.set(source, cache)
    }
    const wrapS = layout.mirrorX ? THREE.MirroredRepeatWrapping : THREE.RepeatWrapping
    const wrapT = layout.mirrorY ? THREE.MirroredRepeatWrapping : THREE.RepeatWrapping
    const key = [wrapS, wrapT].join(':')
    let map = cache.variants.get(key)
    if (!map) {
      map = new THREE.Texture(cache.pixels)
      map.wrapS = wrapS
      map.wrapT = wrapT
      map.colorSpace = THREE.SRGBColorSpace
      map.anisotropy = 4
      map.needsUpdate = true
      cache.variants.set(key, map)
    }
    used.add(map)
    return map
  }

  function surface(finish: Finish, layer: Layer, images: ReadonlyMap<string, Source>) {
    const kind = finish.material
    const source = !webgl ? undefined : kind === 'texture'
      ? images.get(finish.texture_id!) : patternCanvas(kind)
    const aspect = source && ('naturalHeight' in source
      ? source.naturalHeight / source.naturalWidth : source.height / source.width)
    const layout = aspect ? tileLayout(finish, aspect) : undefined
    const map = source && layout && texture(source, layout)
    const color = finishColor(finish)
    const key = [layer, kind, color, map?.uuid].join(':')
    let material = materials.get(key)
    if (!material) {
      const { roughness, bump } = properties[kind]
      const ceiling = layer === 'ceiling'
      // Horizontal faces receive both the sky and direct sun. Preserve the
      // lightest grain instead of clipping pale textures to solid white.
      const tint = new THREE.Color(color).multiplyScalar(webgl && layer !== 'wall' ? .81 : 1)
      material = new THREE.MeshStandardMaterial({
        color: tint, roughness, map: map ?? null, bumpMap: bump && map ? map : null, bumpScale: bump,
        transparent: ceiling, opacity: ceiling ? .84 : 1, depthWrite: !ceiling,
      })
      materials.set(key, material)
    }
    used.add(material)
    return {
      material,
      project: layout ? (geometry: THREE.BufferGeometry, panel?: Panel) =>
        project(geometry, layout, panel) : undefined,
    }
  }

  // Keep only resources referenced by the latest frame. Images and preset
  // canvases belong to the caller, while GPU allocations belong to this view.
  function prune() {
    for (const [key, material] of materials) if (!used.has(material)) {
      materials.delete(key)
      material.dispose()
    }
    for (const [source, { variants }] of maps) {
      for (const [key, map] of variants) if (!used.has(map)) {
        variants.delete(key)
        map.dispose()
      }
      if (!variants.size) maps.delete(source)
    }
    used.clear()
  }
  function dispose() {
    used.clear()
    prune()
  }
  return { surface, prune, dispose }
}
