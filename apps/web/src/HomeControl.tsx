import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Box, Check, Cpu, Eye, EyeOff, LampFloor, Layers3, Lightbulb, Link2, Maximize2,
  MoveVertical, PanelsTopLeft, Plus, RotateCw, Tags, X } from 'lucide-react'
import { ApiError, request } from './http'
import { preset } from './furniture'
import { allRooms, example, findSpace, ground, metres, placeItem, planApi, replaceRoom, validate,
  type Level, type LoadedPlan, type PlanRoom } from './plan'
import type { Room } from './rooms'
import { useFloorDevices } from './RoomDevices'
import { RoomTemperature } from './RoomTemperature'
import { deviceCount, litBindings } from './devices'
import { describePoint, DeviceCard, Scene, summary, type SceneProps, type Devices } from './HomeScene'
import ImmersiveHome from './ImmersiveHome'
import DemoHome from './DemoHome'
import { alignVisibleLevels, buildingLayers, slabDepth } from './building'
import { reservedAreas, structureError } from './structures'
import './floor-plan.css'
import './home-control.css'

type Props = {
  userId: string; rooms: Room[]; admin: boolean; status: 'pending' | 'online' | 'offline'
  startRoom: string; create: () => void; design: (id?: string, trace?: boolean) => void; devices: () => void; refresh: () => void
}
type Focus = { id: string; item?: number; model?: string; point?: string }

// The API rebases each authorized floor. Never fetch an administrator's plan for a member.
async function visiblePlan(): Promise<LoadedPlan> {
  const { levels } = await request<{ levels: Level[] }>('floor-plan/visible')
  return { revision: 0, levels: levels.length ? alignVisibleLevels(levels) : [ground] }
}

