// Build one self-contained GLB from explicitly selected local files. Never
// resolve URIs through fetch, the page URL, a filesystem path or a CDN.
const limit = 20 * 1024 * 1024
const magic = 0x46546c67, jsonChunk = 0x4e4f534a, binChunk = 0x004e4942
const align = (length: number) => Math.ceil(length / 4) * 4
const decoder = new TextDecoder('utf-8', { fatal: true })
const malformed = '模型结构或数据不完整，请重新导出 glTF 2.0 文件'
const oversized = '模型及配套文件合计不能超过 20 MiB'
const unsupported = '仅支持静态三角网格，请移除动画、骨骼、相机、灯光或压缩扩展后重新导出'
const extensions = new Set(['KHR_materials_unlit', 'KHR_texture_transform'])

type View = { buffer: number; byteOffset?: number; byteLength: number; byteStride?: number }
type Document = {
  asset: { version: string }
  buffers: { uri?: string; byteLength: number }[]
  bufferViews: View[]
  images?: { uri?: string; bufferView?: number; mimeType?: string }[]
  nodes: { mesh?: number; children?: number[] }[]
  scenes: { nodes?: number[] }[]
  scene?: number
  meshes: { primitives: { attributes: { POSITION: number }; indices?: number; mode?: number }[] }[]
  accessors: { count: number; bufferView: number }[]
}

function check(condition: unknown, message = malformed): asserts condition {
  if (!condition) throw new Error(message)
}
const index = (n: number, end: number) => Number.isInteger(n) && n >= 0 && n < end

function unpack(bytes: Uint8Array, binary: boolean) {
  let json = bytes, bin: Uint8Array | undefined
  if (binary) {
    const view = new DataView(bytes.buffer)
    const read = (offset: number) => view.getUint32(offset, true)
    check(bytes.length >= 20 && read(0) === magic && read(4) === 2 && read(8) === bytes.length &&
      read(16) === jsonChunk && read(12) % 4 === 0, '无法读取 GLB，请选择有效的 GLB 2.0 文件')
    const end = 20 + read(12)
    check(end <= bytes.length)
    json = bytes.subarray(20, end)
    if (end !== bytes.length) {
      check(end + 8 <= bytes.length && read(end + 4) === binChunk && read(end) % 4 === 0 &&
        end + 8 + read(end) === bytes.length)
      bin = bytes.subarray(end + 8)
    }
  }
  // Discard optional exporter metadata, filesystem names and user data.
  const doc: Document = JSON.parse(decoder.decode(json), (key, value) => {
    if (['name', 'extras', 'generator', '__proto__', 'constructor', 'prototype'].includes(key)) return undefined
    if (key === 'extensions') check(Object.keys(value).every(k => extensions.has(k)), unsupported)
    if (key === 'extensionsUsed' || key === 'extensionsRequired') {
      check(Array.isArray(value) && value.every(k => extensions.has(k)), unsupported)
    }
    if (['animations', 'skins', 'cameras', 'lights', 'targets', 'weights', 'sparse', 'camera', 'skin', 'light'].includes(key)) {
      check(Array.isArray(value) && !value.length, unsupported)
      return undefined
    }
    return value
  })
  check(doc?.asset?.version === '2.0' && Array.isArray(doc.buffers) && Array.isArray(doc.bufferViews))
  check(doc.buffers.length <= 64 && doc.bufferViews.length <= 4096 && (doc.images?.length ?? 0) <= 64,
    '模型资源过多，请合并网格或贴图')
  return { doc, bin }
}

