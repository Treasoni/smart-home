import { request } from './http'

export type Device = { id: string; name: string; manufacturer: string | null; model: string | null }
export type Entity = {
  entity_id: string
  device_id: string | null
  registry_id: string | null
  channel_id?: string | null
  can_control?: boolean
  name: string
  state: string
  unit: string | null
}
export function entityKey(item: Entity) {
  return item.device_id ? item.channel_id : item.registry_id
}

export type HAState = {
  installation?: 'bundled' | 'existing' | 'skip'
  config_version: number
  url: string | null
  version: string | null
  status: 'unconfigured' | 'connected' | 'offline' | 'auth_failed' | 'error'
  last_sync: string | null
  last_attempt: string | null
  error: string | null
  devices: Device[]
  entities: Entity[]
}

export type Credentials = { url: string; token: string }
type TestResult = { version: string; device_count: number; entity_count: number }

// Only accept the normalized origin from the admin API. Paths are chosen by the UI.
export function instanceUrl(origin: string | null) {
  if (!origin) return
  try {
    const url = new URL(origin)
    if (['http:', 'https:'].includes(url.protocol) && url.origin === origin) return url
  } catch {
    return
  }
}

export const ha = {
  read: () => request<HAState>('ha'),
  test: (data: Credentials) => request<TestResult>('ha/test', 'POST', data, 20000),
  connect: (data: Credentials, version: number, replacement?: string[]) =>
    request<HAState>('ha?config_version=' + version, 'PUT',
      // An older API rejects this extra field instead of silently clearing
      // all bindings on renewal. Only an explicit list means replacement.
      version ? { ...data, replace_binding_ids: replacement ?? null } : data, 20000),
  sync: () => request<HAState>('ha/sync', 'POST', undefined, 20000),
  disconnect: (version: number, bindingIds: string[]) =>
    request<void>('ha/disconnect?config_version=' + version, 'POST', { binding_ids: bindingIds }),
}

export const stateNames = new Map(Object.entries({
  on: '已开启', off: '已关闭', unavailable: '不可用', unknown: '未知', disabled: '已停用',
  above_horizon: '日出后', below_horizon: '日落后', playing: '播放中', paused: '已暂停',
  locked: '已上锁', unlocked: '已解锁', heat: '制热', cool: '制冷', auto: '自动',
  open: '已打开', closed: '已关闭', home: '在家', not_home: '离家', idle: '空闲',
}))

export function formatState(entity: Pick<Entity, 'state' | 'unit'>) {
  return stateNames.get(entity.state) ?? [entity.state, entity.unit].filter(Boolean).join(' ')
}
