import { useEffect, useRef, useState } from 'react'
import { fetchLocal } from './http'
import type { PlanRoom } from './plan'
import { imageSize } from './rasterSize'
import { textureIds } from './surfaces'

export type LocalTexture = { id: string; name: string; width: number; height: number; size: number; uses: number }
export const thumbnail = (id: string) => '/api/textures/' + id + '/thumbnail'
const invalid = '请选择完整的 PNG、JPEG 或 WebP 静态图片'
const animated = '请使用静态贴图，暂不支持动画'

function webpSize(bytes: DataView) {
  if (bytes.getUint32(0) !== 0x52494646 || bytes.getUint32(8) !== 0x57454250 ||
    bytes.getUint32(4, true) + 8 !== bytes.byteLength) throw new Error(invalid)
  switch (bytes.getUint32(12)) {
    case 0x56503858: // VP8X
      if (bytes.getUint8(20) & 2) throw new Error(animated)
      return [(bytes.getUint32(24, true) & 0xffffff) + 1, (bytes.getUint32(26, true) >>> 8) + 1]
    case 0x5650384c: { // VP8L
      const bits = bytes.getUint32(21, true)
      return [(bits & 0x3fff) + 1, ((bits >>> 14) & 0x3fff) + 1]
    }
    case 0x56503820: // VP8
      return [bytes.getUint16(26, true) & 0x3fff, bytes.getUint16(28, true) & 0x3fff]
    default: throw new Error(invalid)
  }
}

async function decode(data: Blob) {
  const image = new Image()
  image.src = URL.createObjectURL(data)
  try {
    await image.decode()
    return image
  } catch {
    URL.revokeObjectURL(image.src)
    throw new Error(invalid)
  }
}

export async function prepareTexture(file: File) {
  if (file.size > 8 * 1024 * 1024) throw new Error('单张贴图不能超过 8 MiB')
  if (file.size < 24) throw new Error(invalid)
  const bytes = await file.arrayBuffer()
  const view = new DataView(bytes)
  const mime = view.getUint16(0) === 0xffd8 ? 'image/jpeg' : view.getUint32(0) === 0x89504e47 ? 'image/png' : 'image/webp'
  let size: number[]
  try {
    if (mime === 'image/png') {
      for (let p = 8; p + 12 <= bytes.byteLength; p += 12 + view.getUint32(p)) {
        if (view.getUint32(p + 4) === 0x6163544c) throw new Error(animated)
        if (view.getUint32(p + 4) === 0x49444154) break
      }
    }
    size = mime === 'image/webp' ? webpSize(view) : imageSize(new Uint8Array(bytes), mime)
  } catch (e) {
    throw new Error(e instanceof Error && e.message === animated ? animated : invalid)
  }
  if (size.some(n => n <= 0 || n > 4096)) throw new Error('贴图宽度和高度均须在 1 至 4096 像素之间')
  const data = new Blob([bytes], { type: mime })
  const image = await decode(data)
  return { data, image, name: file.name.replace(/\.[^.]+$/, '').trim().slice(0, 40) }
}

export async function uploadTexture(data: Blob, name: string): Promise<LocalTexture> {
  const response = await fetchLocal('textures', {
    method: 'POST', body: data, signal: AbortSignal.timeout(45000),
    headers: { 'Content-Type': data.type, 'X-Texture-Name': encodeURIComponent(name) },
  })
  return response.json()
}

async function readTexture(id: string, small: boolean, signal: AbortSignal) {
  const path = 'textures/' + id + (small ? '/thumbnail' : '/file')
  const response = await fetchLocal(path, { signal: AbortSignal.any([signal, AbortSignal.timeout(30000)]) })
  const blob = await response.blob()
  signal.throwIfAborted()
  return decode(blob)
}

// One object URL per referenced texture, shared by 2D, 3D and the inspector.
// Load sequentially, and fall back to thumbnails when many large maps are used.
export function useTextures(rooms: PlanRoom[]) {
  const ids = [...textureIds(rooms)].sort().join()
  const cache = useRef(new Map<string, HTMLImageElement>())
  const small = useRef(new Set<string>())
  const [images, setImages] = useState(new Map<string, HTMLImageElement>())
  const [failed, setFailed] = useState(false)
  const [limited, setLimited] = useState(false)
  const [revision, setRevision] = useState(0)
  useEffect(() => () => {
    cache.current.forEach(image => URL.revokeObjectURL(image.src))
    cache.current.clear()
    small.current.clear()
  }, [])
  useEffect(() => {
    const loaded = cache.current
    const abort = new AbortController()
    const needed = new Set(ids ? ids.split(',') : [])
    const budget = 16 * 1024 * 1024
    let pixels = 0
    let changed = false
    for (const [id, image] of loaded) {
      if (!needed.has(id) || small.current.has(id)) {
        URL.revokeObjectURL(image.src)
        loaded.delete(id)
        small.current.delete(id)
        changed = true
      } else pixels += image.naturalWidth * image.naturalHeight
    }
    if (changed) setImages(new Map(loaded))
    setFailed(false)
    setLimited(false)
    async function load() {
      for (const id of needed) {
        if (loaded.has(id)) continue
        try {
          let reduced = pixels >= budget
          let image = await readTexture(id, reduced, abort.signal)
          if (!reduced && pixels + image.naturalWidth * image.naturalHeight > budget) {
            URL.revokeObjectURL(image.src)
            if (abort.signal.aborted) return
            reduced = true
            image = await readTexture(id, true, abort.signal)
          }
          if (abort.signal.aborted) return URL.revokeObjectURL(image.src)
          if (reduced) {
            small.current.add(id)
            setLimited(true)
          }
          pixels += image.naturalWidth * image.naturalHeight
          loaded.set(id, image)
          setImages(new Map(loaded))
        } catch {
          if (abort.signal.aborted) return
          setFailed(true)
        }
      }
    }
    void load()
    return () => abort.abort()
  }, [ids, revision])
  return { images, failed, limited, retry: () => setRevision(n => n + 1) }
}
