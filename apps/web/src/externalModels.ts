import * as THREE from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'

type Size = { width: number; height: number; depth: number }

export type ExternalModel = Readonly<Size & {
  triangles: number
  meshes: number
  instance(size: Size): THREE.Group
  releaseGPU(): void
  dispose(): void
}>

// The importer already validates the graph and resource budgets. Enforce the
// no-network boundary again at the loader, also for assets read from storage.
function localLoader(data: ArrayBuffer) {
  const header = new DataView(data)
  if (data.byteLength < 28 || header.getUint32(0) !== 0x676c5446 || header.getUint32(4, true) !== 2) {
    throw new Error('请选择 glTF 2.0 格式的 GLB 模型')
  }
  const binary = 28 + header.getUint32(12, true)
  const manager = new THREE.LoadingManager()
  let failed = false
  manager.setURLModifier(url => {
    if (!url.startsWith('blob:')) throw new Error('模型不能引用外部资源')
    return url
  })
  manager.onError = url => {
    // GLTFLoader revokes successful loads itself but otherwise drops the map.
    failed = true
    URL.revokeObjectURL(url)
  }
  const loader = new GLTFLoader(manager)
  loader.register(parser => {
    const json = parser.json
    if (json.animations?.length || json.skins?.length || json.cameras?.length ||
        json.extensionsUsed?.some((name: string) => !['KHR_materials_unlit', 'KHR_texture_transform'].includes(name))) {
      throw new Error('请使用不含动画、蒙皮、相机或额外扩展的静态模型')
    }
    if (json.buffers?.length !== 1 || json.buffers[0].uri !== undefined) {
      throw new Error('模型必须使用内置二进制数据')
    }
    for (const image of json.images ?? []) {
      const view = json.bufferViews?.[image.bufferView]
      if (image.uri !== undefined || !Number.isInteger(image.bufferView) || view?.buffer !== 0) {
        throw new Error('模型贴图必须内嵌在 GLB 文件中')
      }
      const offset = binary + (view.byteOffset ?? 0)
      const png = image.mimeType === 'image/png' && header.getUint32(offset) === 0x89504e47
      const jpeg = image.mimeType === 'image/jpeg' && header.getUint16(offset) === 0xffd8
      if (!png && !jpeg) throw new Error('模型贴图仅支持 PNG 和 JPEG')
    }
    // A static item only needs its default scene. Use image elements to
    // avoid holding ImageBitmaps beyond the life of the shared textures.
    json.scenes = [json.scenes[json.scene ?? 0]]
    json.scene = 0
    parser.textureLoader = new THREE.TextureLoader(manager)
    return { name: 'LocalFurniture' }
  })
  return { loader, imageFailed: () => failed }
}

// Discard the renderer's buffers without clearing the decoded source meshes.
// A restored WebGL context can upload the same model without a new request.
function releaseGPU(group: THREE.Group) {
  const resources = new Set<THREE.Material | THREE.BufferGeometry | THREE.Texture>()
  group.traverse(node => {
    if (!(node instanceof THREE.Mesh)) return
    resources.add(node.geometry)
    for (const material of [node.material].flat()) {
      if (resources.has(material)) continue
      resources.add(material)
      for (const value of Object.values(material)) if (value instanceof THREE.Texture) resources.add(value)
    }
  })
  for (const resource of resources) resource.dispose()
}

// Fully metallic glTF surfaces reflect their environment instead of diffuse
// room lights. A small neutral studio gradient keeps the original PBR values.
function reflections() {
  const data = new Uint8Array(64 * 32 * 4)
  for (let y = 0; y < 32; y++) for (let x = 0; x < 64; x++) {
    const panel = Math.max(0, Math.cos(x * Math.PI / 16)) ** 4
    const offset = (y * 64 + x) * 4
    data.fill(60 + 4 * y + 64 * panel, offset, offset + 3)
    data[offset + 3] = 255
  }
  const sky = new THREE.DataTexture(data, 64, 32)
  sky.mapping = THREE.EquirectangularReflectionMapping
  sky.needsUpdate = true
  return sky
}

