import { Component, lazy, Suspense, useEffect, useRef, useState, type ReactNode } from 'react'
import type { Level } from './plan'
import type { Layer } from './building'
import { Reading, type useFloorDevices } from './RoomDevices'
import type { RoomInventory } from './devices'
import { useCustomModels } from './customModels'
import { useTextures } from './textures'
import { presetLighting } from './LightingControls'
import type { LampAction } from './PlanPreview'

const Preview = lazy(() => import('./PlanPreview'))
const daylight = presetLighting('day')
const buildingLight = { ...daylight, ambient: 89, direct: 63 }
const noop = () => {}

class SceneBoundary extends Component<{ children: ReactNode }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    if (!this.state.failed) return this.props.children
    return <div className="fp-empty" role="alert">3D 视图暂时无法加载，仍可使用房间设备列表。</div>
  }
}

export type Devices = ReturnType<typeof useFloorDevices>
type Summary = { text: string; tone: 'on' | 'neutral' | 'offline'; empty?: boolean }

export function summary(data: RoomInventory | undefined, unavailable: boolean): Summary {
  if (!data) return unavailable ? { text: '暂不可用', tone: 'offline' } : { text: '读取中…', tone: 'neutral' }
  if (!data.devices.length) return { text: '暂无设备', tone: 'neutral', empty: true }
  if (data.stale) return { text: '状态过期', tone: 'offline' }
  const entities = data.devices.flatMap(d => d.entities)
  const lights = entities.filter(e => e.entity_id.startsWith('light.'))
  const lit = lights.filter(e => e.state === 'on').length
  const temp = entities.find(e => (e.unit === '°C' || e.unit === '°F') && Number.isFinite(Number(e.state)))
  const other = entities.filter(e => !e.entity_id.startsWith('light.') && e.state === 'on').length
  const lost = entities.some(e => e.state === 'unavailable' || e.state === 'unknown')
  const text = [
    lit ? '亮灯 ' + lit + ' 盏' : lights.length && lights.every(e => e.state === 'off') ? '灯已关' : '',
    temp ? temp.state + temp.unit : '', other ? other + ' 开启' : '', lost ? '有离线' : '',
  ].filter(Boolean).join(' · ')
  return { text: text || data.devices.length + ' 台设备', tone: lit || other ? 'on' : lost ? 'offline' : 'neutral' }
}

export type SceneProps = {
  level: Level; names: Map<string, string>; admin: boolean; revision: number; item?: number
  immersive?: boolean; onEmpty?: () => void
  lampAction?: (roomId: string, bindingId: string) => LampAction | undefined
  selected: string; pick: (id: string, index?: number) => void; lit: string[]
  summaries: Map<string, Summary>; lazyLoad: boolean
  layers?: Layer[]; hideMarkers?: boolean; structureLevels: Level[]
}

// Only keep WebGL contexts and decoded assets for floors near the viewport.
export function Scene(props: SceneProps) {
  const node = useRef<HTMLDivElement>(null)
  const [ready, setReady] = useState(!props.lazyLoad)
  useEffect(() => {
    if (!props.lazyLoad) return
    const observer = new IntersectionObserver(([entry]) => setReady(entry.isIntersecting), { rootMargin: '180px' })
    observer.observe(node.current!)
    return () => observer.disconnect()
  }, [props.lazyLoad])
  return <div className="fp-view" ref={node}>
    {ready && <SceneBoundary><SceneModel {...props} /></SceneBoundary>}
  </div>
}

function SceneModel({ level, names, admin, revision, selected, item, pick, lit, summaries, layers, hideMarkers,
  immersive, onEmpty, lampAction, structureLevels }: SceneProps) {
  const rooms = layers ? layers.flatMap(l => l.level.rooms) : level.rooms
  const models = useCustomModels(admin ? rooms : [], admin ? revision : undefined, false)
  const textures = useTextures(admin && !immersive ? rooms : [])
  return <Suspense fallback={<div className="fp-empty">正在加载模型…</div>}>
    <Preview daily rooms={rooms} levelId={layers && (!immersive || layers.length > 1) ? 'all' : 'level-' + level.id} selected={selected} selectedItem={item}
      immersive={immersive} onEmpty={onEmpty} lampAction={lampAction} layers={layers} structureLevels={structureLevels}
      hideMarkers={hideMarkers} roomNames={names} roomStatus={summaries}
      onRoom={id => pick(id)} onItem={pick} lighting={layers ? buildingLight : daylight} lit={lit}
      customModels={models.models} textures={textures.images} onRenderer={noop} onLightingChange={noop}
      showCeiling={false} onCeilingChange={noop} />
    {(models.failed || models.limited || textures.failed || textures.limited ||
      (!admin && rooms.some(r => r.items.some(i => i.kind === 'custom')))) &&
      <span className="live-simplified">部分模型使用简化外观</span>}
  </Suspense>
}

export function DeviceCard({ device, control, roomId, stale, state, linked }: {
  device: RoomInventory['devices'][number]; control: boolean; roomId: string; stale: boolean; state: Devices; linked?: boolean
}) {
  return <div className={'room-device' + (linked ? ' live-linked' : '')}>
    {!linked && (device.entities.length > 1 || device.name !== device.entities[0]?.name) && <h4>{device.name}</h4>}
    {device.entities.map(e => <Reading key={e.entity_id} item={e} stale={stale}
      control={control} state={state}
      change={() => void state.change(roomId, device.binding_id, e)} />)}
  </div>
}
