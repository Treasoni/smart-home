import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, Box, ChevronRight, Layers3, Lightbulb, MapPin, PanelsTopLeft, Star, Tags, Thermometer, X } from 'lucide-react'
import { Clock, DemoGuide, DemoScene } from './DemoHome'
import { buildingLayers } from './building'
import { allRooms, type Level } from './plan'
import type { Room } from './rooms'
import type { Placement, Spot, Surface } from './devicePosition'
import PlacementPanel, { type Setup } from './PlacementPanel'
import { describePoint, DeviceCard, Scene, summary } from './HomeScene'
import { lightFeedback, Reading, useFloorDevices } from './RoomDevices'
import { RoomTemperature } from './RoomTemperature'
import { controllableLight, deviceCount, lightCounts, litBindings, roomTemperature, type RoomInventory } from './devices'
import './immersive.css'

type Props = {
  setup?: Setup
  levels: Level[]; rooms: Map<string, Room>; names: Map<string, string>
  revision: number; admin: boolean; userId?: string; design?: (id?: string, trace?: boolean) => void
} & ({ close: () => void; details?: never } | { details: (floor?: string, room?: string) => void; close?: never })

// Member floor aliases can change. Locate the saved floor from a room
// that the current user still has permission to see.
function favoriteFloor(levels: Level[], key: string) {
  let room = ''
  try { room = localStorage.getItem(key) ?? '' } catch { /* Private browsing may disable storage. */ }
  return levels.find(l => l.rooms.some(r => r.room_id === room)) ??
    levels.find(l => l.elevation === 0) ?? levels[0]
}