export default function HomeControl(props: Props) {
  const { rooms, admin, status, create, refresh } = props
  const [focus, setFocus] = useState<Focus>({ id: props.startRoom })
  const [levelId, setLevelId] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState<{ scope: string; plan?: LoadedPlan }>()
  const [mode, setMode] = useState<'floor' | 'overview' | 'stack'>('floor')
  const [detailed, setDetailed] = useState(!!props.startRoom)
  const [immersive, setImmersive] = useState(false)
  const [filter, setFilter] = useState<{ key: string; hidden: string[] }>()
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
        if (!Array.isArray(next.levels) || !next.levels.every(l => Array.isArray(l.rooms))) {
          throw new Error('户型数据不完整')
        }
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
  const level = levels.find(l => l.rooms.some(r => r.room_id === focus.id)) ??
    levels.find(l => l.id === levelId) ??
    levels.find(l => l.id === ground.id && l.rooms.length) ?? levels.find(l => l.rooms.length) ?? levels[0]
  const placed = new Set(allRooms(levels).map(r => r.room_id))
  const available = rooms.filter(r => !placed.has(r.id))
  const occupied = levels.filter(l => l.rooms.length)
  const whole = mode === 'overview' && levels.length > 1
  const stacked = mode === 'stack' && occupied.length > 1
  // Member floor aliases may be reassigned after revocation or moving a room.
  const filterKey = JSON.stringify(occupied.map(l => [l.id, l.rooms.map(r => r.room_id)]))
  const hidden = filter?.key === filterKey ? filter.hidden : []
  const shown = stacked ? occupied.filter(l => !hidden.includes(l.id)).reverse() :
    whole ? [...levels].reverse() : level ? [level] : []
  const byId = new Map(rooms.map(r => [r.id, r]))
  const drawn = allRooms(shown).flatMap(r => byId.get(r.room_id) ?? [])
  const choices = stacked ? drawn : [...drawn, ...available]
  const room = choices.find(r => r.id === focus.id) ?? (!drawn.length && !whole ? available[0] : undefined)
  const layout = level?.rooms.find(r => r.room_id === room?.id)
  const item = room?.id === focus.id && focus.item !== undefined &&
    (admin || focus.model === JSON.stringify(layout?.items[focus.item])) ? focus.item : undefined
  useEffect(() => {
    if (props.startRoom) select(props.startRoom)
  }, [props.startRoom])

  function select(id: string, item?: number, detail = false, point?: string) {
    if (saving) return
    const owner = levels.find(l => l.rooms.some(r => r.room_id === id))
    if (owner) setLevelId(owner.id)
    if (id && (!stacked || !owner || detail)) setMode('floor')
    const picked = item === undefined ? undefined : owner?.rooms.find(r => r.room_id === id)?.items[item]
    setFocus({ id, item, point, model: admin ? undefined : JSON.stringify(picked) })
    setMessage('')
    if (!conflict) setWarning('')
  }
  function visit(next?: Level, stack = false) {
    if (saving) return
    setMode(next ? 'floor' : stack ? 'stack' : 'overview')
    setFilter(undefined)
    if (next) setLevelId(next.id)
    select('')
  }
  function toggleFloor(id: string) {
    const show = hidden.includes(id)
    if (!show && shown.length === 1) return
    if (room && level?.id === id) select('')
    setFilter({ key: filterKey, hidden: show ? hidden.filter(key => key !== id) : [...hidden, id] })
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
    const problem = structureError(levels)
    if (problem) return setWarning(problem)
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
  if (waiting || failed) return <main className="container fp live-home">
    {failed ? <div className="fp-error" role="alert">暂时无法打开户型，请检查本地连接。
      <button className="secondary" onClick={reload}><RotateCw />重新加载</button></div> :
      <p role="status">正在打开 3D 家庭…</p>}
  </main>
  if (admin && !rooms.length && plan && !occupied.length) return <DemoHome design={props.design} />
  if (!rooms.length || !plan) return <main className="container fp live-home">
    <section className="live-start live-welcome">
      <div>
        <Box size={32} />
        <h1>{admin ? '还没有设计户型' : '暂无可访问的房间'}</h1>
        <p>{admin ? '先画楼层外轮廓，再用隔墙划分房间、设置门的位置。保存后就能在这里查看你的家。' :
          '请联系管理员为你分配房间权限。'}</p>
        {admin && <button className="primary" onClick={() => props.design()}><PanelsTopLeft />去户型设计</button>}
      </div>
    </section>
  </main>
  if (!detailed || !level || !occupied.length) return <ImmersiveHome key={scope} levels={occupied} rooms={byId} names={names}
    design={admin ? props.design : undefined} userId={props.userId}
    setup={admin ? { plan, update: next => { setResult({ scope, plan: next }); refresh() }, devices: props.devices } : undefined}
    revision={plan.revision} admin={admin} details={(floor, id) => {
      setMode('floor')
      setLevelId(floor ?? '')
      setFilter(undefined)
      select(id ?? '')
      setDetailed(true)
    }} />
  return <main className="container fp live-home">
    <div className="live-heading">
      <div><h1>3D 家庭</h1><p>{stacked ? '拖动旋转整栋住宅，点灯泡找到开关。楼层互相遮挡时，试试分层展开。' :
        drawn.length ? '点房间查看设备，点灯泡找到对应开关。' : '先布置房间，再从模型查看设备。'}</p></div>
      <div className="live-actions">
        <button className="secondary" disabled={saving} onClick={() => setDetailed(false)}><ArrowLeft />返回首页</button>
        <button className="secondary live-immerse" disabled={saving}
          onClick={() => setImmersive(true)}><Maximize2 />沉浸预览</button>
        {admin && <>
          <button className="secondary" onClick={() => props.design(room?.id)}><PanelsTopLeft />编辑户型</button>
          <button className="secondary" onClick={props.devices}><Cpu />管理设备</button>
        </>}
      </div>
    </div>
    <div className="live-toolbar">
      {levels.length > 1 && <div className="live-levels" role="group" aria-label="楼层视图">
        {occupied.length > 1 && <button aria-pressed={stacked} onClick={() => visit(undefined, true)}>
          <Box size={16} />立体分层</button>}
        <button aria-pressed={whole} onClick={() => visit()}><Layers3 size={16} />整栋总览</button>
        {levels.map(l => <button key={l.id} aria-pressed={!stacked && !whole && l.id === level.id}
          aria-label={'查看楼层 ' + l.name} onClick={() => visit(l)}>{l.name}</button>)}
      </div>}
      {!!choices.length && <label>房间
        <select aria-label="选择房间" value={room?.id ?? ''} disabled={saving} onChange={e => select(e.target.value)}>
          {!!drawn.length && <option value="">{stacked ? '可见房间' : whole ? '全部楼层' : '整层总览'}</option>}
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
    {immersive ? <ImmersiveHome key={scope} levels={occupied} rooms={byId} names={names}
      revision={plan.revision} admin={admin} close={() => setImmersive(false)} /> :
    <Overview key={JSON.stringify([scope, stacked, (stacked ? occupied : shown).map(l => l.id)])}
      levels={levels} shown={shown} drawn={drawn} room={room} stack={stacked ? { occupied, toggle: toggleFloor } : undefined}
      level={level} admin={admin} layout={layout} revision={plan.revision} names={names} item={item} point={room?.id === focus.id ? focus.point : undefined}
      select={select} save={save} disabled={saving || conflict} visit={visit}
      design={props.design} devices={props.devices} create={create} />}
  </main>
}

type FloorProps = Pick<Props, 'admin' | 'design' | 'devices' | 'create'> & {
  level: Level; revision: number; layout?: PlanRoom; room?: Room; names: Map<string, string>
  levels: Level[]; shown: Level[]; drawn: Room[]; visit: (level: Level) => void
  stack?: { occupied: Level[]; toggle: (id: string) => void }
  item?: number; point?: string; select: (id: string, item?: number, detail?: boolean, point?: string) => void
  save: (next: PlanRoom | undefined, index?: number) => void; disabled: boolean
}
function Overview(props: FloorProps) {
  const { shown, room, layout, drawn, select, admin, create, devices, stack } = props
  const whole = !!stack || shown.length > 1
  // Visibility changes are local. Keep a single authorized inventory and any
  // command in flight while the user isolates a floor.
  const ids = stack ? allRooms(stack.occupied).map(r => r.room_id) : drawn.map(r => r.id)
  if (room && !layout) ids.push(room.id)
  const state = useFloorDevices(ids)
  const panel = useRef<HTMLElement>(null)
  const summaries = new Map(ids.map(id => [id, summary(state.data?.[id], state.unreachable, state.pending)]))
  const devicesHere = drawn.flatMap(r => state.data?.[r.id]?.devices ?? [])
  const lit = drawn.flatMap(r => litBindings(state.data?.[r.id]))
  const selected = props.point ?? (props.item === undefined ? undefined : layout?.items[props.item]?.binding_id)
  function revealDevice() {
    const card = panel.current?.querySelector('.live-linked') ?? panel.current?.querySelector('.live-active')
    card?.scrollIntoView({ block: 'nearest' })
  }
  function pointDisplay(id: string, binding: string) {
    return describePoint(state.data?.[id], binding, () => pick(id, undefined, binding))
  }
  function pick(id: string, index?: number, binding?: string) {
    const source = shown.flatMap(l => l.rooms).find(r => r.room_id === id)
    select(id, index, false, binding ?? (index === undefined ? undefined :
      source?.points?.find(p => p.item === index)?.binding_id))
    if (stack) {
      requestAnimationFrame(revealDevice)
    } else if (whole) {
      requestAnimationFrame(() => document.querySelector('.live-grid')?.scrollIntoView({ block: 'start' }))
    } else if (window.matchMedia('(max-width: 810px)').matches) {
      requestAnimationFrame(() => panel.current?.scrollIntoView({ block: 'nearest' }))
    }
  }
  return <div className={'live-grid' + (stack ? ' live-stack' : whole ? ' live-building' : '')}>
    <div className="live-scenes">
      {stack ? <BuildingScene level={props.level} structureLevels={props.levels} admin={admin} names={props.names} stack={stack} shown={shown}
        selected={room?.id ?? ''} item={props.item} pick={pick} lit={lit} summaries={summaries} pointDisplay={pointDisplay}
        revision={props.revision} lazyLoad={false} /> :
        shown.map(l => <section key={l.id} className="live-scene" aria-label={whole ? l.name : '整层模型'}>
        {whole && <button className="live-floor-title" onClick={() => props.visit(l)}>
          <Layers3 size={17} />{l.name}<span>{l.rooms.length} 个房间</span><ArrowRight size={16} />
        </button>}
        {l.rooms.length ? <Scene level={l} structureLevels={props.levels} admin={admin} names={props.names}
          selected={room?.id ?? ''} item={props.item} pick={pick} lit={lit} summaries={summaries} pointDisplay={pointDisplay}
          revision={props.revision} lazyLoad={shown.length > 3} /> : whole ? <p className="live-footnote">暂无布局</p> :
          room ? <Start {...props} room={room} /> : <div className="live-start"><h2>这层还没有房间</h2>
            {admin && <button className="secondary" onClick={create}><Plus />添加房间</button>}</div>}
      </section>)}
      {room && !layout && !!drawn.length && <Start {...props} room={room} />}
    </div>
    <aside ref={panel} className="live-panel" aria-label="房间控制">
      {!stack && room && !!drawn.length && <button className="live-link live-back" onClick={() => select('')}>
        <ArrowLeft size={16} />返回整层</button>}
      {room && !stack ? <ControlPanel key={room.id} {...props} room={room} state={state} /> : <>
        <div className="live-room">
          <h2>{stack && stack.occupied.length > shown.length ? '可见楼层设备' : whole ? '整栋设备' : '整层设备'}</h2>
          <span>{drawn.length} 个房间{state.data && ' · ' + deviceCount(devicesHere)}</span>
        </div>
        {props.names.size > allRooms(props.levels).length &&
          <p className="live-tip">这里仅显示已布置的房间。返回首页可查看所有已授权房间。</p>}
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
                const active = stack && room?.id === id
                return <section className={'live-room-row' + (active ? ' live-active' : '')} key={id}>
                  <button onClick={() => select(active ? '' : id)} aria-pressed={stack ? !!active : undefined}><strong>{info.name}</strong>
                    <span>{data.stale ? '状态过期' : !canControl ? '仅查看' :
                      data.devices.length ? deviceCount(data.devices) : '暂无设备'}</span>
                    <ArrowRight size={15} />
                  </button>
                  {data.devices.map(device => <DeviceCard key={device.binding_id} roomId={id} device={device}
                    state={state} control={canControl} stale={data.stale} linked={active && device.binding_id === selected} />)}
                  {active && <>
                    {props.item !== undefined && !selected && layout?.items[props.item]?.kind === 'lamp' &&
                      <p className="live-tip">这盏灯还没有关联设备。</p>}
                    <div><button className="live-link" onClick={() => select(id, props.item, true)}>
                      进入所在层 <ArrowRight size={14} /></button></div>
                  </>}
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

function BuildingScene({ stack, shown, ...props }: SceneProps & {
  stack: NonNullable<FloorProps['stack']>; shown: Level[]
}) {
  const [expanded, setExpanded] = useState(false)
  const [gap, setGap] = useState(400)
  const [markers, setMarkers] = useState(true)
  const layers = buildingLayers(shown, expanded ? gap : 0)
  const close = layers.some((l, i) => i > 0 && l.base - layers[i - 1].base < layers[i - 1].height + slabDepth)
  const single = shown.length === 1
  return <section className="live-scene" aria-label="整栋立体模型">
    <div className="stack-tools">
      <div className="stack-modes" role="group" aria-label="楼层排列">
        <button aria-pressed={!expanded} onClick={() => setExpanded(false)}>
          <Layers3 size={16} />{props.admin ? '实际标高' : '楼层叠加'}</button>
        <button aria-pressed={expanded} disabled={single} onClick={() => setExpanded(true)}>
          <MoveVertical size={16} />分层展开</button>
      </div>
      {expanded && !single && <label className="stack-gap">间距
        <input type="range" aria-label="额外展开间距" min={100} max={800} step={50} value={gap}
          aria-valuetext={metres(gap) + ' 米'} onChange={e => setGap(e.target.valueAsNumber)} />
        <span>{metres(gap)} m</span>
      </label>}
      <button className="stack-markers" aria-label="显示标记" aria-pressed={markers}
        title={markers ? '隐藏标记' : '显示标记'} onClick={() => setMarkers(!markers)}>
        <Tags size={17} /><span>标记</span></button>
    </div>
    <Scene {...props} layers={layers} hideMarkers={!markers} />
    <div className="stack-levels" role="group" aria-label="可见楼层">
      {stack.occupied.map(level => {
        const checked = shown.includes(level)
        return <label key={level.id} title={level.name}>
          <input type="checkbox" aria-label={'显示楼层 ' + level.name} checked={checked}
            disabled={single && checked} onChange={() => stack.toggle(level.id)} />
          {checked ? <Eye size={15} /> : <EyeOff size={15} />}
          <strong>{level.name}</strong>
          {props.admin && <span>{level.elevation > 0 ? '+' : ''}{metres(level.elevation)} m</span>}
        </label>
      })}
    </div>
    {!props.admin ? <p className="live-footnote">仅展示已授权的房间，跨层位置和高度为示意。</p> :
      close && <p className="live-footnote">部分楼层的高差小于房间高度与楼板厚度之和，展开后可分开查看。</p>}
  </section>
}

function ControlPanel({ admin, room, layout, level, levels, item, point, select, disabled, save, devices, state }:
  FloorProps & { room: Room; state: Devices }) {
  const control = admin || room.access === 'control'
  const { warning, unreachable, read } = state
  const data = state.data?.[room.id]
  const [binding, setBinding] = useState('')
  const picked = item === undefined ? undefined : layout?.items[item]
  const lamp = picked?.kind === 'lamp'
  const selected = point ?? (lamp ? picked.binding_id : null)
  const inventory = data?.devices ?? []
  const linked = inventory.find(d => d.binding_id === selected)
  const lights = inventory.filter(d => d.entities.some(e => e.entity_id.startsWith('light.')))
  const available = lights.filter(d => d.entities.filter(e => e.entity_id.startsWith('light.')).length === 1 &&
    !layout?.items.some(i => i.binding_id === d.binding_id) && !layout?.points?.some(p => p.binding_id === d.binding_id))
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
      x: layout.width - 50, y: 50 }, level.rooms, reservedAreas(levels, layout))
    save(light && { ...layout, items: [...layout.items, light] }, layout.items.length)
  }

  const showLink = admin && layout && !data?.stale && (available.length > 0 || !!binding) &&
    !selected && (lamp || (!picked && canAdd))
  return <>
    <div className="live-room">
      <h2>{room.name}</h2>
      {!control && <span>仅查看</span>}
    </div>
    {picked && !linked && <div className="live-selection">
      <div><strong>{lamp && <LampFloor size={17} />}{preset(picked).label}</strong>
        <button className="icon-button" aria-label="取消选中" onClick={() => select(room.id)}><X /></button>
      </div>
      {!lamp ? <p>这件家具尚未关联设备。</p> : selected ? <p>{data ? '暂时找不到关联的灯具' : '正在读取灯具…'}</p> :
        <p>{lights.length && !available.length ? '没有可直接关联的灯具。多路灯请在 3D 家庭按实体布置。' : '这盏灯还没有关联真实设备。'}</p>}
    </div>}
    {unreachable ? <p className="room-device-alert" role="alert">设备状态暂不可用
      <button onClick={() => void read()}><RotateCw size={15} />重试</button></p> :
      !data ? <p className="empty-devices">正在读取设备…</p> : <>
        {data.stale && <p className="room-device-alert" role="alert">设备离线或状态过期，暂时无法控制。</p>}
        {warning && <p className="room-device-alert" role="alert">{warning}</p>}
        <RoomTemperature roomId={room.id} data={data} admin={admin} read={read} />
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
