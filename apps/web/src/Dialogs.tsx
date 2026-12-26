import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Check, CircleAlert, Pencil, Trash2, X } from 'lucide-react'
import { allKinds, api, ApiError, kinds, type Kind, type Room } from './rooms'

export function KindIcon({ kind }: { kind: Kind }) {
  const Icon = kinds[kind].icon
  return <span className="kind-icon" data-kind={kind}><Icon size={25} /></span>
}

export function Modal({ title, close, children, busy }: {
  title: string; close: () => void; children: ReactNode; busy?: boolean
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const node = dialog.current!
    node.showModal()
    return () => node.close()
  }, [])
  return <dialog ref={dialog} aria-labelledby="modal-title" onCancel={event => {
    event.preventDefault()
    if (!busy) close()
  }}>
    <div className="modal-head">
      <h2 id="modal-title">{title}</h2>
      <button className="icon-button" aria-label="关闭" onClick={close} disabled={busy}><X /></button>
    </div>
    {children}
  </dialog>
}

export type RoomSelection = { room: Room } | { preset?: Kind }

export function RoomDialog({ selection, close, onSuccess, onError }: {
  selection: RoomSelection
  close: () => void
  onSuccess: (message: string) => void
  onError: (error: unknown) => void
}) {
  const room = 'room' in selection ? selection.room : null
  const preset = 'preset' in selection ? selection.preset : null
  const [mode, setMode] = useState<'detail' | 'form' | 'delete'>(room ? 'detail' : 'form')
  const [name, setName] = useState(room?.name ?? (preset && preset !== 'other' ? kinds[preset].label : ''))
  const [kind, setKind] = useState<Kind>(room?.kind ?? preset ?? 'living')
  const [area, setArea] = useState(room?.area?.toString() ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (mode === 'form') {
      input.current?.focus()
      input.current?.select()
    }
  }, [mode])

  const title = mode === 'detail' ? '房间详情' : mode === 'delete' ? '删除房间' : room ? '编辑房间' : '添加房间'
  function cancel() {
    if (!room || mode === 'detail') return close()
    setError('')
    setName(room.name)
    setArea(room.area?.toString() ?? '')
    setKind(room.kind)
    setMode('detail')
  }

  async function submit() {
    if (busy) return
    const value = name.trim()
    if (!value && mode === 'form') {
      input.current?.focus()
      return setError('请输入房间名称')
    }
    if (mode === 'form' && area && (!/^\d+(\.\d)?$/.test(area) || +area <= 0 || +area > 9999)) {
      return setError('请输入 0 到 9999 之间的正数，最多保留一位小数')
    }
    setBusy(true)
    setError('')
    try {
      if (mode === 'delete' && room) {
        await api.remove(room.id)
        onSuccess('已删除房间')
      } else {
        const data = { name: value, kind, area: area ? +area : null }
        if (room) await api.update(room.id, data)
        else await api.create(data)
        onSuccess(room ? '已保存修改' : '已添加房间')
      }
    } catch (err) {
      setBusy(false)
      setError((mode === 'delete' ? '删除失败，' : '保存失败，') +
        (err instanceof ApiError ? err.message : '请重试'))
      onError(err)
    }
  }

  return <Modal title={title} close={close} busy={busy}>
    {mode === 'detail' && room ? <>
      <div className="room-title"><KindIcon kind={kind} /><strong>{room.name}</strong></div>
      <dl>
        <div><dt>房间类型</dt><dd>{kinds[kind].label}</dd></div>
        <div><dt>面积</dt><dd>{room.area === null ? '未填写' : room.area + ' m²'}</dd></div>
        <div><dt>房间编号</dt><dd className="identifier">{room.id}</dd></div>
      </dl>
      <div className="actions">
        <button className="delete-link" onClick={() => setMode('delete')}><Trash2 />删除房间</button>
        <button className="primary" onClick={() => setMode('form')}><Pencil />编辑房间</button>
      </div>
    </> : <form onSubmit={e => { e.preventDefault(); void submit() }}>
      {mode === 'delete'
        ? <p className="delete-prompt">确定删除「{room?.name}」吗？删除后无法恢复。</p>
        : <>
          <label className="field">房间名称
            <input ref={input} placeholder="例如：主卧" value={name} maxLength={40}
              onChange={e => { setName(e.target.value); setError('') }} disabled={busy} />
          </label>
          <fieldset disabled={busy}>
            <legend>房间类型</legend>
            <div className="options">{allKinds.map(key => {
              const { icon: Icon, label } = kinds[key]
              return <label key={key}>
                <input type="radio" name="kind" checked={kind === key} onChange={() => {
                  if (!room && name === kinds[kind].label) setName(key === 'other' ? '' : label)
                  setKind(key)
                }} />
                <Icon size={23} />{label}
                {kind === key && <Check size={14} />}
              </label>
            })}</div>
          </fieldset>
          <label className="field"><span>面积 <small>选填</small></span>
            <span className="area-input">
              <input inputMode="decimal" placeholder="0.0" value={area} disabled={busy}
                onChange={e => { setArea(e.target.value); setError('') }} />
              <span aria-hidden="true">m²</span>
            </span>
          </label>
        </>}
      {error && <p className="error-text" role="alert"><CircleAlert size={17} />{error}</p>}
      <div className="actions">
        <button type="button" className="secondary" onClick={cancel} disabled={busy}>取消</button>
        <button type="submit" className={mode === 'delete' ? 'danger' : 'primary'} disabled={busy}>
          {busy ? '正在处理…' : mode === 'delete' ? '确认删除' : room ? '保存修改' : '确认添加'}
        </button>
      </div>
    </form>}
  </Modal>
}

export function Help({ close }: { close: () => void }) {
  return <Modal title="房间管理帮助" close={close}>
    <div className="guide">
      <h3>如何添加房间？</h3>
      <p>选择“添加房间”，输入名称并选择类型。面积可以稍后填写，已填写的面积会计入首页汇总。</p>
      <h3>如何修改或删除？</h3>
      <p>点开房间查看详情，再选择编辑或删除。修改名称和类型会保留原来的房间编号。</p>
      <h3>数据保存在哪里？</h3>
      <p>房间保存在当前中控的本地数据库。切换浏览器仍可看到同一份数据。连接中断时请先恢复服务，再检查保存结果。</p>
    </div>
  </Modal>
}
