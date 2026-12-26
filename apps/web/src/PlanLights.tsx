import { useEffect } from 'react'
import { Reading, useRoomDevices } from './RoomDevices'
import type { Item, PlanRoom } from './plan'

// Only subscribe to rooms with linked lights or a lamp currently being configured.
export default function PlanLights({ room, lamp, update, illuminate }: {
  room: PlanRoom; lamp?: Item; update: (item: Item) => void
  illuminate: (id: string, lights: string[]) => void
}) {
  const { room_id: id } = room
  const { data, pending, warning, unreachable, change } = useRoomDevices(id, true, lamp ? 2000 : 10000)
  useEffect(() => {
    const on = !data?.stale && data?.devices.filter(d =>
      d.entities.some(e => e.entity_id.startsWith('light.') && e.state === 'on')).map(d => d.binding_id)
    illuminate(id, on || [])
    return () => illuminate(id, [])
  }, [data, id, illuminate])

  if (!lamp) return null
  const devices = data?.devices.filter(d => d.entities.some(e => e.entity_id.startsWith('light.'))) ?? []
  const linked = devices.find(d => d.binding_id === lamp.binding_id)
  return <div className="fp-lights">
    <label>关联房间灯具
      <select aria-label="关联房间灯具" value={lamp.binding_id ?? ''} disabled={!!pending}
        onChange={e => update({ ...lamp, binding_id: e.target.value || null })}>
        <option value="">仅展示模型</option>
        {lamp.binding_id && !linked && <option value={lamp.binding_id}>已关联 · 暂无状态</option>}
        {devices.map(d => <option key={d.binding_id} value={d.binding_id}
          disabled={room.items.some(i => i !== lamp && i.binding_id === d.binding_id)}>{d.name}</option>)}
      </select>
    </label>
    {unreachable ? <span>设备状态暂不可用</span> : data?.stale ? <span>设备离线，暂停控制</span> :
      data && !devices.length && <span>可在设备中心为此房间绑定灯具</span>}
    {linked?.entities.filter(e => e.entity_id.startsWith('light.')).map(e =>
      <Reading key={e.entity_id} item={e} stale={!!data?.stale} busy={!!pending} pending={pending === e.entity_id}
        control={data?.access === 'control'} change={() => void change(linked.binding_id, e)} />)}
    {warning && <span role="alert">{warning}</span>}
  </div>
}
