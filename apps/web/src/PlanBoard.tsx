import { useLayoutEffect, useRef, useState, type PointerEvent } from 'react'
import { Maximize, Minus, Plus } from 'lucide-react'
import {
  area, bounds, clamp, contain, furniture, metres, replaceRoom, resize, roomAt, snap, walls,
  type Item, type Opening, type PlanRoom, type Point, type Wall,
} from './plan'

type Drag = { start: Point; room?: PlanRoom; part?: number | Wall; origin: Point; dx: number; dy: number }
type Props = {
  rooms: PlanRoom[]; preview?: PlanRoom[]; names: Map<string, string>; selected: string; item: number; drawing: string
  select: (id: string, item?: number) => void
  change: (next?: PlanRoom[], end?: boolean) => void
}

function Symbol2D({ item }: { item: Item }) {
  switch (item.kind) {
    case 'sofa': return <>
      <rect x="-100" y="-42.5" width="200" height="85" rx="10" fill="#b4bfad" />
      {[-82, 1].map(x => <rect key={x} x={x} y="-24" width="81" height="65" rx="7" fill="#d2d9c8" />)}
      <path d="M-83 31V-24H83V31" fill="none" />
    </>
    case 'bed': return <>
      <rect x="-80" y="-100" width="160" height="200" rx="5" fill="#eee6da" />
      {[-70, 5].map(x => <rect key={x} x={x} y="-90" width="65" height="39" rx="6" fill="#fff" />)}
      <rect x="-80" y="-39" width="160" height="139" rx="5" fill="#ccd4dc" />
      <path d="M-80 -15H80" />
    </>
    case 'table': return <>
      <rect x="-60" y="-37.5" width="120" height="75" rx="11" fill="#d9ad80" />
      <rect x="-50" y="-27.5" width="100" height="55" rx="6" fill="none" opacity=".5" />
    </>
    case 'lamp': return <>
      <circle r="20" fill={item.binding_id ? '#ffce7a' : '#ffedc1'} />
      <circle r="8" fill="#fff9e9" />
    </>
  }
}

function Gap({ room, opening }: { room: PlanRoom; opening: Opening }) {
  const w = room.width, d = room.depth
  const pos = { north: [w / 2, 0, 0], south: [w / 2, d, 180], east: [w, d / 2, 90], west: [0, d / 2, 270] }
  const [x, y, angle] = pos[opening.wall]
  return <g transform={`translate(${x} ${y}) rotate(${angle})`} stroke="var(--fp-line)" fill="none">
    {opening.kind === 'window' ? <>
      <rect x="-60" y="-5" width="120" height="10" fill="#d9edf6" />
      <path d="M-60 0H60" />
    </> : <>
      <path d="M-45 0H45" style={{ stroke: 'var(--fp-floor)', strokeWidth: 14 }} />
      <path d="M-45 0V90" style={{ strokeWidth: 4 }} />
      <path d="M-45 90A90 90 0 0 0 45 0" strokeDasharray="4 4" />
    </>}
  </g>
}

