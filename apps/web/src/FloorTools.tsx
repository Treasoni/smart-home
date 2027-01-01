import { useState } from 'react'
import { Check, Columns2, PenTool, Pentagon, Ruler, ScanLine, X } from 'lucide-react'
import { area, bounds, metres, outline, worldPoints, type PlanRoom, type Point } from './plan'
import { Modal } from './Dialogs'
import { labelPoint } from './geometry'
import type { Room } from './rooms'
import { entrances, linkLabel, linkLabels, wallKey, type LinkType, type Partition } from './floorEditing'
import type { SharedWall } from './floorTopology'

function Measure({ label, value, set }: { label: string; value: string; set: (v: string) => void }) {
  return <label>{label}
    <input inputMode="decimal" aria-label={label + '（米）'} required pattern="[0-9]{1,2}([.][0-9]{1,2})?"
      title="请填写米数，最多保留两位小数" value={value} onFocus={e => e.target.select()} onChange={e => set(e.target.value)} />m
  </label>
}

const cm = (value: string) => Math.round(Number(value) * 100)

export function StartFloor({ draw, rectangle }: {
  draw: (polygon: boolean) => void; rectangle: (width: number, depth: number) => void
}) {
  const [width, setWidth] = useState('7'), [depth, setDepth] = useState('6')
  return <div className="fp-empty fp-start">
    <h3>画楼层外轮廓</h3>
    <p>先画整层，再用隔墙或虚线分出房间。</p>
    <div>
      <button className="primary" onClick={() => draw(false)}><PenTool size={16} />画矩形外框</button>
      <button className="secondary" onClick={() => draw(true)}><Pentagon size={16} />逐点画外框</button>
    </div>
    <form className="fp-form" onSubmit={e => { e.preventDefault(); rectangle(cm(width), cm(depth)) }}>
      <Measure label="面宽" value={width} set={setWidth} />
      <Measure label="进深" value={depth} set={setDepth} />
      <button type="submit"><Ruler size={15} />按尺寸生成</button>
    </form>
  </div>
}

type Props = {
  active: PlanRoom; available: Room[]; names: Map<string, string>
  partition?: Partition; start: (virtual?: boolean, continuous?: boolean) => void
  removeWall: (index: number) => void
  divide: (id: string, a: Point, b: Point, end: boolean) => void
  rename: (value: string) => void; associate: (id: string) => void
}

