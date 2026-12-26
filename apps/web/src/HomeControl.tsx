import { Component, lazy, Suspense, useEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowLeft, ArrowRight, Box, Check, Cpu, LampFloor, Layers3, Lightbulb, Link2, PanelsTopLeft, Plus, RotateCw, X } from 'lucide-react'
import { ApiError, request } from './http'
import { preset } from './furniture'
import { allRooms, example, findSpace, ground, placeItem, planApi, replaceRoom, validate,
  type Level, type LoadedPlan, type PlanRoom } from './plan'
import type { Room } from './rooms'
import { Reading, useFloorDevices } from './RoomDevices'
import { litBindings, type RoomInventory } from './devices'
import { useCustomModels } from './customModels'
import { useTextures } from './textures'
import { presetLighting } from './LightingControls'
import './floor-plan.css'
import './home-control.css'

const Preview = lazy(() => import('./PlanPreview'))
const daylight = presetLighting('day')
const noop = () => {}
type Props = {
  rooms: Room[]; admin: boolean; status: 'pending' | 'online' | 'offline'
  startRoom: string; create: () => void; design: (id?: string) => void; devices: () => void; refresh: () => void
}
type Focus = { id: string; item?: number; model?: string }

class SceneBoundary extends Component<{ children: ReactNode }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    if (!this.state.failed) return this.props.children
    return <div className="fp-empty" role="alert">3D 视图暂时无法加载，仍可使用房间设备列表。</div>
  }
}

// The API rebases each authorized floor. Never fetch an administrator's plan for a member.
async function visiblePlan(): Promise<LoadedPlan> {
  const { levels } = await request<{ levels: Level[] }>('floor-plan/visible')
  return { revision: 0, levels: levels.length ? levels : [ground] }
}

