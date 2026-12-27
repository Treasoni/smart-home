import { request } from './http'

export type Binding = {
  id: string
  kind: 'device' | 'entity'
  target_id: string
  room_id: string
  room_name: string
  name: string
}

export type BindingChange = {
  kind: Binding['kind']
  target_id: string
  previous_id: string | null
  room_id: string | null
  config_version: number
}

export type RoomEntity = {
  entity_id: string
  name: string
  state: string
  unit: string | null
  can_control: boolean
}

export type RoomInventory = {
  access: 'view' | 'control'
  stale: boolean
  last_sync: string | null
  devices: { binding_id: string; name: string; entities: RoomEntity[] }[]
}

export function controllableLight(item: RoomEntity) {
  return item.entity_id.startsWith('light.') && item.can_control && (item.state === 'on' || item.state === 'off')
}

export function litBindings(data?: RoomInventory) {
  if (!data || data.stale) return []
  return data.devices.filter(d => d.entities.some(e => e.entity_id.startsWith('light.') && e.state === 'on'))
    .map(d => d.binding_id)
}

const roomPath = (roomId: string) => 'rooms/' + encodeURIComponent(roomId) + '/devices'

export const devicesApi = {
  bindings: (version: number) => request<Binding[]>('bindings?config_version=' + version),
  bind: (data: BindingChange) => request<Binding[]>('bindings', 'PUT', data, 20000),
  inRoom: (roomId: string) => request<RoomInventory>(roomPath(roomId)),
  overview: (query: string) => request<Record<string, RoomInventory>>('room-devices?' + query),
  light: (roomId: string, bindingId: string, entityId: string, state: 'on' | 'off') =>
    request<{ confirmed: boolean }>(roomPath(roomId) + '/' + encodeURIComponent(bindingId) + '/control',
      'POST', { entity_id: entityId, state }, 20000),
}
