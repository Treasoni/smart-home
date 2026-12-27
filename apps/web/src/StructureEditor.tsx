import { useRef, useState, type PointerEvent } from 'react'
import { ArrowRight, Check, Move, Scan, Trash2 } from 'lucide-react'
import { Modal } from './Dialogs'
import { clamp, itemSize, metres, worldPoints, type Level, type PlanRoom, type Structure } from './plan'
import { findStructure, footprintFor, structureError } from './structures'
import './structures.css'

const titles = { stairs: '直跑楼梯', opening: '楼板开洞', void: '挑空' }
const descriptions = {
  stairs: '自动开洞。箭头指向上楼方向，虚线框是两端的落脚区。',
  opening: '贯穿上层楼板和下层天花板，楼下可以保留家具。',
  void: '上层洞口带护栏。连续楼层使用相同位置和尺寸，可形成多层挑空。',
}
const angles = { east: 0, south: 90, west: 180, north: 270 }
const directions = { east: '向右', south: '向下', west: '向左', north: '向上' }
type Direction = keyof typeof angles
type Props = {
  levels: Level[]; level: Level; reference?: Level; active?: PlanRoom; names: Map<string, string>
  connections: Structure[]; initial: Structure | 'new'; close: () => void; apply: (next: Level[]) => void
}

// Draw the very same footprint in both rooms and in the placement dialog.
export function StructureSymbol({ s, upper, invalid }: { s: Structure; upper?: boolean; invalid?: boolean }) {
  const { x, y, width: w, depth: h, direction } = s
  const vertical = direction === 'south' || direction === 'north'
  const run = vertical ? h : w, span = vertical ? w : h
  const n = Math.min(30, Math.ceil(run / 22))
  const color = invalid ? 'var(--red)' : s.kind === 'stairs' ? 'var(--accent)' : 'var(--reference)'
  const size = Math.min(w / 3, h / 2, 23)
  return <g data-structure={s.kind} stroke={color} fill="none" strokeWidth={2.3}>
    <title>{titles[s.kind]} · {w} × {h} cm</title>
    {direction && (upper === undefined ? [false, true] : [upper]).map(top => {
      const area = footprintFor(s, top)
      return <rect key={String(top)} x={area.x} y={area.y} width={area.width} height={area.depth}
        strokeDasharray="7 6" strokeWidth={1.6} opacity=".8" />
    })}
    <rect x={x} y={y} width={w} height={h} fill="var(--surface)" fillOpacity=".82" />
    <rect x={x} y={y} width={w} height={h} fill={color} fillOpacity=".1" />
    <g transform={`translate(${x + w / 2} ${y + h / 2})`}>
      {direction ? <g transform={`rotate(${angles[direction]})`}>
        {Array.from({ length: n - 1 }, (_, i) => {
          const u = run * ((i + 1) / n - .5)
          return <line key={i} x1={u} x2={u} y1={-span / 2} y2={span / 2} strokeWidth={1.4} opacity=".7" />
        })}
        <path d={`M${-run * .36} 0 H${run * .36} l-17 -11 m17 11 l-17 11`}
          strokeLinecap="round" strokeLinejoin="round" strokeWidth={4} />
      </g> : <>
        <path d={`M${-w / 2} ${-h / 2}l${w} ${h} M${w / 2} ${-h / 2}l${-w} ${h}`} opacity=".6" strokeDasharray="8 5" />
        {s.kind === 'void' && w > 10 && h > 10 && <rect x={-w / 2 + 5} y={-h / 2 + 5} width={w - 10} height={h - 10} />}
        <text textAnchor="middle" fontSize={size} y={size * .35} stroke="var(--surface)" strokeWidth={5}
          paintOrder="stroke" fill={color}>{s.kind === 'void' ? '挑空' : '开洞'}</text>
      </>}
    </g>
  </g>
}

function overlap(a: PlanRoom, b: PlanRoom) {
  return Math.max(0, Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x)) *
    Math.max(0, Math.min(a.y + a.depth, b.y + b.depth) - Math.max(a.y, b.y))
}