// Only keep IDs in the navigation state. The room, lamp and authorization
// are resolved from the current snapshot each time the server refreshes it.
export default function ImmersiveHome({ levels, admin, revision, rooms, names, close, details, design, userId, setup }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const floors = useRef<HTMLDivElement>(null)
  const activeLight = useRef<HTMLDivElement>(null)
  const [highlight, setHighlight] = useState<{ entity: string }>()
  const key = 'smart-home:primary-floor:' + userId
  const [favorite, setFavorite] = useState(() => favoriteFloor(levels, key)?.id)
  const [floor, setFloor] = useState(() => details && levels.length > 1 ? favorite : '')
  const [preferenceError, setPreferenceError] = useState(false)
  const [focus, setFocus] = useState<{ room: string; binding?: string }>()
  const [markers, setMarkers] = useState(true)
  const [placing, setPlacing] = useState(false)
  const [locked, setLocked] = useState(false)
  const [anchor, setAnchor] = useState<Surface>('ceiling')
  const [spot, setSpot] = useState<Spot>()
  const [modelNames, setModelNames] = useState(new Map<string, string>())
  const [hint, setHint] = useState('')
  const placement: Placement | undefined = placing && setup && levels.length ? {
    anchor, locked, spot, onModelNames: setModelNames, pick: next => { setSpot(next); setHint('') },
  } : undefined
  // Inventory follows room permissions. The plan only defines where to draw
  // markers and which rooms belong in a focused floor.
  const state = useFloorDevices([...rooms.keys()].sort())
  const placed = new Set(allRooms(levels).map(r => r.room_id))
  const unplaced = [...rooms.keys()].filter(id => !placed.has(id))
  const chooseFloor = levels.length > 1 || (levels.length === 1 && unplaced.length > 0)
  useEffect(() => {
    const node = dialog.current
    if (!node) return
    node.showModal()
    return () => node.close()
  }, [])

  const owner = (id?: string) => levels.find(l => l.rooms.some(r => r.room_id === id))
  const current = chooseFloor ? owner(focus?.room) ?? levels.find(l => l.id === floor) ??
    (placement ? levels[0] : undefined) : levels[0]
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
  const drawn = allRooms(shown).map(r => r.room_id).filter(id => rooms.has(id))
  const ids = current ? drawn : [...drawn, ...unplaced]
  const selected = focus && ids.includes(focus.room) ? rooms.get(focus.room) : undefined
  const layout = current?.rooms.find(r => r.room_id === selected?.id)
  const item = focus?.binding ? layout?.items.findIndex(i => i.binding_id === focus.binding) : undefined
  const lit = drawn.flatMap(id => litBindings(state.data?.[id]))
  const status = new Map(ids.flatMap(id => {
    const data = state.data?.[id]
    return details || data?.devices.length || data?.temperature_source ? [[id, summary(data, state.unreachable, state.pending)] as const] : []
  }))
  const entries = (selected ? [selected.id] : ids).flatMap(id => {
    const data = state.data?.[id], room = rooms.get(id)
    return data && room && (selected || details || data.devices.length || data.temperature_source)
      ? [{ room, data, canControl: allowed(room, data) }] : []
  })
  const devices = entries.flatMap(({ data }) => data.devices)
  const counts = lightCounts(entries.map(entry => entry.data), state.pending)
  const lights = entries.flatMap(({ room, data, canControl }) => !canControl ? [] :
    data.devices.flatMap(device => device.entities.filter(controllableLight)
      .map(item => ({ room, binding: device.binding_id, item }))))
  const waiting = lights.filter(({ item }) => state.pending.has(item.entity_id)).length
  const panels = entries.map(({ room, data, canControl }) => {
    const other = data.devices.flatMap(device => {
      if (!canControl) return [device]
      const entities = device.entities.filter(e => !controllableLight(e))
      return entities.length ? [{ ...device, entities }] : []
    })
    other.sort((a, b) => Number(b.binding_id === focus?.binding) - Number(a.binding_id === focus?.binding))
    return { room, data, canControl, other }
  })
  const temperatureRoom = entries.find(entry => entry.data.temperature_source)
  const temperature = temperatureRoom && roomTemperature(temperatureRoom.data)
  const onlyLights = selected && lights.length && !temperatureRoom && !panels.some(p => p.other.length)

  function visit(id: string) {
    if (locked) return
    setSpot(undefined)
    setHint('')
    setHighlight(undefined)
    setFloor(id)
    setFocus(undefined)
  }
  function lampAction(id: string, binding: string) {
    if (placement) return
    const data = state.data?.[id], room = rooms.get(id)
    if (!room || !data || !allowed(room, data)) return
    const lamps = data.devices.find(d => d.binding_id === binding)?.entities.filter(e => e.entity_id.startsWith('light.'))
    // Never guess which entity a multi-channel fitting should switch.
    if (lamps?.length !== 1 || !controllableLight(lamps[0])) return
    const item = lamps[0]
    const op = state.pending.get(item.entity_id)
    return {
      entity: item.entity_id, name: item.name, feedback: lightFeedback(op), uncertain: op?.phase === 'unknown',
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
    const room = level.rooms.find(r => r.room_id === id)
    const binding = index === undefined ? undefined : room?.items[index]?.binding_id ??
      room?.points?.find(p => p.item === index)?.binding_id
    setHighlight(undefined)
    setFloor(level.id)
    if (current || levels.length === 1 || binding) setFocus({ room: id, binding: binding ?? undefined })
  }
  function pointDisplay(id: string, binding: string) {
    return describePoint(state.data?.[id], binding, () => {
      setFloor(owner(id)?.id ?? '')
      setFocus({ room: id, binding })
      setHighlight(undefined)
    })
  }
  function togglePlacement() {
    if (!setup || locked || !levels.length) return
    visit(current?.id ?? levels.find(l => l.id === favorite)?.id ?? levels[0].id)
    setPlacing(!placing)
    if (placing) { setMarkers(true); void state.read() }
  }
  function back() {
    setHighlight(undefined)
    if (selected) setFocus(undefined)
    else visit('')
  }
  const title = selected?.name ?? current?.name ?? '全屋'
  const content = <>
    <div className="im-bar">
      <Box size={22} />{details && <h1>3D 家庭</h1>}<Clock /><span className="im-divider" />
      <span className="im-title">{title}</span>
      {!placement && details && levels.length > 1 && current && !selected && <button className="im-fav"
        aria-label={favorite === current.id ? '常用层' : '设为常用层'} title={favorite === current.id ? '登录后默认显示这一层' : '设为常用层'}
        aria-pressed={favorite === current.id} onClick={() => {
          try {
            localStorage.setItem(key, current.rooms[0].room_id)
            setFavorite(current.id)
            setPreferenceError(false)
          } catch { setPreferenceError(true) }
        }}><Star size={16} fill={favorite === current.id ? 'currentColor' : 'none'} />
        <span>{favorite === current.id ? '常用层' : '设为常用层'}</span></button>}
      {setup && !!levels.length && <button className="im-place" disabled={locked} onClick={togglePlacement} aria-pressed={!!placement}>
        <MapPin size={16} />{placement ? '完成布置' : '布置设备'}</button>}
      {!placement && !!levels.length && <button aria-label="显示标记" aria-pressed={markers} title="显示或隐藏标记"
        onClick={() => setMarkers(!markers)}><Tags size={17} /><span>标记</span></button>}
      {details ? !placement && !!levels.length && <button className="im-details" aria-label="详细视图" onClick={() => details(current?.id, selected?.id)}>
        <PanelsTopLeft size={16} /><span>详细视图</span>
      </button> : <button aria-label="退出沉浸预览" title="退出沉浸预览" onClick={close}><X size={20} /></button>}
    </div>
    <div className="im-stage">
      {chooseFloor && <div ref={floors} className="im-floors" role="group" aria-label="选择楼层">
        {!placement && <button aria-pressed={!current} onClick={() => visit('')}><Layers3 size={15} />全屋</button>}
        {levels.map(l => <button key={l.id} disabled={locked} aria-pressed={current === l} title={l.name}
          aria-label={'聚焦楼层 ' + l.name} onClick={() => visit(l.id)}><span>{l.name}</span></button>)}
      </div>}
      {levels.length ? <Scene immersive focusRoom={!!details} layers={buildingLayers(shown, details ? 230 : 450)} structureLevels={levels} level={current ?? levels[0]} admin={admin}
        names={names} selected={layout?.room_id ?? ''} item={item} pick={pick} lit={lit} summaries={status}
        hideMarkers={!markers && !placement} revision={revision} lazyLoad={false} onEmpty={back} lampAction={lampAction}
        pointDisplay={pointDisplay} placement={placement && { ...placement, pick(next) {
          if (next) placement.pick(next)
          else setHint(anchor === 'model' ? '没有选中家具，请点模型或按房间选择。' : '请点在户型轮廓内。')
        } }} /> :
        design ? <DemoScene /> : <section className="im-no-plan">
          <h2>暂无可查看的户型</h2>
          <p>在全屋列表中查看房间和设备。有控制权限的灯可以直接开关。</p>
        </section>}
      {placement && current && setup ? <PlacementPanel level={current} placement={placement} names={names} modelNames={modelNames}
        inventories={state.data}
        setup={{ ...setup, update(next) { setup.update(next); void state.read() } }}
        busy={setLocked} hint={hint} setAnchor={surface => { setAnchor(surface); setSpot(undefined); setHint('') }} /> :
      <aside className="im-data" aria-label="家中状态" key={JSON.stringify([current?.id, selected?.id, focus?.binding])}>
        {preferenceError && <p role="alert">浏览器不允许保存常用层，请开启本地存储。</p>}
        {!levels.length && design && <>
          <DemoGuide design={design} />
          {!!devices.length && <h2 className="im-actual">我家的设备 · 下方开关可控制真实家电</h2>}
        </>}
        {selected || (current && chooseFloor) ? <button className="im-back" onClick={back}>
          <ArrowLeft size={16} />{selected && current ? '返回本层' : '返回全屋'}</button> : null}
        {!selected && <div className={'im-metric' + (lights.length ? ' im-with-lights' : '')}>
          {temperatureRoom ? <><Thermometer />{temperature &&
            <strong>{temperature.state}<small>{temperature.unit}</small></strong>}
            <span>{temperatureRoom.room.name}室温{!temperature && '暂不可用'}</span></> :
            <><Layers3 /><strong>{ids.length}</strong><span>个房间</span></>}
        </div>}
        {!!lights.length && <section className="im-quick" aria-label="快捷灯控">
          <div className="im-heading">
            <h2><Lightbulb size={17} />快捷灯控</h2>
            <span>{counts.total > lights.length && '可控灯 '}{waiting ? waiting + ' 盏待确认' :
              lights.filter(l => l.item.state === 'on').length + ' / ' + lights.length + ' 亮着'}</span>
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
            {state.data && <span>{deviceCount(devices, true)}</span>}
          </div>
          {counts.total > lights.length && <div className="im-lit" data-lit={!!counts.on}><Lightbulb size={17} />
            {[counts.waiting ? counts.waiting + ' 盏待确认' : counts.total > counts.unknown ? counts.on + ' 盏灯亮着' : '',
              counts.unknown ? counts.unknown + ' 盏状态未知' : ''].filter(Boolean).join(' · ')}
          </div>}
          {state.unreachable ? <button onClick={() => void state.read()}>设备暂不可用，点击重试</button> :
            !state.data ? <p>正在读取设备…</p> :
            !devices.length && !temperatureRoom && (selected || !panels.length) ? <p>暂无已关联的设备</p> :
            panels.map(({ room, data, canControl, other }) => {
              const info = status.get(room.id)
              const showDevices = !!selected || !!details || other.some(d => d.entities.some(e => state.pending.has(e.entity_id)))
              return <div key={room.id}>
                {!selected && info && <button className="im-row" data-tone={info.tone} onClick={() => {
                  setHighlight(undefined)
                  setFloor(owner(room.id)?.id ?? '')
                  setFocus({ room: room.id })
                }}>
                  <i /><span>{room.name}{!!levels.length && !placed.has(room.id) && <em>未布置</em>}</span>
                  <small>{info.text}</small><ChevronRight size={15} />
                </button>}
                {selected && <RoomTemperature roomId={room.id} data={data} admin={admin} read={state.read} />}
                {showDevices && (data.stale || !canControl) && <p>{data.stale ? '状态过期，暂时无法控制' : '仅查看'}</p>}
                {showDevices && other.map(device =>
                  <DeviceCard key={device.binding_id} device={device} roomId={room.id} control={canControl}
                    stale={data.stale} state={state} linked={device.binding_id === focus?.binding} />)}
              </div>
            })}
        </div>}
        {!levels.length || (selected && !layout) ? null : <p className="im-hint">{selected ? '点空白处返回本层' : current ? '点房间查看设备' :
          admin ? '点模型进入对应楼层' : '仅显示授权区域，层间位置为示意'}</p>}
      </aside>}
    </div>
  </>
  if (details) return <main className="fp live-home immersive-home im-home">{content}</main>
  return <dialog ref={dialog} className="immersive-home" aria-label="沉浸预览"
    onCancel={e => { e.preventDefault(); close() }}>{content}</dialog>
}
