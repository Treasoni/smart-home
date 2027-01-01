import { useEffect, useState } from 'react'
import { Check, DoorOpen, House, Link2, MapPin, Pencil, Search, Unlink } from 'lucide-react'
import { Alert } from './Auth'
import { KindIcon, Modal } from './Dialogs'
import type { Binding } from './devices'
import { ApiError } from './http'
import { api, type Room } from './rooms'
import './bindings.css'

export type BindingTarget = {
  kind: Binding['kind']
  target_id: string
  name: string
  entity?: string
  binding?: Binding
  missing?: boolean
}

export function BindingActions({ target, stale, empty, onEdit, onOpenRoom }: {
  target: BindingTarget; stale: boolean; empty?: boolean
  onEdit: (target: BindingTarget) => void
  onOpenRoom: (roomId: string) => void
}) {
  const { binding, name } = target
  const locked = stale || empty
  const action = binding ? '更换房间' : '绑定房间'
  return <div className="binding-actions">
    {binding ? <button className="room-chip" onClick={() => onOpenRoom(binding.room_id)}
      aria-label={'打开房间 · ' + binding.room_name} title={binding.room_name}>
      <MapPin size={15} /><span>{binding.room_name}</span>
    </button> : <span className="not-bound">{empty ? '暂无实体' : '未绑定'}</span>}
    <button className="binding-edit" disabled={!!locked && !binding} aria-label={action + ' · ' + name}
      onClick={() => onEdit(target)}>
      {binding ? <Pencil size={14} /> : <Link2 size={16} />}{action}
    </button>
  </div>
}

export function BindingEditor({ target, stale, save, close, busy, error }: {
  target: BindingTarget; stale: boolean; save: (roomId: string | null) => void
  close: () => void; busy: boolean; error: string
}) {
  const { binding, name, missing } = target
  const [rooms, setRooms] = useState<Room[]>()
  const [selected, setSelected] = useState(binding?.room_id)
  const [query, setQuery] = useState('')
  const [remove, setRemove] = useState(!!missing)
  const [attempt, setAttempt] = useState(0)
  const [failure, setFailure] = useState('')
  useEffect(() => {
    if (stale || missing) return
    let active = true
    setFailure('')
    void api.list().then(list => {
      if (active) setRooms(list)
    }).catch(err => {
      if (active) setFailure(err instanceof ApiError ? err.message : '无法加载房间，请重试')
    })
    return () => { active = false }
  }, [stale, missing, attempt])

  const matches = rooms?.filter(room => room.name.toLowerCase().includes(query.toLowerCase().trim()))
  const title = remove ? '解除绑定' : binding ? '更换房间' : '绑定房间'
  return <Modal title={title} close={close} busy={busy}>
    <div className="binding-editor">
      {remove && binding ? <p className="delete-prompt">
        确认将「{name}」从「{binding.room_name}」移除？成员将无法再通过该房间查看或控制它。Home Assistant 中的设备不受影响。
      </p> : <>
        <div className="binding-subject">
          <span><House size={20} /></span>
          <div><strong>{name}</strong>
            <small>{binding ? '当前房间 · ' + binding.room_name : target.kind === 'device' ? '设备及其全部实体' : target.entity ?? target.target_id}</small>
          </div>
        </div>
        {stale ? <p className="binding-hint">连接中断时只能解除绑定。恢复连接后可更换房间。</p> :
          failure ? <div className="binding-retry"><Alert message={failure} />
            <button className="secondary" onClick={() => setAttempt(n => n + 1)}>重试</button>
          </div> :
          !rooms ? <p className="binding-hint" role="status">正在加载房间…</p> :
          rooms.length === 0 ? <div className="empty-rooms"><DoorOpen size={26} />
            <p>暂无房间，请先在“房间”页面添加房间。</p>
          </div> : <>
            <div className="search">
              <Search size={17} />
              <input value={query} disabled={busy} placeholder="搜索房间" aria-label="搜索房间"
                onChange={event => setQuery(event.target.value)} />
            </div>
            <div className="binding-rooms" role="radiogroup" aria-label="选择房间">
              {matches?.map(room => <label key={room.id}>
                <input type="radio" name="binding-room" checked={selected === room.id}
                  disabled={busy} onChange={() => setSelected(room.id)} />
                <KindIcon kind={room.kind} /><span>{room.name}</span>
                {selected === room.id && <Check size={18} />}
              </label>)}
              {!matches?.length && <p className="binding-hint">没有匹配的房间</p>}
            </div>
            <p className="binding-hint">{target.kind === 'device' ? '设备的全部实体' : '此实体'}将继承所选房间的成员权限。
              {target.entity && binding && <>实体 {target.entity}。</>}
              {binding && '更换后，原房间的授权不再适用，原来的 3D 标记会被移除。'}</p>
          </>}
      </>}
      <Alert message={error} />
      <div className="actions">
        {!remove && binding && <button className="delete-link" disabled={busy} onClick={() => setRemove(true)}>
          <Unlink size={15} />解除绑定</button>}
        <button className="secondary" disabled={busy} onClick={close}>取消</button>
        {remove ? <button className="danger" disabled={busy} onClick={() => save(null)}>
          {busy ? '正在解除…' : '确认解除'}</button> :
          !stale && !!rooms?.length && <button className="primary"
            disabled={busy || !selected || selected === binding?.room_id || !matches?.some(room => room.id === selected)}
            onClick={() => selected && save(selected)}>{busy ? '保存中…' : '保存绑定'}</button>}
      </div>
    </div>
  </Modal>
}
