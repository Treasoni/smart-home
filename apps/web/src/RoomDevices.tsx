import { useCallback, useEffect, useRef, useState } from 'react'
import { CircleAlert, Cpu, Lightbulb, LoaderCircle, RotateCw, Thermometer } from 'lucide-react'
import { controllableLight, devicesApi, type RoomEntity, type RoomInventory } from './devices'
import { useTap } from './useTap'
import { formatState } from './ha'
import { ApiError } from './http'
import './room-devices.css'

type Operation = {
  roomId: string; bindingId: string; target: 'on' | 'off'
  phase: 'sending' | 'checking' | 'unknown' | 'query'
}

export function lightFeedback(op?: Operation) {
  if (!op) return ''
  if (op.phase === 'unknown') return '状态待确认'
  if (op.phase === 'query') return '查询中'
  return op.target === 'on' ? '开启中' : '关闭中'
}

export function Reading({ item, stale, state, control, change, roomName }: {
  item: RoomEntity; stale: boolean; control: boolean; roomName?: string
  state: Pick<ReturnType<typeof useInventory>, 'pending' | 'query'>; change: () => void
}) {
  const tap = useTap()
  const lamp = item.entity_id.startsWith('light.')
  const on = item.state === 'on'
  const enabled = control && !stale && controllableLight(item)
  const op = state.pending.get(item.entity_id)
  const unknown = op?.phase === 'unknown'
  const Icon = lamp ? Lightbulb : item.unit === '°C' || item.unit === '°F' ? Thermometer : Cpu
  return <div className={'room-reading' + (unknown ? ' reading-unknown' : '')}>
    <span className={'reading-icon' + (lamp && on && !stale ? ' lit' : '')}><Icon size={18} /></span>
    <span className="reading-name">{roomName && <small>{roomName}</small>}{item.name}</span>
    <span className="reading-value" aria-live={lamp ? 'polite' : undefined}>{lightFeedback(op) || formatState(item)}</span>
    {enabled && <button role="switch" aria-label={item.name}
      className="light-switch" aria-checked={on} aria-busy={!!op && !unknown} disabled={!!op}
      {...tap(item.entity_id + ':' + item.state, change)}>
      <span>{op && !unknown && <LoaderCircle size={15} className="rotating" />}</span>
    </button>}
    {unknown && <button className="reading-query" title="读取最近同步的状态，不重发指令"
      onClick={() => state.query(item.entity_id)}><RotateCw size={15} />查询状态</button>}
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
  // Both the scene and panel can activate one entity before React repaints.
  const operations = useRef(new Map<string, Operation>())
  const [pending, setPending] = useState(new Map<string, Operation>())
  const [warning, setWarning] = useState('')
  const sequence = useRef(0)
  const timer = useRef<number | undefined>(undefined)
  const alive = useRef(false)
  const publish = useCallback(() => {
    setPending(new Map(Array.from(operations.current, ([id, op]) => [id, { ...op }])))
  }, [])

  const read = useCallback(async () => {
    if (document.hidden || !alive.current || !scope) return
    window.clearTimeout(timer.current)
    const id = ++sequence.current
    try {
      const next = single ? { [scope]: await devicesApi.inRoom(scope) } : await devicesApi.overview(scope)
      if (id !== sequence.current || document.hidden) return
      for (const [entity, op] of operations.current) {
        const room = next[op.roomId]
        const item = room?.devices.find(d => d.binding_id === op.bindingId)?.entities.find(e => e.entity_id === entity)
        if (!item || room.access !== 'control') {
          operations.current.delete(entity)
        } else if (op.phase !== 'sending') {
          // Only a fresh, permission-filtered snapshot can settle a change.
          // An explicit query accepts the actual value even when it differs.
          if (!room.stale && controllableLight(item) && (op.target === item.state || op.phase === 'query')) {
            operations.current.delete(entity)
          } else op.phase = 'unknown'
        }
      }
      publish()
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
  }, [scope, single, interval, publish])

  useEffect(() => {
    alive.current = true
    setData(undefined)
    setWarning('')
    setPending(new Map())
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
      operations.current.clear()
      ++sequence.current
      window.clearTimeout(timer.current)
      document.removeEventListener('visibilitychange', visibility)
      window.removeEventListener('focus', read)
    }
  }, [read])

  function query(entity: string) {
    const op = operations.current.get(entity)
    if (op?.phase !== 'unknown') return
    op.phase = 'query'
    publish()
    void read()
  }

  async function change(roomId: string, bindingId: string, item: RoomEntity) {
    const room = data?.[roomId]
    const entity = item.entity_id
    if (!alive.current || document.hidden || operations.current.has(entity) || room?.access !== 'control' ||
        room.stale || !controllableLight(item) || !room.devices.some(d => d.binding_id === bindingId && d.entities.includes(item))) return
    const op: Operation = { roomId, bindingId, target: item.state === 'on' ? 'off' : 'on', phase: 'sending' }
    operations.current.set(entity, op)
    publish()
    setWarning('')
    try {
      const result = await devicesApi.light(roomId, bindingId, entity, op.target)
      if (operations.current.get(entity) !== op) return
      op.phase = result.confirmed ? 'checking' : 'unknown'
    } catch (error) {
      if (operations.current.get(entity) !== op) return
      if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 408) {
        operations.current.delete(entity)
        setData(undefined)
        setWarning(error.message)
      } else op.phase = 'unknown'
    }
    if (!alive.current) return
    publish()
    await read()
  }

  return { data, pending, warning, unreachable, read, change, query }
}

export function RoomDevices({ roomId, control, manage }: {
  roomId: string; control: boolean; manage?: () => void
}) {
  const state = useRoomDevices(roomId, control)
  const { data, warning, unreachable, read, change } = state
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
          control={control && data.access === 'control'} state={state}
          change={() => void change(device.binding_id, item)} />)}
      </div>)}
      {data.last_sync && <p className="device-sync-note">上次同步 {new Date(data.last_sync).toLocaleString('zh-CN', { hour12: false })}</p>}
    </>}
  </section>
}
