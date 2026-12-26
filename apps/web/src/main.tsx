import { useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Check, ChevronRight, CircleHelp, Clapperboard, DoorOpen, LayoutGrid, List, Moon,
  Plus, RotateCw, Scan, Search, Settings, Sun, WifiOff, X,
} from 'lucide-react'
import { checkSetup } from './entry'
import { api, ApiError, allKinds, kinds, type Kind, type Room } from './rooms'
import { Help, KindIcon, RoomDialog, type RoomSelection } from './Dialogs'
import './styles.css'

function App() {
  const [hasSetup, setHasSetup] = useState(false)
  useEffect(() => checkSetup(setHasSetup), [])
  const [rooms, setRooms] = useState<Room[]>([])
  const [status, setStatus] = useState<'pending' | 'online' | 'offline'>('pending')
  const [dialog, setDialog] = useState<RoomSelection | 'help' | null>(null)
  const [dark, setDark] = useState(() => localStorage.getItem('theme') === 'dark')
  const [list, setList] = useState(false)
  const [query, setQuery] = useState('')
  const [notice, setNotice] = useState('')
  const requestNumber = useRef(0)

  const refresh = useCallback(async () => {
    const number = ++requestNumber.current
    try {
      const data = await api.list()
      if (number !== requestNumber.current) return
      setRooms(data)
      setStatus('online')
    } catch {
      if (number === requestNumber.current) setStatus('offline')
    }
  }, [])

  useEffect(() => {
    void refresh()
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh()
    }, 20000)
    window.addEventListener('focus', refresh)
    window.addEventListener('online', refresh)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', refresh)
      window.removeEventListener('online', refresh)
    }
  }, [refresh])

  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light'
    localStorage.setItem('theme', dark ? 'dark' : 'light')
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
    try {
      const room = await api.get(id)
      setDialog({ room })
    } catch (error) {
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
  const themeLabel = dark ? '切换到浅色模式' : '切换到深色模式'

  return <>
    <header>
      <div className="container topbar">
        <div className="brand"><img width="36" height="36" src="/favicon.svg" alt="" />Smart Home</div>
        <div className="tools">
          <span className={'status ' + status} role="status"><i />
            {online ? '本地服务在线' : status === 'offline' ? '连接中断' : '正在连接'}
          </span>
          <span className="divider" />
          <a href="/cinema" className="icon-button cinema-link" aria-label="家庭影院" title="家庭影院">
            <Clapperboard /><span>影视</span>
          </a>
          {hasSetup && <a href="/setup" className="icon-button" aria-label="影院设置" title="影院设置">
            <Settings />
          </a>}
          <button className="icon-button" aria-label={themeLabel} title={themeLabel} onClick={() => setDark(!dark)}>
            {dark ? <Sun /> : <Moon />}
          </button>
          <button className="icon-button" aria-label="使用帮助" title="使用帮助" onClick={() => setDialog('help')}>
            <CircleHelp />
          </button>
        </div>
      </div>
    </header>
    <main className="container">
      <section className="hero" aria-labelledby="home-title">
        <div className="summary">
          <h1 id="home-title">我的家</h1>
          <div className="metrics">
            <span><DoorOpen />{online ? rooms.length : '—'} 个房间</span>
            <span><Scan />{online ? Number(total.toFixed(1)) : '—'} m²</span>
          </div>
          <button className="primary add" disabled={!online} onClick={() => create()}>
            <Plus />添加房间
          </button>
        </div>
        <img className="illustration" width="990" height="660" src="/living-room.webp" alt="" />
      </section>
      {status === 'offline' && <div className="offline" role="alert">
        <WifiOff size={22} /><div>无法连接本地服务<small>请检查服务是否运行，重新连接以获取最新数据。</small></div>
        <button className="secondary" onClick={() => void refresh()}><RotateCw />重试</button>
      </div>}
      {online && (empty ? <section className="rooms">
        <div className="section-title"><h2>快速添加</h2></div>
        <div className="presets">{allKinds.map(key =>
          <button key={key} className="tile" onClick={() => create(key)}>
            <KindIcon kind={key} />{kinds[key].label}<Plus className="trailing" size={19} />
          </button>
        )}</div>
      </section> : <section className="rooms">
        <div className="section-title">
          <h2>全部房间</h2>
          <div className="toolbar">
            <div className="search">
              <Search size={17} />
              <input aria-label="搜索房间" placeholder="搜索房间" value={query} onChange={e => setQuery(e.target.value)} />
              {query && <button className="icon-button" aria-label="清空搜索" onClick={() => setQuery('')}><X /></button>}
            </div>
            <div className="view-toggle">
              <button className="icon-button" aria-pressed={!list} aria-label="网格视图" onClick={() => setList(false)}>
                <LayoutGrid />
              </button>
              <button className="icon-button" aria-pressed={list} aria-label="列表视图" onClick={() => setList(true)}>
                <List />
              </button>
            </div>
          </div>
        </div>
        {visible.length === 0 ? <div className="no-results">未找到匹配的房间</div> :
          <div className={'cards' + (list ? ' list' : '')}>{visible.map(room =>
            <button key={room.id} className="tile room" onClick={() => void openDetails(room.id)}>
              <KindIcon kind={room.kind} />
              <span className="room-name">{room.name}</span>
              <span className="meta">{kinds[room.kind].label} · {room.area == null ? '面积未填' : room.area + ' m²'}</span>
              <ChevronRight className="trailing" size={18} />
            </button>
          )}</div>}
      </section>)}
    </main>
    {dialog === 'help' ? <Help close={() => setDialog(null)} /> : dialog &&
      <RoomDialog selection={dialog} close={() => setDialog(null)} onError={handleError}
        onSuccess={message => {
          setDialog(null)
          setQuery('')
          setNotice(message)
          void refresh()
        }} />}
    {notice && <div className="notice" role="status">{!notice.startsWith('无法') && <Check size={16} />}{notice}</div>}
  </>
}

createRoot(document.getElementById('root')!).render(<App />)
