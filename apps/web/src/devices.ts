import { request } from './http'
import type { DeviceLocation } from './plan'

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
  placement?: DeviceLocation & { revision: number }
  expected_entity_id?: string
}

export type RoomEntity = {
  entity_id: string
  name: string
  state: string
  unit: string | null
  can_control: boolean
}

export type TemperatureTarget = { binding_id: string; entity_id: string }

export type RoomInventory = {
  access: 'view' | 'control'
  stale: boolean
  last_sync: string | null
  temperature_source?: { id: string; target: TemperatureTarget | null } | null
  devices: { binding_id: string; name: string; channel?: boolean; entities: RoomEntity[] }[]
}

export function deviceCount(devices: RoomInventory['devices'], compact = false) {
  const channels = devices.filter(d => d.channel).length
  const whole = devices.length - channels
  return [whole || !channels ? whole + (compact ? ' 台' : ' 台设备') : '',
    channels ? channels + (compact ? ' 路' : ' 路实体') : ''].filter(Boolean).join(' · ')
}

export function temperatureSensor(item: RoomEntity) {
  return /^sensor\.[a-z0-9_]+$/.test(item.entity_id) && (item.unit === '°C' || item.unit === '°F')
}

export function validTemperature(item: RoomEntity) {
  const value = item.state.trim()
  return temperatureSensor(item) && /^[0-9.eE+-]+$/.test(value) && Number.isFinite(Number(value))
}

export function roomTemperature(data: RoomInventory) {
  const target = data.temperature_source?.target
  if (!target || data.stale) return
  return data.devices.find(d => d.binding_id === target.binding_id)?.entities
    .find(item => item.entity_id === target.entity_id && validTemperature(item))
}

export function controllableLight(item: RoomEntity) {
  return item.entity_id.startsWith('light.') && item.can_control && (item.state === 'on' || item.state === 'off')
}

// A binding may illuminate one 3D model and expose several independent lights.
export function lightCounts(rooms: RoomInventory[], pending: ReadonlyMap<string, unknown>) {
  let total = 0, on = 0, waiting = 0, unknown = 0
  for (const room of rooms) {
    for (const device of room.devices) {
      for (const item of device.entities) {
        if (!item.entity_id.startsWith('light.')) continue
        total++
        if (pending.has(item.entity_id)) waiting++
        else if (room.stale || (item.state !== 'on' && item.state !== 'off')) unknown++
        else if (item.state === 'on') on++
      }
    }
  }
  return { total, on, waiting, unknown }
}

export function litBindings(data?: RoomInventory) {
  if (!data || data.stale) return []
  return data.devices.filter(d => d.entities.some(e => e.entity_id.startsWith('light.') && e.state === 'on'))
    .map(d => d.binding_id)
}

const roomPath = (roomId: string) => 'rooms/' + encodeURIComponent(roomId) + '/devices'
export const roomBatchSize = 40

async function overview(query: string) {
  // The plan can contain 40 rooms, but the authorized catalog can contain more.
  // Only publish a complete set. Never show a partial count after a failed page.
  const params = query.split('&')
  const rooms: Record<string, RoomInventory> = {}
  for (let i = 0; i < params.length; i += roomBatchSize) {
    const batch = params.slice(i, i + roomBatchSize).join('&')
    Object.assign(rooms, await request<Record<string, RoomInventory>>('room-devices?' + batch))
  }
  return rooms
}

export const devicesApi = {
  bindings: (version: number) => request<Binding[]>('bindings?config_version=' + version),
  bind: (data: BindingChange) => request<Binding[]>('bindings', 'PUT', data, 20000),
  split: (data: { binding_id: string; config_version: number; channels: Record<string, string>; lamp_target?: string }) =>
    request<Binding[]>('bindings/split', 'POST', data, 20000),
  inRoom: (roomId: string) => request<RoomInventory>(roomPath(roomId)),
  overview,
  setTemperature: (roomId: string, previous_id: string | null, target: TemperatureTarget | null) =>
    request<void>('rooms/' + encodeURIComponent(roomId) + '/temperature-source', 'PUT', { previous_id, target }),
  query: (roomId: string, bindingId: string, entityId: string) =>
    request<{ state: 'on' | 'off' }>(roomPath(roomId) + '/' + encodeURIComponent(bindingId) + '/query',
      'POST', { entity_id: entityId }, 20000),
  light: (roomId: string, bindingId: string, entityId: string, state: 'on' | 'off') =>
    request<{ confirmed: boolean }>(roomPath(roomId) + '/' + encodeURIComponent(bindingId) + '/control',
      'POST', { entity_id: entityId, state }, 20000),
}
