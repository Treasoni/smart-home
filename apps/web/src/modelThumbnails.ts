import * as THREE from 'three'
import { SVGRenderer } from 'three/addons/renderers/SVGRenderer.js'
import { createFurnitureModels, svgTriangleLimit } from './FurnitureModels'
import type { ExternalModel } from './externalModels'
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

function createStage() {
  const width = 384, height = 224
  const renderer = rendererForCards()
  const gl = renderer instanceof THREE.WebGLRenderer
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
  function draw(group: THREE.Group, bounds?: THREE.Box3) {
    scene.add(group)
    // Fit the projected parts, so a tall lamp and a wide sofa each fill the frame.
    const limits = new THREE.Box3()
    group.updateMatrixWorld()
    if (bounds) limits.copy(bounds).applyMatrix4(camera.matrixWorldInverse)
    else {
      group.traverse(mesh => {
        if (!(mesh instanceof THREE.Mesh)) return
        if (!mesh.geometry.boundingBox) mesh.geometry.computeBoundingBox()
        const toCamera = new THREE.Matrix4().multiplyMatrices(camera.matrixWorldInverse, mesh.matrixWorld)
        limits.union(mesh.geometry.boundingBox.clone().applyMatrix4(toCamera))
      })
    }
    const center = limits.getCenter(new THREE.Vector3()), size = limits.getSize(new THREE.Vector3())
    const unit = Math.max(size.x / width, size.y / height) * .595
    camera.left = center.x - unit * width
    camera.right = center.x + unit * width
    camera.top = center.y + unit * height
    camera.bottom = center.y - unit * height
    camera.updateProjectionMatrix()
    renderer.render(scene, camera)
    scene.remove(group)
    if (gl) return renderer.domElement.toDataURL('image/png')
    renderer.domElement.style.backgroundColor = 'transparent'
    const xml = new XMLSerializer().serializeToString(renderer.domElement)
    return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(xml)
  }

  function dispose() {
    floor.geometry.dispose()
    floor.material.dispose()
    light.shadow.dispose()
    if (gl) {
      renderer.dispose()
      renderer.forceContextLoss()
    }
  }
  return { gl, eye, draw, dispose }
}

// One temporary renderer for the entire shelf. The main preview keeps its camera.
async function renderCards() {
  const stage = createStage()
  const models = createFurnitureModels(stage.gl)
  try {
    for (const kind of Object.keys(furniture) as ItemKind[]) {
      const group = models.build({ kind, x: 0, y: 0, binding_id: null, rotation: 0 })
      if (!stage.gl) models.orderSVG(group, stage.eye)
      cache.set(kind, stage.draw(group))
      if (cache.size % 4 === 0) await new Promise(resolve => setTimeout(resolve, 0))
    }
    return cache
  } finally {
    models.dispose()
    stage.dispose()
  }
}

export function modelThumbnail(model: ExternalModel): string {
  const stage = createStage()
  try {
    if (!stage.gl && model.triangles > svgTriangleLimit) return ''
    // Leave room for the shadows even if the file needs unit calibration.
    const scale = 180 / Math.max(model.width, model.depth, model.height)
    const width = model.width * scale, depth = model.depth * scale, height = model.height * scale
    const bounds = new THREE.Box3(new THREE.Vector3(-width / 2, 0, -depth / 2), new THREE.Vector3(width / 2, height, depth / 2))
    return stage.draw(model.instance({ width, depth, height }), bounds)
  } finally {
    stage.dispose()
  }
}

export function thumbnails() {
  return pending ??= renderCards()
}
