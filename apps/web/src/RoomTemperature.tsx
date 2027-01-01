import { useEffect, useRef, useState } from 'react'
import { Pencil, Thermometer } from 'lucide-react'
import { devicesApi, roomTemperature, temperatureSensor, validTemperature,
  type RoomEntity, type RoomInventory, type TemperatureTarget } from './devices'
import { ApiError } from './http'
import { formatState } from './ha'

type Props = { roomId: string; data: RoomInventory; admin: boolean; read: () => Promise<void> }
type Draft = { previous: string | null; key: string }

const sensorKey = (item: TemperatureTarget) => JSON.stringify([item.binding_id, item.entity_id])

export function RoomTemperature({ roomId, data, admin, read }: Props) {
  const [draft, setDraft] = useState<Draft>()
  const editor = useRef<HTMLDivElement>(null)
  const editing = !!draft
  useEffect(() => {
    if (editing) {
      editor.current?.querySelector('select')?.focus({ preventScroll: true })
      editor.current?.scrollIntoView({ block: 'nearest' })
    }
  }, [editing])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const source = data.temperature_source
  const reading = roomTemperature(data)
  const names = new Map<string, number>()
  const choices = data.devices.flatMap(device => device.entities.filter(temperatureSensor).map(item => {
    names.set(item.name, (names.get(item.name) ?? 0) + 1)
    const target = { binding_id: device.binding_id, entity_id: item.entity_id }
    return { target, key: sensorKey(target), device: device.name, item, enabled: !data.stale && validTemperature(item) }
  }))
  // Readings can change while the menu is open. Disambiguate by name alone.
  const suffix = (item: RoomEntity) => admin && (names.get(item.name) ?? 0) > 1 ? ' · ' + item.entity_id : ''
  if (!source && !(admin && (choices.length || draft || error))) return null
  const current = source ? source.target ? sensorKey(source.target) : 'missing' : ''
  const value = draft?.key ?? current
  const selected = choices.find(choice => choice.key === value)
  const changed = draft && !busy && draft.previous !== (source?.id ?? null)
  const canSave = draft && !changed && !busy && value !== current && (!value || selected?.enabled)
  async function save() {
    if (!admin || !draft || !canSave) return
    setBusy(true)
    try {
      await devicesApi.setTemperature(roomId, draft.previous, selected?.target ?? null)
      setError('')
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '未能确认室温来源，请重新查看。')
    } finally {
      await read()
      setBusy(false)
      setDraft(undefined)
    }
  }
  return <div className="room-temperature">
    {(source || !draft) && <div className="room-temperature-line">
      <Thermometer size={16} />
      {source && <span>{reading ? '室温 ' + formatState(reading) + ' · ' + reading.name + suffix(reading) : '室温暂不可用'}</span>}
      {admin && !draft && <button type="button" onClick={() => {
        setError('')
        setDraft({ previous: source?.id ?? null, key: current })
      }}><Pencil size={13} />{source ? '更改室温来源' : '设置室温来源'}</button>}
    </div>}
    {admin && draft && <div className="temperature-editor" ref={editor}>
      <label>室温传感器
        <select value={value} disabled={busy || !!changed} onChange={e => setDraft({ ...draft, key: e.target.value })}>
          <option value="">不指定，仅显示原始读数</option>
          {value && !selected && <option value={value} disabled>原传感器不可用</option>}
          {choices.map(choice => <option key={choice.key} value={choice.key} disabled={!choice.enabled}>
            {choice.item.name} · {formatState(choice.item)}{suffix(choice.item)}
            {choice.device !== choice.item.name && ' · ' + choice.device}
          </option>)}
        </select>
      </label>
      {changed ? <p role="alert">室温来源已变更，请取消后重新选择。</p> :
        <p>请选择室内空气温度。此设置适用于所有能查看该房间的成员。</p>}
      <div>
        <button type="button" disabled={busy} onClick={() => setDraft(undefined)}>取消</button>
        <button type="button" disabled={!canSave} onClick={() => void save()}>{busy ? '保存中…' : '保存室温来源'}</button>
      </div>
    </div>}
    {error && <p role="alert">{error}</p>}
  </div>
}
