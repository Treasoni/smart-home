import * as THREE from 'three'
import { SVGRenderer } from 'three/addons/renderers/SVGRenderer.js'
import { createFurnitureModels } from './FurnitureModels'
import { furniture, type ItemKind } from './plan'

// Only stock models go into this memory cache. Do not serialize the user's layout.
const cache = new Map<ItemKind, string>()
let pending: Promise<Map<ItemKind, string>> | undefined

function rendererForCards() {
  try {
    const canvas = document.createElement('canvas')
    const context = canvas.getContext('webgl2', { antialias: true, alpha: true })
    if (context) {
      const renderer = new THREE.WebGLRenderer({ canvas, context, alpha: true, antialias: true })
      renderer.shadowMap.enabled = true
      renderer.shadowMap.type = THREE.PCFSoftShadowMap
      return renderer
    }
  } catch { /* A GPU context is optional. */ }
  const renderer = new SVGRenderer()
  renderer.setPrecision(2)
  return renderer
}

// One temporary renderer for the entire shelf. The main preview keeps its camera.
async function renderCards() {
  const width = 384, height = 224
  const renderer = rendererForCards()
  const gl = renderer instanceof THREE.WebGLRenderer
  const models = createFurnitureModels(gl)
  const scene = new THREE.Scene()
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 1, 3000)
  const eye = new THREE.Vector3(.58, .63, 1)
  const light = new THREE.DirectionalLight(0xfff8ef, gl ? 2.3 : .65)
  scene.add(light, gl ? new THREE.HemisphereLight(0xfffdf9, 0xf2dccb, 1.95) : new THREE.AmbientLight(0xbfbab7))
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(1000, 1000),
    new THREE.ShadowMaterial({ color: 0x56371c, opacity: .13 }))
  floor.rotation.x = -Math.PI / 2
  floor.position.y = -.2
  floor.receiveShadow = true
  if (gl) scene.add(floor)
  light.position.set(-180, 530, 240)
  light.castShadow = true
  light.shadow.normalBias = .4
  light.shadow.bias = -.0003
  Object.assign(light.shadow.camera, { left: -220, right: 220, bottom: -220, top: 220, near: 1, far: 1000 })
  light.shadow.camera.updateProjectionMatrix()
  renderer.setSize(width, height)
  camera.position.copy(eye).setLength(1200)
  camera.lookAt(0, 0, 0)
  camera.updateMatrixWorld()
  try {
    for (const kind of Object.keys(furniture) as ItemKind[]) {
      const group = models.build({ kind, x: 0, y: 0, binding_id: null, rotation: 0 })
      scene.add(group)
      // Fit the projected parts, so a tall lamp and a wide sofa each fill the frame.
      const limits = new THREE.Box3()
      group.updateMatrixWorld()
      group.traverse(mesh => {
        if (!(mesh instanceof THREE.Mesh)) return
        if (!mesh.geometry.boundingBox) mesh.geometry.computeBoundingBox()
        const toCamera = new THREE.Matrix4().multiplyMatrices(camera.matrixWorldInverse, mesh.matrixWorld)
        limits.union(mesh.geometry.boundingBox.clone().applyMatrix4(toCamera))
      })
      const center = limits.getCenter(new THREE.Vector3()), size = limits.getSize(new THREE.Vector3())
      const unit = Math.max(size.x / width, size.y / height) * .595
      camera.left = center.x - unit * width
      camera.right = center.x + unit * width
      camera.top = center.y + unit * height
      camera.bottom = center.y - unit * height
      camera.updateProjectionMatrix()
      if (!gl) models.orderSVG(group, eye)
      renderer.render(scene, camera)
      if (gl) cache.set(kind, renderer.domElement.toDataURL('image/png'))
      else {
        renderer.domElement.style.backgroundColor = 'transparent'
        const xml = new XMLSerializer().serializeToString(renderer.domElement)
        cache.set(kind, 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(xml))
      }
      scene.remove(group)
      if (cache.size % 4 === 0) await new Promise(resolve => setTimeout(resolve, 0))
    }
    return cache
  } finally {
    floor.geometry.dispose()
    floor.material.dispose()
    light.shadow.dispose()
    models.dispose()
    if (gl) {
      renderer.dispose()
      renderer.forceContextLoss()
    }
  }
}

export function thumbnails() {
  return pending ??= renderCards()
}
