import { useEffect, useRef, useState } from 'react'
import { Check, Cpu, Image, Lightbulb, MapPin, RotateCw, Search, Trash2, X } from 'lucide-react'
import { anchors, modelPosition, roomPosition, wallPosition, type Placement, type Surface, type Spot } from './devicePosition'
import { devicesApi, type Binding, type RoomInventory } from './devices'
import { preset } from './furniture'
import { entityKey, formatState, ha, type HAState } from './ha'
import { ApiError } from './http'
import { allRooms, metres, mountableWall, planApi, type Level, type LoadedPlan } from './plan'
import './placement.css'

export type Setup = {
  plan: LoadedPlan
  update: (latest: LoadedPlan) => void
  devices: () => void
}
type Catalog = { state: HAState; bindings: Binding[] }
type Props = {
  level: Level; names: Map<string, string>; modelNames: Map<string, string>; setup: Setup; placement: Placement
  inventories?: Record<string, RoomInventory>
  setAnchor: (surface: Surface) => void; busy: (value: boolean) => void; hint: string
}
const tips = {
  ceiling: '点房间内的安装位置，会自动对齐天花板。',
  wall: '点墙面确定位置和高度，或点墙边地面吸附到最近的实墙。',
  floor: '点地面选择安装位置。',
  model: '点家具或导入的模型，设备会跟随模型移动。',
}

async function loadCatalog(): Promise<Catalog> {
  const state = await ha.read()
  return { state, bindings: state.config_version ? await devicesApi.bindings(state.config_version) : [] }
}

function Coordinates({ level, modelNames, point, pick }: Pick<Props, 'level' | 'modelNames'> & {
  point: Spot; pick: Placement['pick']
}) {
  const room = level.rooms.find(r => r.room_id === point.room_id)!
  const p = point.location
  function adjust(axis: 'x' | 'y' | 'z', value: number) {
    const next = { ...p, [axis]: value }
    if (p.anchor === 'wall') {
      const snapped = wallPosition(level.rooms, room, next, next.z)
      if (snapped) pick(snapped)
    } else pick({ ...point, location: next })
  }
  if (p.anchor === 'model') return <label className="placement-model">附着到
    <select value={p.item} onChange={e => pick(modelPosition(room, Number(e.target.value)))}>
      {room.items.map((item, i) => <option key={i} value={i}>{i + 1} · {modelNames.get(item.model_id ?? '') ?? preset(item).label}</option>)}
    </select></label>
  return <details className="placement-location" open={p.anchor === 'wall' || undefined}>
    <summary>位置 {metres(p.x)} × {metres(p.y)} 米 · 高 {metres(p.z)} 米</summary>
    <div>{(['x', 'y', 'z'] as const).map((axis, i) => axis === 'z' && p.anchor !== 'wall' ? null :
      <label key={axis}>{['距左', '距上', '高度'][i]}（厘米）
        <input type="number" min="0" max={[room.width, room.depth, room.height][i]} inputMode="numeric"
          key={p[axis]} defaultValue={p[axis]} onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }}
          onBlur={e => {
            const input = e.currentTarget
            if (input.value && input.validity.valid) adjust(axis, input.valueAsNumber)
            input.value = String(p[axis])
          }} /></label>)}
    </div>
  </details>
}