export default function HomeControl(props: Props) {
  const { rooms, admin, status, create, refresh } = props
  const [focus, setFocus] = useState<Focus>({ id: props.startRoom })
  const [levelId, setLevelId] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState<{ scope: string; plan?: LoadedPlan }>()
  const [building, setBuilding] = useState(false)
  const scope = admin ? 'building' : rooms.map(r => r.id).sort().join(',')
  const plan = result?.scope === scope ? result?.plan : undefined
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState('')
  const [warning, setWarning] = useState('')
  const [conflict, setConflict] = useState(false)

  useEffect(() => {
    let closed = false
    let timer: number
    setResult(undefined)
    if (!scope) return
    async function load(id: string) {
      try {
        const next = admin ? await planApi.load() : await visiblePlan()
        if (closed || (!admin && document.hidden)) return
        setResult({ scope: id, plan: next })
      } catch {
        if (!closed) setResult({ scope: id })
      }
      if (!closed && !admin) timer = window.setTimeout(() => void load(id), 10000)
    }
    void load(scope)
    return () => { closed = true; window.clearTimeout(timer) }
  }, [scope, admin, attempt])

  const names = new Map(rooms.map(r => [r.id, r.name]))
  const levels = plan?.levels ?? []
  const level = levels.find(l => l.id === levelId) ??
    levels.find(l => l.rooms.some(r => r.room_id === focus.id)) ??
    levels.find(l => l.id === ground.id && l.rooms.length) ?? levels.find(l => l.rooms.length) ?? levels[0]
  const placed = new Set(allRooms(levels).map(r => r.room_id))
  const available = rooms.filter(r => !placed.has(r.id))
  const whole = building && levels.length > 1
  const shown = whole ? [...levels].reverse() : level ? [level] : []
  const byId = new Map(rooms.map(r => [r.id, r]))
  const drawn = allRooms(shown).flatMap(r => byId.get(r.room_id) ?? [])
  const choices = [...drawn, ...available]
  const room = choices.find(r => r.id === focus.id) ?? (!drawn.length && !whole ? available[0] : undefined)
  const layout = level?.rooms.find(r => r.room_id === room?.id)
  const item = room?.id === focus.id && focus.item !== undefined &&
    (admin || focus.model === JSON.stringify(layout?.items[focus.item])) ? focus.item : undefined
  useEffect(() => {
    if (props.startRoom) select(props.startRoom)
  }, [props.startRoom])

  function select(id: string, item?: number) {
    if (saving) return
    const owner = levels.find(l => l.rooms.some(r => r.room_id === id))
    if (owner) setLevelId(owner.id)
    if (id) setBuilding(false)
    const picked = item === undefined ? undefined : owner?.rooms.find(r => r.room_id === id)?.items[item]
    setFocus({ id, item, model: admin ? undefined : JSON.stringify(picked) })
    setMessage('')
    if (!conflict) setWarning('')
  }
  function visit(next?: Level) {
    if (saving) return
    setBuilding(!next)
    if (next) setLevelId(next.id)
    select('')
  }
  function reload() {
    setConflict(false)
    setWarning('')
    setMessage('')
    setFocus({ id: room?.id ?? '' })
    setAttempt(n => n + 1)
    refresh()
  }
  async function save(next: PlanRoom | undefined, index?: number) {
    if (!admin || !plan || !level || !room || saving || conflict) return
    if (!next) return setWarning('没有足够的空位，请到户型设计中调整布局。')
    const updated = layout ? replaceRoom(level.rooms, next) : [...level.rooms, next]
    const issue = validate(updated, level.rooms)
    if (issue) return setWarning(issue)
    const levels = plan.levels.map(l => l === level ? { ...l, rooms: updated } : l)
    setSaving(true)
    setWarning('')
    setMessage('')
    try {
      const saved = await planApi.save(plan, levels)
      setResult({ scope: 'building', plan: { ...plan, levels, revision: saved.revision } })
      setLevelId(level.id)
      setFocus({ id: room.id, item: index })
      setMessage(layout ? '已关联灯具，点击开关即可控制。' : '布局已保存，点灯泡即可关联设备。')
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        setConflict(true)
        setWarning('户型已在其他位置修改，请重新加载后再试')
      } else setWarning(error instanceof ApiError ? error.message : '保存未完成，请重新加载后确认。')
    } finally { setSaving(false) }
  }
  const waiting = status === 'pending' || (scope && result?.scope !== scope)
  const failed = status === 'offline' || (scope && !waiting && !plan)
  return <main className="container fp live-home">
    <div className="live-heading">
      <div><h1>3D 家庭</h1><p>{drawn.length ? '点房间查看设备，点灯泡找到对应开关。' : '先布置房间，再从模型查看设备。'}</p></div>
      {admin && <div className="live-actions">
        <button className="secondary" onClick={() => props.design(room?.id)}><PanelsTopLeft />编辑户型</button>
        <button className="secondary" onClick={props.devices}><Cpu />管理设备</button>
      </div>}
    </div>
    {waiting ? <p role="status">正在打开房间…</p> : failed ?
      <div className="fp-error" role="alert">暂时无法打开房间，请检查本地连接。
        <button className="secondary" onClick={reload}><RotateCw />重新加载</button></div> :
      !rooms.length || !level || !plan ? <section className="live-start">
        <Box size={34} />
        <h2>{admin ? '先添加第一个房间' : '暂无可访问的房间'}</h2>
        <p>{admin ? '添加房间后，就可以用示例布局开始体验 3D 家庭。' : '请让管理员在房间权限中为你开放房间。'}</p>
        {admin && <button className="primary" onClick={create}><Plus />添加房间</button>}
      </section> : <>
        <div className="live-toolbar">
          {levels.length > 1 && <div className="live-levels" role="group" aria-label="楼层视图">
            <button aria-pressed={whole} onClick={() => visit()}><Layers3 size={16} />整栋总览</button>
            {levels.map(l => <button key={l.id} aria-pressed={!whole && l.id === level.id}
              aria-label={'查看楼层 ' + l.name} onClick={() => visit(l)}>{l.name}</button>)}
          </div>}
          {!!choices.length && <label>房间
            <select aria-label="选择房间" value={room?.id ?? ''} disabled={saving} onChange={e => select(e.target.value)}>
              {!!drawn.length && <option value="">{whole ? '全部楼层' : '整层总览'}</option>}
              {choices.map(r => <option key={r.id} value={r.id}>{r.name}{admin && !placed.has(r.id) ? ' · 未布置' : ''}</option>)}
            </select>
          </label>}
          {admin && <button onClick={create} disabled={saving}><Plus size={15} />添加房间</button>}
          {admin && !warning && <button className="live-reload" aria-label="刷新布局" title="刷新布局"
            disabled={saving} onClick={reload}><RotateCw size={15} /></button>}
        </div>
        {warning && <div className="fp-error" role="alert"><span>{warning}</span>
          <button className="secondary" onClick={reload}>重新加载</button></div>}
        {message && <p className="live-saved" role="status"><Check size={16} />{message}</p>}
        <Overview key={scope + ':' + shown.map(l => l.id).join(',')} shown={shown} drawn={drawn} room={room}
          level={level} admin={admin} layout={layout} revision={plan.revision} names={names} item={item}
          select={select} save={save} disabled={saving || conflict} visit={visit}
          design={props.design} devices={props.devices} create={create} />
      </>}
  </main>
}

