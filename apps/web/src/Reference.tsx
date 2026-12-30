import { useState } from 'react'
import { Layers2, Magnet, ScanLine } from 'lucide-react'
import { Modal } from './Dialogs'
import { labelPoint } from './geometry'
import {
  bounds, edges, openingWidth, replaceRoom, validate, worldPoints, type Level, type PlanRoom,
} from './plan'
import './reference.css'

const points = (room: PlanRoom) => worldPoints(room).map(p => p.x + ',' + p.y).join(' ')

// Only draw structural geometry. No selection targets, model or texture lookups.
export function ReferenceDrawing({ level, opacity, unit, rooms, names }: {
  level: Level; opacity: number; unit: number; rooms: PlanRoom[]; names: Map<string, string>
}) {
  const occupied = rooms.map(({ x, y, width, depth }) => ({ x: x + width / 2, y: y + depth / 2, width, depth }))
  return <g data-reference-level={level.id} opacity={opacity / 100} pointerEvents="none" aria-hidden="true"
    fill="var(--reference)" stroke="var(--reference)" strokeLinejoin="round">
    {level.rooms.map(room => {
      const parts = edges(room)
      const label = labelPoint(worldPoints(room), occupied, unit)
      const name = names.get(room.room_id) ?? ''
      const limit = Math.floor((label.width / unit - 22) / 13)
      return <g key={room.room_id}>
        <polygon data-reference-room={room.room_id} points={points(room)} fillOpacity=".12"
          vectorEffect="non-scaling-stroke" strokeWidth="2" strokeDasharray="7 4" />
        {limit >= 3 && <text x={label.x} y={label.y} fontSize={13 * unit} textAnchor="middle"
          dominantBaseline="central" stroke="none" fontWeight="550">
          {name.length > limit ? name.slice(0, limit - 1) + '…' : name}
        </text>}
        {room.openings.map((opening, index) => {
          const { a, b, length } = parts.find(edge => edge.wall === opening.wall)!
          const centre = opening.offset ?? length / 2
          const half = openingWidth(opening) / 2
          const dx = (b.x - a.x) / length, dy = (b.y - a.y) / length
          return <line key={index} vectorEffect="non-scaling-stroke" strokeWidth="5"
            strokeDasharray={opening.kind === 'door' ? '3 3' : opening.kind === 'passage' ? '1 5' : undefined}
            x1={room.x + a.x + dx * (centre - half)} y1={room.y + a.y + dy * (centre - half)}
            x2={room.x + a.x + dx * (centre + half)} y2={room.y + a.y + dy * (centre + half)} />
        })}
      </g>
    })}
  </g>
}

const anchors = ['左上', '顶部', '右上', '左侧', '中心', '右侧', '左下', '底部', '右下']
type AlignmentProps = {
  level: Level; active: PlanRoom; rooms: PlanRoom[]; names: Map<string, string>
  apply: (room: PlanRoom) => boolean; close: () => void
}

