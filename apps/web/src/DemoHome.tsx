import { useEffect, useState } from 'react'
import { Box, ImagePlus, PenTool } from 'lucide-react'
import { buildingLayers } from './building'
import { Scene } from './HomeScene'
import { ground, roomAt, type Item, type Level } from './plan'

export function Clock({ calendar }: { calendar?: boolean }) {
  const [date, setDate] = useState(() => new Date())
  useEffect(() => {
    const timer = window.setInterval(() => setDate(new Date()), 10000)
    return () => window.clearInterval(timer)
  }, [])
  return <time>{date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })}
    {calendar && <small>{date.toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'short' })}</small>}
  </time>
}

// Fictional lighting IDs live exclusively in this illustration. It never receives
// a household inventory, a command callback, or a writable plan.
function model(kind: Item['kind'], x: number, y: number, rotation = 0, binding_id: string | null = null): Item {
  return { kind, x, y, rotation, binding_id }
}

const demo: Level = { ...ground, rooms: [
  { ...roomAt('sitting', 0, 0, 505, 420), openings: [
    { wall: 'north', kind: 'window', width: 230 },
    { wall: 'south', kind: 'passage', width: 235, offset: 345 },
    { wall: 'east', kind: 'passage', width: 115, offset: 335 },
    { wall: 'west', kind: 'window', width: 220 },
  ], items: [
    { ...model('sofa', 213, 82), width: 260 }, model('lamp', 50, 62, 0, 'demo-gold'),
    model('armchair', 81, 214, 90), model('coffee_table', 213, 209),
    model('tv_console', 121, 380), model('ottoman', 338, 205), model('bookcase', 472, 95, 90),
  ] },
  { ...roomAt('dining', 85, 420, 420, 295), openings: [
    { wall: 'south', kind: 'window', width: 190 }, { wall: 'east', kind: 'passage', width: 110, offset: 125 },
  ], items: [
    model('table', 229, 141), model('chair', 198, 64), model('chair', 260, 64),
    model('chair', 198, 219, 180), model('chair', 260, 219, 180),
    model('dresser', 52, 123, 90), model('lamp', 50, 233, 0, 'demo-amber'),
  ] },
  { ...roomAt('bedroom', 505, 0, 410, 420), openings: [
    { wall: 'east', kind: 'window', width: 230 }, { wall: 'north', kind: 'window', width: 160 },
  ], items: [
    model('bed', 247, 132), model('nightstand', 120, 72), model('nightstand', 371, 72),
    model('lamp', 375, 153, 0, 'demo-bed'), model('wardrobe', 46, 121, 90),
    model('bench', 247, 283), model('dresser', 319, 379),
  ] },
  { ...roomAt('study', 505, 420, 345, 265), openings: [
    { wall: 'south', kind: 'window', width: 155 },
  ], items: [
    model('desk', 162, 55), model('chair', 162, 129, 180),
    model('bookcase', 312, 92, 90), model('lamp', 54, 47), model('armchair', 267, 204, 180),
  ] },
] }
const levels = [demo]
const layers = buildingLayers(levels, 230)
const lit = ['demo-gold', 'demo-amber', 'demo-bed']

export function DemoScene() {
  return <Scene immersive hideMarkers layers={layers} structureLevels={levels} level={demo} names={new Map()}
    admin={false} revision={0} selected="" pick={() => {}} lit={lit} summaries={new Map()} lazyLoad={false} />
}

export function DemoGuide({ design }: { design: (id?: string, trace?: boolean) => void }) {
  return <section className="im-guide">
    <span className="im-eyebrow"><Box size={16} />演示户型</span>
    <h1>还没有设计户型</h1>
    <p>先画整层轮廓，再加隔墙。也可以导入户型图，沿墙描出你的家。</p>
    <div>
      <button className="im-start" onClick={() => design()} aria-label="去户型设计"><PenTool size={17} />画我家</button>
      <button onClick={() => design(undefined, true)}><ImagePlus size={17} />导入底图</button>
    </div>
    <small>示例仅供预览，不保存，也不会控制家电。</small>
  </section>
}

export default function DemoHome({ design }: { design: (id?: string, trace?: boolean) => void }) {
  return <main className="fp live-home immersive-home im-home im-demo">
    <div className="im-bar"><Clock calendar /></div>
    <div className="im-stage"><DemoScene /><DemoGuide design={design} /></div>
  </main>
}
