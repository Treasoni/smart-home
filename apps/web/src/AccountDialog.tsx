import { isNativeHome } from './nativeHome'
import { useState, type MouseEventHandler } from 'react'
import {
  ArrowUpCircle, ChevronRight, Clapperboard, DoorOpen, KeyRound, LogOut, QrCode, ShieldCheck, Smartphone, UserPlus, Users,
} from 'lucide-react'
import { accounts, cinemaUrl, roles, type Role, type User, type UserChanges } from './accounts'
import { Alert, Password, Username } from './Auth'
import { Modal } from './Dialogs'
import { PhoneConnect } from './PhoneConnect'
import { inHomeWindow } from './homeInstall'
import { InstallHome } from './InstallHome'
import { RoomPermissions } from './RoomPermissions'
import { SystemUpdates, type Updates } from './SystemUpdates'
import { ApiError } from './http'

type Panel = 'profile' | 'password' | 'list' | 'create' | 'edit' | 'reset' | 'permissions' | 'updates' | 'connect' | 'install'
const titles = {
  profile: '我的账号', password: '修改密码', list: '成员管理', create: '添加成员',
  edit: '管理成员', reset: '重置密码', permissions: '房间权限', updates: '系统更新', connect: '手机连接',
  install: '添加到主屏幕',
}

function Identity({ user, self }: { user: User; self?: boolean }) {
  return <>
    <span className="avatar" aria-hidden="true">{Array.from(user.username)[0]}</span>
    <span className="identity">
      <strong>{user.username}{self && '（我）'}</strong>
      <small>{roles[user.role]}{user.role === 'member' && user.cinema && ' · 可看影视'}{!user.enabled && ' · 已停用'}</small>
    </span>
  </>
}

function RoleField({ role, change }: { role: Role; change: (value: Role) => void }) {
  return <fieldset className="role-field">
    <legend>账号角色</legend>
    {(['member', 'admin'] as const).map(key => <label key={key}>
      <input type="radio" name="role" checked={role === key} onChange={() => change(key)} />
      <span>{roles[key]}<small>{key === 'admin' ? '管理账号和所有房间' : '按房间分配权限'}</small></span>
    </label>)}
  </fieldset>
}

