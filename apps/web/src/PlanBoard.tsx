import { useId, useLayoutEffect, useMemo, useRef, useState, type PointerEvent } from 'react'
import { Maximize, Minus, Plus } from 'lucide-react'
import {
  area, bounds, clamp, itemSize, metres, replaceRoom, roomAt, snap, walls, edges, validate, solidEdges, worldPoints,
  moveOpening, offsetRange, openingWidth, openingConflicts, wallName, collisionPairs, footprint, outline,
  type Item, type Level, type Opening, type PlanRoom, type Point, type Wall, type Edge, type Structure,
} from './plan'
import { axes, preset } from './furniture'
import { FurnitureSymbol } from './FurnitureSymbol'
import { wallFinish } from './surfaces'
import { surfacePaint } from './surfacePaint'
import { linkLabel, wallKey, type Partition } from './floorEditing'
import { sharedWalls, type ConversionIssue, type SharedWall } from './floorTopology'
import { contourError, labelPoint, surroundsBox, twiceArea } from './geometry'
import { sweepPoints, sweeps } from './swing'
import { adjustItem, adjustmentText, type Grip, type Adjustment } from './alignment'
import { snapToWall } from './wallDrawing'
import type { Underlay } from './FloorUnderlay'
import { ReferenceDrawing } from './Reference'
import { StructureSymbol } from './StructureEditor'
import { snapLevelPoint, snapLevelRoom, type LevelGuide } from './levelSnap'

type Part = Grip | number | keyof typeof walls | { vertex: number } | { gap: Opening; edge: Edge; index: number; handle?: number }
type Drag = { shared?: SharedWall; start: Point; room?: PlanRoom; part?: Part; origin: Point; dx: number; dy: number }
type Props = {
  partition?: Partition; common?: SharedWall; issues: ConversionIssue[]
  blockedWall?: { wall: SharedWall; room?: PlanRoom; item?: Item }; clearBlocked: () => void
  chooseShared: (w: SharedWall, p?: Point) => void
  shift: (w: SharedWall, delta: Point, end: boolean) => void
  divide: (id: string, a: Point, b: Point, end: boolean) => void
  connections: Structure[]; editStructure: (s: Structure) => void
  underlay?: Underlay; reference?: Level; referenceOpacity: number; crossSnap: boolean
  textures: ReadonlyMap<string, HTMLImageElement>
  models: ReadonlyMap<string, { name: string }>
  rooms: PlanRoom[]; preview?: PlanRoom[]; names: Map<string, string>; selected: string; item: number; drawing: string
  snapping: boolean; sketch?: Point[]; addPoint: (p: Point, close: boolean) => void
  wall: Wall; selectedOpening: number; setWall: (wall: Wall, index?: number, owner?: string) => void
  select: (id: string, item?: number) => void
  change: (next?: PlanRoom[], end?: boolean) => boolean
}
const pairs = (points: Point[]) => points.map(p => p.x + ',' + p.y).join(' ')
const gridPoint = (p: Point) => ({ x: snap(p.x), y: snap(p.y) })

function ItemHandles({ room, index, unit, grab }: {
  room: PlanRoom; index: number; unit: number; grab: (e: PointerEvent, room: PlanRoom, part: Grip | number) => void
}) {
  const item = room.items[index]
  const { width, depth } = itemSize(item)
  const w = width / unit / 2, h = depth / unit / 2
  const grips = [[1, 1], [-1, -1], [1, -1], [-1, 1], [1, 0], [-1, 0], [0, 1], [0, -1]]
  // Leave a clear drag target in the middle of a small lamp, even when zoomed out.
  const pad = Math.max(0, 12 - Math.min(w, h))
  return <g transform={`translate(${room.x + item.x} ${room.y + item.y}) rotate(${item.rotation}) scale(${unit})`}
    stroke="var(--action)" fill="var(--surface)" strokeWidth="1.8">
    {/* Selected furniture remains draggable above wide door/window touch targets. */}
    <rect x={-w} y={-h} width={2 * w} height={2 * h} fill="transparent" stroke="none"
      style={{ cursor: 'move' }} onPointerDown={e => grab(e, room, index)} />
    <g pointerEvents="none" fill="none">
      <rect x={-w} y={-h} width={2 * w} height={2 * h} strokeDasharray="4 3" />
      <path d={`M0 ${-h}v-21`} />
    </g>
    {grips.map(([sx, sy]) => {
      if ((!sx && (w < 25 || h < 16)) || (!sy && (h < 25 || w < 16))) return null
      const angle = item.rotation + Math.atan2(sy, sx) * 180 / Math.PI
      const cursor = ['ew', 'nwse', 'ns', 'nesw'][Math.round((angle + 360) / 45) % 4] + '-resize'
      return <g key={[sx, sy].join()} transform={`translate(${sx * (w + pad)} ${sy * (h + pad)})`}
        data-item-resize={[sx, sy].join()} style={{ cursor }}
        onPointerDown={e => grab(e, room, { action: 'resize', index, sx, sy })}>
        <title>绕中心调整{!sx ? '进深' : !sy ? '宽度' : '宽度和进深'}</title>
        <circle r="10" stroke="none" fill="transparent" />
        <rect x="-3.5" y="-3.5" width="7" height="7" rx="1.5" />
      </g>
    })}
    <g data-rotate-handle={index} transform={`translate(0 ${-h - 27})`} style={{ cursor: 'grab' }}
      onPointerDown={e => grab(e, room, { action: 'rotate', index })}>
      <title>拖动旋转 · 按住 Alt 自由微调</title>
      <circle r="14" stroke="none" fill="transparent" />
      <circle r="10" fill="var(--action)" stroke="var(--surface)" />
      <path d="M4 2a4.5 4.5 0 1 1 0-4M4-5v3.5H.5" stroke="white" strokeWidth="1.5"
        strokeLinecap="round" strokeLinejoin="round" fill="none" />
    </g>
  </g>
}