function measure(scene: THREE.Group) {
  const box = new THREE.Box3()
  const normal = new THREE.Vector3()
  const a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3()
  let triangles = 0, meshes = 0
  let sky: THREE.Texture | undefined
  scene.updateMatrixWorld(true)
  scene.traverse(node => {
    if (!(node instanceof THREE.Mesh)) return
    for (const material of [node.material].flat()) {
      if (material instanceof THREE.MeshStandardMaterial && material.metalness > .5) {
        material.envMap = sky ??= reflections()
      }
    }
    const geometry: THREE.BufferGeometry = node.geometry
    // SVGRenderer reads tightly packed arrays. Deinterleave shared attributes
    // once on import, before any instance references the geometry.
    for (const name of ['position', 'normal', 'uv', 'color']) {
      const attr = geometry.getAttribute(name)
      if (!(attr instanceof THREE.InterleavedBufferAttribute) && !attr?.normalized) continue
      const values = new Float32Array(attr.count * attr.itemSize)
      for (let i = 0; i < attr.count; i++) {
        for (let j = 0; j < attr.itemSize; j++) values[i * attr.itemSize + j] = attr.getComponent(i, j)
      }
      geometry.setAttribute(name, new THREE.BufferAttribute(values, attr.itemSize))
    }
    const position = geometry.getAttribute('position')
    const index = geometry.index
    const count = index?.count ?? position?.count
    if (!position || position.itemSize !== 3 || count % 3) throw new Error('模型缺少有效的三角网格')
    function vertex(i: number, out: THREE.Vector3) {
      out.fromBufferAttribute(position, index ? index.getX(i) : i).applyMatrix4(node.matrixWorld)
    }
    // Ignore unused vertices, zero-area triangles and untrusted accessor bounds.
    for (let i = 0; i < count; i += 3) {
      vertex(i, a)
      vertex(i + 1, b)
      vertex(i + 2, c)
      if (!Number.isFinite(a.lengthSq() + b.lengthSq() + c.lengthSq())) {
        throw new Error('模型顶点数据无效，请检查坐标和网格索引')
      }
      if (THREE.Triangle.getNormal(a, b, c, normal).lengthSq() === 0) continue
      box.expandByPoint(a).expandByPoint(b).expandByPoint(c)
    }
    geometry.computeBoundingBox()
    geometry.computeBoundingSphere()
    // Plain colour models may lack texture coordinates. Give finish overrides
    // a consistent projection without changing existing UV sets.
    if (!geometry.hasAttribute('uv')) {
      const bounds = geometry.boundingBox!
      const scale = bounds.getSize(new THREE.Vector3()).length() || 1
      const uv = new THREE.BufferAttribute(new Float32Array(position.count * 2), 2)
      for (let i = 0; i < position.count; i++) {
        a.fromBufferAttribute(position, i).sub(bounds.min).divideScalar(scale)
        uv.setXY(i, a.x - .4 * a.z, a.z + a.y)
      }
      geometry.setAttribute('uv', uv)
    }
    triangles += count / 3
    meshes++
    node.castShadow = node.receiveShadow = true
  })
  const size = box.getSize(new THREE.Vector3())
  if (size.toArray().some(n => !Number.isFinite(n) || n <= 0)) {
    throw new Error('模型缺少有效体积，请检查网格和尺寸')
  }
  return { box, size, triangles, meshes }
}

export async function decodeModel(data: ArrayBuffer): Promise<ExternalModel> {
  const { loader, imageFailed } = localLoader(data)
  const { scene } = await loader.parseAsync(data, '')
  try {
    if (imageFailed()) throw new Error('模型贴图无法读取，请检查 PNG 或 JPEG 文件')
    const { box, size, triangles, meshes } = measure(scene)
    const center = box.getCenter(new THREE.Vector3())
    const cm = (metres: number) => Math.max(1, Math.round(metres * 100))
    return {
      width: cm(size.x), height: cm(size.y), depth: cm(size.z), triangles, meshes,
      instance({ width, depth, height }) {
        // Cloning the hierarchy shares geometry, original materials and images.
        // Keep grounding separate from the item's rotation and floor position.
        const group = new THREE.Group()
        const copy = scene.clone()
        copy.position.set(-center.x, -box.min.y, -center.z)
        group.add(copy)
        group.scale.set(width / size.x, height / size.y, depth / size.z)
        return group
      },
      releaseGPU() { releaseGPU(scene) },
      dispose() { releaseGPU(scene); scene.clear() },
    }
  } catch (error) {
    releaseGPU(scene)
    throw error
  }
}
