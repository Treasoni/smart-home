import { Component, lazy, Suspense, useCallback, useEffect, useMemo, useState, type ReactNode, type RefObject } from 'react'
import {
  BedDouble, Box, Check, DoorOpen, Grid2X2, LampFloor, PanelsTopLeft, PenTool, Plus,
  Redo2, RotateCw, Save, Sofa, SquareDashed, Table2, Trash2, Undo2, X,
} from 'lucide-react'
import { ApiError } from './http'
import type { Room } from './rooms'
import {
  area, contain, example, findSpace, furniture, metres, planApi, replaceRoom, resize, roomAt, validate, walls,
  type Item, type ItemKind, type Opening, type Plan, type PlanRoom, type Wall,
} from './plan'
import PlanBoard from './PlanBoard'
import PlanLights from './PlanLights'
import './floor-plan.css'

const Preview = lazy(() => import('./PlanPreview'))
const icons = { sofa: Sofa, bed: BedDouble, table: Table2, lamp: LampFloor }
const sample = [example('sample')]
const dimensions = { width: '宽度', depth: '进深', height: '墙高' }

// A failed 3D bundle or renderer must not discard edits in the plan.
class PreviewBoundary extends Component<{ children: ReactNode }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    if (!this.state.failed) return this.props.children
    return <div role="alert" className="fp-empty">
      <h3>3D 预览暂时无法加载</h3><p>仍可编辑平面图。请先保存户型，再刷新页面。</p>
    </div>
  }
}

function Dimension({ label, value, update, invalid }: {
  label: string; value: number; update: (cm: number) => void; invalid: (message: string) => void
}) {
  const [typing, setTyping] = useState<string>()
  return <label>{label}<span>
    <input inputMode="decimal" aria-label={label + '（米）'} value={typing ?? metres(value)}
      onFocus={e => e.target.select()} onChange={e => setTyping(e.target.value)}
      onBlur={() => {
        if (typing === undefined) return
        setTyping(undefined)
        if (!/^\d{1,2}(\.\d{1,2})?$/.test(typing)) return invalid('请用米填写尺寸，最多保留两位小数')
        const cm = Math.round(+typing * 100)
        if (cm !== value) update(cm)
      }}
      onKeyDown={e => {
        if (e.key === 'Enter') e.currentTarget.blur()
        if (e.key === 'Escape') setTyping(undefined)
      }} />
    m
  </span></label>
}

