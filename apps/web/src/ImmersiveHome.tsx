import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, Box, ChevronRight, Layers3, Lightbulb, PanelsTopLeft, Tags, Thermometer, X } from 'lucide-react'
import { buildingLayers } from './building'
import { allRooms, type Level } from './plan'
import type { Room } from './rooms'
import { DeviceCard, Scene, summary } from './HomeScene'
import { lightFeedback, Reading, useFloorDevices } from './RoomDevices'
import { controllableLight, litBindings, type RoomInventory } from './devices'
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
  const activeLight = useRef<HTMLDivElement>(null)
  const [highlight, setHighlight] = useState<{ entity: string }>()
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
  useEffect(() => {
    activeLight.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [highlight])
  function allowed(room: Room, data: RoomInventory) {
    return (admin || room.access === 'control') && data.access === 'control' && !data.stale
  }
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
    return data && room && (selected || data.devices.length) ? [{ room, data, canControl: allowed(room, data) }] : []
  })
  const devices = entries.flatMap(({ data }) => data.devices)
  const lights = entries.flatMap(({ room, data, canControl }) => !canControl ? [] :
    data.devices.flatMap(device => device.entities.filter(controllableLight)
      .map(item => ({ room, binding: device.binding_id, item }))))
  const panels = entries.map(({ room, data, canControl }) => {
    const other = data.devices.flatMap(device => {
      if (!canControl) return [device]
      const entities = device.entities.filter(e => !controllableLight(e))
      return entities.length ? [{ ...device, entities }] : []
    })
    other.sort((a, b) => Number(b.binding_id === focus?.binding) - Number(a.binding_id === focus?.binding))
    return { room, data, canControl, other }
  })
  const onlyLights = selected && lights.length && !panels.some(p => p.other.length)
  const temperature = entries.flatMap(({ room, data }) => data.stale ? [] :
    data.devices.flatMap(d => d.entities.filter(e => (e.unit === '°C' || e.unit === '°F') &&
      Number.isFinite(Number(e.state))).map(e => ({ room, e }))))[0]

  function visit(id: string) {
    setHighlight(undefined)
    setFloor(id)
    setFocus(undefined)
  }
  function lampAction(id: string, binding: string) {
    const data = state.data?.[id], room = rooms.get(id)
    if (!room || !data || !allowed(room, data)) return
    const lamps = data.devices.find(d => d.binding_id === binding)?.entities.filter(e => e.entity_id.startsWith('light.'))
    // Never guess which entity a multi-channel fitting should switch.
    if (lamps?.length !== 1 || !controllableLight(lamps[0])) return
    const item = lamps[0]
    return {
      entity: item.entity_id, name: item.name, feedback: lightFeedback(state.pending.get(item.entity_id)),
      toggle() {
        if (selected) setFocus({ room: id, binding })
        setHighlight({ entity: item.entity_id })
        void state.change(id, binding, item)
      },
    }
  }
  function pick(id: string, index?: number) {
    const level = owner(id)
    if (!level) return
    const binding = index === undefined ? undefined : level.rooms.find(r => r.room_id === id)?.items[index]?.binding_id
    setHighlight(undefined)
    setFloor(level.id)
    if (current || binding) setFocus({ room: id, binding: binding ?? undefined })
  }
  function back() {
    setHighlight(undefined)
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
        hideMarkers={!markers} revision={revision} lazyLoad={false} onEmpty={back} lampAction={lampAction} />
      <aside className="im-data" aria-label="家中状态" key={JSON.stringify([current?.id, selected?.room_id, focus?.binding])}>
        {selected || (current && levels.length > 1) ? <button className="im-back" onClick={back}>
          <ArrowLeft size={16} />{selected ? '返回本层' : '返回全屋'}</button> : null}
        {!selected && <div className={'im-metric' + (lights.length ? ' im-with-lights' : '')}>
          {temperature ? <><Thermometer /><strong>{temperature.e.state}<small>{temperature.e.unit}</small></strong>
            <span>{temperature.room.name}温度</span></> : <><Layers3 /><strong>{ids.length}</strong><span>个房间</span></>}
        </div>}
        {!!lights.length && <section className="im-quick" aria-label="快捷灯控">
          <div className="im-heading">
            <h2><Lightbulb size={17} />快捷灯控</h2>
            <span>{lights.filter(l => l.item.state === 'on').length} / {lights.length} 亮着</span>
          </div>
          <div className="im-switches">
            {lights.map(({ room, binding, item }) => {
              const active = highlight?.entity === item.entity_id
              // A grant or binding can change between pointerdown and click.
              // Remount the switch so a press cannot follow a reassigned light.
              return <div className="im-light" key={room.id + ':' + binding + ':' + item.entity_id} ref={active ? activeLight : undefined}
                data-lit={item.state === 'on'} data-active={active || (!highlight && binding === focus?.binding)}>
                <Reading item={item} stale={false} state={state} control roomName={selected ? undefined : room.name}
                  change={() => void state.change(room.id, binding, item)} />
              </div>
            })}
          </div>
        </section>}
        {state.warning && <p className="room-device-alert" role="alert">{state.warning}</p>}
        {!onlyLights && <div className="im-section">
          <div className="im-heading">
            <h2>{selected ? title : current ? '本层设备' : '全屋设备'}</h2>
            <span>{devices.length} 台</span>
          </div>
          {state.unreachable ? <button onClick={() => void state.read()}>设备暂不可用，点击重试</button> :
            !state.data ? <p>正在读取设备…</p> :
            !devices.length ? <p>暂无已关联的设备</p> :
            panels.map(({ room, data, canControl, other }) => {
              const info = status.get(room.id)
              const showDevices = !!selected || !!details || other.some(d => d.entities.some(e => state.pending.has(e.entity_id)))
              return <div key={room.id}>
                {!selected && info && <button className="im-row" data-tone={info.tone} onClick={() => {
                  setHighlight(undefined)
                  setFloor(owner(room.id)!.id)
                  setFocus({ room: room.id })
                }}>
                  <i /><span>{room.name}</span><small>{info.text}</small><ChevronRight size={15} />
                </button>}
                {showDevices && (data.stale || !canControl) && <p>{data.stale ? '状态过期，暂时无法控制' : '仅查看'}</p>}
                {showDevices && other.map(device =>
                  <DeviceCard key={device.binding_id} device={device} roomId={room.id} control={canControl}
                    stale={data.stale} state={state} linked={device.binding_id === focus?.binding} />)}
              </div>
            })}
        </div>}
        {!selected && !!lit.length && !lights.length && <div className="im-lit"><Lightbulb size={17} />{lit.length} 盏灯亮着</div>}
        <p className="im-hint">{selected ? '点空白处返回本层' : current ? '点房间查看设备' :
          admin ? '点模型进入对应楼层' : '仅显示授权区域，层间位置为示意'}</p>
      </aside>
    </div>
  </>
  if (details) return <main className="fp live-home immersive-home im-home">{content}</main>
  return <dialog ref={dialog} className="immersive-home" aria-label="沉浸预览"
    onCancel={e => { e.preventDefault(); close() }}>{content}</dialog>
}
