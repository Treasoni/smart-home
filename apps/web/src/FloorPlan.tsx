import { Component, lazy, Suspense, useCallback, useEffect, useMemo, useState, type ReactNode, type RefObject } from 'react'
import {
  BedDouble, Box, Check, DoorOpen, Grid2X2, LampFloor, PanelsTopLeft, PenTool, Plus,
  Redo2, RotateCw, Save, Sofa, SquareDashed, Table2, Trash2, Undo2, X, Pentagon, GitCommitHorizontal,
} from 'lucide-react'
import { ApiError } from './http'
import type { Room } from './rooms'
import {
  area, collisionPairs, contain, edges, example, findSpace, furniture, metres, moveOpening, openingConflicts, placeOpening,
  outline, placeItem, planApi, polygonRoom, replaceRoom, resize, roomAt, squareMetres, validate, wallName, walls,
  type Item, type ItemKind, type Opening, type Plan, type PlanRoom, type Point, type Wall,
} from './plan'
import { contourError } from './geometry'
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
  const [chosenWall, chooseWall] = useState<Wall>('north')
  const [chosenOpening, chooseOpening] = useState(-1)
  const [sketch, setSketch] = useState<Point[]>()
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
  const parts = active ? edges(active) : []
  const edge = parts.find(e => e.wall === chosenWall) ?? parts[0]
  const wall = edge?.wall
  const onWall = active?.openings.flatMap((o, i) => o.wall === wall ? [i] : []) ?? []
  const gapIndex = onWall.includes(chosenOpening) ? chosenOpening : onWall[0] ?? -1
  const gap = active?.openings[gapIndex]
  const modified = !!saved && (saved.rooms !== current || !!sketch?.length)
  const empty = !layout.length
  const total = +layout.reduce((s, r) => s + squareMetres(r), 0).toFixed(2)
  const collisions = useMemo(() => current.flatMap(r => [
    ...collisionPairs(r).map(([item]) => ({ id: r.room_id, item, opening: -1, message: '有家具重叠，请移开或删除后保存' })),
    ...openingConflicts(r).map(({ opening, item, message }) => ({ id: r.room_id, item, opening, message })),
  ]), [current])
  const draft = sketch && sketch.length >= 3 ? [...current, polygonRoom(roomAt(drawing, 0, 0), sketch)] : undefined
  const model = draft && !validate(draft, current) ? draft : layout

  useEffect(() => {
    dirty.current = modified
    if (!modified) return
    function warn(e: BeforeUnloadEvent) { e.preventDefault(); e.returnValue = true }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty, modified])

  function setWall(side: Wall, index = -1) {
    chooseWall(side)
    chooseOpening(index)
    setError('')
  }

  function locateConflict() {
    const { id, item, opening } = collisions[0]
    select(id, item)
    if (opening >= 0) setWall(current.find(r => r.room_id === id)!.openings[opening].wall, opening)
  }

  function select(id: string, index = -1) {
    setSelected(id)
    setItem(index)
    setDrawing('')
    setSketch(undefined)
    if (id !== selected) setWall('north')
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
    if (!saved || !modified || busy || conflict || preview || drawing) return
    const issue = validate(current)
    if (issue) return setError(issue)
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
    const issue = validate(next, current)
    if (end) setError(issue)
    else if (issue) setDragError(issue)
    setPreview(!end && !issue ? next : undefined)
    if (!end || issue) return !issue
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

  function finish() {
    if (!sketch) return
    const problem = contourError(sketch)
    if (problem) return setError(problem)
    if (draft) change(draft, true)
  }

  function addPoint(p: Point, close: boolean) {
    if (close) return finish()
    const next = [...(sketch ?? []), p]
    const problem = contourError(next, false)
    setError(problem)
    if (!problem) setSketch(next)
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
    if (active.openings.length >= 32) return setError('每个房间最多放置 32 个门窗')
    const next = placeOpening(active, edge, kind)
    if (!next) return setError(kind === 'door'
      ? '没有能完全打开门的空位，请调整门窗间距或移开家具'
      : '没有足够的空位放窗，距墙端和其他门窗至少留 10 厘米')
    if (update({ ...active, openings: [...active.openings, next] })) {
      chooseOpening(active.openings.length)
      setItem(-1)
    }
  }

  function removeOpening() {
    const openings = active.openings.filter((_, i) => i !== gapIndex)
    if (update({ ...active, openings })) chooseOpening(-1)
  }

  function setHinge(hinge: 'start' | 'end') {
    if ((gap.hinge ?? 'start') === hinge) return
    update({ ...active, openings: active.openings.map((o, i) => i === gapIndex ? { ...o, hinge } : o) })
  }

  function editCorners(action: 'convert' | 'split' | 'remove') {
    if (action === 'convert') {
      const openings = active.openings.map(o => ({ ...o, wall: Object.keys(walls).indexOf(String(o.wall)) }))
      if (update({ ...active, vertices: outline(active), openings })) setWall(0)
      return
    }
    if (typeof wall !== 'number' || !active.vertices) return
    const vertices = [...active.vertices]
    const split = action === 'split'
    const prev = (wall + vertices.length - 1) % vertices.length
    if (gap || (!split && active.openings.some(o => o.wall === prev))) {
      return setError('请先移除要修改的墙段上的门窗')
    }
    if (split) {
      vertices.splice(wall + 1, 0, { x: Math.round((edge.a.x + edge.b.x) / 2), y: Math.round((edge.a.y + edge.b.y) / 2) })
    } else vertices.splice(wall, 1)
    const openings = active.openings.map(o => ({
      ...o, wall: typeof o.wall === 'number' && o.wall > wall ? o.wall + (split ? 1 : -1) : o.wall,
    }))
    const next = polygonRoom({ ...active, openings }, vertices.map(p => ({ x: p.x + active.x, y: p.y + active.y })))
    if (update(next)) setWall(split ? wall + 1 : (wall + vertices.length - 1) % vertices.length)
  }

  function add(kind: ItemKind) {
    const x = kind === 'lamp' ? active.width - 45 : Math.round(active.width / 2)
    const y = { sofa: 65, bed: 110, table: Math.round(active.depth * .65), lamp: 50 }[kind]
    const next = placeItem(active, { x, y, rotation: 0, kind, binding_id: null })
    if (!next) return setError('没有找到能放下' + furniture[kind].label + '的空位，请调整布局')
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
        <button className="icon-button" aria-label="撤销" title="撤销" disabled={!step || busy || !!preview || !!drawing} onClick={() => travel(-1)}><Undo2 /></button>
        <button className="icon-button" aria-label="重做" title="重做" disabled={step === history.length - 1 || busy || !!preview || !!drawing} onClick={() => travel(1)}><Redo2 /></button>
        <button className="primary" disabled={!modified || busy || !!preview || conflict || !!drawing || !!collisions.length} onClick={() => void save()}>
          <Save />{busy ? '保存中…' : '保存户型'}
        </button>
      </div>
    </div>
    {!!collisions.length && <div className="fp-error" role="alert">
      {names.get(collisions[0].id)} · {collisions[0].message}。还剩 {collisions.length} 处
      <button className="secondary" onClick={locateConflict}>定位冲突</button>
    </div>}
    {(error || conflict) && <div className="fp-error fp-feedback" role="alert">
      <span>{error || '户型已在其他位置修改，请重新加载'}</span>
      {!conflict && <button aria-label="关闭提示" onClick={() => setError('')}><X size={18} /></button>}
      {conflict && <button className="secondary" onClick={() => { refresh(); void load() }}>重新加载</button>}
    </div>}
    <div inert={busy}>
      <div className="fp-add">
        <PanelsTopLeft size={19} />
        {drawing ? <><strong>绘制「{names.get(drawing)}」</strong>
          {sketch ? <>
            <span>点击转角，点起点闭合 · {sketch.length} 个点</span>
            <button className="secondary" disabled={!sketch.length} onClick={() => {
              setSketch(sketch.slice(0, -1))
              setError('')
            }}><Undo2 />退回一点</button>
            <button className="primary" onClick={finish} disabled={sketch.length < 3}><Check />完成绘制</button>
          </> : <span>拖出矩形，每边至少 1.5 米</span>}
          <button className="secondary" onClick={() => select(selected)}><X />取消绘制</button></> :
          <>
            {target ? <>
              <select aria-label="待绘制房间" value={target.id} onChange={e => setCandidate(e.target.value)}>
                {available.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}
              </select>
              <button className="secondary" onClick={() => { select(selected); setDrawing(target.id) }}><PenTool />绘制房间</button>
              <button className="secondary" onClick={() => { select(selected); setDrawing(target.id); setSketch([]) }}><Pentagon />绘制异形房间</button>
              <button className="secondary" onClick={() => place(false)}><SquareDashed />放入 4 × 3 m</button>
            </> : <span>{rooms.length ? '所有房间已放入户型' : '先添加房间，再绘制户型'}</span>}
            <button className="fp-create" onClick={create}><Plus size={17} />新建房间</button>
          </>}
      </div>
      <div className="fp-views">
        <section>
          <div className="fp-bar"><h2><Grid2X2 />2D 平面图</h2>
            <span>{sketch ? '点击加点 · 拖动平移' : drawing ? '拖动绘制' : empty ? '按实际尺寸绘制' :
              active.vertices ? '拖动顶点 · 点墙选中' : '拖动圆点调整墙体'}</span>
          </div>
          <div className="fp-view">
            <PlanBoard rooms={current} preview={preview} names={names} selected={active?.room_id ?? ''}
              item={item} drawing={drawing} select={select} change={change}
              sketch={sketch} addPoint={addPoint} wall={wall} setWall={setWall} selectedOpening={gapIndex} />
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
            <span>{draft && model === draft ? '草稿 · ' + area(draft.at(-1)!) + ' m²' :
              drawing && !model.length ? '等待绘制' : empty ? '示例 · 4 × 3 m' : '随平面图更新'}</span>
          </div>
          <div className="fp-view">
            {drawing && !model.length ? <div className="fp-empty">
              <div className="fp-sketch"><Pentagon /></div>
              <p>{sketch ? '画出有效轮廓后，这里会显示立体草稿。' : '在平面图中拖出房间，查看实时预览。'}</p>
            </div> : <PreviewBoundary>
              <Suspense fallback={<div className="fp-empty">正在加载 3D 预览…</div>}>
                <Preview rooms={model.length ? model : sample} selected={drawing || active?.room_id || 'sample'} lit={lit}
                  selectedOpening={drawing || empty ? undefined : gapIndex}
                  onLamp={empty || drawing ? undefined : select} />
              </Suspense>
            </PreviewBoundary>}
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
            <select aria-label="选择墙面" value={wall} onChange={e => setWall(active.vertices ? +e.target.value : e.target.value as Wall)}>
              {parts.map(p => <option key={p.wall} value={p.wall}>{wallName(p.wall)}</option>)}
            </select>
            {(['door', 'window'] as const).map(k =>
              <button key={k} title={k === 'door' ? '添加门' : '添加窗'} onClick={() => opening(k)}>
                {k === 'door' ? <><DoorOpen />门</> : <><Grid2X2 />窗</>}<Plus size={13} />
              </button>)}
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
        <div className="fp-wall">
          <b>{wallName(wall)} · {metres(edge.length)} m</b>
          {active.vertices ? <>
            <button onClick={() => editCorners('split')} disabled={parts.length >= 32}><GitCommitHorizontal />添加顶点</button>
            <button onClick={() => editCorners('remove')} disabled={parts.length <= 3}><Trash2 />删除起点</button>
          </> : <button onClick={() => editCorners('convert')}><Pentagon />转为异形房间</button>}
          <span>{gap ? '沿墙拖动把手调整位置' : '可连续添加门窗'} · 间隔至少 10 厘米</span>
          {gap && <div className="fp-opening">
            <select aria-label="选择门窗" value={gapIndex} onChange={e => setWall(wall, +e.target.value)}>
              {onWall.map((i, n) => {
                const o = active.openings[i]
                return <option key={i} value={i}>{n + 1} · {o.kind === 'door' ? '门' : '窗'} · {metres(o.offset ?? edge.length / 2)} m</option>
              })}
            </select>
            <div className="fp-dims">
              <Dimension key={active.room_id + ':' + gapIndex} label={gap.kind === 'door' ? '门中心距起点' : '窗中心距起点'}
                value={Math.round(gap.offset ?? edge.length / 2)}
                update={cm => update(moveOpening(active, gapIndex, cm))} invalid={setError} />
            </div>
            <button onClick={() => update(moveOpening(active, gapIndex))} disabled={gap.offset == null}>居中</button>
            {gap.kind === 'door' && <div className="fp-hinge" role="group" aria-label="门扇铰链方向">
              <span>铰链</span>
              {(['start', 'end'] as const).map(side =>
                <button key={side} aria-pressed={(gap.hinge ?? 'start') === side} onClick={() => setHinge(side)}>
                  {side === 'start' ? '靠起点' : '靠终点'}
                </button>)}
            </div>}
            <button className="fp-remove" onClick={removeOpening}><Trash2 />移除{gap.kind === 'door' ? '门' : '窗'}</button>
          </div>}
        </div>
        {picked && <div className="fp-picked">
          <strong>{furniture[picked.kind].label}</strong>
          <span>水平位置 {metres(picked.x)} m · 垂直位置 {metres(picked.y)} m</span>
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