function Diagram({ lower, upper, s, others, invalid, change }: {
  lower: PlanRoom; upper: PlanRoom; s: Structure; others: Structure[]
  invalid: boolean; change: (s: Structure) => void
}) {
  const drag = useRef<{ x: number; y: number; pointer: number } | undefined>(undefined)
  const x = Math.min(lower.x, upper.x) - 24, y = Math.min(lower.y, upper.y) - 24
  const w = Math.max(lower.x + lower.width, upper.x + upper.width) - x + 24
  const h = Math.max(lower.y + lower.depth, upper.y + upper.depth) - y + 24
  function move(e: PointerEvent<SVGSVGElement>, start = false) {
    if (!e.isPrimary || (!start && drag.current?.pointer !== e.pointerId)) return
    const matrix = e.currentTarget.getScreenCTM()
    if (!matrix) return
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(matrix.inverse())
    if (start) {
      e.currentTarget.setPointerCapture(e.pointerId)
      const inside = p.x >= s.x && p.x <= s.x + s.width && p.y >= s.y && p.y <= s.y + s.depth
      drag.current = { x: inside ? p.x - s.x : s.width / 2, y: inside ? p.y - s.y : s.depth / 2, pointer: e.pointerId }
      if (inside) return
    }
    const snap = (value: number) => Math.round(value / 5) * 5
    change({ ...s, x: clamp(snap(p.x - drag.current!.x), lower.x, lower.x + lower.width),
      y: clamp(snap(p.y - drag.current!.y), lower.y, lower.y + lower.depth) })
  }
  return <svg className="st-map" aria-label="跨层对齐图" viewBox={[x, y, w, h].join(' ')}
    onPointerDown={e => { if (e.button === 0) move(e, true) }} onPointerMove={e => move(e)}
    onLostPointerCapture={() => { drag.current = undefined }}>
    {[lower, upper].map((room, i) => {
      const color = i ? 'var(--reference)' : 'var(--accent)'
      return <g key={room.room_id} fill={color} stroke={color}>
        <polygon points={worldPoints(room).map(p => p.x + ',' + p.y).join(' ')} fillOpacity=".07"
          strokeLinejoin="round" strokeDasharray={i ? '10 7' : undefined} strokeWidth={i ? 4 : 7} />
        {room.items.map((it, index) => {
          const box = itemSize(it)
          return <rect key={index} width={box.width} height={box.depth} x={-box.width / 2} y={-box.depth / 2}
            transform={`translate(${room.x + it.x} ${room.y + it.y}) rotate(${it.rotation})`} rx="4" fillOpacity=".17" />
        })}
      </g>
    })}
    {others.map(other => <g key={other.id} opacity=".5"><StructureSymbol s={other} /></g>)}
    <StructureSymbol s={s} invalid={invalid} />
  </svg>
}

export function StructureEditor({ levels, level, active, reference, initial, connections, names, close, apply }: Props) {
  const pairs = levels.slice(0, -1).flatMap((lower, i) => {
    const upper = levels[i + 1]
    return (level === lower || level === upper) && lower.rooms.length && upper.rooms.length ? [{ lower, upper }] : []
  })
  const [editing, setEditing] = useState(initial)
  const original = editing === 'new' ? undefined : editing
  const first = pairs.find(pair => pair.upper.id === original?.upper_level_id) ??
    pairs.find(pair => pair.upper === reference || pair.lower === reference) ??
    pairs.find(pair => pair.lower === level) ?? pairs[0]
  return <Modal title="跨层结构" close={close}>
    {!first ? <div className="st-panel"><p>需要在相邻的两层各放一个房间，让两间房有重叠区域。可先打开参考底图对齐。</p>
      <button className="primary" onClick={close}>返回画布</button></div> :
      <div className="st-panel">
        {!!connections.length && <label className="st-select">本层结构
          <select aria-label="本层结构" value={original?.id ?? ''} onChange={e =>
            setEditing(connections.find(c => c.id === e.target.value) ?? 'new')}>
            <option value="">＋ 新建跨层结构</option>
            {connections.map((s, i) => <option key={s.id} value={s.id}>{i + 1} · {titles[s.kind]} · {names.get(s.lower_room_id)} → {names.get(s.upper_room_id)}</option>)}
          </select>
        </label>}
        <Placement key={original?.id ?? ''} {...{ levels, original, first, pairs, names, active, apply, close }} />
      </div>}
  </Modal>
}