function Gap({ edge, opening, unit, grab, chosen, conflict, index }: {
  edge: Edge; opening: Opening; unit: number; grab?: (e: PointerEvent, handle?: number) => void
  chosen?: boolean; conflict: boolean; index?: number
}) {
  const { a, b, length } = edge
  const dx = (b.x - a.x) / length, dy = (b.y - a.y) / length
  const offset = opening.offset ?? length / 2
  const width = openingWidth(opening), half = width / 2
  const x = a.x + dx * offset, y = a.y + dy * offset
  const color = conflict ? 'var(--red)' : chosen ? 'var(--orange-9)' : 'var(--fp-line)'
  const sliding = opening.door_type === 'sliding'
  const arrow = Math.min(half * .26, 8 * unit)
  return <g stroke={color} fill="none" data-gap={grab && opening.wall} data-opening={index} data-selected={chosen}
    data-model={opening.kind === 'door' ? opening.door_type ?? 'single' : opening.kind}
    onPointerDown={e => grab?.(e)} style={{ cursor: 'grab', strokeWidth: (chosen || conflict ? 2 : 1.4) * unit }}>
    <title>沿{wallName(edge.wall)}拖动{opening.kind === 'door' ? '门' : opening.kind === 'passage' ? '开放门洞' : '窗'} · 宽 {metres(width)} m</title>
    <g transform={`matrix(${dx} ${dy} ${-dy} ${dx} ${x} ${y})`}>
      {opening.kind === 'window' ? <>
        <rect x={-half} y="-5" width={width} height="10" fill="#d9edf6" />
        <path d={`M${-half} 0H${half}`} />
      </> : <line x1={-half} x2={half} stroke="var(--fp-floor)" style={{ strokeWidth: 14 }} />}
      {opening.kind === 'passage' && <path d={`M${-half} -8v16M${half} -8v16`} />}
      {sliding && <g transform={opening.slide === 'end' ? 'scale(-1 1)' : undefined} data-slide={opening.slide ?? 'start'}>
        <rect x={-half} y="-6" width={width} height="12" rx="2" fill="var(--fp-floor)" />
        {[-5, 1].map(y => <rect key={y} x={-half} y={y} width={half} height="4" fill="#a7d2dd" />)}
        <g transform={`translate(${half / 2} 0)`} strokeLinecap="round" strokeLinejoin="round">
          <path d={`M${arrow} 0H${-arrow}l${arrow * .55} ${-arrow * .55}M${-arrow} 0l${arrow * .55} ${arrow * .55}`} />
        </g>
      </g>}
    </g>
    {sweeps(edge, opening).map(({ origin, u, v, radius: r }, i) =>
      <g key={i} data-leaf={i} transform={`matrix(${u.x} ${u.y} ${v.x} ${v.y} ${origin.x} ${origin.y})`}>
        <path d={`M0 0V${r}A${r} ${r} 0 0 0 ${r} 0Z`} stroke="none" fill={color}
          fillOpacity={chosen || conflict ? .19 : .08} pointerEvents="none" />
        <path d={`M0 0V${r}`} strokeLinecap="round" style={{ strokeWidth: 4 }} />
        <circle r={3.5 * unit} fill="var(--surface)" />
        <path d={`M0 ${r}A${r} ${r} 0 0 0 ${r} 0`} strokeDasharray="4 4" pointerEvents="none" />
      </g>)}
    <g transform={`matrix(${dx} ${dy} ${-dy} ${dx} ${x} ${y})`}>
      <rect x={-half} y={-12 * unit} width={width} height={24 * unit} stroke="none" fill="transparent" />
      <g transform={`scale(${unit})`} pointerEvents="none" style={{ strokeWidth: chosen ? 2 : 1.5 }}>
        <rect x="-10" y="-6" width="20" height="12" rx="5" fill={chosen ? color : 'var(--surface)'} />
        <path d="M-3 -2V2M0 -2V2M3 -2V2" stroke={chosen ? 'white' : color} style={{ strokeWidth: 1.2 }} />
      </g>
      {chosen && width >= 44 * unit && [-1, 1].map(sign =>
        <g key={sign} transform={`translate(${sign * half} 0) scale(${unit})`} data-width-handle={sign}
          onPointerDown={e => grab?.(e, sign)} style={{ cursor: Math.abs(dx) >= Math.abs(dy) ? 'ew-resize' : 'ns-resize' }}>
          <title>拖动调整宽度，中心保持不变</title>
          <rect x="-9" y="-11" width="18" height="22" fill="transparent" stroke="none" />
          <rect x="-4" y="-6" width="8" height="12" rx="2" fill="var(--surface)" style={{ strokeWidth: 2 }} />
        </g>)}
    </g>
  </g>
}

