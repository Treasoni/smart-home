import * as THREE from 'three'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'
import type { SVGRenderer } from 'three/addons/renderers/SVGRenderer.js'
import type { Lighting } from './LightingControls'
import type { Item } from './plan'

const palette = {
  morning: { sky: 0xfff6ea, bounce: 0xe6c4a7, sun: 0xffd7a3, background: '#f5e8db' },
  day: { sky: 0xf7faff, bounce: 0xffdec2, sun: 0xfff3de, background: '#f4f0e8' },
  evening: { sky: 0xffd9ce, bounce: 0xe0b29d, sun: 0xffad63, background: '#ebd3be' },
  night: { sky: 0xadc8ff, bounce: 0x9085a4, sun: 0x8bafff, background: '#253047' },
}

export type Bulb = { x: number; y: number; height: number; priority: number; base?: number; floor?: number }
export const lightLimit = 3

// One small falloff texture for the pool of occlusion directly under a
// piece and the halo around a lit shade. Neither participates in picking.
export function createLightAccents(immersive = false) {
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 96
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  const fade = ctx.createRadialGradient(48, 48, 0, 48, 48, 48)
  fade.addColorStop(0, '#fff')
  if (immersive) {
    fade.addColorStop(.18, '#ffffff92')
    fade.addColorStop(.5, '#ffffff30')
  } else fade.addColorStop(.42, '#ffffffa0')
  fade.addColorStop(1, '#ffffff00')
  ctx.fillStyle = fade
  ctx.fillRect(0, 0, 96, 96)
  const map = new THREE.CanvasTexture(canvas)
  const plane = new THREE.PlaneGeometry()
  const contact = new THREE.MeshBasicMaterial({
    map, color: 0x27190e, transparent: true, opacity: .32, depthWrite: false,
  })
  const glow = new THREE.SpriteMaterial({
    map, color: immersive ? 0xffcc89 : 0xffb455, opacity: immersive ? .61 : .36,
    blending: THREE.AdditiveBlending, depthWrite: false,
  })
  return {
    add(parent: THREE.Group, item: Item, size: { width: number; depth: number; height: number }) {
      // The immersive floor already includes footprint-shaped occlusion.
      if (!immersive) {
        const shade = new THREE.Mesh(plane, contact)
        shade.position.set(item.x, .15, item.y)
        shade.rotation.set(-Math.PI / 2, -item.rotation * Math.PI / 180, 0, 'YXZ')
        shade.scale.set(size.width, size.depth, 1)
        shade.raycast = () => {}
        shade.renderOrder = -2
        parent.add(shade)
      }
      if (item.kind === 'lamp') {
        const halo = new THREE.Sprite(glow)
        halo.position.set(item.x, size.height * 147 / 165, item.y)
        const diameter = Math.max(size.width, size.depth)
        halo.scale.setScalar(immersive ? Math.min(235, 5.4 * diameter) : Math.min(135, 2.8 * diameter))
        halo.raycast = () => {}
        parent.add(halo)
        return halo
      }
    },
    contact,
    dispose() {
      plane.dispose()
      contact.dispose()
      glow.dispose()
      map.dispose()
    },
  }
}

export function lampOn(item: Item, lit: string[], simulate: boolean) {
  return item.kind === 'lamp' && (item.binding_id ? lit.includes(item.binding_id) : simulate)
}

// From plan north, clockwise. The model is centred on the origin and +Z is south.
export function sunlight(azimuth: number, altitude: number) {
  const a = THREE.MathUtils.degToRad(azimuth), h = THREE.MathUtils.degToRad(altitude)
  return new THREE.Vector3(Math.sin(a) * Math.cos(h), Math.sin(h), -Math.cos(a) * Math.cos(h))
}

// Local, low-resolution reflections for metal and polished materials. The
// diffuse sky and floor bounce also work without floating-point render targets.
function reflectionMap(renderer: THREE.WebGLRenderer) {
  if (!renderer.extensions.has('EXT_color_buffer_float')) return
  const room = new RoomEnvironment()
  const generator = new THREE.PMREMGenerator(renderer)
  try {
    return generator.fromScene(room, .04, .1, 100, { size: 128 })
  } finally {
    room.traverse(object => { if (object instanceof THREE.InstancedMesh) object.dispose() })
    room.dispose()
    generator.dispose()
  }
}

