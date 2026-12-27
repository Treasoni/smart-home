import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, Box, ChevronRight, Layers3, Lightbulb, PanelsTopLeft, Tags, Thermometer, X } from 'lucide-react'
import { buildingLayers } from './building'
import { allRooms, type Level } from './plan'
import type { Room } from './rooms'
import { DeviceCard, Scene, summary } from './HomeScene'
import { useFloorDevices } from './RoomDevices'
import { litBindings } from './devices'
import './immersive.css'

type Props = {
  levels: Level[]; rooms: Map<string, Room>; names: Map<string, string>
  revision: number; admin: boolean
} & ({ close: () => void; details?: never } | { details: (floor?: string, room?: string) => void; close?: never })

function Clock() {
  const [time, setTime] = useState(() => new Date())
  useEffect(() => {
    const timer = window.setInterval(() => setTime(new Date()), 10000)
    return () => window.clearInterval(timer)
  }, [])
  return <time>{time.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })}</time>
}

// Only keep IDs in the navigation state. The room, lamp and authorization
// are resolved from the current snapshot each time the server refreshes it.
export default function ImmersiveHome({ levels, admin, revision, rooms, names, close, details }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const floors = useRef<HTMLDivElement>(null)
  const [floor, setFloor] = useState('')
  const [focus, setFocus] = useState<{ room: string; binding?: string }>()
  const [markers, setMarkers] = useState(true)
  const state = useFloorDevices(allRooms(levels).map(r => r.room_id).sort())
  useEffect(() => {
    const node = dialog.current
    if (!node) return
    node.showModal()
    return () => node.close()
  }, [])

  const owner = (id?: string) => levels.find(l => l.rooms.some(r => r.room_id === id))
  const current = levels.length === 1 ? levels[0] : owner(focus?.room) ?? levels.find(l => l.id === floor)
  useEffect(() => {
    floors.current?.querySelector('[aria-pressed=true]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [current?.id])
  const shown = current ? [current] : levels
  const selected = current?.rooms.find(r => r.room_id === focus?.room)
  const item = focus?.binding ? selected?.items.findIndex(i => i.binding_id === focus.binding) : undefined
  const ids = allRooms(shown).map(r => r.room_id)
  const lit = ids.flatMap(id => litBindings(state.data?.[id]))
  const status = new Map(ids.flatMap(id => {
    const data = state.data?.[id]
    return details || data?.devices.length ? [[id, summary(data, state.unreachable)] as const] : []
  }))
  const entries = (selected ? [selected.room_id] : ids).flatMap(id => {
    const data = state.data?.[id], room = rooms.get(id)
    return data && room && (selected || data.devices.length) ? [{ room, data }] : []
  })
  const devices = entries.flatMap(({ data }) => data.devices)
  const temperature = entries.flatMap(({ room, data }) => data.stale ? [] :
    data.devices.flatMap(d => d.entities.filter(e => (e.unit === '°C' || e.unit === '°F') &&
      Number.isFinite(Number(e.state))).map(e => ({ room, e }))))[0]

  function visit(id: string) {
    setFloor(id)
    setFocus(undefined)
  }
  function pick(id: string, index?: number) {
    const level = owner(id)
    if (!level) return
    const binding = index === undefined ? undefined : level.rooms.find(r => r.room_id === id)?.items[index]?.binding_id
    setFloor(level.id)
    if (current || binding) setFocus({ room: id, binding: binding ?? undefined })
  }
  function back() {
    if (selected) setFocus(undefined)
    else visit('')
  }
  const title = selected ? names.get(selected.room_id) : current?.name ?? '全屋'
  const content = <>
    <div className="im-bar">
      <Box size={22} />{details ? <h1>3D 家庭</h1> : <Clock />}<span className="im-divider" />
      <span className="im-title">{title}</span>
      <button aria-label="显示标记" aria-pressed={markers} title="显示或隐藏标记"
        onClick={() => setMarkers(!markers)}><Tags size={17} /><span>标记</span></button>
      {details ? <button className="im-details" onClick={() => details(current?.id, selected?.room_id)}>
        <PanelsTopLeft size={16} />详细视图
      </button> : <button aria-label="退出沉浸预览" title="退出沉浸预览" onClick={close}><X size={20} /></button>}
    </div>
    <div className="im-stage">
      {levels.length > 1 && <div ref={floors} className="im-floors" role="group" aria-label="选择楼层">
        <button aria-pressed={!current} onClick={() => visit('')}><Layers3 size={15} />全屋</button>
        {levels.map(l => <button key={l.id} aria-pressed={current === l} title={l.name}
          aria-label={'聚焦楼层 ' + l.name} onClick={() => visit(l.id)}><span>{l.name}</span></button>)}
      </div>}
      <Scene immersive layers={buildingLayers(shown, details ? 230 : 450)} structureLevels={levels} level={current ?? levels[0]} admin={admin}
        names={names} selected={selected?.room_id ?? ''} item={item} pick={pick} lit={lit} summaries={status}
        hideMarkers={!markers} revision={revision} lazyLoad={false} onEmpty={back} />
      <aside className="im-data" aria-label="家中状态" key={JSON.stringify([current?.id, selected?.room_id, focus?.binding])}>
        {selected || (current && levels.length > 1) ? <button className="im-back" onClick={back}>
          <ArrowLeft size={16} />{selected ? '返回本层' : '返回全屋'}</button> : null}
        {!selected && <div className="im-metric">
          {temperature ? <><Thermometer /><strong>{temperature.e.state}<small>{temperature.e.unit}</small></strong>
            <span>{temperature.room.name}温度</span></> : <><Layers3 /><strong>{ids.length}</strong><span>个房间</span></>}
        </div>}
        <div className="im-section">
          <div className="im-heading">
            <h2>{selected ? title : current ? '本层设备' : '全屋设备'}</h2>
            <span>{devices.length} 台</span>
          </div>
          {state.warning && <p role="alert">{state.warning}</p>}
          {state.unreachable ? <button onClick={() => void state.read()}>设备暂不可用，点击重试</button> :
            !state.data ? <p>正在读取设备…</p> :
            !devices.length ? <p>暂无已关联的设备</p> :
            entries.map(({ room, data }) => {
              const canControl = (admin || room.access === 'control') && data.access === 'control'
              const info = status.get(room.id)
              const showDevices = !!selected || !!details
              return <div key={room.id}>
                {!selected && info && <button className="im-row" data-tone={info.tone} onClick={() => {
                  setFloor(owner(room.id)!.id)
                  setFocus({ room: room.id })
                }}>
                  <i /><span>{room.name}</span><small>{info.text}</small><ChevronRight size={15} />
                </button>}
                {showDevices && (data.stale || !canControl) && <p>{data.stale ? '状态过期，暂时无法控制' : '仅查看'}</p>}
                {showDevices && [...data.devices].sort((a, b) => Number(b.binding_id === focus?.binding) -
                  Number(a.binding_id === focus?.binding)).map(device =>
                  <DeviceCard key={device.binding_id} device={device} roomId={room.id} control={canControl}
                    stale={data.stale} state={state} linked={device.binding_id === focus?.binding} />)}
              </div>
            })}
        </div>
        {!selected && !!lit.length && <div className="im-lit"><Lightbulb size={17} />{lit.length} 盏灯亮着</div>}
        <p className="im-hint">{selected ? '点空白处返回本层' : current ? '点房间或灯泡查看设备' :
          admin ? '点模型进入对应楼层' : '仅显示授权区域，层间位置为示意'}</p>
      </aside>
    </div>
  </>
  if (details) return <main className="fp live-home immersive-home im-home">{content}</main>
  return <dialog ref={dialog} className="immersive-home" aria-label="沉浸预览"
    onCancel={e => { e.preventDefault(); close() }}>{content}</dialog>
}
