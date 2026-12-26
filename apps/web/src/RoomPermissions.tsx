import { useEffect, useState } from 'react'
import { Check, DoorOpen, RotateCw, Search, X } from 'lucide-react'
import { accounts, type RoomPermission, type User } from './accounts'
import { Alert } from './Auth'
import { KindIcon, Modal } from './Dialogs'
import { ApiError } from './http'
import { accessLabels, type Access } from './rooms'

const levels: Access[] = ['none', 'view', 'control']

export function RoomPermissions({ member, close, cancel, saved }: {
  member: User; close: () => void; cancel: () => void; saved: () => void
}) {
  const [rooms, setRooms] = useState<RoomPermission[]>()
  const [draft, setDraft] = useState<Record<string, Access>>({})
  const [query, setQuery] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    let active = true
    setError('')
    setConflict(false)
    setRooms(undefined)
    setDraft({})
    setQuery('')
    accounts.permissions(member.id).then(data => {
      if (active) setRooms(data)
    }).catch(err => {
      if (active) setError(err instanceof ApiError ? err.message : '暂时无法获取房间权限')
    })
    return () => { active = false }
  }, [member.id, reload])

  const changes = (rooms ?? []).flatMap(({ room_id, access }) =>
    draft[room_id] && draft[room_id] !== access ? [{ room_id, previous: access, access: draft[room_id] }] : [])
  const selected = (room: RoomPermission) => draft[room.room_id] ?? room.access
  const opened = rooms?.filter(room => selected(room) !== 'none').length
  const visible = rooms?.filter(room => room.name.toLowerCase().includes(query.trim().toLowerCase()))

  async function save() {
    if (busy || !changes.length || conflict) return
    setBusy(true)
    setError('')
    try {
      await accounts.savePermissions(member.id, changes)
      saved()
    } catch (err) {
      setConflict(err instanceof ApiError && err.status === 409)
      setError(err instanceof ApiError ? err.message : '保存失败，请重试')
      setBusy(false)
    }
  }

  return <Modal title="房间权限" close={close} busy={busy}>
    <div className="permissions">
      <div className="permissions-user">
        <span className="avatar">{Array.from(member.username)[0]}</span>
        <strong>{member.username}</strong>
        {rooms && <span>已开放 {opened} / {rooms.length} 间</span>}
      </div>
      {!rooms && !error && <p role="status" className="permission-empty">正在读取房间权限…</p>}
      {rooms && !rooms.length && <div className="permission-empty">
        <DoorOpen /><p>还没有房间，请先在首页添加。</p>
      </div>}
      {!!rooms?.length && <>
        <p className="permission-hint">无权限的房间会完全隐藏。允许控制仅适用于设备，成员无法编辑房间。</p>
        {rooms.length > 6 && <div className="search">
          <Search size={17} />
          <input aria-label="筛选房间" placeholder="搜索房间" value={query} onChange={e => setQuery(e.target.value)} />
          {query && <button className="icon-button" aria-label="清空搜索" onClick={() => setQuery('')}><X /></button>}
        </div>}
        <div className="access-list">
          {visible?.map(room =>
            <div className="access-row" key={room.room_id}>
              <div className="access-name"><KindIcon kind={room.kind} /><strong>{room.name}</strong></div>
              <div className="access-options" role="radiogroup" aria-label={room.name}>
                {levels.map(level => <label className={'access-' + level} key={level}>
                  <input name={room.room_id} type="radio" value={level} checked={selected(room) === level}
                    disabled={busy || conflict} onChange={() => setDraft(prev => ({ ...prev, [room.room_id]: level }))} />
                  {selected(room) === level && <Check size={14} />}{accessLabels[level]}
                </label>)}
              </div>
            </div>)}
          {!visible?.length && <p className="permission-empty">未找到匹配的房间</p>}
        </div>
      </>}
      <Alert message={error} />
      <div className="actions">
        <button className="secondary" onClick={cancel} disabled={busy}>{changes.length ? '取消' : '返回'}</button>
        {error && (!rooms || conflict)
          ? <button className="primary" onClick={() => setReload(reload + 1)}><RotateCw />重新加载</button>
          : !!rooms?.length && <button className="primary" disabled={!changes.length || busy} onClick={() => void save()}>
            {busy ? '正在保存…' : '保存权限'}
          </button>}
      </div>
    </div>
  </Modal>
}