function AlignRoom({ level, active, rooms, names, apply, close }: AlignmentProps) {
  const [id, setId] = useState(level.rooms[0].room_id)
  const [anchor, setAnchor] = useState(4)
  const [axis, setAxis] = useState('双轴')
  const target = level.rooms.find(r => r.room_id === id) ?? level.rooms[0]
  const next = {
    ...active,
    x: axis === '垂直' ? active.x : target.x + Math.round((target.width - active.width) * (anchor % 3) / 2),
    y: axis === '水平' ? active.y : target.y + Math.round((target.depth - active.depth) * Math.floor(anchor / 3) / 2),
  }
  const dx = next.x - active.x, dy = next.y - active.y
  const issue = validate(replaceRoom(rooms, next), rooms)
  const box = bounds([active, target, next])
  const pad = Math.max(box.width, box.depth) * .09
  const view = [box.x - pad, box.y - pad, box.width + pad * 2, box.depth + pad * 2].join(' ')
  const status = !dx && !dy ? '已对齐，无需移动' :
    [dx && (dx > 0 ? '向右 ' : '向左 ') + Math.abs(dx) + ' cm',
      dy && (dy > 0 ? '向下 ' : '向上 ') + Math.abs(dy) + ' cm'].filter(Boolean).join(' · ')
  return <Modal title="对齐房间" close={close}>
    <div className="fp-align">
      <label>参考房间 · {level.name}
        <select aria-label="参考房间" value={target.room_id} onChange={e => setId(e.target.value)}>
          {level.rooms.map(r => <option key={r.room_id} value={r.room_id}>{names.get(r.room_id)}</option>)}
        </select>
      </label>
      <div className="fp-align-preview">
        <svg viewBox={view} role="img" aria-label="对齐位置预览" fill="none" strokeWidth="2">
          <polygon points={points(active)} vectorEffect="non-scaling-stroke" stroke="var(--soft)" strokeDasharray="2 3" />
          <polygon points={points(target)} vectorEffect="non-scaling-stroke" stroke="var(--reference)"
            strokeDasharray="6 3" fill="var(--reference)" fillOpacity=".12" />
          <polygon points={points(next)} vectorEffect="non-scaling-stroke" stroke={issue ? 'var(--red)' : 'var(--accent)'}
            fill={issue ? 'var(--red)' : 'var(--accent)'} fillOpacity=".16" />
        </svg>
        <div className="fp-anchors" role="group" aria-label="对齐锚点">
          {anchors.map((name, i) => <button key={name} aria-label={name + '对齐'} title={name + '对齐'}
            aria-pressed={anchor === i} onClick={() => setAnchor(i)}><i /></button>)}
        </div>
      </div>
      <div className="fp-level-quick" role="group" aria-label="移动方向">
        {['双轴', '水平', '垂直'].map(value => <button key={value}
          aria-pressed={axis === value} onClick={() => setAxis(value)}>{value}</button>)}
      </div>
      <div aria-live="polite">
        <strong>{names.get(active.room_id)} · {anchors[anchor]}对齐</strong>
        <p className={issue ? 'error-text' : ''}>{issue || status}</p>
      </div>
    </div>
    <div className="actions">
      <button className="secondary" onClick={close}>取消</button>
      <button className="primary" disabled={!!issue || (!dx && !dy)} onClick={() => {
        if (apply(next)) close()
      }}>应用对齐</button>
    </div>
  </Modal>
}

type Props = {
  adjacent: Level[]; level: Level; reference?: Level; select: (id: string) => void
  opacity: number; setOpacity: (value: number) => void
  snap: boolean; setSnap: (value: boolean) => void
  active?: PlanRoom; names: Map<string, string>; apply: AlignmentProps['apply']; disabled: boolean
}

export function ReferenceBar({ adjacent, level, reference, select, opacity, setOpacity, snap, setSnap,
  active, names, apply, disabled }: Props) {
  const [aligning, setAligning] = useState(false)
  return <div className="fp-reference">
    <label><Layers2 size={17} />参考底图
      <select aria-label="参考底图" value={reference?.id ?? ''} disabled={disabled} onChange={e => select(e.target.value)}>
        <option value="">关闭</option>
        {adjacent.map(l => <option key={l.id} value={l.id} disabled={!l.rooms.length}>
          {l.elevation < level.elevation ? '下层' : '上层'} · {l.name}{!l.rooms.length && '（空）'}
        </option>)}
      </select>
    </label>
    {reference ? <>
      <label className="fp-opacity">不透明度
        <input type="range" aria-label="底图不透明度" value={opacity} min="10" max="80" step="5"
          onChange={e => setOpacity(Number(e.target.value))} />
        <span>{opacity}%</span>
      </label>
      <button aria-pressed={snap} disabled={disabled} title="绘制和拖动时吸附到参考层，按住 Alt 暂停"
        onClick={() => setSnap(!snap)}><Magnet size={15} />跨层吸附</button>
      <button disabled={!active || disabled} onClick={() => setAligning(true)}><ScanLine size={15} />对齐房间</button>
      <span className="fp-reference-hint">虚线为只读底图{snap && ' · 按住 Alt 暂停吸附'}</span>
      {aligning && active && <AlignRoom level={reference} active={active} rooms={level.rooms} names={names}
        apply={apply} close={() => setAligning(false)} />}
    </> : <span className="fp-reference-hint">{adjacent.some(l => l.rooms.length)
      ? '选择相邻楼层，参照墙线绘制或对齐房间' : '相邻楼层暂无房间'}</span>}
  </div>
}
