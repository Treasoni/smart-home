import { isNativeHome } from './nativeHome'
import { lazy, Suspense, useCallback, useEffect, useRef, useState, type MouseEvent } from 'react'
import { Provider as TooltipProvider } from '@radix-ui/react-tooltip'
import { applyTheme, Brand, Hint, RoomView } from './Design'
import { createRoot } from 'react-dom/client'
import {
  Box, CalendarDays, Check, ChevronRight, CircleHelp, Clapperboard, Cpu, DoorOpen, House, Moon,
  PanelsTopLeft, Plus, RotateCw, Scan, Search, Sun, WifiOff, X,
} from 'lucide-react'
import { api, allKinds, kinds, type Kind, type Room } from './rooms'
import { Help, KindIcon, RoomDialog, type RoomSelection } from './Dialogs'
import { ApiError } from './http'
import { deviceEventsLive } from './deviceEvents'
import { Auth } from './Auth'
import { DeviceCenter } from './DeviceCenter'
import { pendingJourney } from './onboarding'
import { AccountDialog } from './AccountDialog'
import { inHomeWindow } from './homeInstall'
import { PhoneConnect } from './PhoneConnect'
import { ConnectButton, MobileAccess } from './MobileAccess'
import { useSystemUpdates } from './SystemUpdates'
import { cinemaUrl, type User } from './accounts'
import './theme.css'
import './styles.css'
import './accounts.css'
import './permissions.css'
import './device-center.css'

const FloorPlan = lazy(() => import('./FloorPlan'))
const HomeControl = lazy(() => import('./HomeControl'))
const pages = { control: '3D 家庭', rooms: '房间管理', devices: '设备中心', plan: '户型设计' }

