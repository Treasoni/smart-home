import { request } from './http'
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
export const accessLabels = { none: '无权限', view: '仅查看', control: '允许控制' } as const
export type Access = keyof typeof accessLabels
export type Room = Draft & { id: string; access?: Exclude<Access, 'none'> }

export const api = {
  list: () => request<Room[]>('rooms'),
  get: (id: string) => request<Room>('rooms/' + id),
  create: (data: Draft) => request<Room>('rooms', 'POST', data),
  update: (id: string, data: Draft) => request<Room>('rooms/' + id, 'PUT', data),
  remove: (id: string) => request<void>('rooms/' + id, 'DELETE'),
}