export default function PlanBoard({ rooms, preview, names, selected, item, drawing, select, change }: Props) {
  const svg = useRef<SVGSVGElement>(null)
  const drag = useRef<Drag | null>(null)
  const [size, setSize] = useState({ width: 500, height: 400 })
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [frame, setFrame] = useState(() => bounds(rooms.length ? rooms : [roomAt('', 0, 0)]))
  const geometry = rooms.map(r => [r.room_id, r.x, r.y, r.width, r.depth].join(':')).join(',')
  const scale = Math.min((size.width - 88) / frame.width, (size.height - 130) / frame.depth) * zoom
  const width = size.width / scale, height = size.height / scale
  const x = frame.x + (frame.width - width) / 2 + pan.x
  const y = frame.y + (frame.depth - height) / 2 + pan.y + 10 / scale
  const unit = 1 / scale

  function fit() {
    setFrame(bounds(rooms.length ? rooms : [roomAt('', 0, 0)]))
    setZoom(1)
    setPan({ x: 0, y: 0 })
  }
  useLayoutEffect(() => {
    if (drag.current) return
    const outside = rooms.some(r => r.x < x + 20 * unit || r.y < y + 24 * unit ||
      r.x + r.width > x + width - 20 * unit || r.y + r.depth > y + height - 44 * unit)
    if (!rooms.length || outside || (zoom === 1 && !pan.x && !pan.y)) fit()
  }, [geometry])
  useLayoutEffect(() => {
    const node = svg.current!
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect
      if (width > 100 && height > 150) setSize({ width, height })
    })
    observer.observe(node)
    return () => observer.disconnect()
  }, [])

  function start(e: PointerEvent, room?: PlanRoom, part?: number | Wall) {
    if (!e.isPrimary || e.button !== 0 || drag.current) return
    e.stopPropagation()
    const node = svg.current!
    node.setPointerCapture(e.pointerId)
    const rect = node.getBoundingClientRect()
    const start = { x: snap(x + (e.clientX - rect.left) * unit), y: snap(y + (e.clientY - rect.top) * unit) }
    drag.current = { start, room: drawing ? undefined : room, part, origin: pan, dx: e.clientX, dy: e.clientY }
    if (room && !drawing) select(room.room_id, typeof part === 'number' ? part : -1)
  }

  function move(e: PointerEvent, end = false) {
    const d = drag.current
    if (!d || !e.isPrimary) return
    if (end) drag.current = null
    const { room, part, start, origin } = d
    const dx = (e.clientX - d.dx) * unit, dy = (e.clientY - d.dy) * unit
    if (!room && !drawing) {
      setPan({ x: origin.x - dx, y: origin.y - dy })
      return
    }
    const mx = snap(dx), my = snap(dy)
    if (!mx && !my) return change()
    if (drawing) {
      const box = roomAt(drawing, start.x + Math.min(0, mx), start.y + Math.min(0, my), Math.abs(mx), Math.abs(my))
      return change([...rooms, box], end)
    }
    if (!room) return
    let next = { ...room }
    if (typeof part === 'number') {
      const it = room.items[part]
      next.items = room.items.map((v, i) => i === part ? contain(room, { ...it, x: it.x + mx, y: it.y + my }) : v)
    } else if (part === 'east') next = resize(room, { width: room.width + mx })
    else if (part === 'south') next = resize(room, { depth: room.depth + my })
    else if (part === 'west') next = resize(room, { x: room.x + mx, width: room.width - mx })
    else if (part === 'north') next = resize(room, { y: room.y + my, depth: room.depth - my })
    else next = { ...room, x: room.x + mx, y: room.y + my }
    change(replaceRoom(rooms, next), end)
  }

  const grid = unit > 4 ? 100 : 50
  return <>
    <svg ref={svg} className={'fp-board' + (drawing ? ' drawing' : '')} viewBox={[x, y, width, height].join(' ')}
      aria-label="2D 户型画布" onPointerDown={e => start(e)} onPointerMove={e => move(e)}
      onPointerUp={e => move(e, true)} onPointerCancel={() => { drag.current = null; change() }}>
      <defs>
        <pattern id="fp-grid" width={grid} height={grid} patternUnits="userSpaceOnUse">
          <path d={`M${grid} 0H0V${grid}`} fill="none" stroke="var(--stroke)" style={{ strokeWidth: 1.6 * unit }} />
          <circle cx={grid / 2} cy={grid / 2} r={unit} fill="var(--stroke)" />
        </pattern>
      </defs>
      <rect x={x} y={y} width={width} height={height} fill="url(#fp-grid)" />
      {[...(preview ?? rooms)].sort((a, b) => Number(a.room_id === selected) - Number(b.room_id === selected)).map(room => {
        const { width: w, depth: h, room_id: id } = room
        const active = id === selected
        const points = { north: [w / 2, 0], east: [w, h / 2], south: [w / 2, h], west: [0, h / 2] }
        const big = Math.min(w, h) > 90 * unit
        const name = names.get(id) ?? '已移除房间'
        const limit = Math.max(1, Math.floor((w / unit - 28) / 14))
        return <g key={id} data-room={id} transform={`translate(${room.x} ${room.y})`}
          className={'fp-space' + (active ? ' active' : '')} onPointerDown={e => start(e, room)}>
          <rect width={w} height={h} fill="var(--fp-floor)" stroke="var(--fp-line)" style={{ strokeWidth: 10 }} />
          {room.openings.map(o => <Gap key={o.wall} opening={o} room={room} />)}
          {room.items.map((it, i) =>
            <g key={i} transform={`translate(${it.x} ${it.y}) rotate(${it.rotation})`}
              data-item={it.kind} stroke={active && i === item ? 'var(--action)' : '#766550'}
              style={{ strokeWidth: active && i === item ? 3 * unit : 1.4 * unit }}
              onPointerDown={e => start(e, room, i)}>
              <title>{furniture[it.kind].label}</title><Symbol2D item={it} />
            </g>)}
          {big && <g pointerEvents="none" textAnchor="middle" transform={`translate(${w / 2} ${h / 2}) scale(${unit})`}>
            <text className="fp-label" y={room.items.length ? h / unit / 2 - 16 : -3}>
              {name.length > limit ? name.slice(0, limit - 1) + '…' : name}
            </text>
            {!room.items.length && <text y="17" fontSize="12" fill="var(--muted)">{area(room)} m²</text>}
          </g>}
          {active && <>
            <g fill="var(--accent)" fontSize={12 * unit} textAnchor="middle" pointerEvents="none">
              <text x={w / 2} y={-18 * unit}>{metres(w)} m</text>
              <text transform={`translate(${-18 * unit} ${h / 2}) rotate(-90)`}>{metres(h)} m</text>
            </g>
            {(Object.keys(walls) as Wall[]).map(side => {
              const [cx, cy] = points[side]
              return <g key={side} data-wall={side} transform={`translate(${cx} ${cy}) scale(${unit})`}
                style={{ cursor: cx === w / 2 ? 'ns-resize' : 'ew-resize' }} onPointerDown={e => start(e, room, side)}>
                <title>拖动{walls[side]}</title>
                <circle r="16" fill="transparent" />
                <circle r="5" fill="var(--surface)" stroke="var(--accent)" style={{ strokeWidth: 2.5 }} />
              </g>
            })}
          </>}
        </g>
      })}
    </svg>
    <span className="fp-grid-label">每格 {grid / 100} m</span>
    <div className="fp-zoom">
      <button aria-label="缩小平面图" onClick={() => setZoom(clamp(zoom / 1.25, .25, 8))}><Minus /></button>
      <button aria-label="适应画布" onClick={fit}><Maximize /></button>
      <button aria-label="放大平面图" onClick={() => setZoom(clamp(zoom * 1.25, .25, 8))}><Plus /></button>
    </div>
  </>
}