function drawingBounds(rooms: PlanRoom[]) {
  const box = bounds(rooms.length ? rooms : [roomAt('', 0, 0)])
  let { x, y } = box
  let right = x + box.width, bottom = y + box.depth
  for (const room of rooms) {
    const parts = edges(room)
    for (const o of room.openings) {
      if (o.direction !== 'out') continue
      const edge = parts.find(e => e.wall === o.wall)!
      for (const p of sweeps(edge, o).flatMap(sweepPoints)) {
        x = Math.min(x, room.x + p.x)
        y = Math.min(y, room.y + p.y)
        right = Math.max(right, room.x + p.x)
        bottom = Math.max(bottom, room.y + p.y)
      }
    }
  }
  return { x, y, width: right - x, depth: bottom - y }
}

export default function PlanBoard({ rooms, preview, names, models, textures, selected, item, drawing, select, change,
  sketch, addPoint, wall, setWall, selectedOpening, snapping, underlay, reference, referenceOpacity, crossSnap,
  partition, divide, common, chooseShared, shift, blockedWall, clearBlocked, issues,
  connections, editStructure }: Props) {
  const [levelGuides, setLevelGuides] = useState<LevelGuide[]>()
  const [feedback, setFeedback] = useState<{ room: PlanRoom; guides: Adjustment['guides']; text: string }>()
  const [cursor, setCursor] = useState<Point>()
  const [blockedGap, setBlockedGap] = useState<{ room: PlanRoom; gap: Opening; edge: Edge }>()
  const [blocked, setBlocked] = useState<{ room: PlanRoom; it: Item }>()
  const svg = useRef<SVGSVGElement>(null)
  const patternKey = useId()
  const drag = useRef<Drag | null>(null)
  const pointers = useRef(new Map<number, Point>())
  const pinch = useRef<{ distance: number; zoom: number } | null>(null)
  const displayed = preview ?? rooms
  const segments = useMemo(() => sharedWalls(displayed), [displayed])
  const [guide, setGuide] = useState<Point[]>()
  const [size, setSize] = useState({ width: 500, height: 400 })
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const extent = useMemo(() => {
    const drawing = reference ? [...rooms, ...reference.rooms] : rooms
    if (!underlay) return drawingBounds(drawing)
    const { x, y, width, depth } = underlay
    return drawingBounds([...drawing, roomAt('', x, y, width, depth)])
  }, [rooms, reference, underlay])
  const [frame, setFrame] = useState(extent)
  const geometry = [extent.x, extent.y, extent.width, extent.depth].join(':')
  const scale = Math.min((size.width - 88) / frame.width, (size.height - 130) / frame.depth) * zoom
  const width = size.width / scale, height = size.height / scale
  const x = frame.x + (frame.width - width) / 2 + pan.x
  const y = frame.y + (frame.depth - height) / 2 + pan.y + 10 / scale
  const unit = 1 / scale

  function fit() {
    setFrame(extent)
    setZoom(1)
    setPan({ x: 0, y: 0 })
  }
  useLayoutEffect(() => {
    if (!drag.current) fit()
  }, [reference?.id, underlay?.url])
  useLayoutEffect(() => {
    setLevelGuides(undefined)
    setCursor(undefined)
  }, [reference, crossSnap, drawing])
  useLayoutEffect(() => {
    if (drag.current) return
    const outside = extent.x < x + 20 * unit || extent.y < y + 24 * unit ||
      extent.x + extent.width > x + width - 20 * unit || extent.y + extent.depth > y + height - 44 * unit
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

  function toWorld(e: PointerEvent) {
    const rect = svg.current!.getBoundingClientRect()
    return { x: x + (e.clientX - rect.left) * unit, y: y + (e.clientY - rect.top) * unit }
  }
  const targets = (e: PointerEvent) => reference && crossSnap && !e.altKey ? reference.rooms : []
  const pointAt = (raw: Point, e: PointerEvent) => snapLevelPoint(raw, gridPoint(raw), targets(e), unit,
    p => !sketch || !contourError([...sketch, p], false))

  function cancel() {
    drag.current = null
    setGuide(undefined)
    setLevelGuides(undefined)
    setCursor(undefined)
    setFeedback(undefined)
    setBlocked(undefined)
    setBlockedGap(undefined)
    clearBlocked()
    change()
  }

  function pointerDistance() {
    const [a, b] = pointers.current.values()
    return Math.max(1, Math.hypot(a.x - b.x, a.y - b.y))
  }

  function start(e: PointerEvent, room?: PlanRoom, part?: Part, shared?: SharedWall) {
    if (!e.isPrimary || e.button !== 0 || drag.current || pinch.current) return
    e.stopPropagation()
    const node = svg.current!
    node.setPointerCapture(e.pointerId)
    const start = toWorld(e)
    clearBlocked()
    if (!shared && room && typeof part === 'string') {
      shared = segments.find(w => w.sides.some(s => s.room_id === room.room_id && s.wall === part))
    }
    drag.current = { start, shared, room: drawing ? undefined : room, part, origin: pan, dx: e.clientX, dy: e.clientY }
    if (partition) return
    if (shared && !drawing) return chooseShared(shared, start)
    if (drawing && reference) setLevelGuides(pointAt(start, e).guides)
    if (room && !drawing) {
      select(room.room_id, typeof part === 'number' ? part : typeof part === 'object' && 'action' in part ? part.index : -1)
      if (typeof part === 'object') {
        if ('gap' in part) setWall(part.gap.wall, part.index, room.room_id)
        else if ('vertex' in part) setWall(part.vertex)
      }
      if (typeof part === 'string') setWall(part)
    }
  }

  function move(e: PointerEvent, end = false) {
    if (pinch.current) {
      if (!end && pointers.current.size === 2) {
        pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
        setZoom(clamp(pinch.current.zoom * pointerDistance() / pinch.current.distance, .25, 8))
      }
      return
    }
    const d = drag.current
    if (e.isPrimary && !d && partition?.continuous && partition.from) {
      const raw = toWorld(e)
      setCursor(snapToWall(rooms, raw, gridPoint(raw), 12 * unit))
    }
    if (e.isPrimary && !d && (sketch || (drawing && reference))) {
      const raw = toWorld(e)
      const point = pointAt(raw, e)
      if (sketch) setCursor(point.value)
      setLevelGuides(point.guides)
    }
    if (!d || !e.isPrimary) return
    setFeedback(undefined)
    setBlocked(undefined)
    setBlockedGap(undefined)
    setLevelGuides(undefined)
    if (end) drag.current = null
    const { room, part, start, origin } = d
    const dx = (e.clientX - d.dx) * unit, dy = (e.clientY - d.dy) * unit
    if (partition?.continuous) {
      const tap = Math.hypot(dx, dy) < 6 * unit
      const snapAt = (p: Point) => snapToWall(rooms, p, gridPoint(p), 12 * unit)
      const a = tap && partition.from ? partition.from : snapAt(start)
      const raw = tap ? start : { x: start.x + dx, y: start.y + dy }
      if (Math.abs(raw.x - a.x) < 6 * unit) raw.x = a.x
      if (Math.abs(raw.y - a.y) < 6 * unit) raw.y = a.y
      const b = snapAt(raw)
      setGuide(end ? undefined : [a, b])
      setCursor(undefined)
      if (end) divide(room?.room_id ?? selected, a, b, true)
      return
    }
    if (partition) {
      const a = gridPoint(start), b = gridPoint({ x: start.x + dx, y: start.y + dy })
      if (Math.abs(dx) < Math.abs(dy) * .12) b.x = a.x
      if (Math.abs(dy) < Math.abs(dx) * .12) b.y = a.y
      setGuide(end ? undefined : [a, b])
      if (Math.hypot(dx, dy) < 7 * unit) return change()
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
      const target = rooms.find(r => surroundsBox(worldPoints(r), mid, .01, .01))
      return divide(target?.room_id ?? room?.room_id ?? selected, a, b, end)
    }
    if (d.shared && !drawing) {
      const delta = e.altKey ? { x: Math.round(dx), y: Math.round(dy) } : gridPoint({ x: dx, y: dy })
      if (Math.hypot(dx, dy) < 3 * unit || !(delta.x || delta.y)) {
        clearBlocked()
        return change()
      }
      return shift(d.shared, delta, end)
    }
    if (sketch) {
      if (Math.hypot(dx, dy) > 6 * unit) setPan({ x: origin.x - dx, y: origin.y - dy })
      else if (end) {
        const first = sketch[0]
        const point = pointAt(start, e)
        const close = first && Math.hypot(start.x - first.x, start.y - first.y) <= Math.max(12 * unit, 8)
        addPoint(point.value, !!close)
      }
      setCursor(undefined)
      return
    }
    if (!room && !drawing) {
      setPan({ x: origin.x - dx, y: origin.y - dy })
      return
    }
    if (room && typeof part === 'object' && 'gap' in part) {
      const { gap, edge } = part
      const delta = (dx * (edge.b.x - edge.a.x) + dy * (edge.b.y - edge.a.y)) / edge.length
      if (Math.abs(delta) < 1) return change()
      const { min, max } = offsetRange(edge, gap)
      if (!part.handle && min > max) return change()
      const center = gap.offset ?? edge.length / 2
      const width = Math.max(1, Math.round(openingWidth(gap) + 2 * (part.handle ?? 0) * delta))
      const next = part.handle
        ? { ...room, openings: room.openings.map((o, i) => i === part.index ? { ...o, width } : o) }
        : moveOpening(room, part.index, clamp(Math.round(center + delta), min, max))
      const valid = change(replaceRoom(rooms, next), end)
      if (!valid && !end) setBlockedGap({ room, edge, gap: next.openings[part.index] })
      return
    }
    if (room && (typeof part === 'number' || (typeof part === 'object' && 'action' in part))) {
      if (Math.hypot(dx, dy) < 2 * unit) return change()
      const adjustment = adjustItem(room, part, start, { x: dx, y: dy }, unit, snapping && !e.altKey, rooms)
      const { item: it, guides } = adjustment
      const index = typeof part === 'number' ? part : part.index
      const prev = room.items[index]
      const from = itemSize(prev), to = itemSize(it)
      const same = it.x === prev.x && it.y === prev.y && it.rotation === prev.rotation &&
        to.width === from.width && to.depth === from.depth
      let valid = true
      if (same) change()
      else {
        const next = { ...room, items: room.items.map((v, i) => i === index ? it : v) }
        valid = change(replaceRoom(rooms, next), end)
      }
      if (!valid && !end) setBlocked({ room, it })
      if (valid && !end) setFeedback({ room, guides, text: adjustmentText(adjustment, part) })
      return
    }
    const refs = targets(e)
    if (drawing) {
      const mx = snap(dx), my = snap(dy)
      if (!mx && !my) return change()
      // Use the original pointer for both corners so Alt can bypass an already snapped start.
      const gridStart = gridPoint(start)
      const gridEnd = { x: gridStart.x + mx, y: gridStart.y + my }
      const a = snapLevelPoint(start, gridStart, refs, unit)
      const box = (p: Point, q: Point) => roomAt(drawing, Math.min(p.x, q.x), Math.min(p.y, q.y),
        Math.abs(p.x - q.x), Math.abs(p.y - q.y))
      const b = snapLevelPoint({ x: start.x + dx, y: start.y + dy }, gridEnd,
        refs, unit, point => !validate([...rooms, box(a.value, point)], rooms))
      const next = [...rooms, box(a.value, b.value)]
      if (a.guides.length && validate(next, rooms)) {
        return change([...rooms, box(gridStart, gridEnd)], end)
      }
      if (change(next, end) && !end) setLevelGuides([...a.guides, ...b.guides])
      return
    }
    if (!room) return
    const handle = typeof part === 'string' || (typeof part === 'object' && 'vertex' in part) ? part : undefined
    // Dragging inside a partitioned floor must never detach a room from its neighbours.
    if (!handle && segments.some(w => w.sides.some(s => s.room_id === room.room_id))) {
      setPan({ x: origin.x - dx, y: origin.y - dy })
      return
    }
    const { value, guides } = snapLevelRoom(room, handle, { x: dx, y: dy }, refs, unit, rooms)
    if (value === room) return change()
    if (change(replaceRoom(rooms, value), end) && !end) setLevelGuides(guides)
  }

  const grid = unit > 4 ? 100 : 50
  const layers = [...(preview ?? rooms)].sort((a, b) => Number(a.room_id === selected) - Number(b.room_id === selected)).map(room => {
    const parts = edges(room)
    const conflicts = new Set(collisionPairs(room).flat())
    const blockedOpenings = new Set<number>()
    for (const issue of openingConflicts(room, parts, displayed)) {
      blockedOpenings.add(issue.opening)
      if (issue.other != null) blockedOpenings.add(issue.other)
      if (issue.item != null) conflicts.add(issue.item)
    }
    return { room, active: room.room_id === selected && !drawing && !partition?.continuous, parts, conflicts, blockedOpenings }
  })
  const chosen = layers.find(layer => layer.active)?.room
  return <>
    <svg ref={svg} className={'fp-board' + (drawing || partition ? ' drawing' : '')} viewBox={[x, y, width, height].join(' ')}
      aria-label="2D 户型画布" onPointerDownCapture={e => {
        if (e.pointerType !== 'touch') return
        pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
        if (pointers.current.size === 2) {
          cancel()
          e.currentTarget.setPointerCapture(e.pointerId)
          pinch.current = { distance: pointerDistance(), zoom }
        }
      }}
      onPointerDown={e => start(e)} onPointerMove={e => move(e)}
      onPointerUp={e => {
        move(e, true)
        pointers.current.delete(e.pointerId)
        if (!pointers.current.size) pinch.current = null
      }}
      onPointerLeave={() => { setCursor(undefined); if (!drag.current) setLevelGuides(undefined) }}
      onPointerCancel={e => {
        pointers.current.delete(e.pointerId)
        if (!pointers.current.size) pinch.current = null
        cancel()
      }}>
      <defs>
        <pattern id="fp-grid" width={grid} height={grid} patternUnits="userSpaceOnUse">
          <path d={`M${grid} 0H0V${grid}`} fill="none" stroke="var(--stroke)" style={{ strokeWidth: 1.6 * unit }} />
          <circle cx={grid / 2} cy={grid / 2} r={unit} fill="var(--stroke)" />
        </pattern>
      </defs>
      {underlay && <image data-underlay="" x={underlay.x} y={underlay.y} width={underlay.width} height={underlay.depth}
        opacity={underlay.opacity / 100} pointerEvents="none" preserveAspectRatio="none" href={underlay.url} />}
      <rect x={x} y={y} width={width} height={height} fill="url(#fp-grid)" />
      {reference && <ReferenceDrawing level={reference} opacity={referenceOpacity}
        unit={unit} rooms={preview ?? rooms} names={names} />}
      {layers.map(({ room, active, parts }, index) => {
        const { depth: h, room_id: id } = room
        const picked = active && room.items[item]
        const handle = picked && axes(picked).v
        const offset = picked ? itemSize(picked).depth / 2 + unit * 27 : 0
        const links = connections.filter(s => s.lower_room_id === id || s.upper_room_id === id)
        const label = labelPoint(outline(room), [
          ...room.items.map(it => ({ ...it, ...footprint(it) })),
          ...links.map(s => ({ x: s.x - room.x + s.width / 2, y: s.y - room.y + s.depth / 2, width: s.width, depth: s.depth })),
        ], unit)
        const big = Math.min(label.width, h) > 70 * unit
        const name = names.get(id) ?? '已移除房间'
        const limit = Math.max(1, Math.floor((label.width / unit - 16) / 14))
        const key = patternKey + '-' + index
        const flooring = room.surfaces?.floor
        const fill = flooring && surfacePaint(key, flooring, textures.get(flooring.texture_id ?? ''))
        const open = !!room.open_sides?.length
        const solid = solidEdges(room, displayed, parts)
        const floor = { fill: fill?.paint ?? 'var(--fp-floor)', fillOpacity: underlay ? .23 : reference ? .55 : fill ? .68 : 1,
          stroke: open ? 'none' : 'var(--fp-line)', style: { strokeWidth: 10 } }
        return <g key={id} data-room={id} transform={`translate(${room.x} ${room.y})`}
          className={'fp-space' + (active ? ' active' : '')} onPointerDown={e => start(e, room)}>
          {fill?.definition}
          {room.vertices ? <polygon {...floor} points={pairs(room.vertices)} strokeLinejoin="round" /> :
            <rect width={room.width} height={h} {...floor} />}
          {open && solid.map(({ a, b }, idx) =>
            <line key={idx} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="var(--fp-line)" strokeWidth="10" />)}
          {room.partitions?.map(({ a, b }, i) => <g key={i} data-short-wall="" pointerEvents="none">
            <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="var(--fp-line)" strokeWidth={10} strokeLinecap="round" />
            {partition?.continuous && [a, b].map((p, j) => <circle key={j} cx={p.x} cy={p.y} r={4 * unit}
              fill="var(--surface)" stroke="var(--accent)" strokeWidth={2 * unit} />)}
          </g>)}
          {room.points?.map(p => <circle key={p.binding_id} pointerEvents="none" cx={p.x} cy={p.y}
            r={5 * unit} fill="var(--accent)" stroke="var(--surface)" strokeWidth={2 * unit} />)}
          {parts.map(edge => {
            const { a, b } = edge
            const chosen = !common && active && item < 0 && edge.wall === wall
            const finish = wallFinish(room, edge.wall)
            const inset = finish && surfacePaint(key + '-' + edge.wall, finish, textures.get(finish.texture_id ?? ''), edge)
            return <g key={edge.wall} onPointerDown={e => {
              start(e, room)
              if (!drawing && !partition) setWall(edge.wall)
            }}>
              {inset?.definition}
              {inset && solid.filter(s => s.wall === edge.wall).map(({ a, b }, i) =>
                <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={inset.paint}
                  strokeWidth="7" strokeLinecap="round" pointerEvents="none" />)}
              <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} data-edge={edge.wall} stroke="transparent"
                style={{ strokeWidth: 16 * unit, cursor: 'pointer' }} />
              {chosen && <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="var(--orange-9)"
                strokeLinecap="round" style={{ strokeWidth: 3 * unit }} />}
              {chosen && room.openings.some(o => o.wall === edge.wall) && <g pointerEvents="none"
                transform={`translate(${a.x + edge.nx * 19 * unit} ${a.y + edge.ny * 19 * unit}) scale(${unit})`}>
                <circle r="9" fill="var(--action)" />
                <text fontSize="11" y="4" textAnchor="middle" fill="white">起</text>
              </g>}
            </g>
          })}
          {links.map(s => <g key={s.id} transform={`translate(${-room.x} ${-room.y})`}
            style={{ cursor: 'pointer' }} pointerEvents={drawing || partition ? 'none' : undefined}
            onPointerDown={e => e.stopPropagation()} onClick={() => editStructure(s)}>
            <StructureSymbol s={s} upper={s.upper_room_id === id} />
          </g>)}
          {big && <g pointerEvents="none" textAnchor="middle" transform={`translate(${label.x} ${label.y}) scale(${unit})`}>
            <text className="fp-label" y={room.items.length ? 5 : -3}>
              {name.length > limit ? name.slice(0, limit - 1) + '…' : name}
            </text>
            {!room.items.length && <text y="17" fontSize="12" fill="var(--muted)" stroke="var(--fp-floor)"
              strokeWidth="3" paintOrder="stroke">{area(room)} m²</text>}
          </g>}
          {active && parts.map(({ wall: side, a, b, length, nx, ny }, i) => {
            // Keep the selected piece's rotation control off the wall measurement.
            const midX = (a.x + b.x) / 2 + nx * 20 * unit
            const midY = (a.y + b.y) / 2 + ny * 20 * unit
            const crowded = picked && handle &&
              Math.hypot(midX - picked.x + handle.x * offset, midY - picked.y + handle.y * offset) < 40 * unit
            const shift = crowded && length > 148 * unit ? 56 * unit / length : 0
            const vertex = typeof side === 'number'
            // Keep the wall handle outside a row of tightly packed openings.
            const occupied = !vertex && room.openings.some(o => o.wall === side)
            const along = occupied ? .22 : .5
            const outward = occupied ? unit * 21 : 0
            const cx = vertex ? a.x : a.x + (b.x - a.x) * along + nx * outward
            const cy = vertex ? a.y : a.y + (b.y - a.y) * along + ny * outward
            const show = vertex ? length > unit * 72 || side === wall : side === 'north' || side === 'west'
            const angle = ((Math.atan2(b.y - a.y, b.x - a.x) * 180 / Math.PI + 450) % 180) - 90
            return <g key={i}>
              {show && <text transform={`translate(${midX + (b.x - a.x) * shift} ${midY + (b.y - a.y) * shift}) rotate(${angle})`}
                fill="var(--accent)" textAnchor="middle" dominantBaseline="middle" fontSize={12 * unit} pointerEvents="none">
                {vertex && '墙 ' + (i + 1) + ' · '}{metres(length)} m
              </text>}
              {occupied && <line x1={cx} y1={cy} x2={cx - nx * outward} y2={cy - ny * outward}
                stroke="var(--accent)" strokeDasharray={3 * unit} style={{ strokeWidth: unit }} pointerEvents="none" />}
              <g data-wall={side} data-vertex={vertex ? i : undefined} transform={`translate(${cx} ${cy}) scale(${unit})`}
                style={{ cursor: vertex ? 'move' : a.x === b.x ? 'ew-resize' : 'ns-resize' }}
                onPointerDown={e => start(e, room, vertex ? { vertex: i } : side)}>
                <title>{vertex ? '拖动顶点 ' + (i + 1) : '拖动' + walls[side]}</title>
                <circle r="13" fill="transparent" />
                <circle r="5" fill="var(--surface)" stroke="var(--accent)" style={{ strokeWidth: 2.5 }} />
              </g>
            </g>
          })}
        </g>
      })}
      {segments.map(w => {
        const selectedWall = common && wallKey(common) === wallKey(w)
        const color = selectedWall ? 'var(--orange-9)' : w.virtual ? 'var(--accent)' : 'var(--sand-10)'
        return <g key={wallKey(w)} data-shared={wallKey(w)} data-virtual={w.virtual} data-selected={!!selectedWall}
          onPointerDown={e => start(e, undefined, undefined, w)}
          style={{ cursor: w.a.x === w.b.x ? 'ew-resize' : 'ns-resize' }}>
          <title>{w.sides.map(s => names.get(s.room_id)).join(' ↔ ')} · {linkLabel(displayed, w)} · 拖动整条墙线</title>
          <line x1={w.a.x} y1={w.a.y} x2={w.b.x} y2={w.b.y} stroke={color}
            strokeDasharray={w.virtual ? 5 * unit + ' ' + 4 * unit : undefined}
            strokeWidth={(selectedWall ? 3 : 1.8) * unit} />
          <line x1={w.a.x} y1={w.a.y} x2={w.b.x} y2={w.b.y} stroke="transparent" strokeWidth={18 * unit} />
        </g>
      })}
      {/* A table crossing a dashed division must stay above both floor fills. */}
      {layers.map(({ room, active, conflicts }) =>
        <g key={room.room_id} transform={`translate(${room.x} ${room.y})`}>
          {room.items.map((it, i) =>
            <g key={i} transform={`translate(${it.x} ${it.y}) rotate(${it.rotation})`}
              data-item={it.kind} stroke={conflicts.has(i) ? 'var(--red)' : active && i === item ? 'var(--action)' : '#766550'}
              style={{ strokeWidth: (active && i === item || conflicts.has(i)) ? 2.2 : 1.4 }}
              onPointerDown={e => start(e, room, i)}>
              <title>{models.get(it.model_id ?? '')?.name ?? preset(it).label}</title><FurnitureSymbol item={it} />
            </g>)}
        </g>)}
      {/* Exterior leaves must stay visible over the neighbouring floor. */}
      {layers.map(({ room, active, parts, blockedOpenings }) =>
        <g key={room.room_id} className={'fp-apertures' + (active ? ' active' : '')}
          transform={`translate(${room.x} ${room.y})`}>
          {room.openings.map((o, index) => {
            const edge = parts.find(s => s.wall === o.wall)!
            return <Gap key={index} opening={o} edge={edge} unit={unit} index={index}
              chosen={active && item < 0 && index === selectedOpening} conflict={blockedOpenings.has(index)}
              grab={(e, handle) => start(e, room, { gap: o, edge, index, handle })} />
          })}
        </g>)}
      {issues.map(({ point, message }, i) => <g key={i} data-review={i + 1} pointerEvents="none"
        transform={`translate(${point.x} ${point.y}) scale(${unit})`}>
        <title>{message}</title>
        <circle r="10" fill="var(--orange-9)" />
        <text fill="white" fontSize="12" textAnchor="middle" y="4">{i + 1}</text>
      </g>)}
      {partition?.continuous && partition.from && !guide && <g pointerEvents="none">
        {cursor && <polyline points={pairs([partition.from, cursor])} fill="none" stroke="var(--accent)"
          strokeDasharray={5 * unit} strokeWidth={2 * unit} />}
        <circle cx={partition.from.x} cy={partition.from.y} r={6 * unit} fill="var(--accent)" stroke="white"
          strokeWidth={2 * unit} />
      </g>}
      {guide && partition?.continuous && <text textAnchor="middle" pointerEvents="none" fill="var(--accent)"
        x={(guide[0].x + guide[1].x) / 2} y={(guide[0].y + guide[1].y) / 2 - 13 * unit} fontSize={13 * unit}>
        {metres(Math.hypot(guide[0].x - guide[1].x, guide[0].y - guide[1].y))} m</text>}
      {guide && <polyline points={pairs(guide)} pointerEvents="none" fill="none"
        stroke="var(--accent)" strokeWidth={3 * unit} strokeDasharray={partition?.virtual ? 5 * unit : undefined} />}
      {blockedWall && <g data-wall-conflict="" stroke="var(--red)" pointerEvents="none" strokeWidth={3 * unit}>
        <line x1={blockedWall.wall.a.x} x2={blockedWall.wall.b.x} y1={blockedWall.wall.a.y}
          y2={blockedWall.wall.b.y} strokeDasharray={5 * unit} />
        {blockedWall.item && blockedWall.room &&
          <g transform={`translate(${blockedWall.room.x + blockedWall.item.x} ${blockedWall.room.y + blockedWall.item.y}) rotate(${blockedWall.item.rotation})`}>
            <FurnitureSymbol item={blockedWall.item} />
          </g>}
      </g>}
      {!!levelGuides?.length && <g stroke="var(--reference)" strokeWidth={2 * unit} pointerEvents="none">
        {levelGuides.map(({ a, b }, i) => <line key={i} data-level-guide={i}
          x1={a.x} y1={a.y} x2={b.x} y2={b.y} strokeDasharray={6 * unit + ' ' + 3 * unit} />)}
      </g>}
      {feedback?.guides && <g transform={`translate(${feedback.room.x} ${feedback.room.y})`}
        stroke="#128177" strokeDasharray={5 * unit + ' ' + 3 * unit} strokeWidth={1.8 * unit} pointerEvents="none">
        {feedback.guides.map(({ a, b }, i) => <line key={i} data-guide={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} />)}
      </g>}
      {chosen?.items[item] && <ItemHandles room={chosen} index={item} unit={unit} grab={start} />}
      {blockedGap && <g className="fp-apertures" transform={`translate(${blockedGap.room.x} ${blockedGap.room.y})`} opacity=".75" pointerEvents="none">
        <Gap opening={blockedGap.gap} edge={blockedGap.edge} unit={unit} conflict />
      </g>}
      {blocked && <g transform={`translate(${blocked.room.x + blocked.it.x} ${blocked.room.y + blocked.it.y}) rotate(${blocked.it.rotation})`}
        stroke="var(--red)" opacity=".7" strokeDasharray="5 3" style={{ strokeWidth: 3 }} pointerEvents="none">
        <FurnitureSymbol item={blocked.it} />
      </g>}
      {sketch && sketch.length > 0 && <g stroke="var(--accent)" pointerEvents="none" style={{ strokeWidth: 2.5 * unit }}>
        <polyline points={pairs(sketch)} fill={sketch.length >= 3 && twiceArea(sketch) ? 'var(--tint)' : 'none'} fillOpacity=".62" />
        {sketch.length >= 3 && <polyline points={pairs([sketch.at(-1)!, sketch[0]])} fill="none" strokeDasharray={6 * unit} />}
        {cursor && <line x1={sketch.at(-1)!.x} y1={sketch.at(-1)!.y} x2={cursor.x} y2={cursor.y}
          strokeDasharray={5 * unit} />}
        {sketch.map((p, i) => <circle key={i} cx={p.x} cy={p.y} r={(i ? 4 : 7) * unit}
          fill={i ? 'var(--surface)' : 'var(--accent)'} />)}
      </g>}
    </svg>
    {reference && levelGuides?.length ? <span className="fp-adjustment">
      吸附到 {reference.name} · {[...new Set(levelGuides.map(g => names.get(g.roomId)))].join('、')}
    </span> : feedback ? <span className="fp-adjustment">{feedback.text}</span> :
      <span className="fp-grid-label">每格 {grid / 100} m</span>}
    <div className="fp-zoom">
      <button aria-label="缩小平面图" onClick={() => setZoom(clamp(zoom / 1.25, .25, 8))}><Minus /></button>
      <button aria-label="适应画布" onClick={fit}><Maximize /></button>
      <button aria-label="放大平面图" onClick={() => setZoom(clamp(zoom * 1.25, .25, 8))}><Plus /></button>
    </div>
  </>
}