export function FloorTools({ active, available, names, partition, start, divide, rename, associate, removeWall }: Props) {
  const [vertical, setVertical] = useState(true)
  const [value, set] = useState<string>()
  const name = names.get(active.room_id)
  const dimension = vertical ? active.width : active.depth
  const half = String(metres(Math.round(dimension / 2)))
  if (partition?.continuous) return <div className="fp-tools fp-pen">
    <b><PenTool size={16} /> 连续画墙</b>
    <span>{partition.enclosing ? '独立房间已闭合。外围以虚线分成两个相通区域，可分别命名。' :
      partition.from ? '点下一个转角继续，或拖动另起一段' : '拖动画墙，或依次点墙角。闭合自动分房。'}</span>
    <button className="secondary" disabled={!partition.from} onClick={() => start(false, true)}>另起一段</button>
    <button className="primary" onClick={() => start()}><Check size={16} />结束画墙</button>
  </div>
  if (partition) return <div className="fp-tools">
    <b>{partition.virtual ? '画无墙分区' : '画隔墙'}</b>
    <span>在图上拖一条线，自动延伸到两端。</span>
    <form className="fp-form" onSubmit={e => {
      e.preventDefault()
      const { x, y, width, depth } = active
      const d = cm(value ?? half)
      if (vertical) divide(active.room_id, { x: x + d, y }, { x: x + d, y: y + depth }, true)
      else divide(active.room_id, { x, y: y + d }, { x: x + width, y: y + d }, true)
    }}>
      <b>{name}</b>
      <select aria-label="分割方向" value={vertical ? 'vertical' : 'horizontal'}
        onChange={e => { setVertical(e.target.value === 'vertical'); set(undefined) }}>
        <option value="vertical">竖向</option><option value="horizontal">横向</option>
      </select>
      <Measure label={vertical ? '距左边' : '距上边'} value={value ?? half} set={set} />
      <button type="submit"><Check size={16} />按尺寸划分</button>
    </form>
    <button onClick={() => start()}><X size={16} />取消划分</button>
  </div>
  return <div className="fp-tools">
    <button className="primary" onClick={() => start(false, true)}><PenTool size={16} />连续画墙</button>
    <button className="secondary" onClick={() => start(false)}><Columns2 size={16} />画隔墙</button>
    <button className="secondary" onClick={() => start(true)}><ScanLine size={16} />画无墙分区</button>
    {active.draft_name !== undefined ? <>
      <label>区域名称<input value={active.draft_name} maxLength={40} placeholder="例如客厅"
        onFocus={e => e.target.select()} onChange={e => rename(e.target.value)} /></label>
      {available.length > 0 && <select aria-label="关联已有房间" value="" onChange={e => associate(e.target.value)}>
        <option value="" disabled>关联已有房间</option>
        {available.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}
      </select>}
    </> : <b>{name}</b>}
    {active.partitions?.length ? <details className="fp-short-list">
      <summary>短墙 {active.partitions.length} 段</summary>
      {active.partitions.map(({ a, b }, i) => <button key={i} className="secondary" onClick={() => removeWall(i)}>
        移除短墙 {i + 1} · {metres(Math.hypot(a.x - b.x, a.y - b.y))} m
      </button>)}
    </details> : <span>点区域选房间，点隔墙设置通道</span>}
  </div>
}

export function Connections({ rooms, names, walls, selected, active, index, choose, connect, move }: {
  rooms: PlanRoom[]; names: Map<string, string>; walls: SharedWall[]; selected?: SharedWall
  active: string; index: number; choose: (w: SharedWall) => void
  connect: (kind: LinkType) => void; move: (wall: SharedWall, delta: Point, end: boolean) => void
}) {
  if (!walls.length) return null
  const relevant = walls.filter(w => w.sides.some(s => s.room_id === active))
  const peer = (w: SharedWall) => w.sides.find(s => s.room_id !== active)?.room_id
  function segment(w: SharedWall) {
    const same = relevant.filter(other => peer(other) === peer(w))
    return same.length < 2 ? '' : ' · 第 ' + (same.indexOf(w) + 1) + ' 段'
  }
  const entries = selected && entrances(rooms, selected)
  const entry = entries?.find(e => e.room.room_id === active && e.index === index) ?? entries?.[0]
  const type = selected?.virtual ? 'virtual' : entry?.opening.kind ?? 'solid'
  return <div className="fp-links" role="group" aria-label="房间连接">
    <div><b>相邻房间</b>
      {relevant.length === 0 && <span>当前区域没有共墙</span>}
      {relevant.map(w => <button key={wallKey(w)} aria-pressed={w === selected} onClick={() => choose(w)}>
        {w.sides.map(s => names.get(s.room_id)).join(' ↔ ')} · {linkLabel(rooms, w)}{segment(w)}
      </button>)}
    </div>
    {selected && <div className="fp-link-options">
      {(Object.keys(linkLabels) as LinkType[]).map(kind =>
        <button key={kind} aria-pressed={type === kind} onClick={() => connect(kind)}>{linkLabels[kind]}</button>)}
      {(selected.a.x === selected.b.x || selected.a.y === selected.b.y) &&
        <WallPosition key={wallKey(selected) + '/' + selected.a.x + '/' + selected.a.y}
          wall={selected} rooms={rooms} move={move} />}
    </div>}
  </div>
}

