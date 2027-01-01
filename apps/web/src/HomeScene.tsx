import { Component, lazy, Suspense, useEffect, useRef, useState, type ReactNode } from 'react'
import type { Level } from './plan'
import type { Placement } from './devicePosition'
import type { PointDisplay } from './PlanPreview'
import type { Layer } from './building'
import { Reading, type useFloorDevices } from './RoomDevices'
import { formatState } from './ha'
import { deviceCount, lightCounts, roomTemperature, temperatureSensor, validTemperature, type RoomInventory } from './devices'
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
type Summary = { text: string; marker?: string; tone: 'on' | 'neutral' | 'offline'; empty?: boolean }

export function describePoint(data: RoomInventory | undefined, binding: string, select: () => void): PointDisplay {
  const entity = data?.devices.find(d => d.binding_id === binding)?.entities[0]
  return {
    name: entity?.name ?? '设备暂不可用', entity: entity?.entity_id,
    status: data?.stale || !entity ? '状态暂不可用' : formatState(entity),
    select,
  }
}

export function summary(data: RoomInventory | undefined, unavailable: boolean, pending: Devices['pending']): Summary {
  if (!data) return unavailable ? { text: '暂不可用', tone: 'offline' } : { text: '读取中…', tone: 'neutral' }
  if (!data.devices.length && !data.temperature_source) return { text: '暂无设备', tone: 'neutral', empty: true }
  if (data.stale) return { text: data.temperature_source ? '状态过期 · 室温暂不可用' : '状态过期', tone: 'offline' }
  const entities = data.devices.flatMap(d => d.entities)
  const { on, total, waiting, unknown } = lightCounts([data], pending)
  const temp = roomTemperature(data)
  // A raw reading always keeps its sensor name. Never pick among several
  // sensors or fall back to a different one if the chosen source goes away.
  const raw = data.temperature_source ? [] : entities.filter(temperatureSensor)
  const single = raw.length === 1 && validTemperature(raw[0]) ? raw[0] : undefined
  const other = entities.filter(e => !e.entity_id.startsWith('light.') && e.state === 'on').length
  const lost = entities.some(e => e.state === 'unavailable' || e.state === 'unknown')
  const missing = data.temperature_source && !temp
  const lightText = waiting ? '灯态待确认' : on || (total > 1 && !unknown) ? '亮灯 ' + on + ' 盏' :
    total && !unknown ? '灯已关' : ''
  const temperatureText = temp ? '室温 ' + temp.state + temp.unit : missing ? '室温暂不可用' :
    single ? single.name + ' ' + single.state + single.unit : ''
  const text = [
    lightText, unknown ? unknown + ' 盏状态未知' : '', temperatureText,
    other ? other + ' 开启' : '', lost && !missing && !unknown ? '有离线' : '',
  ].filter(Boolean).join(' · ')
  const marker = waiting ? lightText : unknown ? '灯态未知' : missing ? temperatureText :
    temp && total ? '亮' + on + '盏 · ' + temp.state + temp.unit : lightText || temperatureText
  return { text: text || deviceCount(data.devices), marker, tone: on || other ? 'on' : lost || missing || unknown ? 'offline' : 'neutral' }
}

export type SceneProps = {
  level: Level; names: Map<string, string>; admin: boolean; revision: number; item?: number
  immersive?: boolean; onEmpty?: () => void; focusRoom?: boolean
  placement?: Placement
  pointDisplay?: (id: string, binding: string) => PointDisplay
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
  immersive, onEmpty, lampAction, structureLevels, placement, pointDisplay, focusRoom }: SceneProps) {
  const rooms = layers ? layers.flatMap(l => l.level.rooms) : level.rooms
  const models = useCustomModels(admin ? rooms : [], admin ? revision : undefined, false)
  const textures = useTextures(admin && !immersive ? rooms : [])
  const onModelNames = placement?.onModelNames
  useEffect(() => {
    if (onModelNames) onModelNames(new Map(models.records.map(m => [m.id, m.name])))
  }, [models.records, onModelNames])
  return <Suspense fallback={<div className="fp-empty">正在加载模型…</div>}>
    <Preview daily rooms={rooms} levelId={layers && (!immersive || layers.length > 1) ? 'all' : 'level-' + level.id} selected={selected} selectedItem={item}
      immersive={immersive} onEmpty={onEmpty} placement={placement} pointDisplay={pointDisplay} focusRoom={focusRoom} lampAction={lampAction} layers={layers} structureLevels={structureLevels}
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
