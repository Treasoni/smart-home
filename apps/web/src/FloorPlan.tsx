import { Component, lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from 'react'
import {
  Armchair, BedDouble, Box, Boxes, Check, DoorOpen, Grid2X2, LampFloor, PaintRoller, PanelsTopLeft, PenTool, Plus,
  Magnet, Redo2, RotateCw, Save, Sofa, SquareDashed, Table2, Trash2, Undo2, X, Pentagon, GitCommitHorizontal, SlidersHorizontal,
} from 'lucide-react'
import { flushSync } from 'react-dom'
import { ApiError } from './http'
import type { Room } from './rooms'
import {
  allRooms, area, collisionPairs, contain, edges, example, findSpace, furniture, ground, itemSize, metres, moveOpening, openingConflicts, openingError, placeOpening,
  mountableWall, outline, placeItem, planApi, polygonRoom, replaceRoom, resizeFixed, roomAt, squareMetres, validate, validateSharedOpenings, fits, wallName, walls,
  type Item, type ItemKind, type Level, type LoadedPlan, type Opening, type PlanRoom, type Point, type Structure, type Wall,
} from './plan'
import { Connections, FloorTools, RegionNames, StartFloor } from './FloorTools'
import { boundaryError, draftId, draftName, editLink, entrances, linkDraft, nearestSegment, wallKey, type LinkType, type Partition } from './floorEditing'
import { AffectedDevices, alignGap, conversionIssues, moveSharedWall, normalizeOpenings, sharedWalls, splitRoom,
  type ConversionIssue, type SharedWall } from './floorTopology'
import { drawWall } from './wallDrawing'
import { contourError, coversPoint } from './geometry'
import { followModels, removeModel } from './devicePosition'
import { openingHeight, openingWidth, sillHeight } from './swing'
import PlanBoard from './PlanBoard'
import { useUnderlays } from './FloorUnderlay'
import PlanLights from './PlanLights'
import LevelBar from './LevelBar'
import { ReferenceBar } from './Reference'
import { StructureEditor } from './StructureEditor'
import { reservedAreas, structureError } from './structures'
import { LightingControls, presetLighting } from './LightingControls'
import { FinishFields, ModelLibrary } from './ModelLibrary'
import { useCustomModels, usesModel, type CustomModel } from './customModels'
import { preset } from './furniture'
import { remapSurfaces, textureIds, type Target } from './surfaces'
import { useTextures } from './textures'
import SurfaceEditor from './SurfaceEditor'
import './floor-plan.css'

const Preview = lazy(() => import('./PlanPreview'))
const icons = { sofa: Sofa, bed: BedDouble, table: Table2, lamp: LampFloor }
const sample: PlanRoom[] = [
  { ...example('sample'), depth: 600, openings: [
    { wall: 'north', kind: 'window' }, { wall: 'east', kind: 'passage', offset: 150 },
    { wall: 'east', kind: 'door', offset: 450 },
  ] },
  { ...roomAt('dining', 400, 0, 300), items: [{ kind: 'table', x: 150, y: 150, rotation: 0, binding_id: null }] },
  { ...roomAt('bedroom', 400, 300, 300), items: [{ kind: 'bed', x: 160, y: 145, rotation: 0, binding_id: null }] },
]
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

function FurnitureFields({ room, picked, edit, invalid, remove, replace, model }: {
  room: PlanRoom; picked: Item; model?: CustomModel; edit: (next: Item, merge?: boolean) => void
  invalid: (message: string) => void; remove: () => void; replace: () => void
}) {
  const [angle, setAngle] = useState<string>()
  const { width, depth, height, ...original } = picked
  const size = itemSize(picked)
  const reset = model ? { ...original, width: model.width, depth: model.depth, height: model.height } : original
  const Icon = picked.kind === 'custom' ? Box : Object.hasOwn(icons, picked.kind) ? icons[picked.kind as keyof typeof icons] :
    { 座椅: Armchair, 床具: BedDouble, 桌几: Table2, 收纳: Box, 灯具: LampFloor }[furniture[picked.kind].category]
  return <div className="fp-picked" role="group" aria-label="家具属性">
    <div className="fp-item-title">
      <strong><Icon size={18} />{model?.name ?? preset(picked).label}</strong>
      <button className="fp-replace" disabled={!!picked.binding_id} title={picked.binding_id ? '请先解除灯具关联' : '从模型库选择新款式'}
        onClick={replace}>更换模型</button>
      <button disabled={picked.kind === 'custom'
        ? !model || (width === model.width && depth === model.depth && height === model.height)
        : width == null && depth == null && height == null}
        onClick={() => edit(reset)}>恢复默认尺寸</button>
      <button className="fp-remove" onClick={remove}><Trash2 />移除家具</button>
    </div>
    <div className="fp-dims">
      <Dimension label="家具宽" value={size.width} update={width => edit({ ...picked, width })} invalid={invalid} />
      <Dimension label="家具深" value={size.depth} update={depth => edit({ ...picked, depth })} invalid={invalid} />
      <Dimension label="家具高" value={size.height} update={height => edit({ ...picked, height })} invalid={invalid} />
      <Dimension label="水平位置" value={picked.x} update={x => edit({ ...picked, x })} invalid={invalid} />
      <Dimension label="垂直位置" value={picked.y} update={y => edit({ ...picked, y })} invalid={invalid} />
      <label>旋转角度<span>
        <input inputMode="numeric" aria-label="旋转角度（度）" value={angle ?? picked.rotation}
          onFocus={e => e.target.select()} onChange={e => setAngle(e.target.value)}
          onBlur={() => {
            if (angle === undefined) return
            setAngle(undefined)
            if (!/^\d{1,3}$/.test(angle) || +angle > 359) return invalid('旋转角度须为 0 至 359 的整数')
            if (+angle !== picked.rotation) edit({ ...picked, rotation: +angle })
          }}
          onKeyDown={e => {
            if (e.key === 'Enter') e.currentTarget.blur()
            if (e.key === 'Escape') setAngle(undefined)
          }} />
        °
      </span></label>
    </div>
    <button className="fp-quarter" aria-label={'旋转 ' + picked.rotation + '°'} title="顺时针旋转 90°"
      onClick={() => edit(contain(room, { ...picked, rotation: (picked.rotation + 90) % 360 }))}>
      <RotateCw />+90°
    </button>
    <FinishFields item={picked} edit={edit} invalid={invalid} />
  </div>
}

const openingNames = { door: '门', window: '窗', passage: '门洞' }
const doorNames = { single: '单开门', double: '双开门', sliding: '推拉门' } as const

function OpeningFields({ o, edit, invalid }: {
  o: Opening; edit: (next: Opening) => void; invalid: (message: string) => void
}) {
  const type = o.door_type ?? 'single'
  const door = o.kind === 'door'
  const side = type === 'sliding' ? 'slide' : 'hinge'
  function switchType(next: keyof typeof doorNames) {
    if (type === next) return
    // Keep the opening's position and dimensions, discard incompatible hardware.
    const { wall, width, height, offset } = o
    const opening: Opening = { wall, kind: 'door', width, height, offset, door_type: next }
    if (next !== 'sliding' && o.direction) opening.direction = o.direction
    edit(opening)
  }
  return <>
    <div className="fp-dims fp-gap-size">
      <Dimension label={openingNames[o.kind] + '宽'} value={openingWidth(o)}
        update={width => edit({ ...o, width })} invalid={invalid} />
      <Dimension label={openingNames[o.kind] + '高'} value={openingHeight(o)}
        update={height => edit({ ...o, height })} invalid={invalid} />
      {o.kind === 'window' && <Dimension label="窗台高度" value={sillHeight(o)}
        update={sill => edit({ ...o, sill })} invalid={invalid} />}
    </div>
    {door && <div className="fp-door-settings">
      <div className="fp-hinge" role="group" aria-label="门型">
        <span>门型</span>
        {(Object.keys(doorNames) as (keyof typeof doorNames)[]).map(k =>
          <button key={k} aria-pressed={type === k} onClick={() => switchType(k)}>{doorNames[k]}</button>)}
      </div>
      {type !== 'sliding' && <div className="fp-hinge" role="group" aria-label="开启方向">
        <span>开启</span>
        {(['in', 'out'] as const).map(direction =>
          <button key={direction} aria-pressed={(o.direction ?? 'in') === direction}
            onClick={() => { if ((o.direction ?? 'in') !== direction) edit({ ...o, direction }) }}>
            {direction === 'in' ? '向内开' : '向外开'}
          </button>)}
      </div>}
      {type !== 'double' && <div className="fp-hinge" role="group" aria-label={side === 'slide' ? '推拉收拢方向' : '门扇铰链方向'}>
        <span>{side === 'slide' ? '收拢' : '铰链'}</span>
        {(['start', 'end'] as const).map(k =>
          <button key={k} aria-pressed={(o[side] ?? 'start') === k}
            onClick={() => { if ((o[side] ?? 'start') !== k) edit({ ...o, [side]: k }) }}>
            {side === 'slide' ? '向' : '靠'}{k === 'start' ? '起点' : '终点'}
          </button>)}
      </div>}
      {type !== 'single' && <span className="fp-leaf-info">
        {type === 'double' ? '每扇宽 ' : '双轨 · 净开口 '}{openingWidth(o) / 200} m
      </span>}
    </div>}
  </>
}

type Props = {
  rooms: Room[]; create: () => void; refresh: () => void; dirty: RefObject<boolean>
  startRoom: string; startImport?: boolean; control: (id?: string) => void
}
type Snapshot = { levels: Level[]; changed: string; moved?: string }

export default function FloorPlan({ rooms, create, refresh, dirty, control, startRoom, startImport }: Props) {
  const [saved, setSaved] = useState<LoadedPlan>()
  const [history, setHistory] = useState<Snapshot[]>([{ levels: [ground], changed: ground.id }])
  const [levelId, setLevelId] = useState(ground.id)
  const [referenceId, setReferenceId] = useState('')
  const [structure, setStructure] = useState<Structure | 'new'>()
  const [referenceOpacity, setReferenceOpacity] = useState(45)
  const [crossSnap, setCrossSnap] = useState(true)
  const [step, setStep] = useState(0)
  const [preview, setPreview] = useState<PlanRoom[]>()
  const [selected, setSelected] = useState('')
  const [item, setItem] = useState(-1)
  const [library, setLibrary] = useState<'add' | 'replace'>()
  const [targetSurface, setTargetSurface] = useState<Target>()
  const [showCeiling, setShowCeiling] = useState(false)
  const [lighting, setLighting] = useState(() => presetLighting('day'))
  const [showLighting, setShowLighting] = useState(false)
  const [webgl, setWebgl] = useState(false)
  const [snapping, setSnapping] = useState(true)
  const [chosenWall, chooseWall] = useState<Wall>('north')
  const [chosenOpening, chooseOpening] = useState(-1)
  const [custom, setCustom] = useState<Opening>()
  const [sketch, setSketch] = useState<Point[]>()
  const [candidate, setCandidate] = useState('')
  const [drawing, setDrawing] = useState('')
  const [outlineMode, setOutlineMode] = useState(false)
  const [partition, setPartition] = useState<Partition>()
  const [link, setLink] = useState<{ key: string; point?: Point }>()
  const [blocked, setBlocked] = useState<{ wall: SharedWall; room?: PlanRoom; item?: Item }>()
  const [kept, setKept] = useState<string[]>([])
  const [naming, setNaming] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [dragError, setDragError] = useState('')
  const [conflict, setConflict] = useState(false)
  const deviceLabels = useRef(new Map<string, string>())
  const identify = useCallback((id: string, label: string) => { deviceLabels.current.set(id, label) }, [])
  const [lights, setLights] = useState<Record<string, string[]>>({})
  const illuminate = useCallback((id: string, ids: string[]) => {
    setLights(prev => prev[id]?.join() === ids.join() ? prev : { ...prev, [id]: ids })
  }, [])
  const lit = useMemo(() => Object.values(lights).flat(), [lights])
  const { levels } = history[step]
  const level = levels.find(l => l.id === levelId)!
  const { value: layer, controls: traceTools } = useUnderlays(levelId, !!startImport)
  const underlay = layer?.hidden ? undefined : layer
  const index = levels.indexOf(level)
  const adjacent = [levels[index - 1], levels[index + 1]].filter(Boolean)
  const reference = adjacent.find(l => l.id === referenceId && l.rooms.length)
  // Editing elevations or undoing a change can invalidate adjacency without switching floors.
  useEffect(() => {
    if (referenceId && !reference) setReferenceId('')
  }, [referenceId, reference])
  const current = level.rooms
  const connections = useMemo(() => levels.flatMap(l =>
    l.structures?.filter(s => l === level || s.upper_level_id === level.id) ?? []), [levels, level])
  const placed = useMemo(() => allRooms(levels), [levels])
  // An empty floor or a revision left by deleting a room is not a furnished plan.
  const firstLayout = !!placed.length && !!saved && !saved.levels.some(l => l.rooms.length)
  const textures = useTextures(current)
  const collection = useCustomModels(current, saved?.revision, !!library)
  const byId = new Map(collection.records.map(row => [row.id, row]))
  const layout = preview ?? current
  const names = new Map(rooms.map(r => [r.id, r.name]))
  for (const r of placed) {
    if (r.draft_name !== undefined) names.set(r.room_id, r.draft_name || '未命名')
  }
  const suggestedName = draftName(names)
  for (const r of preview ?? []) if (r.draft_name !== undefined) names.set(r.room_id, r.draft_name || '未命名')
  if (outlineMode && drawing) names.set(drawing, '楼层外轮廓')
  const available = rooms.filter(r => !placed.some(p => p.room_id === r.id))
  const target = available.find(r => r.id === candidate) ?? available[0]
  const active = layout.find(r => r.room_id === (drawing || selected)) ?? layout[0]
  const shared = useMemo(() => sharedWalls(current), [current])
  const common = shared.find(w => wallKey(w) === link?.key)
  const upgrading = saved?.converted === false && saved.levels.some(l => l.rooms.length)
  const reviews = useMemo(() => conversionIssues(current).filter(i =>
    (!i.align || upgrading) && !kept.includes(JSON.stringify(i))), [current, kept, upgrading])
  const picked = active?.items[item]
  const parts = active ? edges(active) : []
  const edge = parts.find(e => e.wall === chosenWall) ?? parts[0]
  const wall = edge?.wall
  const onWall = active?.openings.flatMap((o, i) => o.wall === wall &&
    (!common || common.openings.some(ref => ref.room_id === active.room_id && ref.index === i)) ? [i] : []) ?? []
  const gapIndex = onWall.includes(chosenOpening) ? chosenOpening : onWall[0] ?? -1
  const gap = active?.openings[gapIndex]
  const editing = custom ?? gap
  const modified = !!saved && (saved.levels !== levels || !!sketch?.length)
  const empty = !layout.length
  const total = +layout.reduce((s, r) => s + squareMetres(r), 0).toFixed(2)
  const collisions = useMemo(() => levels.flatMap(l => l.rooms.flatMap(r => [
    ...collisionPairs(r).map(([item]) => ({ id: r.room_id, item, opening: -1, message: '有家具重叠，请移开或删除后保存' })),
    ...openingConflicts(r, undefined, l.rooms).map(({ opening, item, message }) => ({ id: r.room_id, item, opening, message })),
  ])), [levels])
  const draft = sketch && sketch.length >= 3 ? [...current, polygonRoom(roomAt(drawing, 0, 0), sketch)] : undefined
  const model = draft && !validate(draft, current) ? draft : layout

  useEffect(() => {
    dirty.current = modified
    if (!modified) return
    function warn(e: BeforeUnloadEvent) { e.preventDefault(); e.returnValue = true }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty, modified])

  function decorate(target?: Target) {
    setTargetSurface(target)
    setShowCeiling(target === 'ceiling')
    if (target) setItem(-1)
  }

  function setWall(side: Wall, index = -1) {
    if (side !== chosenWall || index < 0) setLink(undefined)
    setCustom(undefined)
    chooseWall(side)
    chooseOpening(index)
    setError('')
  }

  function locateConflict() {
    const { id, item, opening } = collisions[0]
    const owner = levels.find(l => l.rooms.some(r => r.room_id === id))!
    if (owner !== level) switchLevel(owner)
    select(id, item)
    if (opening >= 0) setWall(owner.rooms.find(r => r.room_id === id)!.openings[opening].wall, opening)
  }

  function select(id: string, index = -1) {
    setPartition(undefined)
    setLink(undefined)
    setBlocked(undefined)
    setNaming('')
    setOutlineMode(false)
    if (index >= 0 && targetSurface) decorate()
    setCustom(undefined)
    setSelected(id)
    setItem(index)
    setDrawing('')
    setSketch(undefined)
    if (id !== selected) setWall('north')
    setError('')
    setDragError('')
  }

  function switchLevel(next: Level, roomId?: string) {
    setReferenceId('')
    setLevelId(next.id)
    setPreview(undefined)
    setCandidate('')
    decorate()
    setWall('north')
    select(roomId ?? next.rooms[0]?.room_id ?? '')
  }

  function openPlan(data: LoadedPlan) {
    // Conversion is a local view. No save or version bump happens on open.
    const next = { ...data, levels: data.levels.map(l => ({ ...l, rooms: normalizeOpenings(l.rooms) })) }
    const fromControl = !saved && startRoom && next.levels.find(l => l.rooms.some(r => r.room_id === startRoom))
    const initial = fromControl || next.levels.find(l => l.id === levelId) || next.levels.find(l => l.id === ground.id)!
    setHistory([{ levels: next.levels, changed: initial.id }])
    setStep(0)
    setSaved(next)
    setConflict(false)
    setKept([])
    switchLevel(initial, fromControl ? startRoom : undefined)
    if (!saved && !fromControl && startRoom) setCandidate(startRoom)
  }

  async function restore() {
    if (!saved || busy || !window.confirm('恢复首次转换前的户型？当前图纸和未保存修改将被替换。房间权限和设备设置保持不变。')) return
    setBusy(true)
    try {
      openPlan(await planApi.restore(saved.revision))
      refresh()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '恢复失败，当前图纸已保留')
      if (e instanceof ApiError && e.status === 409 && e.message.includes('户型已变更')) setConflict(true)
    } finally { setBusy(false) }
  }

  async function load() {
    if (modified && !window.confirm('重新加载会放弃当前的未保存修改，确定继续吗？')) return
    setBusy(true)
    try {
      openPlan(await planApi.load())
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '读取户型失败')
    } finally { setBusy(false) }
  }
  useEffect(() => { void load() }, [])
  useEffect(() => { if (startRoom) setCandidate(startRoom) }, [startRoom])

  async function save(destination: 'home' | 'room' | 'editor') {
    if (!saved || (!modified && !upgrading) || busy || conflict || preview || drawing || partition) return
    const blank = placed.find(r => r.draft_name !== undefined && !r.draft_name.trim())
    if (blank) {
      switchLevel(levels.find(l => l.rooms.includes(blank))!, blank.room_id)
      return setError('请填写区域名称，或关联已有房间')
    }
    for (const entry of levels) {
      const issue = validate(entry.rooms) || validateSharedOpenings(entry.rooms)
      if (issue) {
        if (entry !== level) switchLevel(entry)
        return setError(levels.length > 1 ? entry.name + ' · ' + issue : issue)
      }
    }
    const problem = structureError(levels)
    if (problem) return setError(problem)
    setBusy(true)
    setError('')
    try {
      const result = await planApi.save(saved, levels, true)
      if (placed.some(r => r.draft_name !== undefined)) {
        // Draft IDs now refer to real rooms. Do not replay a create on undo.
        await refresh()
        const id = active?.room_id
        openPlan(result)
        select(id ?? '')
      } else setSaved({ ...saved, ...result, levels })
      if (destination !== 'editor') {
        dirty.current = false
        control(destination === 'room' ? active?.room_id : undefined)
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setConflict(true)
      setError(e instanceof ApiError ? e.message : '保存失败，请重试')
    } finally { setBusy(false) }
  }

  function remember(next: Level[], changed: string, merge = false, moved?: string) {
    setNaming('')
    setBlocked(undefined)
    // A single drag in the colour picker or texture controls should undo in one step.
    const keep = merge && step > 0 && history[step].changed === changed && levels !== saved?.levels ? step : step + 1
    const states = [...history.slice(Math.max(0, keep - 49), keep), { levels: next, changed, moved }]
    setHistory(states)
    setStep(states.length - 1)
  }

  function withRooms(next: PlanRoom[]) {
    return levels.map(l => l === level ? { ...level, rooms: next } : l)
  }

  function connected(id: string) {
    return connections.some(s => s.lower_room_id === id || s.upper_room_id === id)
  }

  function editLevels(next: Level[], focus: Level, changed: string) {
    remember(next, changed)
    if (focus.id !== level.id) switchLevel(focus)
    else setError('')
  }

  function moveRoom(id: string) {
    const target = levels.find(l => l.id === id)
    if (!target || target === level || !active || preview || drawing) return
    if (active.open_sides?.length) return setError('请先把无墙分区改为实墙，再移动到其他楼层')
    if (connected(active.room_id)) return setError('房间已连接其他楼层，请先移除对应的跨层结构')
    // Keep the original coordinates if possible. Move the whole layout in one
    // history entry, including local geometry, finishes, items and bindings.
    const fits = (room: PlanRoom) => !validate([...target.rooms, room], target.rooms)
    let room = active
    if (!fits(room)) {
      const alternative = findSpace(target.rooms, room)
      if (!alternative || !fits(alternative)) return setError('目标楼层没有合适的空位，请先调整布局或门扇方向')
      room = alternative
    }
    const destination = { ...target, rooms: [...target.rooms, room] }
    const source = { ...level, rooms: current.filter(r => r !== active) }
    const next = levels.map(l => l === target ? destination : l === level ? source : l)
    const problem = structureError(next)
    if (problem) return setError(problem)
    remember(next, id, false, room.room_id)
    switchLevel(destination, room.room_id)
  }

  function confirmDetach(ids: string[], reason: string) {
    if (!ids.length) return true
    const labels = ids.map(id => deviceLabels.current.get(id) ?? '暂未同步的设备 ' + id.slice(0, 8))
    return window.confirm([reason, ...labels, '保留原房间和权限，只移除以上设备的图上关联？',
      '保存后可在 3D 家庭重新布置。取消可返回调整。'].join('\n'))
  }

  function detached(rooms: PlanRoom[], ids: string[]) {
    return rooms.map(r => ({ ...r,
      items: r.items.map(it => it.binding_id && ids.includes(it.binding_id) ? { ...it, binding_id: null } : it),
      ...(r.points && { points: r.points.filter(p => !ids.includes(p.binding_id)) }),
    }))
  }

  function change(next?: PlanRoom[], end = false, merge = false) {
    setDragError('')
    setBlocked(undefined)
    if (!next) { setPreview(undefined); return false }
    if (drawing && outlineMode) next = next.map(r => r.room_id === drawing ? { ...r, draft_name: suggestedName } : r)
    next = next.map(followModels)
    if (end) {
      const candidate = next
      const missing = next.flatMap(r => r.points?.filter(p => !coversPoint(outline(r), p) || p.z > r.height ||
        p.anchor === 'wall' && !mountableWall(r, p, candidate)).map(p => p.binding_id) ?? [])
      if (missing.length) {
        if (!confirmDetach(missing, '改墙会让以下点位离开原来的安装面。')) {
          setPreview(undefined)
          return false
        }
        next = detached(next, missing)
      }
    }
    const updated = withRooms(next)
    const issue = placed.length - current.length + next.length > 40 ? '全屋最多包含 40 个房间' :
      validate(next, current) || boundaryError(current, next, shared) || (connections.length ? structureError(updated) : '') ||
      (validateSharedOpenings(current) ? '' : validateSharedOpenings(next))
    if (end) setError(issue)
    else if (issue) setDragError(issue)
    setPreview(!end && !issue ? next : undefined)
    if (!end || issue) return !issue
    if (common && gapIndex >= 0 && active && current.length === next.length) {
      const owner = next.find(r => r.room_id === active.room_id)
      if (owner?.openings.length === active.openings.length && owner.openings[gapIndex] !== gap) {
        const target = sharedWalls(next).find(w => w.openings.some(o =>
          o.room_id === active.room_id && o.index === gapIndex))
        setLink(target ? { key: wallKey(target) } : undefined)
      }
    }
    remember(updated, level.id, merge)
    if (drawing) select(drawing)
    return true
  }

  function drawOutline(polygon: boolean) {
    select('')
    setDrawing(draftId())
    setOutlineMode(true)
    if (polygon) setSketch([])
  }

  function rectangle(width: number, depth: number) {
    const room = { ...roomAt(draftId(), 0, 0, width, depth), draft_name: suggestedName }
    if (change([room], true)) select(room.room_id)
  }

  function startPartition(virtual?: boolean, continuous?: boolean) {
    select(active.room_id)
    if (virtual !== undefined) setPartition({ id: draftId(), virtual, continuous })
  }

  function invalidGeometry(e: unknown, end: boolean) {
    setPreview(undefined)
    const message = e instanceof Error ? e.message : '请调整墙线位置'
    setDragError(end ? '' : message)
    if (end) setError(message)
  }

  function divide(id: string, a: Point, b: Point, end: boolean, source = current) {
    if (!partition) return
    try {
      if (partition.continuous) {
        if (!end) return
        if (a.x === b.x && a.y === b.y) {
          setPartition({ ...partition, from: b })
          setError('')
          return
        }
        const prior = new Set(current.map(r => r.room_id))
        const labels = new Map(names)
        let focus = id
        let enclosing = false
        const next = drawWall(source, a, b, draftId, () => { enclosing = true }).map(r => {
          if (prior.has(r.room_id)) return r
          const draft_name = draftName(labels)
          labels.set(r.room_id, draft_name)
          focus = r.room_id
          return { ...r, draft_name }
        })
        if (change(next, true)) {
          setSelected(focus)
          setPartition({ ...partition, from: b, enclosing })
        }
        return
      }
      const next = splitRoom(source, id, a, b, partition.id, partition.virtual).map(r =>
        r.room_id === partition.id ? { ...r, draft_name: suggestedName } : r)
      if (change(next, end) && end) select(partition.id)
    } catch (e) {
      if (end && e instanceof AffectedDevices && confirmDetach(e.ids, e.message)) {
        divide(id, a, b, true, detached(source, e.ids))
      } else invalidGeometry(e, end)
    }
  }

  function chooseShared(w: SharedWall, point?: Point) {
    const entry = entrances(current, w)[0]
    const side = w.sides.find(s => s.room_id === active?.room_id) ?? w.sides[0]
    select(entry?.room.room_id ?? side.room_id)
    setWall(entry?.opening.wall ?? side.wall, entry?.index)
    setLink({ key: wallKey(w), point })
  }

  function connect(kind: LinkType) {
    if (!common || (kind === 'virtual' && common.virtual) ||
      (kind === 'solid' && !common.virtual && !common.openings.length)) return
    const removing = kind === 'solid' ? common.openings.length : kind === 'virtual' && shared.some(w =>
      w.openings.length && w.sides.every(s => common.sides.some(o => o.room_id === s.room_id)))
    if (removing &&
      !window.confirm(kind === 'solid' ? '封闭这段墙上的全部门窗和门洞？' : '移除这两个区域共墙上的全部门窗和门洞，改为无墙分区？')) return
    try {
      const next = editLink(current, common, kind, active.room_id, gapIndex, link?.point)
      if (next === current || !change(next, true)) return
      const updated = sharedWalls(next).find(w => wallKey(w) === link?.key)
      const entry = updated && entrances(next, updated)[0]
      if (entry) {
        setSelected(entry.room.room_id)
        setWall(entry.opening.wall, entry.index)
      }
    } catch (e) { invalidGeometry(e, true) }
  }

  function shift(w: SharedWall, delta: Point, end: boolean) {
    setBlocked(undefined)
    try {
      const next = moveSharedWall(current, w, delta)
      if (next === current) { change(); return }
      if (change(next, end)) return
      const room = next.find(r => r.items.some(it => !fits(r, it, next)))
      const item = room?.items.find(it => !fits(room, it, next))
      const moved = sharedWalls(next)
      const segment = moved.find(s => wallKey(s) === wallKey(w))
      const conflict = room && item && segment ? nearestSegment(moved, segment, room, item) : segment
      setBlocked({ wall: conflict ?? w, room, item })
    } catch (e) { invalidGeometry(e, end) }
  }

  function resizeActive(key: keyof typeof dimensions, value: number) {
    if (key !== 'height') {
      const horizontal = key === 'width'
      const wall = shared.find(w => w.sides.some(s => s.room_id === active.room_id) &&
        (horizontal ? w.a.x === w.b.x && w.a.x === active.x + active.width :
          w.a.y === w.b.y && w.a.y === active.y + active.depth))
      if (wall) return shift(wall, { x: horizontal ? value - active.width : 0, y: horizontal ? 0 : value - active.depth }, true)
    }
    update(resizeFixed(active, { [key]: value }))
  }

  function reviewGap(issue: ConversionIssue) {
    try {
      if (change(alignGap(current, issue), true)) select(issue.room_id)
    } catch (e) { invalidGeometry(e, true) }
  }

  function travel(offset: number) {
    const index = step + offset
    const next = history[index].levels
    // Undo/redo must obey the same non-empty level protection as the dialog.
    if (saved?.levels.some(l => l.rooms.length && !next.some(n => n.id === l.id))) {
      return setError('请先移空并保存楼层，再撤销到删除该层的步骤')
    }
    setStep(index)
    const { changed, moved } = history[Math.max(step, index)]
    const destination = moved && next.find(l => l.rooms.some(r => r.room_id === moved))
    if (destination) return switchLevel(destination, moved)
    const focus = next.find(l => l.id === changed) ?? next.find(l => l.id === ground.id)!
    if (focus.id !== level.id) return switchLevel(focus)
    const room = focus.rooms.find(r => r.room_id === selected)
    const same = room && picked && room.items.length === active.items.length
    select(room?.room_id ?? focus.rooms[0]?.room_id ?? '', same ? item : -1)
    if (partition?.continuous && focus.rooms.length) setPartition({ ...partition, from: undefined, enclosing: false })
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

  function opening(input: Opening['kind'] | Opening) {
    if (active.openings.length >= 32) return setError('每个房间最多放置 32 个门窗')
    if (input === 'door' && common && !common.virtual && !common.openings.length) return connect('door')
    const candidate = typeof input === 'string' ? { wall, kind: input } : input
    const issue = openingError(active, edge, candidate)
    if (issue) return setError(issue)
    const next = placeOpening(active, edge, candidate, current)
    if (!next) return setError(candidate.kind === 'door'
      ? '没有合适的空位，请调整门宽、门型或开启方向'
      : '没有足够的空位放窗，距墙端和其他门窗至少留 10 厘米')
    const added = { ...active, openings: [...active.openings, next] }
    if (common && !sharedWalls(replaceRoom(current, added)).some(w => wallKey(w) === wallKey(common) &&
      w.openings.some(o => o.room_id === active.room_id && o.index === active.openings.length))) {
      return setError('开口不在选中的共墙段内，请调整位置或另选墙面')
    }
    if (update(added)) {
      setCustom(undefined)
      chooseOpening(active.openings.length)
      setItem(-1)
    }
  }

  function editOpening(next: Opening) {
    if (custom) {
      setCustom(next)
      setError('')
    } else update({ ...active, openings: active.openings.map((o, i) => i === gapIndex ? next : o) })
  }

  function removeOpening() {
    const openings = active.openings.filter((_, i) => i !== gapIndex)
    if (update({ ...active, openings })) chooseOpening(-1)
  }

  function editCorners(action: 'convert' | 'split' | 'remove') {
    if (action === 'convert') {
      const side = (w: Wall) => Object.keys(walls).indexOf(String(w))
      const openings = active.openings.map(o => ({ ...o, wall: side(o.wall) }))
      const converted = remapSurfaces(active, w => [side(w)])
      if (update({ ...converted, vertices: outline(active), openings })) setWall(side(wall))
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
    const remapped = remapSurfaces(active, side => {
      if (typeof side !== 'number' || side < wall) return [side]
      if (side === wall) return split ? [wall, wall + 1] : []
      return [side + (split ? 1 : -1)]
    })
    const next = polygonRoom({ ...remapped, openings }, vertices.map(p => ({ x: p.x + active.x, y: p.y + active.y })))
    if (update(next)) setWall(split ? wall + 1 : (wall + vertices.length - 1) % vertices.length)
  }

  function pruneHistory(references: (rooms: PlanRoom[]) => boolean) {
    // Retire snapshots that could otherwise resurrect a deleted asset.
    const states = history.filter(snapshot => !references(allRooms(snapshot.levels)))
    setHistory(states)
    setStep(states.indexOf(history[step]))
  }

  function chooseModel(choice: ItemKind | CustomModel) {
    if (!active) return '请先在户型中放入房间'
    const source = typeof choice === 'string' ? { kind: choice } : {
      kind: 'custom' as const, model_id: choice.id, width: choice.width, depth: choice.depth, height: choice.height,
    }
    const { kind } = source
    let updated: Item[]
    if (library === 'replace') {
      if (!picked || picked.binding_id) return '请先解除灯具关联'
      if (active.points?.some(p => p.item === item)) return '请先在 3D 家庭中移动或移除这个模型上的设备标记'
      const { x, y, rotation, color, material } = picked
      const replacement = { x, y, rotation, color, material, ...source, binding_id: null }
      updated = active.items.map((it, i) => i === item ? replacement : it)
    } else {
      if (active.items.length >= 32) return '每个房间最多放置 32 件家具'
      const base = typeof choice === 'string' ? furniture[choice] : { ...choice, label: choice.name }
      const x = kind === 'lamp' ? active.width - 45 : Math.round(active.width / 2)
      const y = kind === 'lamp' ? 50 : kind === 'sofa' ? 65 : kind === 'table' ? Math.round(active.depth * .65) :
        base.category === '床具' || base.category === '收纳' ? Math.ceil(base.depth / 2) + 10 : Math.round(active.depth / 2)
      const next = placeItem(active, { x, y, rotation: 0, ...source, binding_id: null }, current, reservedAreas(levels, active))
      if (!next) return '没有找到能放下' + base.label + '的空位，请调整布局'
      updated = [...active.items, next]
    }
    const next = replaceRoom(current, { ...active, items: updated })
    const updatedLevels = withRooms(next)
    const issue = validate(next, current) || structureError(updatedLevels)
    if (issue) return issue
    remember(updatedLevels, level.id)
    select(active.room_id, library === 'replace' ? item : active.items.length)
    return ''
  }

  function edit(next: Item, merge = false) {
    change(replaceRoom(current, { ...active, items: active.items.map((v, i) => i === item ? next : v) }), true, merge)
  }

  if (!saved) return <main className="container fp">
    {error ? <p role="alert">{error} <button className="secondary" onClick={() => void load()}>重试</button></p> : '正在读取户型…'}
  </main>

  return <main className="container fp">
    <div className="fp-heading">
      <div><h1>户型设计</h1><p>共 {levels.length} 层 · 本层 {layout.length} 个房间 · {total} m²</p>
        <button className="fp-visit" disabled={busy || !!preview || !!drawing || !!partition || (modified && (conflict || !!collisions.length))}
          onClick={() => modified ? void save(firstLayout ? 'editor' : 'room') : control(active?.room_id)}>
          {firstLayout ? <><Save size={15} />保存并继续编辑</> :
            <><Box size={15} />{modified ? '保存并进入 3D 家庭' : '进入 3D 家庭控制灯光'}</>}
        </button>
      </div>
      <div className="fp-actions">
        <span role="status" className={modified ? 'changed' : ''}>
          {modified ? '未保存' : saved.revision > 0 && <><Check size={15} />已保存</>}
        </span>
        <button className="icon-button" aria-label="撤销" title="撤销" disabled={!step || busy || !!preview || !!drawing || (!!partition && !partition.continuous)} onClick={() => travel(-1)}><Undo2 /></button>
        <button className="icon-button" aria-label="重做" title="重做" disabled={step === history.length - 1 || busy || !!preview || !!drawing || (!!partition && !partition.continuous)} onClick={() => travel(1)}><Redo2 /></button>
        <button className="primary" disabled={!modified || busy || !!preview || !!partition || conflict || !!drawing || !!collisions.length}
          onClick={() => void save(firstLayout ? 'home' : 'editor')}>
          <Save />{busy ? '保存中…' : '保存户型'}
        </button>
      </div>
    </div>
    {!!collisions.length && <div className="fp-error" role="alert">
      {names.get(collisions[0].id)} · {collisions[0].message}。还剩 {collisions.length} 处
      <button className="secondary" disabled={busy || !!drawing || !!preview} onClick={locateConflict}>定位冲突</button>
    </div>}
    {(error || conflict) && <div className="fp-error fp-feedback" role="alert">
      <span>{error || '户型已在其他位置修改，请重新加载'}</span>
      {!conflict && <button aria-label="关闭提示" onClick={() => { setError(''); setBlocked(undefined) }}><X size={18} /></button>}
      {conflict && <button className="secondary" onClick={() => { refresh(); void load() }}>重新加载</button>}
    </div>}
    {collection.failed && <div className="fp-error" role="alert">
      部分自定义模型未能加载，已保留占位和尺寸。
      <button className="secondary" onClick={collection.retry}>重试加载模型</button>
    </div>}
    {collection.limited && <div className="fp-error" role="status">
      模型和贴图总量超过预览内存预算，部分家具以等尺寸方块显示。可精简贴图后重新导入。
    </div>}
    {textures.failed && <div className="fp-error" role="alert">
      部分装修贴图暂时无法读取，已保留设置并显示底色。
      <button className="secondary" onClick={textures.retry}>重试加载贴图</button>
    </div>}
    {textures.limited && <div role="status">部分大图使用低分辨率预览，已保存的贴图不受影响。</div>}
    <div inert={busy}>
      {!saved.legacy && <LevelBar levels={levels} level={level}
        occupied={!!saved.levels.find(l => l.id === level.id)?.rooms.length}
        disabled={!!drawing || !!partition || !!preview} select={switchLevel} edit={editLevels} />}
      <div className="fp-prep">{traceTools}
        {!drawing && !partition && <RegionNames key={levelId} rooms={current} names={names} apply={next => change(next, true)} />}
      </div>
      {adjacent.length > 0 && <ReferenceBar key={levelId} adjacent={adjacent} level={level}
        reference={reference} select={setReferenceId} opacity={referenceOpacity} setOpacity={setReferenceOpacity}
        snap={crossSnap} setSnap={setCrossSnap} active={drawing ? undefined : active} names={names}
        apply={update} disabled={!!preview} />}
      {upgrading && <div className="fp-upgrade">
        <span>已按原图识别共墙。首次保存时将备份旧图，并停用旧版编辑。</span>
        {!modified && <button disabled={conflict || !!drawing || !!partition || !!preview} onClick={() => void save('editor')}>保存转换</button>}
      </div>}
      {saved.has_backup && <div className="fp-upgrade">
        <span>已保留转换前的户型</span>
        <button disabled={conflict || !!drawing || !!partition || !!preview} onClick={() => void restore()}>恢复原图</button>
      </div>}
      {!drawing && !partition && reviews.map((issue, i) => <div className="fp-upgrade review" key={i}>
        <button onClick={() => select(issue.room_id)}>待确认 {i + 1} · {names.get(issue.room_id)}</button>
        <span>{issue.message}</span>
        {issue.align && <>
          <button onClick={() => reviewGap(issue)}>对齐墙线</button>
          <button onClick={() => setKept([...kept, JSON.stringify(issue)])}>保留间隙</button>
        </>}
      </div>)}
      {active && !drawing && <FloorTools key={active.room_id} active={active} available={available} names={names}
        partition={partition} start={startPartition} divide={divide}
        removeWall={index => update({ ...active, partitions: active.partitions?.filter((_, i) => i !== index) })}
        rename={value => {
          if (change(replaceRoom(current, { ...active, draft_name: value }), true, naming === active.room_id)) setNaming(active.room_id)
        }}
        associate={id => {
          if (active.draft_name === undefined || !available.some(r => r.id === id)) return
          remember(linkDraft(levels, active.room_id, id), levelId)
          select(id)
        }} />}
      {drawing && <div className="fp-add"><PanelsTopLeft size={19} /><strong>绘制「{names.get(drawing)}」</strong>
          {sketch ? <>
            <span>点击转角，点起点闭合 · {sketch.length} 个点</span>
            <button className="secondary" disabled={!sketch.length} onClick={() => {
              setSketch(sketch.slice(0, -1))
              setError('')
            }}><Undo2 />退回一点</button>
            <button className="primary" onClick={finish} disabled={sketch.length < 3}><Check />完成绘制</button>
          </> : <span>拖出矩形，每边至少 0.5 米</span>}
          <button className="secondary" onClick={() => select(selected)}><X />取消绘制</button></div>}
      {structure && <StructureEditor levels={levels} level={level} active={active} names={names}
        reference={reference} initial={structure} connections={connections} close={() => setStructure(undefined)}
        apply={next => {
          remember(next, level.id)
          setStructure(undefined)
          setError('')
          setItem(-1)
        }} />}
      <div className="fp-views" onPointerDownCapture={() => {
        // Commit a colour or measurement before selection or a drag reads the item.
        const input = document.activeElement
        if (input instanceof HTMLInputElement && input.closest('.fp-dims, .fp-color-entry')) flushSync(() => input.blur())
      }}>
        <section>
          <div className="fp-bar"><h2><Grid2X2 />2D 平面图</h2>
            {!empty && !drawing && <button className="fp-snap" aria-pressed={snapping} aria-label="吸附对齐"
              title="移动和旋转时吸附对齐 · 按住 Alt 暂停" onClick={() => setSnapping(!snapping)}>
              <Magnet size={14} />{reference ? '家具吸附' : '吸附'}
            </button>}
            <span>{partition?.continuous ? '点选或拖动画墙' : partition ? '拖动划分区域' : sketch ? '点击加点 · 拖动平移' : drawing ? '拖动绘制' : empty ? '按实际尺寸绘制' :
              picked ? '拉角调尺寸 · 拖圆柄旋转' : active.vertices ? '拖动顶点 · 点墙选中' : '拖动圆点调整墙体'}</span>
          </div>
          <div className="fp-view">
            <PlanBoard key={levelId} rooms={current} underlay={underlay} preview={preview} names={names} models={byId} textures={textures.images}
              connections={connections} editStructure={setStructure}
              partition={partition} divide={divide} common={common} chooseShared={chooseShared} shift={shift}
              blockedWall={blocked} clearBlocked={() => setBlocked(undefined)} issues={reviews}
              reference={reference} referenceOpacity={referenceOpacity} crossSnap={crossSnap}
              selected={active?.room_id ?? ''}
              item={item} snapping={snapping} drawing={drawing} select={select} change={change}
              sketch={sketch} addPoint={addPoint} wall={wall} setWall={(side, index, owner) => {
                setWall(side, index)
                const match = shared.find(w => w.openings.some(o => o.room_id === owner && o.index === index))
                if (match) setLink({ key: wallKey(match) })
                if (targetSurface && index === undefined) decorate('wall')
              }} selectedOpening={custom ? -1 : gapIndex} />
            {dragError && <div className="fp-error">{dragError}</div>}
            {empty && !drawing && !reference && !underlay && <StartFloor draw={drawOutline} rectangle={rectangle} />}
            {empty && !drawing && (reference || underlay) && <div className="fp-trace">
              <button onClick={() => drawOutline(false)}>画矩形外框</button>
              <button onClick={() => drawOutline(true)}>逐点画外框</button>
            </div>}
          </div>
          {!drawing && !partition && <Connections rooms={current} walls={shared} selected={common} names={names}
            active={active?.room_id ?? ''} index={gapIndex} choose={chooseShared} connect={connect} move={shift} />}
        </section>
        <section>
          <div className="fp-bar fp-preview-bar"><h2><Box />3D 实时预览</h2>
            <span>{draft && model === draft ? '草稿 · ' + area(draft.at(-1)!) + ' m²' :
              drawing && !model.length ? '等待绘制' : empty ? (levels.length > 1 ? '本层暂无房间' : '整层示例 · 7 × 6 m') : !drawing && active?.items.length ? '点选家具可调外观' : '随平面图更新'}</span>
            <button aria-expanded={showLighting} aria-controls="fp-lighting" disabled={!model.length && (levels.length > 1 || !!drawing)}
              onClick={() => setShowLighting(!showLighting)}><SlidersHorizontal size={15} />光照设置</button>
          </div>
          <div className="fp-view">
            {!model.length && !drawing && levels.length > 1 ? <div className="fp-empty">
              <div className="fp-sketch"><Box /></div>
              <h3>本层暂无房间</h3><p>画好外轮廓，即可预览这一层。</p>
            </div> : drawing && !model.length ? <div className="fp-empty">
              <div className="fp-sketch"><Pentagon /></div>
              <p>{sketch ? '画出有效轮廓后，这里会显示立体草稿。' : '在平面图中拖出矩形，查看实时预览。'}</p>
            </div> : <PreviewBoundary>
              <Suspense fallback={<div className="fp-empty">正在加载 3D 预览…</div>}>
                <Preview levelId={level.id} rooms={model.length ? model : sample} selected={drawing || active?.room_id || 'sample'} lit={lit}
                  structureLevels={levels}
                  lighting={lighting} onLightingChange={setLighting} onRenderer={setWebgl}
                  customModels={collection.models}
                  textures={textures.images} showCeiling={showCeiling} onCeilingChange={setShowCeiling}
                  inspectingWall={targetSurface === 'wall' && !drawing ? wall : undefined}
                  selectedItem={drawing || empty || !picked ? undefined : item}
                  selectedOpening={drawing || empty || custom || picked ? undefined : gapIndex}
                  onItem={empty || drawing || partition ? undefined : select} />
              </Suspense>
            </PreviewBoundary>}
          </div>
        </section>
      </div>

      {!partition && !drawing && <div className="fp-add fp-extra">
          <span>其他工具</span>
          {target ? <>
              <select aria-label="待绘制房间" value={target.id} onChange={e => setCandidate(e.target.value)}>
                {available.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}
              </select>
              <button className="secondary" onClick={() => { select(selected); setDrawing(target.id) }}><PenTool />绘制房间</button>
              <button className="secondary" onClick={() => { select(selected); setDrawing(target.id); setSketch([]) }}><Pentagon />绘制异形房间</button>
              <button className="secondary" onClick={() => place(false)}><SquareDashed />放入 4 × 3 m</button>
              {empty && <button className="secondary" onClick={() => place(true)}>使用示例布局</button>}
            </> : null}
            <button className="fp-create" onClick={create}><Plus size={17} />新建房间</button>
            {adjacent.length > 0 && <button className="secondary fp-connect" disabled={!!preview}
              aria-label="跨层结构" onClick={() => setStructure('new')}>
              <GitCommitHorizontal size={17} />楼梯、开洞与挑空{connections.length > 0 && <b>{connections.length}</b>}
            </button>}
            {empty && <button className="secondary" onClick={() => setLibrary('add')} aria-label="家具模型库">
              <Boxes size={17} />管理模型
            </button>}
      </div>}

      {showLighting && (!!model.length || (!drawing && levels.length === 1)) &&
        <LightingControls value={lighting} change={setLighting} webgl={webgl} />}

      {active && !drawing && !partition && <section className="fp-panel" aria-label="房间布局">
        <div className="fp-measure">
          <select aria-label="当前房间" value={active.room_id} onChange={e => select(e.target.value)}>
            {layout.map(r => <option key={r.room_id} value={r.room_id}>{names.get(r.room_id) ?? '已移除房间'}</option>)}
          </select>
          <b>{area(active)} m²</b>
          <button className="fp-decor-toggle" aria-expanded={!!targetSurface}
            onClick={() => decorate(targetSurface ? undefined : 'walls')}><PaintRoller />空间装修</button>
          <div className="fp-dims">
            {(Object.keys(dimensions) as (keyof typeof dimensions)[]).map(key =>
              <Dimension key={active.room_id + key} label={dimensions[key]} value={active[key]}
                update={cm => resizeActive(key, cm)} invalid={setError} />)}
          </div>
          {levels.length > 1 && <select className="fp-move-level" aria-label="移动房间到楼层" value=""
            disabled={!!preview} onChange={e => moveRoom(e.target.value)}>
            <option value="" disabled>移动到楼层</option>
            {levels.filter(l => l !== level).map(l => <option key={l.id} value={l.id}>{l.name}</option>)}
          </select>}
          <button className="fp-remove" onClick={() => {
            const affected = [...active.items.flatMap(i => i.binding_id ? [i.binding_id] : []),
              ...active.points?.map(p => p.binding_id) ?? []]
            if (!confirmDetach(affected, '移出房间会移除以下标记。')) return
            const next = current.filter(r => r.room_id !== active.room_id).map(r =>
              r.open_sides?.includes(active.room_id) ? { ...r, open_sides: r.open_sides.filter(id => id !== active.room_id) } : r)
            if (change(next, true)) select('')
          }}><Trash2 />移出图纸</button>
        </div>
        {targetSurface && <SurfaceEditor room={active} rooms={placed} wall={wall} pickWall={setWall}
          target={targetSurface} select={decorate} images={textures.images}
          edit={(next, merge) => change(replaceRoom(current, next), true, merge)}
          forget={id => pruneHistory(rooms => textureIds(rooms).has(id))} />}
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
            <button className="fp-open-library" onClick={() => setLibrary('add')} aria-label="家具模型库">
              <Boxes />模型库
            </button>
            {(Object.keys(icons) as (keyof typeof icons)[]).map(k => {
              const Icon = icons[k]
              return <button key={k} onClick={() => setError(chooseModel(k))} aria-label={'添加' + furniture[k].label}>
                <Icon />{furniture[k].label}
              </button>
            })}
          </div>
          {!!active.items.length && <select aria-label="选择家具" value={picked ? item : -1} onChange={e => setItem(+e.target.value)}>
            <option value="-1">选择家具</option>
            {active.items.map((v, i) => <option key={i} value={i}>{i + 1} · {byId.get(v.model_id ?? '')?.name ?? preset(v).label}</option>)}
          </select>}
        </div>
        {picked && <FurnitureFields key={active.room_id + ':' + item + (picked.model_id ?? picked.kind)} room={active} picked={picked}
          model={byId.get(picked.model_id ?? '')}
          replace={() => setLibrary('replace')}
          edit={edit} invalid={setError} remove={() => {
            const affected = active.points?.filter(p => p.item === item).map(p => p.binding_id) ?? []
            if (picked.binding_id) affected.push(picked.binding_id)
            if (confirmDetach(affected, '该模型已关联设备。') && update(removeModel(active, item))) setItem(-1)
          }} />}
        <div className="fp-wall">
          <b>{wallName(wall)} · {metres(edge.length)} m</b>
          {active.vertices ? <>
            <button onClick={() => editCorners('split')} disabled={parts.length >= 32}><GitCommitHorizontal />添加顶点</button>
            <button onClick={() => editCorners('remove')} disabled={parts.length <= 3}><Trash2 />删除起点</button>
          </> : <button onClick={() => editCorners('convert')}><Pentagon />转为异形房间</button>}
          <button aria-pressed={!!custom} onClick={() => {
            setCustom(custom ? undefined : { wall, kind: 'door' })
            setError('')
          }}><SlidersHorizontal />自定义添加</button>
          <span>{custom ? '设置好尺寸后放入最近的空位' : gap ? '拖动中心移动 · 拖两端调宽' : '可连续添加门窗'} · 间隔至少 10 厘米</span>
          {editing && <div className="fp-opening" key={custom ? 'custom' : active.room_id + ':' + gapIndex}>
            {custom ? <select aria-label="新增门窗类别" value={custom.kind} onChange={e => {
              setCustom({ wall, kind: e.target.value as Opening['kind'] })
              setError('')
            }}>
              <option value="door">新增门</option><option value="passage">新增开放门洞</option><option value="window">新增窗</option>
            </select> : <>
              <select aria-label="选择门窗" value={gapIndex} onChange={e => setWall(wall, +e.target.value)}>
                {onWall.map((i, n) => {
                  const o = active.openings[i]
                  return <option key={i} value={i}>{n + 1} · {o.kind === 'door' ? doorNames[o.door_type ?? 'single'] : openingNames[o.kind]} · {metres(o.offset ?? edge.length / 2)} m</option>
                })}
              </select>
              <div className="fp-dims">
                <Dimension label={openingNames[gap.kind] + '中心距起点'}
                  value={Math.round(gap.offset ?? edge.length / 2)}
                  update={cm => update(moveOpening(active, gapIndex, cm))} invalid={setError} />
              </div>
              <button onClick={() => update(moveOpening(active, gapIndex))} disabled={gap.offset == null}>居中</button>
            </>}
            <OpeningFields key={editing.kind} o={editing} edit={editOpening} invalid={setError} />
            {custom ? <div className="fp-install">
              <button onClick={() => { setCustom(undefined); setError('') }}>取消</button>
              <button className="primary" onClick={() => opening(custom)}><Plus />放置{openingNames[custom.kind]}</button>
            </div> : <button className="fp-remove" onClick={removeOpening}><Trash2 />移除{openingNames[gap.kind]}</button>}
          </div>}
        </div>
      </section>}
      {library && <ModelLibrary choose={chooseModel} close={() => setLibrary(undefined)}
        collection={collection} rooms={current} placed={placed} forget={id => {
          collection.deleted(id)
          pruneHistory(rooms => usesModel(rooms, id))
        }}
        replacing={library === 'replace' ? picked : undefined} />}
      {current.map(r => {
        const lamp = !drawing && active?.room_id === r.room_id && picked?.kind === 'lamp' ? r.items[item] : undefined
        if (r.draft_name !== undefined) return lamp ? <div className="fp-lights" key={r.room_id}>保存户型后可关联这个区域的灯具。</div> : null
        return (lamp || r.points?.length || r.items.some(i => i.binding_id)) ? <PlanLights key={r.room_id} room={r}
          lamp={lamp} update={edit} illuminate={illuminate} identify={identify} /> : null
      })}
    </div>
  </main>
}
