import { useEffect } from 'react'
import { Reading, useRoomDevices } from './RoomDevices'
import type { Item, PlanRoom } from './plan'
import { litBindings } from './devices'

// Only subscribe to rooms with linked lights or a lamp currently being configured.
export default function PlanLights({ room, lamp, update, illuminate, identify }: {
  room: PlanRoom; lamp?: Item; update: (item: Item) => void
  illuminate: (id: string, lights: string[]) => void
  identify: (id: string, label: string) => void
}) {
  const { room_id: id } = room
  const state = useRoomDevices(id, true, lamp ? 2000 : 10000)
  const { data, pending, warning, unreachable } = state
  useEffect(() => {
    for (const device of data?.devices ?? []) {
      identify(device.binding_id, device.name + ' · ' + device.entities.map(e => e.entity_id).join('、'))
    }
    illuminate(id, litBindings(data))
    return () => illuminate(id, [])
  }, [data, id, illuminate, identify])

  if (!lamp) return null
  const devices = data?.devices.filter(d => d.entities.some(e => e.entity_id.startsWith('light.'))) ?? []
  const linked = devices.find(d => d.binding_id === lamp.binding_id)
  return <div className="fp-lights">
    <label>关联房间灯具
      <select aria-label="关联房间灯具" value={lamp.binding_id ?? ''} disabled={pending.size > 0}
        onChange={e => update({ ...lamp, binding_id: e.target.value || null })}>
        <option value="">仅展示模型</option>
        {lamp.binding_id && !linked && <option value={lamp.binding_id}>已关联 · 暂无状态</option>}
        {devices.map(d => <option key={d.binding_id} value={d.binding_id}
          disabled={room.items.some(i => i !== lamp && i.binding_id === d.binding_id) ||
            room.points?.some(p => p.binding_id === d.binding_id) ||
            (d.binding_id !== lamp.binding_id && d.entities.filter(e => e.entity_id.startsWith('light.')).length > 1)}>
            {d.name}{d.entities.filter(e => e.entity_id.startsWith('light.')).length > 1 ? ' · 请在 3D 家庭按实体布置' :
              room.points?.some(p => p.binding_id === d.binding_id) ? ' · 已布置' : ''}</option>)}
      </select>
    </label>
    {unreachable ? <span>设备状态暂不可用</span> : data?.stale ? <span>设备离线，暂停控制</span> :
      data && !devices.length && <span>可在设备中心为此房间绑定灯具</span>}
    {linked && <small>编辑时仅显示灯态，回到 3D 家庭后可控制。</small>}
    {linked?.entities.filter(e => e.entity_id.startsWith('light.')).map(e =>
      <Reading key={linked.binding_id + ':' + e.entity_id} item={e} stale={!!data?.stale} state={state}
        control={false} change={() => {}} />)}
    {warning && <span role="alert">{warning}</span>}
  </div>
}
