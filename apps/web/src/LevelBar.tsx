import { useLayoutEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowDown, ArrowUp, Layers3, Plus, Settings2, Trash2 } from 'lucide-react'
import { Modal } from './Dialogs'
import { ground, metres, type Level } from './plan'
import { structureError } from './structures'
import './levels.css'

type Props = {
  levels: Level[]
  level: Level
  occupied: boolean
  disabled: boolean
  select: (next: Level) => void
  edit: (next: Level[], focus: Level, changed: string) => void
}

function suggested(levels: Level[], below: boolean) {
  const names = new Set(levels.map(l => l.name.toLowerCase()))
  let index = below ? levels.filter(l => l.elevation < 0).length + 1 : levels.filter(l => l.elevation >= 0).length + 1
  const label = () => below ? 'B' + index : index + 'F'
  while (names.has(label().toLowerCase())) index++
  const outer = below ? levels[0] : levels[levels.length - 1]
  return { name: label(), height: String(metres(outer.elevation + (below ? -300 : 300))) }
}

function LevelForm({ levels, level, occupied, edit, adding, close }: Pick<Props, 'levels' | 'level' | 'occupied' | 'edit'> & {
  adding: boolean; close: () => void
}) {
  const base = !adding && level.id === ground.id
  const [fields, setFields] = useState(() => adding ? suggested(levels, false)
    : { name: level.name, height: String(metres(level.elevation)) })
  const [error, setError] = useState('')
  const occupiedNow = level.rooms.length > 0
  const protection = base ? '基准层固定在 0 米，可改名，不能删除。' : occupiedNow
    ? '请先移出本层所有房间并保存户型，再删除楼层。' : occupied
    ? '本层已移空，请先保存户型，再删除楼层。' : ''
  function suggest(below: boolean) {
    setFields(suggested(levels, below))
    setError('')
  }
  function submit(event: FormEvent) {
    event.preventDefault()
    const name = fields.name.trim()
    const value = fields.height.trim()
    const others = adding ? levels : levels.filter(l => l.id !== level.id)
    if (!name || [...name].length > 20 || /\p{C}/u.test(name)) return setError('楼层名称需为 1 至 20 个可见字符')
    if (others.some(l => l.name.toLowerCase() === name.toLowerCase())) return setError('该楼层名称已存在')
    if (!/^[+-]?\d{1,3}(\.\d{1,2})?$/.test(value) || Math.abs(+value) > 300) {
      return setError('标高须为 −300 至 300 米，最多保留两位小数')
    }
    const elevation = Math.round(+value * 100)
    if (others.some(l => l.elevation === elevation)) return setError('该标高已被其他楼层使用')
    if (adding || level.name !== name || level.elevation !== elevation) {
      // getRandomValues also works on a plain HTTP home network.
      const id = adding ? 'level-' + crypto.getRandomValues(new Uint32Array(4)).join('-') : level.id
      const next = adding ? { id, name, elevation, rooms: [] } : { ...level, name, elevation }
      const updated = [...others, next].sort((a, b) => a.elevation - b.elevation)
      const problem = structureError(updated)
      if (problem) return setError(problem)
      edit(updated, next, id)
    }
    close()
  }

  return <Modal title={adding ? '新增楼层' : '楼层设置'} close={close}>
    <form className="fp-level-form" onSubmit={submit} onChange={() => setError('')}>
      {adding && <div className="fp-level-quick">
        <button type="button" aria-pressed={+fields.height > 0}
          onClick={() => suggest(false)}><ArrowUp />加在顶层上方</button>
        <button type="button" aria-pressed={+fields.height < 0}
          onClick={() => suggest(true)}><ArrowDown />新增地下层</button>
      </div>}
      <label className="field">楼层名称
        <input aria-label="楼层名称" value={fields.name} placeholder="例如 2F 或阁楼"
          onFocus={e => e.target.select()} onChange={e => setFields({ ...fields, name: e.target.value })} />
      </label>
      <label className="field">楼面标高
        <span className="area-input">
          <input aria-label="楼面标高（米）" value={fields.height} disabled={base} inputMode="decimal"
            onFocus={e => e.target.select()} onChange={e => setFields({ ...fields, height: e.target.value })} />
          <span>m</span>
        </span>
      </label>
      <p>{base ? protection : '相对基准层地面的高度，地下层填负数。楼层按标高从低到高排列。'}</p>
      {!adding && !base && protection && <p>{protection}</p>}
      {error && <p role="alert" className="error-text">{error}</p>}
      <div className="actions">
        {!adding && <button type="button" className="delete-link" disabled={!!protection} onClick={() => {
          const next = levels.filter(l => l !== level)
          edit(next, next.find(l => l.id === ground.id)!, level.id)
          close()
        }}><Trash2 />删除楼层</button>}
        <button type="button" className="secondary" onClick={close}>取消</button>
        <button className="primary" type="submit">{adding ? '创建楼层' : '保存设置'}</button>
      </div>
    </form>
  </Modal>
}

export default function LevelBar({ levels, level, occupied, disabled, select, edit }: Props) {
  const [form, setForm] = useState<'add' | 'edit'>()
  const strip = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const rail = strip.current!
    const active = rail.querySelector<HTMLButtonElement>('[aria-pressed=true]')!
    const left = active.offsetLeft, right = left + active.offsetWidth
    if (left < rail.scrollLeft) rail.scrollLeft = left
    else if (right > rail.scrollLeft + rail.clientWidth) rail.scrollLeft = right - rail.clientWidth
  }, [level.id, level.name, level.elevation, levels.length])
  return <div className="fp-levels">
    <span className="fp-level-label"><Layers3 size={17} />楼层</span>
    <div ref={strip} className="fp-level-strip" role="group" aria-label="切换楼层">
      {levels.map(entry => <button key={entry.id} aria-pressed={level.id === entry.id}
        disabled={disabled} aria-label={'切换到 ' + entry.name}
        title={entry.name + ' · ' + entry.rooms.length + ' 个房间 · 标高 ' + metres(entry.elevation) + ' 米'}
        onClick={() => { if (entry.id !== level.id) select(entry) }}>
        <strong>{entry.name}</strong>
        <span>{entry.elevation > 0 ? '+' : ''}{metres(entry.elevation)} m</span>
      </button>)}
    </div>
    <button className="fp-level-add" disabled={disabled || levels.length >= 32} aria-label="新增楼层"
      title={levels.length >= 32 ? '最多 32 层' : '新增楼层'} onClick={() => setForm('add')}>
      <Plus size={17} /><span>新增楼层</span>
    </button>
    <button className="fp-level-settings" disabled={disabled} title="楼层设置" aria-label="楼层设置" onClick={() => setForm('edit')}>
      <Settings2 size={17} /><span>楼层设置</span>
    </button>
    {form && <LevelForm levels={levels} level={level} occupied={occupied} edit={edit} adding={form === 'add'}
      close={() => setForm(undefined)} />}
  </div>
}