type FloorProps = Pick<Props, 'admin' | 'design' | 'devices' | 'create'> & {
  level: Level; revision: number; layout?: PlanRoom; room?: Room; names: Map<string, string>
  shown: Level[]; drawn: Room[]; visit: (level: Level) => void
  item?: number; select: (id: string, item?: number) => void
  save: (next: PlanRoom | undefined, index?: number) => void; disabled: boolean
}
type Devices = ReturnType<typeof useFloorDevices>
type Summary = { text: string; tone: 'on' | 'neutral' | 'offline' }

function summary(data: RoomInventory | undefined, unavailable: boolean): Summary {
  if (!data) return unavailable ? { text: '暂不可用', tone: 'offline' } : { text: '读取中…', tone: 'neutral' }
  if (!data.devices.length) return { text: '暂无设备', tone: 'neutral' }
  if (data.stale) return { text: '状态过期', tone: 'offline' }
  const entities = data.devices.flatMap(d => d.entities)
  const lights = entities.filter(e => e.entity_id.startsWith('light.'))
  const lit = lights.filter(e => e.state === 'on').length
  const temp = entities.find(e => (e.unit === '°C' || e.unit === '°F') && Number.isFinite(Number(e.state)))
  const other = entities.filter(e => !e.entity_id.startsWith('light.') && e.state === 'on').length
  const lost = entities.some(e => e.state === 'unavailable' || e.state === 'unknown')
  const text = [
    lit ? '亮灯 ' + lit + ' 盏' : lights.length && lights.every(e => e.state === 'off') ? '灯已关' : '',
    temp ? temp.state + temp.unit : '', other ? other + ' 开启' : '', lost ? '有离线' : '',
  ].filter(Boolean).join(' · ')
  return { text: text || data.devices.length + ' 台设备', tone: lit || other ? 'on' : lost ? 'offline' : 'neutral' }
}

