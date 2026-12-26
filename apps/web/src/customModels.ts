import { useCallback, useEffect, useRef, useState } from 'react'
import type { ExternalModel } from './externalModels'
import { categories } from './furniture'
import { ApiError, fetchLocal, request } from './http'
import type { PlanRoom } from './plan'

export const groups = [...categories, '其他'] as const
export type ModelFields = {
  name: string; category: typeof groups[number]; width: number; depth: number; height: number
}
export type CustomModel = ModelFields & {
  id: string; format: 'glb' | 'gltf'; size: number; uses: number
}
export type ImportSource = { data: ArrayBuffer; format: CustomModel['format'] }

export function storageSize(size: number) {
  return size < 1048576 ? Math.ceil(size / 1024) + ' KiB' : (size / 1048576).toFixed(1) + ' MiB'
}

export async function createModel(fields: ModelFields, source: ImportSource): Promise<CustomModel> {
  const response = await fetchLocal('models', {
    method: 'POST', body: source.data, signal: AbortSignal.timeout(60000),
    headers: {
      'Content-Type': 'application/octet-stream',
      'X-Model-Meta': encodeURIComponent(JSON.stringify({ ...fields, format: source.format })),
    },
  })
  return response.json()
}

async function loadModel(id: string, signal: AbortSignal, remaining = Infinity) {
  const response = await fetchLocal('models/' + id + '/file', {
    signal: AbortSignal.any([signal, AbortSignal.timeout(45000)]),
  })
  const data = await response.arrayBuffer()
  const { modelMemory } = await import('./gltfImport')
  const cost = modelMemory(data)
  if (cost > remaining) return
  const { decodeModel } = await import('./externalModels')
  signal.throwIfAborted()
  return { model: await decodeModel(data), cost }
}

export function usesModel(rooms: PlanRoom[], id: string) {
  return rooms.some(r => r.items.some(item => item.model_id === id))
}

// Keep only the models used by this plan in GPU memory. Moving furniture,
// changing its finish and reusing a model do not trigger another download.
function useSceneModels(ids: string, retry: number) {
  const cache = useRef(new Map<string, ExternalModel>())
  const costs = useRef(new Map<string, number>())
  const [models, publish] = useState(new Map<string, ExternalModel>())
  const [failed, setFailed] = useState(false)
  const [limited, setLimited] = useState(false)
  useEffect(() => () => {
    cache.current.forEach(model => model.dispose())
    cache.current.clear()
    costs.current.clear()
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    const needed = new Set(ids ? ids.split(',') : [])
    const loaded = cache.current
    let changed = false
    for (const [id, model] of loaded) {
      if (needed.has(id)) continue
      loaded.delete(id)
      costs.current.delete(id)
      model.dispose()
      changed = true
    }
    if (changed) publish(new Map(loaded))
    setFailed(false)
    setLimited(false)
    async function load() {
      let remaining = 192 * 1024 * 1024 - [...costs.current.values()].reduce((a, b) => a + b, 0)
      for (const id of needed) {
        if (loaded.has(id)) continue
        try {
          const next = await loadModel(id, controller.signal, remaining)
          if (controller.signal.aborted) return next?.model.dispose()
          if (!next) {
            setLimited(true)
            continue
          }
          remaining -= next.cost
          costs.current.set(id, next.cost)
          loaded.set(id, next.model)
          publish(new Map(loaded))
        } catch {
          if (controller.signal.aborted) return
          setFailed(true)
        }
      }
    }
    void load()
    return () => controller.abort()
  }, [ids, retry])
  return { models, failed, limited }
}

export function useCustomModels(rooms: PlanRoom[], revision: number | undefined, open: boolean) {
  const [records, setRecords] = useState<CustomModel[]>([])
  const [issue, setIssue] = useState('')
  const [retry, setRetry] = useState(0)
  const version = useRef(0)
  const ids = [...new Set(rooms.flatMap(r => r.items.flatMap(i => i.model_id ? [i.model_id] : [])))].sort().join()
  const { models, failed, limited } = useSceneModels(ids, retry)
  const [images, setImages] = useState(new Map<string, string>())
  const remember = useCallback((id: string, image: string) => {
    setImages(previous => new Map(previous).set(id, image))
  }, [])
  const refresh = useCallback(async () => {
    const ticket = ++version.current
    try {
      const rows = await request<CustomModel[]>('models')
      if (!Array.isArray(rows)) throw new Error()
      if (ticket !== version.current) return
      setRecords(rows)
      setIssue('')
    } catch (e) {
      if (ticket === version.current) setIssue(e instanceof ApiError ? e.message : '模型库读取失败')
    }
  }, [])
  useEffect(() => {
    if (revision !== undefined && (open || ids)) void refresh()
  }, [open, revision, refresh, !!ids])
  useEffect(() => {
    if (open) setImages(previous => new Map([...previous].filter(([, image]) => image)))
  }, [open, retry])
  function changed(row: CustomModel, image?: string) {
    version.current++
    if (image) remember(row.id, image)
    setRecords(previous => [row, ...previous.filter(r => r.id !== row.id)])
    setIssue('')
  }
  function deleted(id: string) {
    version.current++
    setRecords(previous => previous.filter(r => r.id !== id))
    setImages(previous => {
      const next = new Map(previous)
      next.delete(id)
      return next
    })
  }
  return {
    records, models, images, remember, changed, deleted, issue, failed, limited,
    retry: () => { setRetry(n => n + 1); void refresh() }, refresh,
  }
}

export type Collection = ReturnType<typeof useCustomModels>

// Only decode missing previews on the visible page, one at a time. The
// thumbnails are private to the editor session and never enter localStorage.
export function useThumbnails(ids: string, { images, remember }: Collection) {
  const missing = ids.split(',').filter(id => id && !images.has(id)).join()
  useEffect(() => {
    if (!missing) return
    const controller = new AbortController()
    const id = missing.split(',')[0]
    async function render() {
      let model: ExternalModel | undefined
      try {
        model = (await loadModel(id, controller.signal))!.model
        const { modelThumbnail } = await import('./modelThumbnails')
        if (!controller.signal.aborted) remember(id, modelThumbnail(model))
      } catch {
        if (!controller.signal.aborted) remember(id, '')
      } finally { model?.dispose() }
    }
    void render()
    return () => controller.abort()
  }, [missing, remember])
}