type Props = { rooms: Room[]; create: () => void; refresh: () => void; dirty: RefObject<boolean> }
export default function FloorPlan({ rooms, create, refresh, dirty }: Props) {
  const [saved, setSaved] = useState<Plan>()
  const [history, setHistory] = useState<PlanRoom[][]>([[]])
  const [step, setStep] = useState(0)
  const [preview, setPreview] = useState<PlanRoom[]>()
  const [selected, setSelected] = useState('')
  const [item, setItem] = useState(-1)
  const [wall, setWall] = useState<Wall>('north')
  const [candidate, setCandidate] = useState('')
  const [drawing, setDrawing] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [dragError, setDragError] = useState('')
  const [conflict, setConflict] = useState(false)
  const [lights, setLights] = useState<Record<string, string[]>>({})
  const illuminate = useCallback((id: string, ids: string[]) => {
    setLights(prev => prev[id]?.join() === ids.join() ? prev : { ...prev, [id]: ids })
  }, [])
  const lit = useMemo(() => Object.values(lights).flat(), [lights])
  const current = history[step]
  const layout = preview ?? current
  const names = new Map(rooms.map(r => [r.id, r.name]))
  const available = rooms.filter(r => !current.some(p => p.room_id === r.id))
  const target = available.find(r => r.id === candidate) ?? available[0]
  const active = layout.find(r => r.room_id === (drawing || selected)) ?? layout[0]
  const picked = active?.items[item]
  const modified = !!saved && saved.rooms !== current
  const empty = !layout.length
  const total = +layout.reduce((s, r) => s + r.width * r.depth / 10000, 0).toFixed(2)

  useEffect(() => {
    dirty.current = modified
    if (!modified) return
    function warn(e: BeforeUnloadEvent) { e.preventDefault(); e.returnValue = true }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty, modified])

  function select(id: string, index = -1) {
    setSelected(id)
    setItem(index)
    setDrawing('')
    setError('')
    setDragError('')
  }

  async function load() {
    if (modified && !window.confirm('重新加载会放弃当前的未保存修改，确定继续吗？')) return
    setBusy(true)
    try {
      const next = await planApi.load()
      setHistory([next.rooms])
      setStep(0)
      setSaved(next)
      setConflict(false)
      select(next.rooms[0]?.room_id ?? '')
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '读取户型失败')
    } finally { setBusy(false) }
  }
  useEffect(() => { void load() }, [])

  async function save() {
    if (!saved || !modified || busy || conflict || preview) return
    setBusy(true)
    setError('')
    try {
      const result = await planApi.save({ revision: saved.revision, rooms: current })
      setSaved({ revision: result.revision, rooms: current })
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setConflict(true)
      setError(e instanceof ApiError ? e.message : '保存失败，请重试')
    } finally { setBusy(false) }
  }

  function change(next?: PlanRoom[], end = false) {
    setDragError('')
    if (!next) { setPreview(undefined); return false }
    const issue = validate(next)
    if (end) setError(issue)
    else if (issue) setDragError(issue)
    setPreview(!end && !issue ? next : undefined)
    if (!end || issue) return false
    const states = [...history.slice(Math.max(0, step - 48), step + 1), next]
    setHistory(states)
    setStep(states.length - 1)
    if (drawing) select(drawing)
    return true
  }

  function travel(offset: number) {
    setStep(step + offset)
    select(history[step + offset].find(r => r.room_id === selected)?.room_id ?? history[step + offset][0]?.room_id ?? '')
  }

  function place(withFurniture: boolean) {
    if (!target) return
    const room = findSpace(current, withFurniture ? example(target.id) : roomAt(target.id, 0, 0))
    if (!room) return setError('没有合适的空位，请直接在网格上绘制')
    if (change([...current, room], true)) select(room.room_id)
  }

  function update(room: PlanRoom) {
    return change(replaceRoom(current, room), true)
  }

  function opening(kind: Opening['kind']) {
    const others = active.openings.filter(o => o.wall !== wall)
    const exists = active.openings.some(o => o.wall === wall && o.kind === kind)
    update({ ...active, openings: exists ? others : [...others, { wall, kind }] })
  }

  function add(kind: ItemKind) {
    const offset = active.items.filter(i => i.kind === kind).length * 40
    const x = kind === 'lamp' ? active.width - 45 : Math.round(active.width / 2)
    const y = { sofa: 65, bed: 110, table: Math.round(active.depth * .65), lamp: 50 }[kind]
    const next = contain(active, { x: x - offset, y: y + offset, rotation: 0, kind, binding_id: null })
    if (update({ ...active, items: [...active.items, next] })) setItem(active.items.length)
  }

  function edit(next: Item) {
    update({ ...active, items: active.items.map((v, i) => i === item ? contain(active, next) : v) })
  }

  if (!saved) return <main className="container fp">
    {error ? <p role="alert">{error} <button className="secondary" onClick={() => void load()}>重试</button></p> : '正在读取户型…'}
  </main>

  return <main className="container fp">
    <div className="fp-heading">
      <div><h1>户型设计</h1><p>单层户型 · {layout.length} 个房间 · {total} m²</p></div>
      <div className="fp-actions">
        <span role="status" className={modified ? 'changed' : ''}>
          {modified ? '未保存' : saved.revision > 0 && <><Check size={15} />已保存</>}
        </span>
        <button className="icon-button" aria-label="撤销" title="撤销" disabled={!step || busy || !!preview} onClick={() => travel(-1)}><Undo2 /></button>
        <button className="icon-button" aria-label="重做" title="重做" disabled={step === history.length - 1 || busy || !!preview} onClick={() => travel(1)}><Redo2 /></button>
        <button className="primary" disabled={!modified || busy || !!preview || conflict} onClick={() => void save()}>
          <Save />{busy ? '保存中…' : '保存户型'}
        </button>
      </div>
    </div>
    {(error || conflict) && <div className="fp-error" role="alert">
      {error || '户型已在其他位置修改，请重新加载'}
      {conflict && <button className="secondary" onClick={() => { refresh(); void load() }}>重新加载</button>}
    </div>}
    <div inert={busy}>
      <div className="fp-add">
        <PanelsTopLeft size={19} />
        {drawing ? <><strong>绘制「{names.get(drawing)}」</strong><span>拖出矩形，每边至少 1.5 米</span>
          <button className="secondary" onClick={() => setDrawing('')}><X />取消绘制</button></> :
          <>
            {target ? <>
              <select aria-label="待绘制房间" value={target.id} onChange={e => setCandidate(e.target.value)}>
                {available.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}
              </select>
              <button className="secondary" onClick={() => { select(''); setDrawing(target.id) }}><PenTool />绘制房间</button>
              <button className="secondary" onClick={() => place(false)}><SquareDashed />放入 4 × 3 m</button>
            </> : <span>{rooms.length ? '所有房间已放入户型' : '先添加房间，再绘制户型'}</span>}
            <button className="fp-create" onClick={create}><Plus size={17} />新建房间</button>
          </>}
      </div>
      <div className="fp-views">
        <section>
          <div className="fp-bar"><h2><Grid2X2 />2D 平面图</h2>
            <span>{drawing ? '拖动绘制' : empty ? '按实际尺寸绘制' : '拖动圆点调整墙体'}</span>
          </div>
          <div className="fp-view">
            <PlanBoard rooms={current} preview={preview} names={names} selected={active?.room_id ?? ''}
              item={item} drawing={drawing} select={select} change={change} />
            {dragError && <div className="fp-error">{dragError}</div>}
            {empty && !drawing && <div className="fp-empty">
              <div className="fp-sketch"><PanelsTopLeft /></div>
              <h3>从一个房间开始</h3>
              <p>{target ? '自行绘制，或用带家具的示例开始编辑。' : '添加房间后，就可以在这里布置你的家。'}</p>
              {target ? <button className="primary" onClick={() => place(true)}><Plus />使用示例布局</button> :
                <button className="primary" onClick={create}><Plus />添加房间</button>}
            </div>}
          </div>
        </section>
        <section>
          <div className="fp-bar"><h2><Box />3D 实时预览</h2>
            <span>{empty ? '示例 · 4 × 3 m' : '随平面图更新'}</span>
          </div>
          <div className="fp-view">
            <PreviewBoundary>
              <Suspense fallback={<div className="fp-empty">正在加载 3D 预览…</div>}>
                <Preview rooms={empty ? sample : layout} selected={active?.room_id ?? 'sample'} lit={lit}
                  onLamp={empty || drawing ? undefined : select} />
              </Suspense>
            </PreviewBoundary>
          </div>
        </section>
      </div>

      {active && !drawing && <section className="fp-panel" aria-label="房间布局">
        <div className="fp-measure">
          <select aria-label="当前房间" value={active.room_id} onChange={e => select(e.target.value)}>
            {layout.map(r => <option key={r.room_id} value={r.room_id}>{names.get(r.room_id) ?? '已移除房间'}</option>)}
          </select>
          <b>{area(active)} m²</b>
          <div className="fp-dims">
            {(Object.keys(dimensions) as (keyof typeof dimensions)[]).map(key =>
              <Dimension key={active.room_id + key} label={dimensions[key]} value={active[key]}
                update={cm => update(resize(active, { [key]: cm }))} invalid={setError} />)}
          </div>
          <button className="fp-remove" onClick={() => {
            if (change(current.filter(r => r.room_id !== active.room_id), true)) select('')
          }}><Trash2 />移出图纸</button>
        </div>
        <div className="fp-palette">
          <div>
            <select aria-label="选择墙面" value={wall} onChange={e => setWall(e.target.value as Wall)}>
              {Object.entries(walls).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            {(['door', 'window'] as const).map(k =>
              <button key={k} aria-pressed={active.openings.some(o => o.wall === wall && o.kind === k)}
                onClick={() => opening(k)}>{k === 'door' ? <><DoorOpen />门</> : <><Grid2X2 />窗</>}</button>)}
          </div>
          <div>
            {(Object.keys(icons) as ItemKind[]).map(k => {
              const Icon = icons[k]
              return <button key={k} onClick={() => add(k)} aria-label={'添加' + furniture[k].label}>
                <Icon />{furniture[k].label}
              </button>
            })}
          </div>
          {!!active.items.length && <select aria-label="选择家具" value={picked ? item : -1} onChange={e => setItem(+e.target.value)}>
            <option value="-1">选择家具</option>
            {active.items.map((v, i) => <option key={i} value={i}>{i + 1} · {furniture[v.kind].label}</option>)}
          </select>}
        </div>
        {picked && <div className="fp-picked">
          <strong>{furniture[picked.kind].label}</strong>
          <span>距左墙 {metres(picked.x)} m · 距上墙 {metres(picked.y)} m</span>
          <button onClick={() => edit({ ...picked, rotation: ((picked.rotation + 90) % 360) as Item['rotation'] })}>
            <RotateCw />旋转 {picked.rotation}°
          </button>
          <button onClick={() => {
            update({ ...active, items: active.items.filter((_, i) => i !== item) })
            setItem(-1)
          }}><Trash2 />移除家具</button>
        </div>}
      </section>}
      {current.map(r => {
        const lamp = !drawing && active?.room_id === r.room_id && picked?.kind === 'lamp' ? r.items[item] : undefined
        return (lamp || r.items.some(i => i.binding_id)) ? <PlanLights key={r.room_id} room={r}
          lamp={lamp} update={edit} illuminate={illuminate} /> : null
      })}
    </div>
  </main>
}
