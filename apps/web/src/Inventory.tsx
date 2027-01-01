import { useMemo, useState, type ReactNode } from 'react'
import * as ToggleGroup from '@radix-ui/react-toggle-group'
import {
  AirVent, Boxes, ChevronDown, CircleHelp, Cpu, Droplets, Fan, Gauge, Lightbulb, ListTree, LockKeyhole,
  MapPin, Plug, Search, Sun, Thermometer, X,
} from 'lucide-react'
import { entityKey, stateNames, formatState, type Device, type Entity } from './ha'
import { BindingActions, type BindingTarget } from './BindingEditor'
import type { Binding } from './devices'
import { deviceBrand, type Brand } from './brands'
import type { InventoryIds } from './marketplace'
import './inventory.css'

const pageSize = 30
const available = (entity: Entity) => !['unavailable', 'unknown', 'disabled'].includes(entity.state)
const domain = (entity: Entity) => entity.entity_id.split('.')[0]

// Prefer the appliance itself to its diagnostics for the card preview.
const domains = new Map(Object.entries({
  light: Lightbulb, climate: AirVent, fan: Fan, switch: Plug, lock: LockKeyhole, sensor: Gauge, sun: Sun,
}))

function ItemIcon({ entity }: { entity?: Entity }) {
  const type = entity ? domain(entity) : ''
  let Icon = domains.get(type) ?? Cpu
  if (type === 'sensor' && entity) {
    if (entity.unit === '°C' || entity.unit === '°F') Icon = Thermometer
    else if (entity.entity_id.includes('humidity') || entity.name.includes('湿度')) Icon = Droplets
  }
  return <span className="inventory-icon" data-domain={type}><Icon size={22} /></span>
}

function EntityRow({ entity, device, nested, stale, children }: {
  entity: Entity; device?: Device; nested?: boolean; stale: boolean; children?: ReactNode
}) {
  return <div className="entity-row">
    {!nested && <ItemIcon entity={entity} />}
    <div className="inventory-label">
      <strong>{entity.name}</strong>
      <small>{entity.entity_id}{device && ' · ' + device.name}</small>
    </div>
    <span className={'entity-state' + (stale || !available(entity) ? ' dim' : '')}>
      {stale && '上次 · '}{formatState(entity)}
    </span>
    {children}
  </div>
}

function DeviceCard({ device, entities, stale, children }: {
  device: Device; entities: Entity[]; stale: boolean; children?: ReactNode
}) {
  const active = entities.filter(available)
  const primary = entities.find(item => domains.has(domain(item)) && domain(item) !== 'sensor')
    ?? active[0] ?? entities[0]
  const secondary = active.find(item => item !== primary)
  const status = stale ? '已缓存' : !active.length ? '无可用状态' :
    active.length < entities.length ? '部分可用' : '可用'
  const brand = [device.manufacturer, device.model].filter(Boolean).join(' · ')
  return <article className="device-card">
    <details>
      <summary>
        <span className="device-identity">
          <ItemIcon entity={primary} />
          <span className="inventory-label">
            <strong>{device.name}</strong>
            <small>{brand || '未提供品牌或型号'}</small>
          </span>
        </span>
        <span className="device-readings">
          {primary ? [primary, secondary].map(item => item && (
            <span key={item.entity_id} className="device-reading" title={item.name + ' · ' + formatState(item)}>
              <small>{item.name}</small>
              <strong className={stale || !available(item) ? 'dim' : ''}>
                {stateNames.get(item.state) ?? item.state}
                {item.unit && !stateNames.has(item.state) && <span>{item.unit}</span>}
              </strong>
            </span>
          )) : <span className="empty-reading">暂无实体</span>}
        </span>
        <span className="device-footer">
          <span className="device-availability" data-active={!stale && active.length > 0}>{status}</span>
          <span>{entities.length} 个实体</span><ChevronDown size={16} />
        </span>
      </summary>
      <div className="device-details">
        <p>设备 ID · {device.id}</p>
        {entities.map(entity => <EntityRow key={entity.entity_id} entity={entity} stale={stale} nested />)}
        {!entities.length && <p>Home Assistant 暂未返回此设备的实体。</p>}
      </div>
    </details>
    {children}
  </article>
}