function Overview(props: FloorProps) {
  const { shown, room, layout, drawn, select, admin, create, devices } = props
  const whole = shown.length > 1
  const ids = drawn.map(r => r.id)
  if (room && !layout && ids.length < 40) ids.push(room.id)
  const state = useFloorDevices(ids)
  const panel = useRef<HTMLElement>(null)
  const summaries = new Map(ids.map(id => [id, summary(state.data?.[id], state.unreachable)]))
  const devicesHere = drawn.flatMap(r => state.data?.[r.id]?.devices ?? [])
  const lit = drawn.flatMap(r => litBindings(state.data?.[r.id]))
  function pick(id: string, index?: number) {
    select(id, index)
    if (whole) {
      requestAnimationFrame(() => document.querySelector('.live-grid')?.scrollIntoView({ block: 'start' }))
    } else if (window.matchMedia('(max-width: 810px)').matches) {
      requestAnimationFrame(() => panel.current?.scrollIntoView({ block: 'nearest' }))
    }
  }
  return <div className={'live-grid' + (whole ? ' live-building' : '')}>
    <div className="live-scenes">
      {shown.map(l => <section key={l.id} className="live-scene" aria-label={whole ? l.name : '整层模型'}>
        {whole && <button className="live-floor-title" onClick={() => props.visit(l)}>
          <Layers3 size={17} />{l.name}<span>{l.rooms.length} 个房间</span><ArrowRight size={16} />
        </button>}
        {l.rooms.length ? <Scene level={l} admin={admin} names={props.names}
          selected={room?.id ?? ''} item={props.item} pick={pick} lit={lit} summaries={summaries}
          revision={props.revision} lazyLoad={shown.length > 3} /> : whole ? <p className="live-footnote">暂无布局</p> :
          room ? <Start {...props} room={room} /> : <div className="live-start"><h2>这层还没有房间</h2>
            {admin && <button className="secondary" onClick={create}><Plus />添加房间</button>}</div>}
      </section>)}
      {room && !layout && !!drawn.length && <Start {...props} room={room} />}
    </div>
    <aside ref={panel} className="live-panel" aria-label="房间控制">
      {room && !!drawn.length && <button className="live-link live-back" onClick={() => select('')}>
        <ArrowLeft size={16} />返回整层</button>}
      {room && !ids.includes(room.id) ? <p>户型已放满 40 个房间。请在“房间”页面查看未布置房间的设备。</p> :
        room ? <ControlPanel key={room.id} {...props} room={room} state={state} /> : <>
        <div className="live-room">
          <h2>{whole ? '整栋设备' : '整层设备'}</h2>
          <span>{drawn.length} 个房间{state.data && ' · ' + devicesHere.length + ' 台设备'}</span>
        </div>
        {state.unreachable ? <p className="room-device-alert" role="alert">暂时无法读取设备
          <button onClick={() => void state.read()}>重试</button></p> :
          !state.data ? <p className="empty-devices">正在读取设备…</p> : <>
            {state.warning && <p className="room-device-alert" role="alert">{state.warning}</p>}
            {shown.map(l => <div key={l.id}>
              {whole && <h3 className="live-subhead">{l.name}</h3>}
              {l.rooms.map(r => {
                const id = r.room_id
                const info = drawn.find(entry => entry.id === id)
                const data = state.data?.[id]
                if (!info || !data) return null
                const canControl = (admin || info.access === 'control') && data.access === 'control'
                return <section className="live-room-row" key={id}>
                  <button onClick={() => select(id)}><strong>{info.name}</strong>
                    <span>{data.stale ? '状态过期' : !canControl ? '仅查看' :
                      data.devices.length ? data.devices.length + ' 台设备' : '暂无设备'}</span>
                    <ArrowRight size={15} />
                  </button>
                  {data.devices.map(device => <DeviceCard key={device.binding_id} roomId={id} device={device}
                    state={state} control={canControl} stale={data.stale} />)}
                </section>
              })}
            </div>)}
            {admin && !devicesHere.length && <div className="live-setup">
              <h3>还没有接入设备</h3><p>把设备绑定到对应房间，灯光和传感器状态就会显示在模型上。</p>
              <button className="live-link" onClick={devices}>去设备中心 <ArrowRight size={15} /></button>
            </div>}
          </>}
      </>}
    </aside>
  </div>
}

function Start({ room, level, save, admin, design, disabled }: FloorProps & { room: Room }) {
  return <section className="live-start">
      <Box size={34} />
      <h2>这个房间还没有 3D 布局</h2>
      {admin ? <>
        <p>为「{room.name}」放入 4 × 3 米示例房间，含沙发、木桌和落地灯。之后可在户型设计中调整。</p>
        <button className="primary" disabled={disabled}
          onClick={() => {
            const sample = example(room.id)
            save(findSpace(level.rooms, sample), sample.items.findIndex(i => i.kind === 'lamp'))
          }}>一键布置并保存</button>
        <button className="live-link" onClick={() => design(room.id)}>自己绘制 <ArrowRight size={15} /></button>
      </> : <p>请管理员保存户型。你仍可在设备列表中查看本房间的设备。</p>}
  </section>
}

