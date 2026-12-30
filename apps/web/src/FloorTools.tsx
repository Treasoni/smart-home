import { useState } from 'react'
import { Check, Columns2, PenTool, Pentagon, Ruler, ScanLine, X } from 'lucide-react'
import { bounds, metres, type PlanRoom, type Point } from './plan'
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
  partition?: Partition; start: (virtual?: boolean) => void
  divide: (id: string, a: Point, b: Point, end: boolean) => void
  rename: (value: string) => void; associate: (id: string) => void
}

export function FloorTools({ active, available, names, partition, start, divide, rename, associate }: Props) {
  const [vertical, setVertical] = useState(true)
  const [value, set] = useState<string>()
  const name = names.get(active.room_id)
  const dimension = vertical ? active.width : active.depth
  const half = String(metres(Math.round(dimension / 2)))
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
    <button className="primary" onClick={() => start(false)}><Columns2 size={16} />画隔墙</button>
    <button className="secondary" onClick={() => start(true)}><ScanLine size={16} />画无墙分区</button>
    {active.draft_name !== undefined ? <>
      <label>区域名称<input value={active.draft_name} maxLength={40} placeholder="例如客厅"
        onFocus={e => e.target.select()} onChange={e => rename(e.target.value)} /></label>
      {available.length > 0 && <select aria-label="关联已有房间" value="" onChange={e => associate(e.target.value)}>
        <option value="" disabled>关联已有房间</option>
        {available.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}
      </select>}
    </> : <b>{name}</b>}
    <span>点区域选房间，点隔墙设置通道</span>
  </div>
}

export function Connections({ rooms, names, walls, selected, active, index, choose, connect, move }: {
  rooms: PlanRoom[]; names: Map<string, string>; walls: SharedWall[]; selected?: SharedWall
  active: string; index: number; choose: (w: SharedWall) => void
  connect: (kind: LinkType) => void; move: (wall: SharedWall, delta: Point, end: boolean) => void
}) {
  if (!walls.length) return null
  const relevant = walls.filter(w => w.sides.some(s => s.room_id === active))
  const entries = selected && entrances(rooms, selected)
  const entry = entries?.find(e => e.room.room_id === active && e.index === index) ?? entries?.[0]
  const type = selected?.virtual ? 'virtual' : entry?.opening.kind ?? 'solid'
  return <div className="fp-links" role="group" aria-label="房间连接">
    <div><b>相邻房间</b>
      {relevant.length === 0 && <span>当前区域没有共墙</span>}
      {relevant.map(w => <button key={wallKey(w)} aria-pressed={w === selected} onClick={() => choose(w)}>
        {w.sides.map(s => names.get(s.room_id)).join(' ↔ ')} · {linkLabel(rooms, w)}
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
