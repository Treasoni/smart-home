import { useMemo, useState } from 'react'
import { Check, ChevronRight, Lightbulb, MapPin } from 'lucide-react'
import { formatState, type Entity, type HAState } from './ha'
import { modelMatches, sourceName, type Assignment, type Guidance } from './onboarding'
import type { Room } from './rooms'
import type { Binding } from './devices'

function capability(entities: Entity[]) {
  const light = entities.find(entity => entity.can_control)
  if (light) return { text: '可开关 · ' + formatState(light), light: true }
  const reading = entities.find(entity => !['unknown', 'unavailable', 'disabled'].includes(entity.state))
  if (reading) return { text: '只读 · ' + reading.name + ' ' + formatState(reading) }
  return { text: entities.length ? '暂无可用状态，请检查设备连接' : '已识别，尚无实体', issue: true }
}

export function ImportResults({ state, guidance, domain, filterModel, before, previous, bindings, rooms, busy, save,
  showInventory, openRoom, createRoom }: {
  state: HAState; guidance: Guidance; domain: string; filterModel?: string
  before: string[]; previous: string[]; bindings?: Binding[]; rooms: Room[]
  busy: boolean; save: (assignments: Assignment[]) => void
  showInventory: () => void; openRoom: (id: string) => void; createRoom?: () => void
}) {
  const [choices, setChoices] = useState(new Map<string, string>())
  const [onlyPending, setOnlyPending] = useState(false)
  const [limit, setLimit] = useState(30)

  const { rows, missing } = useMemo(() => {
    const existing = new Set(before)
    const bound = new Map(bindings?.filter(b => b.kind === 'device').map(b => [b.target_id, b]))
    const channels = new Map(bindings?.filter(b => b.kind === 'entity').map(b => [b.target_id, b]))
    const byDevice = new Map<string, Entity[]>()
    for (const entity of state.entities) {
      if (!entity.device_id) continue
      const assigned = entity.channel_id && channels.get(entity.channel_id)
      if (assigned && !bound.has(entity.device_id)) bound.set(entity.device_id, assigned)
      const group = byDevice.get(entity.device_id) ?? []
      group.push(entity)
      byDevice.set(entity.device_id, group)
    }
    const devices = new Map(state.devices.map(item => [item.id, item]))
    const peers = new Map<string, { first: string; second?: string; assigned?: string }>()
    for (const { id } of state.devices) {
      const group = guidance.sources[id]?.group
      if (!group) continue
      const entry = peers.get(group) ?? { first: id }
      if (entry.first !== id) entry.second = id
      if (bound.has(id)) entry.assigned = id
      peers.set(group, entry)
    }
    const rows = state.devices.flatMap(device => {
      const origin = guidance.sources[device.id]
      if (domain && origin?.domain !== domain) return []
      if (filterModel && !modelMatches(device, origin, filterModel)) return []
      const entities = byDevice.get(device.id) ?? []
      const assignment = bound.get(device.id)
      const split = assignment?.kind === 'entity'
      const binding = split ? undefined : assignment
      const available = !assignment && entities.length > 0
      const linked = origin?.group ? peers.get(origin.group) : undefined
      const peer = linked?.assigned ?? linked?.first
      const other = peer === device.id ? (linked?.first === peer ? linked?.second : linked?.first) : peer
      const linkedBinding = other ? bound.get(other) : undefined
      const match = origin?.area && !linked ? rooms.filter(room => room.name === origin.area) : []
      const suggested = match.length === 1 ? match[0].id : ''
      const chosen = choices.get(device.id) ?? suggested
      const room = available && !linkedBinding && rooms.some(item => item.id === chosen) ? chosen : ''
      return [{
        device, origin, binding, split, available, suggested, room, linkedBinding,
        other: other ? devices.get(other) : undefined, isNew: !existing.has(device.id), ability: capability(entities),
      }]
    })
    rows.sort((a, b) => Number(b.isNew) - Number(a.isNew) || Number(b.available) - Number(a.available))
    return { rows, missing: previous.filter(id => !devices.has(id)) }
  }, [state, guidance, domain, filterModel, before, previous, bindings, rooms, choices])

  // Until HA has any evidence for this brand, the user is still in setup.
  // Showing an empty import report here would look like a completed import.
  if (domain && !rows.length && !missing.length && !guidance.configurations?.[domain]?.length) return null

  const pending = rows.filter(row => !row.binding && !row.split)
  const issues = rows.filter(row => row.ability.issue || row.other).length + missing.length
  const added = rows.filter(row => row.isNew).length
  const visible = onlyPending ? pending : rows
  const displayed = visible.slice(0, limit)
  const selected = displayed.filter(row => row.room)
  const groups = selected.flatMap(row => row.origin?.group ? [row.origin.group] : [])
  const conflict = groups.length !== new Set(groups).size
  const update = (id: string, value: string) => setChoices(current => new Map(current).set(id, value))
  const apply = () => save(selected.slice(0, 200).map(row => ({ target_id: row.device.id, room_id: row.room })))

  return <section className="import-results" aria-label="接入结果">
    <div className="add-section-heading">
      <h2>{domain ? sourceName(domain) : filterModel || 'HA 设备清单'} · {rows.length} 台</h2>
      <button className="add-link" onClick={showInventory} disabled={busy}>完整清单 <ChevronRight /></button>
    </div>
    <p className="import-counts" role="status">本次新增 {added} 台 · 此前已接入 {rows.length - added} 台 · 需要处理 {issues} 台</p>
    {missing.length > 0 && <p className="stale-note">上次的 {missing.length} 台设备已不在当前 HA 清单中。房间和权限已保留，请在完整清单核对后再决定是否解除绑定。</p>}
    {!rows.length && <p className="add-empty">{domain ? '还没有读到这个来源的设备。' : 'HA 尚未返回设备。'}独立实体可在完整清单查看。</p>}
    {!!rows.length && <>
      <div className="add-section-heading">
        <h3>分配房间</h3>
        <button className="add-link" aria-pressed={onlyPending} onClick={() => setOnlyPending(value => !value)}>
          {onlyPending ? '显示全部' : '只看待分配 · ' + pending.length}
        </button>
      </div>
      {!bindings ? <p className="stale-note">暂时无法核对房间绑定，请重新检查设备。</p>
        : !rooms.length ? <div className="add-empty">先创建房间，稍后可继续分配。
          {createRoom && <button className="secondary" onClick={createRoom}>创建房间</button>}</div>
        : <p className="add-note">{guidance.areas_available ? '仅建议同名且唯一的房间，可逐台修改。' : '当前 HA 未提供区域，请手动选择房间。'}确认后，有房间权限的家人就能使用这些设备。</p>}
      <div className="import-list">
        {displayed.map(({ device, origin, room, binding, split, available, suggested,
          isNew, ability, other, linkedBinding }) => <article className="import-device" key={device.id}>
          <div>
            <strong>{device.name}{isNew && <small>新增</small>}</strong>
            <p>{[sourceName(origin?.domain), device.model || origin?.model_id, origin?.area].filter(Boolean).join(' · ')}</p>
            <span className="import-capability">{ability.light && <Lightbulb />}{ability.text}</span>
            {other && <p className="import-review">与「{other.name}」可能是同一台设备。请只选一个控制入口。
              {linkedBinding && '另一入口已在' + linkedBinding.room_name + '，请先在完整清单核对绑定。'}</p>}
          </div>
          {binding ? <button className="add-link" disabled={busy} onClick={() => openRoom(binding.room_id)}>
            <MapPin />{binding.room_name}<ChevronRight /></button>
            : split ? <span>已按通道分配</span>
            : available && bindings && !!rooms.length && !linkedBinding ? <label>
              <span>{suggested && room === suggested ? '同名建议' : room ? '已选择' : '待分配'}</span>
              <select aria-label={'房间 · ' + device.name} disabled={busy} value={room}
                onChange={event => update(device.id, event.target.value)}>
                <option value="">暂不分配</option>
                {rooms.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
            </label> : <span>待核对</span>}
        </article>)}
      </div>
      {!visible.length && <p className="add-empty">没有待分配的设备。</p>}
      {visible.length > limit && <button className="add-link" onClick={() => setLimit(value => value + 30)}>再显示 30 台（未展开的设备不会分配）</button>}
      {conflict && <p className="stale-note" role="alert">有两条记录可能指向同一台设备，请将其中一个入口改为“暂不分配”。</p>}
      {bindings && !!selected.length && <div className="import-save">
        <button className="add-link" disabled={busy} onClick={() => setChoices(new Map(rows.map(row => [row.device.id, ''])))}>清空选择</button>
        <button className="primary" onClick={apply} disabled={busy || conflict}>
          <Check />{selected.length > 200 ? '先确认前 200 台' : '确认分配 ' + selected.length + ' 台'}
        </button>
      </div>}
    </>}
  </section>
}
