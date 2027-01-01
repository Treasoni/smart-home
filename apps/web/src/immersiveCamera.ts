import * as THREE from 'three'
import type { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import type { Layer } from './building'

type Storey = { id: string; rooms: string; base: number; origin: THREE.Vector3 }

// Advance on the view's own render loop, so the pick ray and DOM markers always
// use the same camera as the model. Never hold a previous scene for a transition.
export function createImmersiveCamera(host: HTMLElement, camera: THREE.OrthographicCamera, controls: OrbitControls) {
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
  let visible: Storey[] = []
  let flight: ((now: number) => void) | undefined
  let projectedZoom = 1

  function stop() {
    if (!flight) return
    flight = undefined
    delete host.dataset.cameraMotion
  }

  function home() {
    stop()
    controls.reset()
  }

  function interrupt() {
    // A single floor in a tall stack can start far below OrbitControls' zoom
    // limit. Keep it in frame when the first gesture clamps the zoom.
    if (flight && projectedZoom < controls.minZoom) {
      camera.position.sub(controls.target)
      controls.target.multiplyScalar(projectedZoom / controls.minZoom)
      camera.position.add(controls.target)
    }
    stop()
  }

  function travel(target: THREE.Vector3, zoom: number) {
    if (reduced.matches) return home()
    const eye = camera.position.clone().sub(controls.target)
    const from = new THREE.Spherical().setFromVector3(eye)
    const to = new THREE.Spherical().setFromVector3(controls.position0)
    const angle = from.theta - to.theta
    const turn = Math.atan2(Math.sin(angle), Math.cos(angle))
    if (Math.abs(turn) + Math.abs(from.phi - to.phi) + Math.abs(zoom - 1) + target.length() < 1e-6) {
      return home()
    }

    let start: number | undefined
    host.dataset.cameraMotion = 'moving'
    flight = now => {
      start ??= now
      const t = reduced.matches ? 1 : THREE.MathUtils.smoothstep(now - start, 0, 460)
      projectedZoom = camera.zoom = THREE.MathUtils.lerp(zoom, 1, t)
      // Ease the displacement in projected pixels. Interpolating world-space
      // targets alone would send the selected floor off screen while zooming.
      controls.target.copy(target).multiplyScalar((1 - t) * zoom / camera.zoom)
      camera.position.setFromSphericalCoords(to.radius, THREE.MathUtils.lerp(from.phi, to.phi, t),
        to.theta + turn * (1 - t)).add(controls.target)
      camera.lookAt(controls.target)
      if (t === 1) stop()
    }
  }

  // Centre the requested room without changing the viewing angle. A gesture
  // interrupts this just like the transition between floors.
  function focus(destination: THREE.Vector3, zoom: number) {
    const origin = controls.target.clone()
    const eye = camera.position.clone().sub(origin)
    const initial = camera.zoom
    let start: number | undefined
    host.dataset.cameraMotion = 'moving'
    flight = now => {
      start ??= now
      const t = reduced.matches ? 1 : THREE.MathUtils.smoothstep(now - start, 0, 360)
      projectedZoom = camera.zoom = THREE.MathUtils.lerp(initial, zoom, t)
      controls.target.copy(origin).multiplyScalar((1 - t) * initial / camera.zoom)
        .addScaledVector(destination, t * zoom / camera.zoom)
      camera.position.copy(eye).add(controls.target)
      camera.lookAt(controls.target)
      if (t === 1) stop()
    }
  }

  function layout(layers: Layer[], offset: THREE.Vector3, halfWidth: number) {
    const before = visible
    visible = layers.map(({ level, base }) => ({
      id: level.id, rooms: JSON.stringify(level.rooms.map(r => r.room_id)), base,
      origin: offset.clone().setY(offset.y + base),
    }))
    controls.position0.set(.84, visible.length === 1 ? .93 : .55, 1).setLength(100000)
    if (!before.length || !visible.length) return home()
    const sameView = before.length === visible.length && before.every((l, i) => visible[i].id === l.id)
    if (sameView) {
      // Device refreshes must not restart a flight. Refit changed permissions
      // or geometry without animating from a no-longer-visible layout.
      if (visible.some((l, i) => l.rooms !== before[i].rooms || !l.origin.equals(before[i].origin))) home()
      return
    }
    if (before.length === 1 && visible.length === 1) {
      // Two isolated floors have no common geometry. Approach the new floor
      // from slightly above or below according to its elevation.
      const direction = Math.sign(visible[0].base - before[0].base) || 1
      return travel(new THREE.Vector3(0, -direction * halfWidth * .14, 0), .88)
    }
    if (before.length > 1 && visible.length > 1) return home()
    const shared = visible.length === 1 ? visible[0] : before[0]
    const old = before.find(l => l.id === shared.id)
    const next = visible.find(l => l.id === shared.id)
    if (!old || !next || old.rooms !== next.rooms) return home()
    // Centering the new model moves every world coordinate. Rebase the camera
    // by exactly that delta and preserve the previous orthographic frustum.
    const target = controls.target.clone().add(next.origin).sub(old.origin)
    travel(target, camera.zoom * halfWidth / camera.right)
  }

  return {
    layout, interrupt, focus,
    reset() { travel(controls.target.clone(), camera.zoom) },
    clear() {
      stop()
      visible = []
    },
    step(now: number) {
      flight?.(now)
      return !!flight
    },
  }
}