type Pair = { lower: Level; upper: Level }
function Placement({ levels, original, first, pairs, names, active, apply, close }:
  Pick<Props, 'levels' | 'names' | 'active' | 'apply' | 'close'> & { original?: Structure; first: Pair; pairs: Pair[] }) {
  const base = original ? levels.map(l => l.structures?.includes(original)
    ? { ...l, structures: l.structures.filter(s => s !== original) } : l) : levels
  function suggest({ lower, upper }: Pair, kind: Structure['kind'], a?: PlanRoom, b?: PlanRoom, preferred?: Structure) {
    const from = a ?? lower.rooms.find(r => r === active) ?? lower.rooms[0]
    const to = b ?? upper.rooms.find(r => r === active) ?? upper.rooms[0]
    const best = (rooms: PlanRoom[], target: PlanRoom) => rooms.reduce((p, q) => overlap(q, target) > overlap(p, target) ? q : p)
    const start = a ?? (b || to === active ? best(lower.rooms, to) : from)
    const end = b ?? (to === active && !a ? to : best(upper.rooms, start))
    const direction = preferred?.direction
    const found = findStructure(base, lower.id, start.room_id, end.room_id, kind, direction, preferred)
      ?? (direction && findStructure(base, lower.id, start.room_id, end.room_id, kind))
    if (found) return original ? { ...found, id: original.id } : found
    if (preferred) return preferred
    // Keep an editable candidate so a blocked location can be corrected manually.
    const run = Math.ceil(Math.min(600, upper.elevation - lower.elevation) * .8)
    const width = kind === 'stairs' ? run : kind === 'void' ? 150 : 80
    const depth = kind === 'stairs' ? 90 : width
    return { id: original?.id ?? 'link-' + crypto.getRandomValues(new Uint32Array(4)).join('-'),
      kind, lower_room_id: start.room_id, upper_room_id: end.room_id, upper_level_id: upper.id,
      x: start.x + Math.round((start.width - width) / 2), y: start.y + Math.round((start.depth - depth) / 2),
      width, depth, ...(kind === 'stairs' ? { direction: 'east' as const } : {}) }
  }
  const [s, set] = useState<Structure>(() => original ?? suggest(first, 'stairs'))
  const pair = pairs.find(p => p.upper.id === s.upper_level_id)!
  const { lower, upper } = pair
  const a = lower.rooms.find(r => r.room_id === s.lower_room_id)!
  const b = upper.rooms.find(r => r.room_id === s.upper_room_id)!
  const next = base.map(l => l.id === lower.id ? { ...l, structures: [...(l.structures ?? []), s] } : l)
  const others = base.flatMap(l => l.structures?.filter(o => [o.lower_room_id, o.upper_room_id].some(id =>
    id === a.room_id || id === b.room_id)) ?? [])
  const issue = !overlap(a, b) ? '两个房间没有重叠，请先用参考底图对齐房间' : structureError(next)
  function rotate(direction: Direction) {
    const turn = (angles[s.direction!] - angles[direction]) % 180 !== 0
    // With one odd side, opposite quarter turns must cancel the half-centimetre rounding.
    const dx = turn ? Math.trunc((s.width - s.depth) / 2) : 0
    set({ ...s, direction, width: turn ? s.depth : s.width, depth: turn ? s.width : s.depth, x: s.x + dx, y: s.y - dx })
  }
  const fields = { width: '宽度', depth: '进深', x: '距左墙', y: '距上墙' }
  return <>
    <div className="st-kinds" role="group" aria-label="结构类型">
      {(Object.keys(titles) as Structure['kind'][]).map(kind => <button key={kind} aria-pressed={s.kind === kind}
        onClick={() => { if (s.kind !== kind) set(suggest(pair, kind, a, b)) }}>
        <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" aria-hidden>
          <path strokeLinejoin="round" d={kind === 'stairs' ? 'M2 20h5v-5h5v-5h5V5h5' :
            kind === 'opening' ? 'M3 5h18v14H3z M4 6l16 12M4 18L20 6' : 'M3 5l9-3 9 3v13l-9 4-9-4z M3 5l9 4 9-4 M12 9v13 M3 11l9 4 9-4'} />
        </svg>{titles[kind]}</button>)}
    </div>
    <div className="st-grid">
      <div className="st-plan">
        <div className="st-legend"><span>{lower.name} · 下层</span><span>{upper.name} · 上层</span></div>
        <Diagram lower={a} upper={b} others={others} s={s} change={set} invalid={!!issue} />
        <p><Move size={15} />拖动调整位置，或点击空白处定位</p>
      </div>
      <div className="st-options">
        <div className="st-pair">
          {pairs.length > 1 ? <select aria-label="连接楼层" value={upper.id} onChange={e =>
            set(suggest(pairs.find(p => p.upper.id === e.target.value)!, s.kind))}>
            {pairs.map(p => <option key={p.upper.id} value={p.upper.id}>{p.lower.name} → {p.upper.name}</option>)}
          </select> : <strong>{lower.name} → {upper.name}</strong>}
          <span>高差 {metres(upper.elevation - lower.elevation)} m</span>
        </div>
        <div className="st-rooms">
          <label>下层房间<select value={a.room_id} onChange={e => set(suggest(pair, s.kind, lower.rooms.find(r => r.room_id === e.target.value)))}>
            {lower.rooms.map(r => <option key={r.room_id} value={r.room_id}>{names.get(r.room_id)}</option>)}
          </select></label>
          <ArrowRight size={16} />
          <label>上层房间<select value={b.room_id} onChange={e => set(suggest(pair, s.kind, a, upper.rooms.find(r => r.room_id === e.target.value)))}>
            {upper.rooms.map(r => <option key={r.room_id} value={r.room_id}>{names.get(r.room_id)}</option>)}
          </select></label>
        </div>
        {s.direction && <div className="st-direction" role="group" aria-label="上行方向">
          <span>上行方向</span>
          {(Object.keys(angles) as Direction[]).map(d => <button key={d} title={directions[d]} aria-label={directions[d] + '上楼'}
            aria-pressed={s.direction === d} onClick={() => rotate(d)}><ArrowRight size={17} style={{ transform: 'rotate(' + angles[d] + 'deg)' }} /></button>)}
        </div>}
        <div className="st-fields">
          {(Object.keys(fields) as (keyof typeof fields)[]).map(k => {
            const offset = k === 'x' || k === 'y' ? a[k] : 0
            return <label key={k}>{fields[k]}<span><input type="number" inputMode="numeric" step={1}
              aria-label={fields[k] + '（厘米）'} value={s[k] - offset} onFocus={e => e.target.select()}
              onChange={e => set({ ...s, [k]: offset + clamp(Number(e.target.value), 0, 2000) })} />cm</span></label>
          })}
        </div>
        <button className="st-auto" onClick={() => set(suggest(pair, s.kind, a, b, s))}><Scan size={16} />自动找位置</button>
      </div>
    </div>
    <p className="st-info" role={issue ? 'alert' : 'status'}>{issue || descriptions[s.kind]}</p>
    <div className="actions">
      {original && <button className="delete-link" onClick={() => apply(base)}><Trash2 size={15} />移除结构</button>}
      <button className="secondary" onClick={close}>取消</button>
      <button className="primary" disabled={!!issue} onClick={() => apply(next)}><Check size={16} />{original ? '应用修改' : '添加结构'}</button>
    </div>
  </>
}