type SceneProps = Pick<FloorProps, 'level' | 'names' | 'admin' | 'revision' | 'item'> & {
  selected: string; pick: (id: string, index?: number) => void; lit: string[]
  summaries: Map<string, Summary>; lazyLoad: boolean
}

// Only keep WebGL contexts and decoded assets for floors near the viewport.
function Scene(props: SceneProps) {
  const node = useRef<HTMLDivElement>(null)
  const [ready, setReady] = useState(!props.lazyLoad)
  useEffect(() => {
    if (!props.lazyLoad) return
    const observer = new IntersectionObserver(([entry]) => setReady(entry.isIntersecting), { rootMargin: '180px' })
    observer.observe(node.current!)
    return () => observer.disconnect()
  }, [props.lazyLoad])
  return <div className="fp-view" ref={node}>
    {ready && <SceneBoundary><SceneModel {...props} /></SceneBoundary>}
  </div>
}

function SceneModel({ level, names, admin, revision, selected, item, pick, lit, summaries }: SceneProps) {
  const models = useCustomModels(admin ? level.rooms : [], admin ? revision : undefined, false)
  const textures = useTextures(admin ? level.rooms : [])
  return <Suspense fallback={<div className="fp-empty">正在加载模型…</div>}>
    <Preview daily rooms={level.rooms} levelId={level.id} selected={selected} selectedItem={item}
      roomNames={names} roomStatus={summaries} onRoom={id => pick(id)} onItem={pick} lighting={daylight} lit={lit}
      customModels={models.models} textures={textures.images} onRenderer={noop} onLightingChange={noop}
      showCeiling={false} onCeilingChange={noop} />
    {(models.failed || textures.failed || (!admin && level.rooms.some(r => r.items.some(i => i.kind === 'custom')))) &&
      <span className="live-simplified">部分模型使用简化外观</span>}
  </Suspense>
}

function DeviceCard({ device, control, roomId, stale, state, linked }: {
  device: RoomInventory['devices'][number]; control: boolean; roomId: string; stale: boolean; state: Devices; linked?: boolean
}) {
  return <div className={'room-device' + (linked ? ' live-linked' : '')}>
    {!linked && (device.entities.length > 1 || device.name !== device.entities[0]?.name) && <h4>{device.name}</h4>}
    {device.entities.map(e => <Reading key={e.entity_id} item={e} stale={stale}
      control={control} busy={!!state.pending} pending={state.pending === e.entity_id}
      change={() => void state.change(roomId, device.binding_id, e)} />)}
  </div>
}