function Home({ user, signOut, remote }: { user: User; signOut: (message?: string) => void; remote: boolean }) {
  const canEdit = user.role === 'admin'
  const pairing = !remote && (isNativeHome || document.documentElement.hasAttribute('data-home-pairing'))
  const [page, setPage] = useState<keyof typeof pages>(() => canEdit && pendingJourney(user.id) ? 'devices' : 'control')
  const [startRoom, setStartRoom] = useState('')
  const dirty = useRef(false)
  const [startImport, setStartImport] = useState(false)
  function navigate(next: keyof typeof pages, roomId = '', trace = false) {
    if (next === page) return true
    if (dirty.current && !window.confirm('户型尚未保存，确定放弃修改并离开吗？')) return false
    dirty.current = false
    setDialog(null)
    setStartRoom(roomId)
    setStartImport(trace)
    setPage(next)
    return true
  }
  function leaveForCinema(event: MouseEvent<HTMLAnchorElement>) {
    if (!dirty.current || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
    // Close the editor on confirmation so its beforeunload guard won't ask twice.
    if (!navigate('control')) event.preventDefault()
  }
  useEffect(() => {
    document.title = pages[page] + ' · Smart Home'
  }, [page])
  const [rooms, setRooms] = useState<Room[]>([])
  const [status, setStatus] = useState<'pending' | 'online' | 'offline'>('pending')
  const [dialog, display] = useState<RoomSelection | 'help' | 'account' | 'mobile' | null>(null)
  const updates = useSystemUpdates(canEdit && !!user.cinema, dialog === 'account')
  const detailRequest = useRef(0)
  const pendingRoom = useRef<string | null>(null)
  function setDialog(next: typeof dialog) {
    pendingRoom.current = null
    ++detailRequest.current
    display(next)
  }
  const [dark, setDark] = useState(() => document.documentElement.dataset.theme === 'dark')
  const [list, setList] = useState(false)
  const [query, setQuery] = useState('')
  const [notice, setNotice] = useState('')
  const requestNumber = useRef(0)
  const currentRooms = useRef<Room[]>([])

  // Keep the member dialog in the same authorized snapshot as the list and totals.
  const publish = useCallback((data: Room[]) => {
    currentRooms.current = data
    setRooms(data)
    if (canEdit) return
    const opening = pendingRoom.current
    pendingRoom.current = null
    if (!data.length) setQuery('')
    display(previous => {
      const current = previous && typeof previous !== 'string' && 'room' in previous ? previous.room.id : null
      const id = opening ?? current
      if (!id) return previous
      const room = data.find(item => item.id === id)
      return room ? { room } : null
    })
  }, [canEdit])

  const refresh = useCallback(async () => {
    if (document.hidden) return
    const number = ++requestNumber.current
    try {
      const data = await api.list()
      if (number !== requestNumber.current || document.hidden) return
      const visible = canEdit ? data : data.filter(room => room.access === 'view' || room.access === 'control')
      publish(visible)
      setStatus('online')
    } catch {
      if (number !== requestNumber.current || document.hidden) return
      if (!canEdit) publish([])
      setStatus('offline')
    }
  }, [canEdit, publish])

  useEffect(() => {
    let timer: number
    let running = true
    async function poll() {
      if (!document.hidden && (canEdit || !deviceEventsLive() || pendingRoom.current)) await refresh()
      if (running) timer = window.setTimeout(poll, canEdit ? 20000 : 2000)
    }
    function accessChanged(event: Event) {
      if (canEdit || document.hidden) return
      const removed = (event as CustomEvent<string[]>).detail
      if (removed.length) publish(currentRooms.current.filter(room => !removed.includes(room.id)))
      void refresh()
    }
    function suspend() {
      ++requestNumber.current
      if (canEdit) return
      ++detailRequest.current
      publish([])
      setStatus('pending')
    }
    function visibility() {
      if (document.hidden) suspend()
      else void refresh()
    }
    void poll()
    document.addEventListener('visibilitychange', visibility)
    window.addEventListener('pagehide', suspend)
    window.addEventListener('focus', refresh)
    window.addEventListener('online', refresh)
    window.addEventListener('room-access-change', accessChanged)
    return () => {
      running = false
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', visibility)
      window.removeEventListener('pagehide', suspend)
      window.removeEventListener('focus', refresh)
      window.removeEventListener('online', refresh)
      window.removeEventListener('room-access-change', accessChanged)
    }
  }, [refresh, canEdit, publish])

  useEffect(() => {
    applyTheme(dark)
    try { localStorage.setItem('theme', dark ? 'dark' : 'light') } catch { /* Use the in-memory theme. */ }
  }, [dark])

  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => setNotice(''), 2600)
    return () => window.clearTimeout(timer)
  }, [notice])

  function handleError(error: unknown) {
    if (error instanceof ApiError && error.status === 404) void refresh()
    if (!(error instanceof ApiError) || !error.status || error.status >= 500) {
      requestNumber.current++
      setStatus('offline')
    }
  }

  async function openDetails(id: string) {
    if (!canEdit) {
      // A newer poll may finish first. Let the newest authorized snapshot fulfill this click.
      pendingRoom.current = id
      return refresh()
    }
    const number = ++detailRequest.current
    try {
      const room = await api.get(id)
      if (number === detailRequest.current) setDialog({ room })
    } catch (error) {
      if (number !== detailRequest.current) return
      handleError(error)
      setNotice('无法打开房间，请刷新后重试')
    }
  }

  const total = rooms.reduce((sum, room) => sum + (room.area ?? 0), 0)
  const online = status === 'online'
  const empty = rooms.length === 0
  const term = query.trim().toLowerCase()
  const visible = rooms.filter(room =>
    room.name.toLowerCase().includes(term) || kinds[room.kind].label.includes(term))
  const create = (preset?: Kind) => setDialog({ preset })
  const today = new Date()
  const themeLabel = dark ? '切换到浅色模式' : '切换到深色模式'

  return <>
    <header>
      <div className="container topbar">
        <Brand />
        <nav className="home-nav" aria-label="家庭管理">
          <button aria-current={page === 'control' ? 'page' : undefined} onClick={() => navigate('control')}><Box />3D 家庭</button>
          <button aria-current={page === 'rooms' ? 'page' : undefined} onClick={() => navigate('rooms')}><House />房间</button>
          {user.cinema && !isNativeHome && <a href={cinemaUrl('watch', remote) + (!remote && inHomeWindow() ? '#home' : '')}
            rel="noreferrer" onClick={leaveForCinema}><Clapperboard />影视</a>}
          {canEdit && <button aria-current={page === 'plan' ? 'page' : undefined} onClick={() => navigate('plan')}><PanelsTopLeft />户型设计</button>}
          {canEdit && <button aria-current={page === 'devices' ? 'page' : undefined} onClick={() => navigate('devices')}><Cpu />设备中心</button>}
        </nav>
        <div className="tools">
          <span className={'status ' + status} role="status"><i />
            {online ? '本地服务在线' : status === 'offline' ? '连接中断' : '正在连接'}
          </span>
          <span className="divider" />
          {(!pairing || canEdit) && <ConnectButton open={() => setDialog('mobile')} />}
          <Hint label={themeLabel}>
            <button className="icon-button" aria-label={themeLabel} onClick={() => setDark(!dark)}>
              {dark ? <Sun /> : <Moon />}
            </button>
          </Hint>
          <Hint label="使用帮助">
            <button className="icon-button" aria-label="使用帮助" onClick={() => setDialog('help')}>
              <CircleHelp />
            </button>
          </Hint>
          <button className="account-button" aria-label="我的账号" aria-description={updates?.badge || undefined}
            title={updates?.badge ? user.username + ' · 系统更新' + updates.badge : user.username}
            onClick={() => setDialog('account')}>
            <span className="avatar">{Array.from(user.username)[0]}{updates?.badge && <i className="update-dot" />}</span>
            <span>{user.username}</span>
          </button>
        </div>
      </div>
    </header>
    {page === 'control' ? <Suspense fallback={<main className="container">正在打开 3D 家庭…</main>}>
      <HomeControl userId={user.id} rooms={rooms} admin={canEdit} status={status} refresh={refresh}
        startRoom={startRoom} create={() => create()} design={(id, trace) => navigate('plan', id, trace)} devices={() => navigate('devices')} />
    </Suspense> : canEdit && page === 'plan' ? <Suspense fallback={<main className="container">正在打开户型…</main>}>
      <FloorPlan rooms={rooms} startImport={startImport} dirty={dirty} create={() => create()} refresh={refresh}
        startRoom={startRoom} control={id => navigate('control', id)} />
    </Suspense> : canEdit && page === 'devices' ? <DeviceCenter userId={user.id} rooms={rooms} onOpenRoom={id => void openDetails(id)}
      createRoom={online && empty ? () => create() : undefined} /> : <main className="container">
      <section className="hero" aria-labelledby="home-title">
        <div className="summary">
          <div className="today">
            <CalendarDays size={16} />
            {today.toLocaleDateString('zh-CN', { month: 'long', day: 'numeric' })}
            {' · '}{today.toLocaleDateString('zh-CN', { weekday: 'long' })}
          </div>
          <h1 id="home-title">我的家</h1>
          <div className="metrics">
            <span><DoorOpen />{online ? rooms.length : '—'} 个房间</span>
            <span><Scan />{online ? Number(total.toFixed(1)) : '—'} m²</span>
          </div>
          {canEdit && <button className="primary add" disabled={!online} onClick={() => create()}>
            <Plus />添加房间
          </button>}
        </div>
        <img className="interior" src="/interior.webp" alt="" fetchPriority="high" />
      </section>
      {status === 'offline' && <div className="offline" role="alert">
        <WifiOff size={22} /><div>无法连接本地服务<small>请检查服务是否运行，重新连接以获取最新数据。</small></div>
        <button className="secondary" onClick={() => void refresh()}><RotateCw />重试</button>
      </div>}
      {online && empty && !canEdit && <section className="member-empty">
        <DoorOpen size={30} /><h2>暂无可访问的房间</h2>
        <p>请联系管理员为你分配房间权限。</p>
      </section>}
      {online && (!empty || canEdit) && (empty ? <section className="rooms">
        <div className="section-title"><h2>快速添加</h2></div>
        <div className="presets">{allKinds.map(key =>
          <button key={key} className="tile" onClick={() => create(key)}>
            <img className="space-photo" src={'/spaces/' + key + '.webp'} alt="" />
            <span className="tile-caption">
              <KindIcon kind={key} />{kinds[key].label}<Plus className="trailing" size={20} />
            </span>
          </button>
        )}</div>
      </section> : <section className="rooms">
        <div className="section-title">
          <h2>{canEdit ? '全部房间' : '我的房间'}</h2>
          <div className="toolbar">
            <div className="search">
              <Search size={17} />
              <input aria-label="搜索房间" placeholder="搜索房间" value={query} onChange={e => setQuery(e.target.value)} />
              {query && <button className="icon-button" aria-label="清空搜索" onClick={() => setQuery('')}><X /></button>}
            </div>
            <RoomView list={list} setList={setList} />
          </div>
        </div>
        {visible.length === 0 ? <div className="no-results">未找到匹配的房间</div> :
          <div className={'cards' + (list ? ' list' : '')}>{visible.map(room =>
            <button key={room.id} className="tile room" onClick={() => void openDetails(room.id)}>
              <img className="space-photo" src={'/spaces/' + room.kind + '.webp'} alt="" loading="lazy" />
              <span className="tile-caption">
                <KindIcon kind={room.kind} />
                <span className="room-name">{room.name}</span>
                <span className="meta">{kinds[room.kind].label} · {room.area == null ? '面积未填' : room.area + ' m²'}</span>
                <ChevronRight className="trailing" size={18} />
              </span>
            </button>
          )}</div>}
      </section>)}
    </main>}
    {dialog === 'account' ? <AccountDialog user={user} signOut={signOut} close={() => setDialog(null)}
      updates={updates} unsaved={dirty.current} remote={remote} onCinemaClick={leaveForCinema} /> :
      dialog === 'mobile' && pairing && canEdit ? <PhoneConnect title="手机连接" close={() => setDialog(null)}
        back={() => setDialog(null)} remoteSession={false} /> :
      dialog === 'mobile' ? <MobileAccess close={() => setDialog(null)} /> :
      dialog === 'help' ? <Help cinema={user.cinema && !isNativeHome} devices={page === 'devices'} plan={page === 'plan'} control={page === 'control'}
        canEdit={canEdit} close={() => setDialog(null)} /> : dialog &&
      <RoomDialog key={'room' in dialog ? dialog.room.id : 'create'} canEdit={canEdit}
        selection={dialog} close={() => setDialog(null)} onError={handleError}
        manage={() => { setDialog(null); navigate('devices') }}
        onSuccess={(message, createdId) => {
          setDialog(null)
          if (createdId && (page === 'control' || page === 'plan')) setStartRoom(createdId)
          setQuery('')
          setNotice(message)
          void refresh()
        }} />}
    {notice && <div className="notice" role="status">{!notice.startsWith('无法') && <Check size={16} />}{notice}</div>}
  </>
}

createRoot(document.getElementById('root')!).render(
  <TooltipProvider delayDuration={450}>
    <Auth>{(user, signOut, remote) => <Home key={user.id + ':' + user.role} user={user} signOut={signOut} remote={remote} />}</Auth>
  </TooltipProvider>,
)