export function createPreviewLighting(scene: THREE.Scene, renderer: THREE.WebGLRenderer | SVGRenderer, immersive = false) {
  const webgl = renderer instanceof THREE.WebGLRenderer
  const sun = new THREE.DirectionalLight()
  const ambient = webgl ? new THREE.HemisphereLight() : new THREE.AmbientLight()
  type Slot = { lamp: THREE.SpotLight | THREE.PointLight; source?: Bulb }
  const slots: Slot[] = []
  let active: Slot[] = []
  scene.add(ambient, sun)
  sun.shadow.mapSize.setScalar(1024)
  sun.shadow.autoUpdate = false
  sun.shadow.bias = -.0002
  const environment = webgl ? reflectionMap(renderer) : undefined
  scene.environment = environment?.texture ?? null
  let previous: Lighting | undefined

  // A downward cone uses one shadow pass per lamp, unlike a point light's six.
  // In SVG the same lamp is approximated by a softly attenuated point source.
  function addLamp() {
    const lamp = webgl ? new THREE.SpotLight(0xffc07a) : new THREE.PointLight(0xffc07a)
    if (lamp instanceof THREE.SpotLight) {
      lamp.angle = 1.22
      lamp.penumbra = .92
      lamp.decay = 1
      lamp.shadow.mapSize.setScalar(512)
      lamp.shadow.camera.near = 3
      lamp.shadow.normalBias = .35
      lamp.shadow.bias = -.00035
      lamp.shadow.autoUpdate = false
      scene.add(lamp.target)
    }
    scene.add(lamp)
    const slot: Slot = { lamp }
    slots.push(slot)
    return slot
  }

  function update(settings: Lighting, size: THREE.Vector3, offset: THREE.Vector3, bulbs: Bulb[], rebuilt: boolean,
    bulbsChanged = false) {
    if (!rebuilt && !bulbsChanged && settings === previous) return
    const { time, direct, azimuth, altitude, softness } = settings
    const colors = immersive ? { sky: 0xe9efff, bounce: 0x97a3b9, sun: 0xfff9ee, background: '#212834' } : palette[time]
    const intensity = settings.ambient / 100
    if (ambient instanceof THREE.HemisphereLight) {
      ambient.color.set(colors.sky)
      ambient.groundColor.set(colors.bounce)
      ambient.intensity = 2.45 * intensity
      scene.environmentIntensity = (immersive ? .3 : time === 'night' ? .08 : .16) * intensity
    } else {
      // SVGRenderer reads the ambient colour directly, ignoring its intensity.
      ambient.color.set(colors.sky).multiplyScalar(.78 * intensity)
    }
    const shadows = webgl && settings.shadows
    if (webgl) {
      renderer.domElement.parentElement!.style.background = immersive ? 'transparent' : colors.background
      renderer.domElement.style.filter = !shadows ? 'none' :
        immersive ? 'drop-shadow(0 5px 4px #04081370) drop-shadow(0 15px 18px #04091678)' : 'drop-shadow(0 10px 10px #62401a26)'
    } else renderer.setClearColor(new THREE.Color(colors.background), 1)
    const changed = rebuilt || !previous || previous.shadows !== settings.shadows
    sun.color.set(colors.sun)
    sun.intensity = direct * (webgl ? .025 : .007)
    sun.castShadow = shadows && direct > 0
    sun.shadow.radius = immersive ? 5 : 1 + softness * .045
    sun.shadow.intensity = immersive ? .64 : .91
    if (changed || !previous || previous.azimuth !== azimuth || previous.altitude !== altitude ||
        (!previous.direct && direct > 0)) {
      const r = Math.max(100, size.length() * .52 + 12)
      sun.position.copy(sunlight(azimuth, altitude)).multiplyScalar(2 * r)
      const camera = sun.shadow.camera
      Object.assign(camera, { left: -r, right: r, bottom: -r, top: r, near: r * .5, far: r * 3.5 })
      camera.updateProjectionMatrix()
      sun.shadow.normalBias = Math.min(2, r / 600)
      sun.shadow.needsUpdate = true
    }
    // Keep the number of additional light/shadow passes independent of plan size.
    // The shade of every lit fixture still glows, even outside this budget.
    if (changed || bulbsChanged) {
      // The shadow map belongs to a fixture, not to its rank in the list.
      // Preserve the other slots when a lamp is switched off or promoted.
      for (const slot of slots) {
        slot.lamp.visible = false
        slot.lamp.castShadow = false
        if (changed) slot.source = undefined
      }
      const sources = [...bulbs].sort((a, b) => b.priority - a.priority).slice(0, lightLimit)
      active = sources.map(source => {
        const slot = slots.find(s => s.source === source) ??
          slots.find(s => !s.source || !sources.includes(s.source)) ?? addLamp()
        const { lamp } = slot
        lamp.visible = true
        lamp.castShadow = shadows
        if (slot.source === source) return slot
        slot.source = source
        const { x, y, height, base = 0 } = source
        const h = height * .77 // Just below the lower edge of the shade.
        lamp.position.set(x, base + h, y).add(offset)
        lamp.distance = Math.min(360, h * 2.6)
        if (lamp instanceof THREE.SpotLight) {
          lamp.intensity = (immersive ? 4.2 : 3.6) * h
          lamp.target.position.set(x, base, y).add(offset)
          lamp.shadow.needsUpdate = true
        } else {
          lamp.intensity = .85
        }
        return slot
      })
    }
    for (const { lamp } of slots) lamp.shadow.radius = 1 + softness * .035
    previous = settings
  }

  // A light's layers mask only filters it against the camera, not against
  // meshes. Draw lit storeys separately, preserving depth between passes.
  // This also isolates floors with overlapping heights or open stairwells.
  const shadowView = new THREE.OrthographicCamera(-1, 1, 1, -1, 1, 2)
  shadowView.position.y = 1e6
  function render(camera: THREE.Camera, floors: THREE.Object3D[]) {
    if (floors.length < 2 || !active.length) return renderer.render(scene, camera)
    const lit = new Set(active.map(slot => slot.source!.floor))
    const clear = renderer.autoClear
    try {
      if (sun.castShadow && sun.shadow.needsUpdate) {
        // Build the shared sun map once with all storeys present. The empty
        // viewing frustum avoids a second colour pass over the building.
        for (const { lamp } of active) lamp.visible = false
        renderer.render(scene, shadowView)
      }
      for (let first = 0; first < floors.length;) {
        let end = first + 1
        if (!lit.has(first)) while (end < floors.length && !lit.has(end)) end++
        floors.forEach((floor, i) => { floor.visible = i >= first && i < end })
        for (const { lamp, source } of active) lamp.visible = source!.floor === first
        renderer.autoClear = first === 0
        renderer.render(scene, camera)
        first = end
      }
    } finally {
      renderer.autoClear = clear
      for (const floor of floors) floor.visible = true
      for (const { lamp } of active) lamp.visible = true
    }
  }

  function dispose() {
    scene.environment = null
    environment?.dispose()
    sun.dispose()
    for (const { lamp } of slots) lamp.dispose()
  }
  return { update, render, dispose }
}