export default function PlacementPanel({ level, names, modelNames, inventories, setup, placement, setAnchor, busy, hint }: Props) {
  const { anchor, spot, locked, pick } = placement
  const [catalog, setCatalog] = useState<Catalog>()
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [query, setQuery] = useState('')
  const [all, setAll] = useState(false)
  const [chosen, setChosen] = useState('')
  const [lamp, setLamp] = useState('')
  const [count, setCount] = useState(30)
  const [reload, setReload] = useState(0)
  const panel = useRef<HTMLElement>(null)
  const reviewPosition = useRef<HTMLDivElement>(null)
  const room = level.rooms.find(r => r.room_id === spot?.room_id)
  const blocked = !!room && spot?.location.anchor === 'wall' && !mountableWall(room, spot.location, level.rooms)
  const { state, bindings = [] } = catalog ?? {}
  const target = new Map(bindings.filter(b => b.kind === 'entity').map(b => [b.target_id, b]))
  const parents = new Map(bindings.filter(b => b.kind === 'device').map(b => [b.target_id, b]))
  const devices = new Map(state?.devices.map(d => [d.id, d.name]))
  const original = allRooms(setup.plan.levels)
  const existing = new Set(original.flatMap(r => r.points?.map(p => p.binding_id) ?? []))
  const models = new Set(original.flatMap(r => r.items.map(i => i.binding_id)))
  const attached = level.rooms.flatMap(r => r.points?.map(p => ({ room: r, point: p })) ?? [])
  const search = query.trim().toLowerCase()
  const live = new Map(Object.values(inventories ?? {}).flatMap(data => data.devices.map(d =>
    [d.binding_id, { stale: data.stale, readings: new Map(d.entities.map(e => [e.entity_id, e])) }] as const)))
  const options = (state?.entities ?? []).map(entity => {
    const id = entityKey(entity)
    const parent = entity.device_id && parents.get(entity.device_id) || undefined
    const binding = parent ?? (id ? target.get(id) : undefined)
    const device = entity.device_id ? devices.get(entity.device_id) : undefined
    const other = !!binding && binding.room_id !== room?.room_id
    const onModel = binding && models.has(binding.id)
    const placed = binding && existing.has(binding.id)
    const key = entity.entity_id
    const inventory = binding && live.get(binding.id), reading = inventory?.readings.get(key)
    const stale = !!inventory && (inventory.stale || !reading)
    const status = stale || state?.status !== 'connected' ? '状态暂不可用' : formatState(reading ?? entity)
    const control = !stale && key.startsWith('light.') && (reading ?? entity).can_control
    return { key, id, device, entity, binding, parent, other, placed, onModel, status, control }
  })
  const matches = options.filter(o => (all || !o.other) &&
    [o.entity.name, o.key, o.device, o.binding?.room_name].some(v => v?.toLowerCase().includes(search)))
  const assigned = new Map(options.filter(o => !o.parent && o.binding).map(o => [o.binding!.id, o]))
  const chosenRow = options.find(o => o.key === chosen)
  const split = chosenRow?.parent
  const children = split && state ? state.entities.filter(e => e.device_id === split.target_id) : []
  const linkedLamp = !!split && models.has(split.id)
  const online = state?.status === 'connected'

  useEffect(() => {
    let active = true
    setError('')
    setCatalog(undefined)
    const refresh = reload ? planApi.load() : Promise.resolve(undefined)
    void Promise.all([loadCatalog(), refresh]).then(([loaded, latest]) => {
      if (!active) return
      if (latest) setup.update(latest)
      setCatalog(loaded)
    }).catch(() => { if (active) setError('未能读取设备或户型，请重新加载。') })
    return () => { active = false }
  }, [reload])
  useEffect(() => {
    setAll(false)
    setChosen(spot?.binding ? assigned.get(spot.binding)?.key ?? '' : '')
    setQuery('')
    setLamp('')
    setCount(30)
    if (spot) setNotice('')
    panel.current?.scrollTo(0, 0)
  }, [anchor, spot?.room_id, level.id])
  useEffect(() => {
    const host = panel.current, detail = reviewPosition.current
    if (host && detail && chosen) host.scrollTop +=
      detail.getBoundingClientRect().top - host.getBoundingClientRect().top - 12
  }, [chosen])
  function review(key: string) {
    setChosen(key)
    setLamp('')
    panel.current?.scrollTo(0, 0)
  }
  async function save(work: () => Promise<unknown>, success: string) {
    if (locked) return
    busy(true)
    setError('')
    setNotice('')
    let written = false
    try {
      await work()
      written = true
      const [next, loaded] = await Promise.all([planApi.load(), loadCatalog()])
      setup.update(next)
      setCatalog(loaded)
      pick()
      setChosen('')
      setNotice(success)
      panel.current?.scrollTo(0, 0)
    } catch (e) {
      panel.current?.scrollTo(0, 0)
      setError(written ? '修改已保存，未能刷新页面，请重新加载核对。' :
        e instanceof ApiError && e.status ? e.message : '无法确认保存结果，请重新加载核对。')
    } finally { busy(false) }
  }
  function bind() {
    if (!chosenRow || !state || !spot || !room || !online || blocked || error) return
    const { entity, id, binding, parent, other, onModel } = chosenRow
    if (!id || parent || other || onModel) return
    void save(() => devicesApi.bind({
      config_version: state.config_version, kind: 'entity', target_id: id, expected_entity_id: entity.entity_id,
      previous_id: binding?.id ?? null, room_id: room.room_id,
      placement: { ...spot.location, revision: setup.plan.revision },
    }), '已布置 ' + entity.name + ' · ' + names.get(room.room_id))
  }
  function separate() {
    if (!split || !state || !online || error || children.some(c => !c.channel_id) || (linkedLamp && !lamp)) return
    const channels = Object.fromEntries(children.map(c => [c.channel_id!, c.entity_id]))
    void save(() => devicesApi.split({ binding_id: split.id, channels, config_version: state.config_version,
      lamp_target: linkedLamp ? lamp : undefined }), '已拆分，所有通道仍在' + split.room_name + '。请选择位置继续。')
  }
  function remove(id: string) {
    if (!window.confirm('只移除这个 3D 标记？实体仍归属原房间。')) return
    const levels = setup.plan.levels.map(l => l.id !== level.id ? l : { ...l,
      rooms: l.rooms.map(r => ({ ...r, points: r.points?.filter(p => p.binding_id !== id) })) })
    void save(() => planApi.save(setup.plan, levels), '已移除标记，房间归属未改变。')
  }

  return <aside className="im-data placement-panel" aria-label="布置设备" ref={panel}>
    <fieldset disabled={locked}>
      <h2><MapPin size={18} />{room ? names.get(room.room_id) + ' · ' + anchors[anchor] : '选择安装位置'}
        <button aria-label="刷新实体与户型" title="刷新实体与户型" onClick={() => {
          pick(); setChosen(''); setReload(n => n + 1)
        }}><RotateCw size={16} /></button></h2>
      {locked && <p role="status">正在保存，请稍候…</p>}
      {error && <p role="alert">{error}<button onClick={() => {
        pick(); setChosen(''); setReload(n => n + 1)
      }}>重新加载</button></p>}
      {notice && <p role="status"><Check size={15} />{notice}</p>}
      <div className="placement-anchors">
        {(Object.keys(anchors) as Surface[]).map(key => <button key={key} aria-pressed={key === anchor}
          onClick={() => { setNotice(''); setAnchor(key) }}>{anchors[key]}</button>)}
      </div>
      {hint && <p role="alert">{hint}</p>}
      {!room && <p>{tips[anchor]}</p>}
      <div className="placement-room">
        <select aria-label="选择布置房间" value={room?.room_id ?? ''} onChange={e => {
          const selected = level.rooms.find(r => r.room_id === e.target.value)
          if (selected) pick(roomPosition(level.rooms, selected, anchor))
        }}>
          <option value="" disabled>或按房间选择位置</option>
          {level.rooms.map(r => <option key={r.room_id} value={r.room_id} disabled={anchor === 'model' && !r.items.length}>
            {names.get(r.room_id)}{anchor === 'model' && !r.items.length ? ' · 暂无模型' : ''}</option>)}
        </select>
        {room && <button onClick={() => pick()} aria-label="重选位置" title="重选位置"><X size={17} /></button>}
      </div>
      {spot && room && <Coordinates level={level} modelNames={modelNames} point={spot} pick={pick} />}
      {blocked && !chosenRow && <p role="alert">这里是门窗或门洞，请换个位置或调整高度。</p>}
      {!state && !error ? <p>正在读取 Home Assistant…</p> :
        state && !online ? <div className="place-note"><p>{state.status === 'unconfigured' ?
          '先连接 Home Assistant，再在这里搜索实体。' : 'Home Assistant 不在线，恢复同步后可继续布置。'}</p>
          <button onClick={setup.devices}>去设备中心</button></div> :
        room && state && (chosenRow ? <div className="placement-review" ref={reviewPosition}>
          <h3>{chosenRow.entity.name}<button onClick={() => review('')}>重选实体</button></h3>
          <code>{chosenRow.key}</code>
          <p>{[chosenRow.device, chosenRow.status, chosenRow.control ? '灯光可控' : '只读'].filter(Boolean).join(' · ')}</p>
          {chosenRow.other ? <>
            <p>已分配到「{chosenRow.binding?.room_name}」，需在设备中心核对并更改归属。</p>
            <button onClick={setup.devices}>去设备中心</button>
          </> : split ? <>
            <p>「{split.name}」已整机绑定。按实体拆分后，下列通道仍在「{split.room_name}」。新增通道需单独分配。</p>
            <ul>{children.map(c => <li key={c.entity_id}>{c.name} · {c.entity_id}</li>)}</ul>
            {linkedLamp && <label>保留原落地灯关联<select value={lamp} onChange={e => setLamp(e.target.value)}>
              <option value="">请选择原灯光</option>
              {children.filter(c => c.entity_id.startsWith('light.')).map(c =>
                <option key={c.entity_id} value={c.channel_id ?? ''}>{c.name} · {c.entity_id}</option>)}
            </select></label>}
            {children.some(c => !c.channel_id) ? <p>通道缺少稳定编号，请先在设备中心重新同步。</p> :
              <button className="place-save" disabled={!!error || (linkedLamp && !lamp)} onClick={separate}>确认按实体拆分</button>}
          </> : chosenRow.onModel ? <p>该实体已关联落地灯。请先在户型设计内解除原关联。</p> : <>
            <p>{chosenRow.placed ? '确认后，原标记会移到这里。' : chosenRow.binding ? '保留原房间归属。' :
              '确认后将该实体分配到「' + names.get(room.room_id) + '」并保存位置。'}</p>
            {blocked && <p role="alert">这里是门窗或门洞，请换个位置或调整高度。</p>}
            <button className="place-save" disabled={!!error || blocked} onClick={bind}>
              {chosenRow.placed ? '确认移动' : '确认绑定'}</button>
          </>}
        </div> : <>
          <label className="placement-search"><Search size={16} /><input type="search" aria-label="搜索实体"
            placeholder="搜索名称或实体 ID" value={query} onChange={e => { setQuery(e.target.value); setCount(30) }} /></label>
          <label className="placement-all"><input type="checkbox" checked={all} onChange={e => setAll(e.target.checked)} />
            包含其他房间</label>
          <div className="placement-results">
            {!matches.length && <p>没有匹配的实体。可在设备中心同步设备后刷新。</p>}
            {matches.slice(0, count).map(({ entity, id, device, key, placed, binding, parent, status, control }) => {
              const light = key.startsWith('light.')
              return <button key={key} disabled={!id} onClick={() => review(key)}>
                <span>{light ? <Lightbulb size={15} /> : <Cpu size={15} />}{entity.name}</span>
                <code>{key}</code>
                <small>{[device, status, control ? '可控' : '只读'].filter(Boolean).join(' · ')}</small>
                <small>{!id ? '缺少稳定注册编号' : [binding?.room_name ?? '未分配', parent ? '整机绑定' : placed ? '已布置' : ''].filter(Boolean).join(' · ')}</small>
              </button>
            })}
            {matches.length > count && <button onClick={() => setCount(count + 30)}>查看更多</button>}
          </div>
        </>)}
      {!room && attached.length > 0 && <div className="placement-list">
        <h3><Image size={15} />已布置 · {attached.length}</h3>
        {attached.map(({ room, point }) => {
          const binding = bindings.find(b => b.id === point.binding_id)
          const info = assigned.get(point.binding_id)
          return <div key={point.binding_id}><button onClick={() => {
            setAnchor(point.anchor); pick({ room_id: room.room_id, binding: point.binding_id, location: {
              x: point.x, y: point.y, z: point.z, anchor: point.anchor, item: point.item,
            } })
          }}>{info?.entity.name ?? binding?.name ?? '未同步实体'}
            <small>{names.get(room.room_id)} · {anchors[point.anchor]}</small>
            {info && <><code>{info.key}</code>
              <small>{info.status}{online && (info.control ? ' · 可控' : ' · 只读')}</small></>}
          </button>
          <button aria-label={'移除标记 ' + (binding?.name ?? '')} onClick={() => remove(point.binding_id)}>
            <Trash2 size={16} /></button></div>
        })}
      </div>}
    </fieldset>
  </aside>
}