// Bound allocations and scene recursion before invoking the local 3D loader.
// The API validates the file again independently before it can be stored.
function checkScene(doc: Document) {
  const { nodes, accessors, meshes, bufferViews } = doc
  check(bufferViews.length <= 4096 && bufferViews.reduce((n, v) => n + v.byteLength, 0) <= 3 * limit,
    '模型缓冲区切片总量过大，请精简模型')
  check(Array.isArray(nodes) && Array.isArray(meshes) && Array.isArray(accessors) && meshes.length > 0)
  const dense = '模型过于复杂，请精简至 20 万个三角面、30 万个顶点和 512 个节点以内'
  check(nodes.length <= 512 && meshes.length <= 512 && accessors.length <= 4096, dense)
  for (const a of accessors) {
    check(index(a.bufferView, bufferViews.length) && index(a.count, 600001) && a.count > 0)
  }
  let triangles = 0, vertices = 0, primitives = 0
  const parents = new Set<number>()
  for (const node of nodes) {
    check(!node.children || Array.isArray(node.children))
    for (const child of node.children ?? []) {
      check(index(child, nodes.length) && !parents.has(child), '模型节点存在重复引用')
      parents.add(child)
    }
    if (node.mesh == null) continue
    check(index(node.mesh, meshes.length))
    for (const p of meshes[node.mesh].primitives) {
      const mode = p.mode ?? 4
      check([4, 5, 6].includes(mode), unsupported)
      const count = accessors[p.attributes.POSITION].count
      const total = p.indices == null ? count : accessors[p.indices].count
      check(total >= 3 && (mode !== 4 || total % 3 === 0))
      vertices += count
      triangles += mode === 4 ? total / 3 : total - 2
      check(++primitives <= 1024 && triangles <= 200000 && vertices <= 300000, dense)
    }
  }
  let visited = 0
  function walk(i: number, depth: number) {
    check(depth <= 64, '模型层级超过 64 层')
    visited++
    for (const child of nodes[i].children ?? []) walk(child, depth + 1)
  }
  nodes.forEach((_, i) => { if (!parents.has(i)) walk(i, 1) })
  check(visited === nodes.length && triangles > 0, '模型包含循环引用或没有可见网格')
  check(Array.isArray(doc.scenes) && doc.scenes.length <= 64 && index(doc.scene ?? 0, doc.scenes.length))
  for (const scene of doc.scenes) {
    const roots = scene.nodes ?? []
    check(Array.isArray(roots) && roots.length <= nodes.length && new Set(roots).size === roots.length &&
      roots.every(i => index(i, nodes.length) && !parents.has(i)), '场景包含重复或无效的根节点')
  }
}

function imageSize(data: Uint8Array, mime: string) {
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength)
  if (mime === 'image/png' && view.getUint32(0) === 0x89504e47 && view.getUint32(12) === 0x49484452) {
    return [view.getUint32(16), view.getUint32(20)]
  }
  if (mime === 'image/jpeg' && view.getUint16(0) === 0xffd8) {
    let pos = 2
    while (pos + 8 < data.length && data[pos++] === 0xff) {
      if (data[pos] === 0xff) continue
      const marker = data[pos++]
      if ([0xc0, 0xc1, 0xc2].includes(marker)) return [view.getUint16(pos + 5), view.getUint16(pos + 3)]
      const length = view.getUint16(pos)
      if (length < 2) break
      pos += length
    }
  }
  throw new Error('贴图格式无效，仅支持 PNG 或 JPEG')
}

