import { Bath, BedDouble, BookOpen, CookingPot, Flower2, Shapes, Sofa, Utensils } from 'lucide-react'

export const kinds = {
  living: { label: '客厅', icon: Sofa },
  bedroom: { label: '卧室', icon: BedDouble },
  kitchen: { label: '厨房', icon: CookingPot },
  dining: { label: '餐厅', icon: Utensils },
  study: { label: '书房', icon: BookOpen },
  bath: { label: '卫生间', icon: Bath },
  balcony: { label: '阳台', icon: Flower2 },
  other: { label: '其他', icon: Shapes },
}
export type Kind = keyof typeof kinds
export const allKinds = Object.keys(kinds) as Kind[]
export type Draft = { name: string; kind: Kind; area: number | null }
export type Room = Draft & { id: string }

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
  }
}

async function request<T>(path: string, method = 'GET', data?: Draft): Promise<T> {
  let response: Response
  try {
    response = await fetch('/api/' + path, {
      method,
      signal: AbortSignal.timeout(8000),
      cache: 'no-store',
      headers: data ? { 'Content-Type': 'application/json' } : {},
      body: data && JSON.stringify(data),
    })
  } catch {
    throw new ApiError(0, '无法连接本地服务，请检查连接后重试')
  }
  if (response.status === 204) return undefined as T
  const result = await response.json().catch(() => null)
  if (!response.ok || !result) {
    throw new ApiError(response.ok ? 0 : response.status, result?.detail || '本地服务暂时不可用，请稍后重试')
  }
  return result
}

export const api = {
  list: () => request<Room[]>('rooms'),
  get: (id: string) => request<Room>('rooms/' + id),
  create: (data: Draft) => request<Room>('rooms', 'POST', data),
  update: (id: string, data: Draft) => request<Room>('rooms/' + id, 'PUT', data),
  remove: (id: string) => request<void>('rooms/' + id, 'DELETE'),
}