export function AccountDialog({ user, close, signOut, updates, unsaved, remote, onCinemaClick }: {
  user: User; close: () => void; signOut: (message?: string) => void
  updates: Updates; unsaved: boolean; remote: boolean
  onCinemaClick: MouseEventHandler<HTMLAnchorElement>
}) {
  const [panel, setPanel] = useState<Panel>('profile')
  const [members, setMembers] = useState<User[]>([])
  const [selected, setSelected] = useState<User>()
  const [role, setRole] = useState<Role>('member')
  const [enabled, setEnabled] = useState(true)
  const [cinema, setCinema] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  function show(next: Panel, message = '') {
    setError('')
    setNotice(message)
    setPanel(next)
  }

  async function run(action: () => Promise<void>) {
    if (busy) return
    setError('')
    setNotice('')
    setBusy(true)
    try {
      await action()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '操作失败，请重试')
    } finally {
      setBusy(false)
    }
  }

  function edit(member: User) {
    setSelected(member)
    setRole(member.role)
    setEnabled(member.enabled)
    setCinema(!!member.cinema)
    show('edit')
  }

  const cinemaChanged = role === 'member' && selected?.role === 'member' &&
    selected.cinema !== undefined && selected.cinema !== cinema

  async function save(data: FormData) {
    const password = String(data.get('password'))
    if (data.has('confirm') && password !== data.get('confirm')) {
      return setError('两次输入的密码不一致')
    }
    if (panel === 'password') {
      await accounts.password(String(data.get('current')), password)
      signOut('密码已修改，请使用新密码登录。')
    } else if (panel === 'create') {
      const username = String(data.get('username')).trim()
      if (!username) return setError('请输入用户名')
      const member = await accounts.create(username, password, role)
      setMembers([...members, member])
      show('list', member.role === 'member' ? '已添加成员，请为新成员分配房间权限。' : '已添加管理员')
    } else if (selected) {
      const changes: UserChanges = panel === 'reset' ? { password }
        : {
            ...(role !== selected.role && { role }),
            ...(enabled !== selected.enabled && { enabled }),
            ...(cinemaChanged && { cinema }),
          }
      const updated = await accounts.update(selected.id, changes)
      setMembers(members.map(item => item.id === updated.id ? updated : item))
      show('list', panel === 'reset' ? '密码已重置' : '成员权限已更新')
    }
  }

  function back() {
    if (panel === 'reset') show('edit')
    else if (panel === 'create' || panel === 'edit') show('list')
    else show('profile')
  }

  const unchanged = panel === 'edit' && enabled === selected?.enabled && role === selected.role && !cinemaChanged
  function openPermissions(member: User) {
    setSelected(member)
    show('permissions')
  }

  if (panel === 'permissions' && selected) {
    return <RoomPermissions member={selected} close={close} cancel={() => show('list')}
      saved={() => show('list', '已保存房间权限')} />
  }

  if (panel === 'updates') return <Modal title={titles.updates} close={close}>
    {updates ? <SystemUpdates updates={updates} unsaved={unsaved} back={back} />
      : <p role="alert">系统更新暂不可用。</p>}
  </Modal>

  if (panel === 'connect') return <PhoneConnect title={titles.connect} close={close} back={back} remoteSession={remote} />
  if (panel === 'install') return <Modal title={titles.install} close={close}>
    <InstallHome back={back} remote={remote} />
  </Modal>

  return <Modal title={titles[panel]} close={close} busy={busy}>
    {panel === 'profile' ? <>
      <div className="user-card"><Identity user={user} /></div>
      {user.role === 'admin' && <button className="account-link" disabled={busy} onClick={() => void run(async () => {
        setMembers(await accounts.list())
        show('list')
      })}><Users />成员管理<ChevronRight /></button>}
      {user.role === 'admin' && <button className="account-link" disabled={busy} onClick={() => show('connect')}>
        <QrCode />手机连接<ChevronRight />
      </button>}
      {!inHomeWindow() && <button className="account-link" disabled={busy} onClick={() => show('install')}>
        <Smartphone />{titles.install}<ChevronRight />
      </button>}
      {user.role === 'admin' && user.cinema && !isNativeHome && <a className="account-link" href={cinemaUrl('manage', remote)}
        rel="noreferrer" onClick={onCinemaClick}><Clapperboard />影视墙设置<ChevronRight /></a>}
      {updates && <button className="account-link" disabled={busy} onClick={() => show('updates')}
        aria-label="系统更新" aria-description={updates.badge || undefined}>
        <ArrowUpCircle />系统更新{updates.badge && <span className="update-badge">{updates.badge}</span>}<ChevronRight />
      </button>}
      <button className="account-link" disabled={busy} onClick={() => show('password')}>
        <KeyRound />修改密码<ChevronRight />
      </button>
      <button className="account-link logout" disabled={busy} onClick={() => void run(async () => {
        await accounts.logout()
        signOut()
      })}><LogOut />退出登录</button>
    </> : panel === 'list' ? <>
      {notice && <p role="status" className="account-note">{notice}</p>}
      <div className="member-list">{members.map(member => member.id === user.id ?
        <div className="member" key={member.id}><Identity user={member} self /></div> :
        <div key={member.id} className="member-row">
          <button className="member" onClick={() => edit(member)}>
            <Identity user={member} /><ChevronRight size={17} />
          </button>
          {member.role === 'member' &&
            <button className="permission-link" onClick={() => openPermissions(member)}
              aria-label={'房间权限 · ' + member.username}><DoorOpen size={16} />房间权限</button>}
        </div>)}</div>
      <div className="actions">
        <button className="secondary" onClick={back}>返回</button>
        <button className="primary" onClick={() => { setRole('member'); show('create') }}><UserPlus />添加成员</button>
      </div>
    </> : <form key={panel} onSubmit={event => {
      event.preventDefault()
      const data = new FormData(event.currentTarget)
      void run(() => save(data))
    }}>
      <fieldset className="credentials" disabled={busy}>
        {panel === 'create' && <Username />}
        {panel === 'password' && <Password name="current" label="当前密码" current />}
        {(panel === 'edit' || panel === 'reset') && selected &&
          <div className="user-card"><Identity user={selected} /></div>}
        {panel !== 'edit' && <Password name="password" label={panel === 'create' ? '初始密码' : '新密码'} />}
        {(panel === 'password' || panel === 'reset') && <Password name="confirm" label="确认新密码" />}
        {panel === 'create' && <RoleField role={role} change={setRole} />}
        {panel === 'create' && role === 'member' &&
          <p className="account-note">新成员默认看不到任何房间，添加后可分配房间权限。</p>}
        {panel === 'edit' && selected && <>
          <RoleField role={role} change={setRole} />
          <label className="enable-account"><input type="checkbox" checked={enabled}
            onChange={event => setEnabled(event.target.checked)} />允许此账号登录</label>
          {role === 'member' && selected.role === 'member' && selected.cinema !== undefined &&
            <div className="cinema-access">
              <label className="enable-account"><input type="checkbox" checked={cinema} aria-describedby="cinema-note"
                onChange={event => setCinema(event.target.checked)} />影视访问</label>
              <p id="cinema-note" className="account-note">允许看影片、投屏和提交“想看”。如果已开启自动转存，“想看”可能把影片保存到家庭网盘。</p>
            </div>}
          {selected.role === 'member' && <button type="button" className="account-link" disabled={!unchanged}
            onClick={() => openPermissions(selected)}><DoorOpen />房间权限<ChevronRight /></button>}
          <button type="button" className="account-link" disabled={!unchanged} onClick={() => show('reset')}>
            <KeyRound />重置密码<ChevronRight /></button>
        </>}
        {panel !== 'create' && <p className="account-note"><ShieldCheck size={16} />
          {panel === 'password' ? '修改后需要在所有设备上重新登录。'
            : panel === 'edit' && role !== selected?.role
              ? role === 'admin' ? '改为管理员后可管理所有房间，原有房间授权会清除。'
                : '改为家庭成员后默认无权限，需要重新分配房间。'
            : panel === 'edit' && !enabled ? '停用后，该成员将无法登录，房间数据保留。'
            : panel === 'edit' && cinemaChanged && enabled === selected?.enabled
              ? '影视权限保存后生效，无需重新登录。'
            : '保存后，该成员需要在所有设备上重新登录。'}</p>}
      </fieldset>
      <Alert message={error} />
      <div className="actions">
        <button type="button" className="secondary" disabled={busy} onClick={back}>取消</button>
        <button type="submit" className={panel === 'edit' && selected?.enabled && !enabled ? 'danger' : 'primary'}
          disabled={busy || unchanged}>
          {busy ? '正在保存…' : panel === 'create' ? '确认添加'
            : panel === 'edit' && selected?.enabled && !enabled ? '确认停用' : '保存修改'}
        </button>
      </div>
    </form>}
    {(panel === 'profile' || panel === 'list') && <Alert message={error} />}
  </Modal>
}