async function pack(main: File, files: File[], binary: boolean) {
  const { doc, bin } = unpack(new Uint8Array(await main.arrayBuffer()), binary)
  let length = 0
  const parts: Uint8Array[] = []
  function append(part: Uint8Array) {
    const start = length
    length += align(part.length)
    check(length <= limit, oversized)
    parts.push(part)
    return start
  }
  async function resource(uri: string, image: boolean) {
    check(typeof uri === 'string')
    if (uri.startsWith('data:')) {
      const prefix = /^data:([^;,]{1,50});base64,/i.exec(uri)
      const types = image ? ['image/png', 'image/jpeg'] : ['application/octet-stream', 'application/gltf-buffer']
      check(prefix && types.includes(prefix[1].toLowerCase()), '内嵌资源必须是 Base64 编码的 BIN、PNG 或 JPEG')
      const decoded = atob(uri.slice(prefix[0].length))
      const data = new Uint8Array(decoded.length)
      for (let i = 0; i < data.length; i++) data[i] = decoded.charCodeAt(i)
      return data
    }
    const path = decodeURIComponent(uri)
    check(!/[:\\?#\x00-\x1f]/.test(path) && !path.startsWith('/') && !path.split('/').includes('..'),
      '不能加载网络地址或上级目录，请将资源放在同一目录后一起选择')
    const name = path.split('/').pop()!
    check(image ? /\.(png|jpe?g)$/i.test(name) : /\.bin$/i.test(name), '配套文件仅支持 BIN、PNG 和 JPEG')
    const found = files.filter(f => f.name === name)
    check(found.length === 1, found.length ? '存在同名资源，请改名后重试' : '缺少配套文件，请同时选择 ' + name)
    return new Uint8Array(await found[0].arrayBuffer())
  }
  const offsets: number[] = []
  for (const [i, buffer] of doc.buffers.entries()) {
    const src = buffer.uri == null && !i ? bin : await resource(buffer.uri!, false)
    check(src && index(buffer.byteLength, limit + 1) && src.length >= buffer.byteLength &&
      src.length - buffer.byteLength <= (src === bin ? 3 : 0))
    offsets.push(append(src.subarray(0, buffer.byteLength)))
  }
  for (const v of doc.bufferViews) {
    const offset = v.byteOffset ?? 0
    check(index(v.buffer, offsets.length) && index(offset, limit) && index(v.byteLength, limit + 1) &&
      offset + v.byteLength <= doc.buffers[v.buffer].byteLength)
    v.byteOffset = offset + offsets[v.buffer]
    v.buffer = 0
  }
  for (const image of doc.images ?? []) {
    if (image.uri != null) {
      check(image.bufferView == null)
      const src = await resource(image.uri, true)
      image.bufferView = doc.bufferViews.length
      doc.bufferViews.push({ buffer: 0, byteOffset: append(src), byteLength: src.length })
      delete image.uri
    }
    check(image.bufferView != null && index(image.bufferView, doc.bufferViews.length))
  }
  doc.buffers = [{ byteLength: length }]
  checkScene(doc)
  const bytes = new Uint8Array(length)
  let pos = 0
  for (const part of parts) {
    bytes.set(part, pos)
    pos += align(part.length)
  }
  imagePixels(doc, bytes)
  const json = new TextEncoder().encode(JSON.stringify(doc, (key, value) => {
    check(!['uri', 'url', 'script', 'scripts'].includes(key.toLowerCase()), '模型包含未嵌入的外部资源或脚本')
    return value
  }))
  check(json.length <= 4 * 1024 * 1024, '模型的 JSON 描述超过 4 MiB')
  const end = 20 + align(json.length)
  check(end + 8 + length <= limit, oversized)
  const result = new ArrayBuffer(end + 8 + length)
  const header = new DataView(result)
  ;[magic, 2, result.byteLength, end - 20, jsonChunk].forEach((n, i) => header.setUint32(i * 4, n, true))
  new Uint8Array(result, 20, end - 20).fill(32).set(json)
  header.setUint32(end, length, true)
  header.setUint32(end + 4, binChunk, true)
  new Uint8Array(result, end + 8).set(bytes)
  return result
}

function imagePixels(doc: Document, bytes: Uint8Array) {
  let pixels = 0, encoded = 0
  for (const image of doc.images ?? []) {
    const { byteOffset = 0, byteLength } = doc.bufferViews[image.bufferView!]
    const data = bytes.subarray(byteOffset, byteOffset + byteLength)
    image.mimeType ??= data[0] === 0x89 ? 'image/png' : 'image/jpeg'
    const [w, h] = imageSize(data, image.mimeType)
    pixels += w * h
    encoded += byteLength
    check(encoded <= limit, oversized)
    check(w && h && w <= 4096 && h <= 4096 && pixels <= 16777216, '请将贴图缩小至单边 4096 像素、总计 4096 × 4096 像素以内')
  }
  return pixels
}

// Estimate the retained geometry and decoded RGBA images before creating
// Three.js objects. A compressed image can be much larger than its stored size.
export function modelMemory(data: ArrayBuffer) {
  const { doc, bin } = unpack(new Uint8Array(data), true)
  check(bin)
  return data.byteLength + 4 * imagePixels(doc, bin) + doc.bufferViews.reduce((n, v) => n + v.byteLength, 0)
}

export async function importModel(files: File[]) {
  const main = files.filter(f => /\.(glb|gltf)$/i.test(f.name))
  check(main.length === 1, '每次请选择一个 GLB 或 GLTF 主文件及其配套资源')
  check(files.reduce((sum, file) => sum + file.size, 0) <= limit, oversized)
  const format = /\.glb$/i.test(main[0].name) ? 'glb' as const : 'gltf' as const
  try {
    const data = await pack(main[0], files, format === 'glb')
    return { data, format, name: main[0].name.replace(/\.[^.]+$/, '').trim().slice(0, 40) }
  } catch (e) {
    if (e instanceof Error && e.constructor === Error) throw e
    throw new Error(malformed)
  }
}