function ControlPanel({ admin, room, layout, level, item, select, disabled, save, devices, state }:
  FloorProps & { room: Room; state: Devices }) {
  const control = admin || room.access === 'control'
  const { warning, unreachable, read } = state
  const data = state.data?.[room.id]
  const [binding, setBinding] = useState('')
  const picked = item === undefined ? undefined : layout?.items[item]
  const lamp = picked?.kind === 'lamp'
  const selected = lamp ? picked.binding_id : null
  const inventory = data?.devices ?? []
  const linked = inventory.find(d => d.binding_id === selected)
  const lights = inventory.filter(d => d.entities.some(e => e.entity_id.startsWith('light.')))
  const available = lights.filter(d => !layout?.items.some(i => i.binding_id === d.binding_id))
  const target = available.find(d => d.binding_id === binding)
  const sole = available.length === 1 ? available[0].binding_id : ''
  // Remember even an automatic choice. Never silently substitute another lamp after polling.
  useEffect(() => {
    if (!binding && sole) setBinding(sole)
  }, [sole, binding])
  useEffect(() => {
    if (binding && layout?.items.some(i => i.binding_id === binding)) setBinding('')
  }, [layout, binding])
  const canAdd = layout && !layout.items.some(i => i.kind === 'lamp' && !i.binding_id)
  function connect() {
    if (!admin || !layout || !target || disabled || data?.stale) return
    if (lamp && !selected && item !== undefined) {
      const items = layout.items.map((it, index) => item === index ? { ...it, binding_id: target.binding_id } : it)
      return save({ ...layout, items }, item)
    }
    if (!canAdd) return
    const light = placeItem(layout, { kind: 'lamp', rotation: 0, binding_id: target.binding_id,
      x: layout.width - 50, y: 50 }, level.rooms)
    save(light && { ...layout, items: [...layout.items, light] }, layout.items.length)
  }

  const showLink = admin && layout && !data?.stale && (available.length > 0 || !!binding) &&
    ((lamp && !selected) || (!picked && canAdd))
  return <>
    <div className="live-room">
      <h2>{room.name}</h2>
      {!control && <span>仅查看</span>}
    </div>
    {picked && !linked && <div className="live-selection">
      <div><strong>{lamp && <LampFloor size={17} />}{preset(picked).label}</strong>
        <button className="icon-button" aria-label="取消选中" onClick={() => select(room.id)}><X /></button>
      </div>
      {!lamp ? <p>这件家具仅用于展示。</p> : selected ? <p>{data ? '暂时找不到关联的灯具' : '正在读取灯具…'}</p> :
        <p>{lights.length && !available.length ? '本房间的灯具都已关联其他模型。' : '这盏灯还没有关联真实设备。'}</p>}
    </div>}
    {unreachable ? <p className="room-device-alert" role="alert">设备状态暂不可用
      <button onClick={() => void read()}><RotateCw size={15} />重试</button></p> :
      !data ? <p className="empty-devices">正在读取设备…</p> : <>
        {data.stale && <p className="room-device-alert" role="alert">设备离线或状态过期，暂时无法控制。</p>}
        {warning && <p className="room-device-alert" role="alert">{warning}</p>}
        {showLink && <div className="live-linker">
          <label>{canAdd ? '添加一盏落地灯，关联到' : '选择真实灯具'}
            <select aria-label="选择真实灯具" value={target?.binding_id ?? ''} disabled={disabled || !available.length}
              onChange={e => setBinding(e.target.value)}>
              {!target && <option value="" disabled>请选择一盏灯</option>}
              {available.map(d => <option key={d.binding_id} value={d.binding_id}>{d.name}</option>)}
            </select>
          </label>
          {binding && !target && <p role="alert" className="room-device-alert">原灯具已不可用，请重新选择。</p>}
          <button className="primary" disabled={disabled || !target} onClick={connect}><Link2 />
            {canAdd ? '添加并关联' : '关联并保存'}</button>
        </div>}
        {admin && !lights.length && <div className="live-setup">
          <Lightbulb size={21} />
          <h3>为房间接入灯具</h3>
          <p>在设备中心连接 Home Assistant，再把灯绑定到「{room.name}」。回到这里点灯泡完成关联。</p>
          <button className="live-link" onClick={devices}>去设备中心 <ArrowRight size={15} /></button>
        </div>}
        {admin && layout && !picked && !canAdd && !!available.length && !data.stale &&
          <p className="live-tip">点模型上的虚线灯泡，关联房间里的真实灯具。</p>}
        <div className="live-inventory">
          {linked ? <div className="live-chosen">
            <h3><LampFloor size={17} />{linked.name}</h3>
            <button className="icon-button" aria-label="取消选中" onClick={() => select(room.id)}><X /></button>
          </div> : <h3>房间设备 <span>{inventory.length}</span></h3>}
          {!inventory.length && <p className="empty-devices">这个房间暂时没有设备。</p>}
          {[...inventory].sort((a, b) => Number(b === linked) - Number(a === linked)).map(d =>
            <DeviceCard key={d.binding_id} device={d} control={control && data.access === 'control'}
              roomId={room.id} stale={data.stale} state={state} linked={d === linked} />)}
        </div>
        {data.last_sync && <p className="live-time">上次同步 {new Date(data.last_sync).toLocaleString('zh-CN', { hour12: false })}</p>}
      </>}
  </>
}