function WallPosition({ wall, rooms, move }: Pick<Parameters<typeof Connections>[0], 'rooms' | 'move'> & { wall: SharedWall }) {
  const vertical = wall.a.x === wall.b.x
  const origin = bounds(rooms)
  const current = vertical ? wall.a.x - origin.x : wall.a.y - origin.y
  const [value, set] = useState(String(metres(current)))
  return <form className="fp-form" onSubmit={e => {
    e.preventDefault()
    const delta = cm(value) - current
    if (delta) move(wall, vertical ? { x: delta, y: 0 } : { x: 0, y: delta }, true)
    set(String(metres(current)))
  }}>
    <Measure label={vertical ? '距楼层左边' : '距楼层上边'} value={value} set={set} />
    <button type="submit">移动整条墙线</button>
  </form>
}

// Names stay in the editor history until the whole floor is saved. An
// existing room keeps its identity, access grants and original name.
export function RegionNames({ rooms, names, apply }: {
  rooms: PlanRoom[]; names: Map<string, string>; apply: (next: PlanRoom[]) => boolean
}) {
  const [drafts, setDrafts] = useState<Map<string, string>>()
  const [active, setActive] = useState('')
  const candidates = rooms.filter(r => r.draft_name !== undefined)
  if (candidates.length < 2) return null
  const box = bounds(rooms)
  const size = Math.max(box.width, box.depth) / 17
  const used = new Set([...names].filter(([id]) => !drafts?.has(id)).map(([, name]) => name.trim()))
  let error = ''
  for (const value of drafts?.values() ?? []) {
    const name = value.trim()
    if (!name) { error = '请填写所有新区域的名称'; break }
    if (used.has(name)) { error = '「' + name + '」已存在。可在画布上选中区域，关联已有房间。'; break }
    used.add(name)
  }
  return <>
    <button className="secondary" onClick={() => {
      setActive(candidates[0].room_id)
      setDrafts(new Map(candidates.map(r => [r.room_id, r.draft_name!])))
    }}>整层命名</button>
    {drafts && <Modal title="整层命名" close={() => setDrafts(undefined)}>
      <form className="fp-name-grid" onSubmit={event => {
        event.preventDefault()
        if (error) return
        const next = rooms.map(r => drafts.has(r.room_id) ? { ...r, draft_name: drafts.get(r.room_id)!.trim() } : r)
        if (apply(next)) setDrafts(undefined)
      }}>
        <svg role="img" aria-label="本层区域编号" viewBox={[box.x - 10, box.y - 10, box.width + 20, box.depth + 20].join(' ')}>
          {rooms.map(r => {
            const i = candidates.indexOf(r)
            const p = labelPoint(outline(r), [], 0)
            return <g key={r.room_id}>
              <polygon points={worldPoints(r).map(v => v.x + ',' + v.y).join(' ')}
                stroke="var(--muted)" strokeWidth={size / 14} fill={active === r.room_id ? 'var(--tint)' : 'var(--surface)'} />
              {i !== -1 && <text x={r.x + p.x} y={r.y + p.y} dominantBaseline="central" textAnchor="middle"
                fontSize={size} fontWeight="650" fill={active === r.room_id ? 'var(--accent)' : 'var(--text)'}>{i + 1}</text>}
            </g>
          })}
        </svg>
        <div className="fp-names">{candidates.map((r, i) => <label key={r.room_id}>
          <b>{i + 1}</b>
          <input aria-label={'第 ' + (i + 1) + ' 区名称'} value={drafts.get(r.room_id)} maxLength={40} required
            onFocus={e => { setActive(r.room_id); e.target.select() }}
            onChange={e => setDrafts(new Map(drafts).set(r.room_id, e.target.value))} />
          <small>{area(r)} m²</small>
        </label>)}</div>
        {error ? <p role="alert">{error}</p> : <p>完成命名后，点「保存户型」一次发布所有房间。</p>}
        <div className="actions">
          <button type="button" className="secondary" onClick={() => setDrafts(undefined)}>取消</button>
          <button type="submit" className="primary" disabled={!!error}>完成命名</button>
        </div>
      </form>
    </Modal>}
  </>
}
