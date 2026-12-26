import { useCallback, useEffect, useRef, useState } from 'react'
import { CircleAlert, Cpu, Lightbulb, LoaderCircle, RotateCw, Thermometer } from 'lucide-react'
import { devicesApi, type RoomEntity, type RoomInventory } from './devices'
import { formatState } from './ha'
import { ApiError } from './http'
import './room-devices.css'

export function Reading({ item, stale, busy, pending, control, change }: {
  item: RoomEntity; stale: boolean; busy: boolean; pending: boolean; control: boolean
  change: () => void
}) {
  const lamp = item.entity_id.startsWith('light.')
  const on = item.state === 'on'
  const Icon = lamp ? Lightbulb : item.unit === '°C' || item.unit === '°F' ? Thermometer : Cpu
  return <div className="room-reading">
    <span className={'reading-icon' + (lamp && on && !stale ? ' lit' : '')}><Icon size={18} /></span>
    <span className="reading-name">{item.name}</span>
    <span className="reading-value">{formatState(item)}</span>
    {control && item.can_control && !stale && <button role="switch" aria-label={item.name}
      className="light-switch" aria-checked={on} aria-busy={pending} disabled={busy} onClick={change}>
      <span>{pending && <LoaderCircle size={15} className="rotating" />}</span>
    </button>}
  </div>
}

export function useRoomDevices(roomId: string, control: boolean, interval = 2000) {
  const state = useInventory(roomId, true, interval)
  return { ...state, data: state.data?.[roomId],
    change: async (binding: string, item: RoomEntity) => {
      if (control) await state.change(roomId, binding, item)
    } }
}

export function useFloorDevices(ids: string[]) {
  const query = new URLSearchParams(ids.map(id => ['room_id', id])).toString()
  return useInventory(query, false, 2000)
}

function useInventory(scope: string, single: boolean, interval: number) {
  const [data, setData] = useState<Record<string, RoomInventory>>()
  const [unreachable, setUnreachable] = useState(false)
  const [pending, setPending] = useState('')
  const [warning, setWarning] = useState('')
  const awaiting = useRef<{ roomId: string; bindingId: string; entityId: string; state: string } | null>(null)
  const sequence = useRef(0)
  const timer = useRef<number | undefined>(undefined)
  const alive = useRef(false)

  const read = useCallback(async () => {
    if (document.hidden || !alive.current || !scope) return
    window.clearTimeout(timer.current)
    const id = ++sequence.current
    try {
      const next = single ? { [scope]: await devicesApi.inRoom(scope) } : await devicesApi.overview(scope)
      if (id !== sequence.current || document.hidden) return
      const expected = awaiting.current
      if (expected) {
        const current = next[expected.roomId]
        const item = current?.devices.find(d => d.binding_id === expected.bindingId)?.entities
          .find(e => e.entity_id === expected.entityId)
        if (!item || (!current.stale && item.state === expected.state)) {
          setWarning('')
          awaiting.current = null
        }
      }
      setData(next)
      setUnreachable(false)
    } catch {
      if (id !== sequence.current) return
      // Never retain device data after access loss or a failed local request.
      setData(undefined)
      setWarning('')
      setUnreachable(true)
    } finally {
      // A slow read must finish before the next poll supersedes it.
      if (id === sequence.current && alive.current && !document.hidden) {
        timer.current = window.setTimeout(read, interval)
      }
    }
  }, [scope, single, interval])

  useEffect(() => {
    alive.current = true
    setData(undefined)
    function visibility() {
      if (document.hidden) {
        ++sequence.current
        window.clearTimeout(timer.current)
        setData(undefined)
        setWarning('')
      } else void read()
    }
    void read()
    document.addEventListener('visibilitychange', visibility)
    window.addEventListener('focus', read)
    return () => {
      alive.current = false
      ++sequence.current
      window.clearTimeout(timer.current)
      document.removeEventListener('visibilitychange', visibility)
      window.removeEventListener('focus', read)
    }
  }, [read])

  async function change(roomId: string, bindingId: string, item: RoomEntity) {
    const room = data?.[roomId]
    if (pending || room?.access !== 'control' || !item.can_control || room.stale || document.hidden) return
    const state = item.state === 'on' ? 'off' : 'on'
    awaiting.current = { roomId, bindingId, entityId: item.entity_id, state }
    setPending(item.entity_id)
    setWarning('')
    try {
      const result = await devicesApi.light(roomId, bindingId, item.entity_id, state)
      if (result.confirmed) awaiting.current = null
      if (alive.current && !result.confirmed) setWarning('尚未确认灯光变化，请核对实际状态。')
    } catch (error) {
      if (!alive.current) return
      if (error instanceof ApiError && [401, 403, 404].includes(error.status)) setData(undefined)
      setWarning(error instanceof ApiError && error.status ? error.message : '操作结果未知，请核对实际状态。')
    } finally {
      // Only the current, permission-filtered room response may update the switch.
      await read()
      if (alive.current) setPending('')
    }
  }

  return { data, pending, warning, unreachable, read, change }
}

export function RoomDevices({ roomId, control, manage }: {
  roomId: string; control: boolean; manage?: () => void
}) {
  const { data, pending, warning, unreachable, read, change } = useRoomDevices(roomId, control)
  return <section className="room-devices" aria-label="房间设备">
    <div className="room-devices-head">
      <h3>房间设备{data && <span>{data.devices.length}</span>}</h3>
      {manage && <button onClick={manage}>管理绑定</button>}
    </div>
    {unreachable ? <div className="room-device-alert" role="alert">
      暂时无法读取房间设备<button onClick={() => void read()}><RotateCw size={14} />重试</button>
    </div> : !data ? <p className="empty-devices">正在读取设备…</p> : <>
      {!data.devices.length && <p className="empty-devices">暂无可显示的设备</p>}
      {data.stale && <p className="room-device-alert" role="alert">
        <CircleAlert size={16} />仅显示上次同步的状态，暂时无法控制。
      </p>}
      {warning && <p className="room-device-alert" role="alert">{warning}</p>}
      {data.devices.map(device => <div key={device.binding_id} className="room-device">
        {(device.entities.length > 1 || device.name !== device.entities[0]?.name) && <h4>{device.name}</h4>}
        {device.entities.map(item => <Reading key={item.entity_id} item={item} stale={data.stale}
          control={control && data.access === 'control'} busy={!!pending} pending={item.entity_id === pending}
          change={() => void change(device.binding_id, item)} />)}
      </div>)}
      {data.last_sync && <p className="device-sync-note">上次同步 {new Date(data.last_sync).toLocaleString('zh-CN', { hour12: false })}</p>}
    </>}
  </section>
}