export type InventoryScope = { brand: Brand } | { added: InventoryIds }

export function Inventory({ devices, entities, stale, bindings, onEdit, onOpenRoom, syncing, initialScope,
  createRoom, browseBrands }: {
  initialScope?: InventoryScope
  createRoom?: () => void; browseBrands: () => void
  devices: Device[]; entities: Entity[]; stale: boolean; bindings?: Binding[]; syncing: boolean
  onEdit: (target: BindingTarget) => void; onOpenRoom: (roomId: string) => void
}) {
  const onlyEntities = initialScope && 'added' in initialScope && !initialScope.added.devices.size
  const [chosenTab, setTab] = useState<'devices' | 'entities'>()
  const tab = chosenTab ?? (devices.length && !onlyEntities ? 'devices' : 'entities')
  const [term, setTerm] = useState('')
  const [controller, setController] = useState<string>()
  const [filter, setFilter] = useState('all')
  const [scope, setScope] = useState(initialScope)
  const [limit, setLimit] = useState(pageSize)
  const index = useMemo(() => {
    const byId = new Map(devices.map(d => [d.id, d]))
    const groups = new Map<string, Entity[]>()
    for (const item of entities) {
      if (!item.device_id) continue
      if (!groups.has(item.device_id)) groups.set(item.device_id, [])
      groups.get(item.device_id)!.push(item)
    }
    const independent = new Set(entities.map(entityKey).filter(Boolean))
    const deviceRooms = new Map<string, Binding>()
    const entityRooms = new Map<string, Binding>()
    const missing: Binding[] = []
    for (const binding of bindings ?? []) {
      const id = binding.target_id
      if (binding.kind === 'device' && byId.has(id)) deviceRooms.set(id, binding)
      else if (binding.kind === 'entity' && independent.has(id)) entityRooms.set(id, binding)
      else missing.push(binding)
    }
    const divided = new Set(entities.filter(e => e.channel_id && entityRooms.has(e.channel_id)).map(e => e.device_id))
    const device = devices.find(item => groups.has(item.id) && !divided.has(item.id))
    const entity = entities.find(item => !item.device_id && item.registry_id)
    const child = device && groups.get(device.id)?.find(e => e.channel_id)
    const first: BindingTarget | undefined = child?.channel_id ?
      { kind: 'entity', target_id: child.channel_id, name: child.name, entity: child.entity_id } :
      device ? { kind: 'device', target_id: device.id, name: device.name } :
      entity?.registry_id ? { kind: 'entity', target_id: entity.registry_id, name: entity.name } : undefined
    return { byId, groups, divided, deviceRooms, entityRooms, missing, first }
  }, [devices, entities, bindings])

  function select(next: typeof tab) {
    setTab(next)
    setController(undefined)
    setFilter('all')
    setTerm('')
    setLimit(pageSize)
  }

  const text = term.trim().toLowerCase()
  const deviceMatch = (d: Device) => [d.name, d.manufacturer, d.model, d.id, index.deviceRooms.get(d.id)?.room_name]
    .some(v => v?.toLowerCase().includes(text))
  const entityMatch = (e: Entity) => e.name.toLowerCase().includes(text) || e.entity_id.toLowerCase().includes(text) ||
    index.entityRooms.get(entityKey(e) ?? '')?.room_name.toLowerCase().includes(text)
  const scoped = useMemo(() => {
    if (!scope) return { devices, entities }
    const matches = 'brand' in scope
      ? devices.filter(device => deviceBrand(device) === scope.brand)
      : devices.filter(device => scope.added.devices.has(device.id))
    const ids = new Set(matches.map(device => device.id))
    const related = entities.filter(item => item.device_id ? ids.has(item.device_id)
      : 'added' in scope && item.registry_id && scope.added.independent.has(item.registry_id))
    return { devices: matches, entities: related }
  }, [scope, devices, entities])
  const visibleDevices = tab === 'devices' ? scoped.devices.filter(device => {
    const related = index.groups.get(device.id) ?? []
    if (filter === 'unbound' || filter === 'bound') {
      const bound = index.deviceRooms.has(device.id)
      if (filter === 'bound' ? !bound && !index.divided.has(device.id) :
        bound || (index.divided.has(device.id) && related.every(e => index.entityRooms.has(entityKey(e) ?? '')))) return false
    } else if (filter !== 'all' && (filter === 'available') !== related.some(available)) return false
    return (!text || deviceMatch(device) || related.some(entityMatch))
  }) : []
  // A device ID can occur in another device's model or name. Limit the
  // list by exact parent identity before applying the optional text search.
  const channels = controller ? scoped.entities.filter(e => e.device_id === controller) : scoped.entities
  const visibleEntities = tab === 'entities' ? channels.filter(entity => {
    const device = index.byId.get(entity.device_id ?? '')
    const binding = index.deviceRooms.get(entity.device_id ?? '') ?? index.entityRooms.get(entityKey(entity) ?? '')
    if (text && !entityMatch(entity) && !(device && deviceMatch(device)) &&
        !binding?.room_name.toLowerCase().includes(text)) return false
    if (filter === 'orphan') return !device
    if (filter === 'bound' || filter === 'unbound') return (filter === 'bound') === !!binding
    return filter === 'all' || (filter === 'available') === available(entity)
  }) : []
  const count = visibleDevices.length + visibleEntities.length

  function actions(device: Device | undefined, entity?: Entity) {
    if (!bindings) return null
    let target: BindingTarget
    const key = entity && entityKey(entity)
    const group = device && index.groups.get(device.id)
    if (!entity && device && group && !index.deviceRooms.has(device.id) &&
        group.length > 1 && group.some(e => e.channel_id)) {
      const assigned = group.filter(e => index.entityRooms.has(entityKey(e) ?? ''))
      const label = (assigned.length ? '已按实体分配 · ' + assigned.length : '按实体分配 · ' + group.length) + ' 路'
      return <button className="binding-edit" aria-label={label + ' · ' + device.name}
        onClick={() => { select('entities'); setController(device.id) }}>{label}</button>
    }
    const single = group?.length === 1 && group[0]
    if (!entity && device && single && single.channel_id && !index.deviceRooms.has(device.id)) {
      target = { kind: 'entity', target_id: single.channel_id, name: device.name, entity: single.entity_id,
        binding: index.entityRooms.get(single.channel_id) }
    } else if (device && (!entity || index.deviceRooms.has(device.id))) {
      target = { kind: 'device', target_id: device.id, name: device.name, binding: index.deviceRooms.get(device.id) }
    } else if (entity && key) {
      target = { kind: 'entity', target_id: key, name: entity.name, entity: entity.entity_id,
        binding: index.entityRooms.get(key) }
    } else {
      return <span className="not-bound">无独立注册记录，暂不可绑定</span>
    }
    return <BindingActions target={target} stale={stale} empty={!!device && !index.groups.has(device.id)}
      onEdit={onEdit} onOpenRoom={onOpenRoom} />
  }

  const first = index.first
  return <section className="inventory" aria-label="同步清单" inert={syncing}>
    {!controller && !scope && !stale && bindings && !text && filter === 'all' && (!first || !bindings.length) &&
      <div className="ha-next">
        <span className="ha-step-icon">{first ? <MapPin size={21} /> : <Boxes size={21} />}</span>
        {!first ? <>
          <div><strong>还没有可分配的设备</strong>
            <p>在品牌目录中查找接入方式。添加到 Home Assistant 后，回来点“立即同步”。</p>
          </div>
          <button className="secondary" onClick={browseBrands}>查找品牌</button>
        </> : createRoom ? <>
          <div><strong>为设备添加第一个房间</strong>
            <p>比如客厅或卧室。添加后就可以在这里分配设备。</p>
          </div>
          <button className="primary" onClick={createRoom}>添加房间</button>
        </> : <>
          <div><strong>「{first.name}」在哪个房间？</strong>
            <p>选择房间后，有权限的家人就能看到它。也可以从下方清单选择其他设备。</p>
          </div>
          <button className="primary" onClick={() => onEdit(first)}>确认房间</button>
        </>}
      </div>}
    {scope && <div className="inventory-brand">
      <span>{'brand' in scope ? scope.brand.name + ' · 按厂商匹配' : '本次同步的新增项'} {count} 项</span>
      <button onClick={() => { setScope(undefined); select(devices.length ? 'devices' : 'entities') }}>查看全部设备 <X size={15} /></button>
    </div>}
    {controller && <div className="inventory-brand">
      <span>{index.byId.get(controller)?.name ?? '设备已离线'} · {channels.length} 路</span>
      <button onClick={() => select('entities')}>查看全部实体 <X size={15} /></button>
    </div>}
    {!controller && !scope && index.missing.length > 0 && <details className="missing-bindings">
      <summary>已不在清单中 · {index.missing.length}</summary>
      <p>以下绑定暂时不可用。可以等待设备重新出现，或解除绑定。</p>
      {index.missing.map(binding => <div key={binding.id}>
        <div className="inventory-label"><strong>{binding.name}</strong>
          <small>{binding.room_name} · {binding.target_id}</small></div>
        <button className="binding-edit" aria-label={'解除绑定 · ' + binding.name} onClick={() =>
          onEdit({ kind: binding.kind, target_id: binding.target_id, name: binding.name, binding, missing: true })
        }>解除绑定</button>
      </div>)}
    </details>}
    <div className="inventory-toolbar">
      <ToggleGroup.Root type="single" className="inventory-tabs" value={tab}
        aria-label="同步清单视图" onValueChange={next => {
          if (next === 'devices' || next === 'entities') select(next)
        }}>
        <ToggleGroup.Item value="devices"><Boxes />设备 <span>{scoped.devices.length}</span></ToggleGroup.Item>
        <ToggleGroup.Item value="entities"><ListTree />实体 <span>{channels.length}</span></ToggleGroup.Item>
      </ToggleGroup.Root>
      <div className="toolbar">
        <div className="search">
          <Search size={17} />
          <input aria-label="搜索设备或实体" placeholder="名称、品牌、房间或 ID" value={term}
            onChange={event => { setTerm(event.target.value); setLimit(pageSize) }} />
          {term && <button className="icon-button" aria-label="清空搜索" onClick={() => setTerm('')}><X /></button>}
        </div>
        <select aria-label="筛选清单" value={filter} onChange={event => { setFilter(event.target.value); setLimit(pageSize) }}>
          <option value="all">全部状态</option>
          <option value="bound" disabled={!bindings}>已绑定</option>
          <option value="unbound" disabled={!bindings}>未绑定</option>
          <option value="available">有可用状态</option>
          <option value="unavailable">无可用状态</option>
          {tab === 'entities' && !controller && !(scope && 'brand' in scope) && <option value="orphan">未关联设备</option>}
        </select>
      </div>
    </div>
    <div className={tab === 'devices' ? 'device-grid' : 'entity-list'}>
      {visibleDevices.slice(0, limit).map(device =>
        <DeviceCard key={device.id} device={device} entities={index.groups.get(device.id) ?? []} stale={stale}>
          {actions(device)}
          {index.deviceRooms.has(device.id) && (index.groups.get(device.id)?.length ?? 0) > 1 &&
            <small className="inventory-split">整机已绑定。可在「3D 家庭 → 布置设备」选原房间，核对后拆分。</small>}
        </DeviceCard>)}
      {visibleEntities.slice(0, limit).map(entity => {
        const device = index.byId.get(entity.device_id ?? '')
        return <EntityRow key={entity.entity_id} entity={entity} device={device} stale={stale}>
          {actions(device, entity)}
        </EntityRow>
      })}
      {!count && <div className="no-results"><CircleHelp size={22} />
        <p>{text || controller || scope || filter !== 'all' ? '没有符合条件的结果' :
          tab === 'devices' ? '暂无设备，可切换到实体查看独立条目。' : '暂无实体，添加设备后请重新同步。'}</p>
      </div>}
      {count > limit && <button className="load-more" onClick={() => setLimit(limit + pageSize)}>
        加载更多（剩余 {count - limit} 项）</button>}
    </div>
  </section>
}
