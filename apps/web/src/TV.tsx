import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Theme } from '@radix-ui/themes'
import {
  Aperture, ArrowLeft, Cast, ChevronRight, CircleCheck, Maximize, Minimize, Pause, Play,
  RefreshCw, RotateCcw, RotateCw, Search, Star, X,
} from 'lucide-react'
import { type Feed, type Film, loadTrending, offlinePreview } from './catalog'
import { Art, useLibrary, useTitleSearch } from './shelf'
import { Sources } from './Playback'
import { CloudBrowser, type CloudControl } from './Cloud'
import { useReceiver } from './receiver'
import '@radix-ui/themes/styles.css'
import './cinema.css'
import './tv.css'

const tabs = { all: '发现', movie: '电影', tv: '剧集', library: '家庭片库', cloud: '网盘' }
type Tab = keyof typeof tabs
type Receiver = ReturnType<typeof useReceiver>

function clock(value: number) {
  const n = Math.floor(value)
  const pad = (part: number) => String(part).padStart(2, '0')
  return (n >= 3600 ? Math.floor(n / 3600) + ':' : '') + pad(Math.floor(n / 60) % 60) + ':' + pad(n % 60)
}

function focus(node?: Element | null) {
  if (!(node instanceof HTMLElement) || !node.isConnected) return
  node.focus({ preventScroll: true })
  node.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}

// Prefer controls in the same row or column, including links inside scrollable episode lists.
function advance(key: string) {
  const controls = [...document.querySelectorAll<HTMLElement>(
    '.tv :is(button:not(:disabled), input, a[href]):not([inert] *)',
  )].filter(node => node.getClientRects().length)
  const here = document.activeElement as HTMLElement
  if (!controls.includes(here)) return focus(controls[0])
  const rect = here.getBoundingClientRect()
  const vertical = key === 'ArrowUp' || key === 'ArrowDown'
  const sign = key === 'ArrowUp' || key === 'ArrowLeft' ? -1 : 1
  const x = rect.left + rect.width / 2
  const y = rect.top + rect.height / 2
  let best = Infinity
  let target: HTMLElement | undefined
  for (const node of controls) {
    const other = node.getBoundingClientRect()
    const dx = other.left + other.width / 2 - x
    const dy = other.top + other.height / 2 - y
    const forward = (vertical ? dy : dx) * sign
    if (forward < 3) continue
    const offset = Math.abs(vertical ? dx : dy)
    const overlap = (vertical ? rect.width + other.width : rect.height + other.height) / 2
    if (!vertical && offset > overlap) continue
    const cost = forward + offset * .65 + Math.max(0, offset - overlap) * 1.4
    if (cost < best) { best = cost; target = node }
  }
  focus(target)
}

function Fullscreen() {
  const [full, setFull] = useState(Boolean(document.fullscreenElement))
  useEffect(() => {
    const change = () => setFull(Boolean(document.fullscreenElement))
    document.addEventListener('fullscreenchange', change)
    return () => document.removeEventListener('fullscreenchange', change)
  }, [])
  if (!document.fullscreenEnabled) return null
  return <button aria-label={full ? '退出全屏' : '全屏'} onClick={() => {
    const action = full ? document.exitFullscreen() : document.documentElement.requestFullscreen()
    void action.catch(() => {})
  }}>{full ? <Minimize /> : <Maximize />}</button>
}

function Pairing({ remote }: { remote: Receiver }) {
  const { paired, code, notice, left } = remote
  const local = ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname)
  return <div className="tv-veil">
    <section className="tv-pair" role="dialog" aria-modal="true" aria-labelledby="pair-title">
      {paired ? <CircleCheck /> : <Cast />}
      <h2 id="pair-title">{paired ? '手机已连接' : '手机投屏'}</h2>
      {paired ? <p>用手机选片、暂停和调整进度。断开后，电视会继续播放。</p> : <>
        <p>手机打开同一个家庭影院，点「连接电视」</p>
        {local ? <small>当前为本机预览，跨设备请启用局域网入口</small> : <small>{location.origin}/cinema</small>}
        {code && <><output aria-label="电视配对码">{code}</output><small>配对码有效期还剩 {clock(left)}</small></>}
        {!code && !notice && <p>正在生成配对码…</p>}
      </>}
      {notice && <p role="status">{notice}</p>}
      <div>
        <button className="tv-pill" onClick={remote.dismiss}>{paired ? '返回' : '取消'}</button>
        <button className="tv-pill" onClick={paired ? remote.disconnect : remote.pair}>
          {paired ? '断开连接' : '更换配对码'}
        </button>
      </div>
    </section>
  </div>
}

function Transport({ remote }: { remote: Receiver }) {
  const { screen, video, apply } = remote
  const { phase, title, label, position, duration } = screen
  const playing = phase === 'playing'
  const [awake, setAwake] = useState(true)
  const timer = useRef<number>(0)
  function wake() {
    setAwake(true)
    clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setAwake(false), 3200)
  }
  useEffect(() => {
    if (playing) wake()
    return () => clearTimeout(timer.current)
  }, [playing])
  function toggle() { apply({ action: playing ? 'pause' : 'play' }) }
  function jump(step: number) {
    if (duration) apply({ action: 'seek', position: Math.max(0, position + step) })
  }
  const message = {
    idle: '', loading: '正在加载影片…', blocked: '按确定开始播放', error: '播放失败，请返回更换片源',
    ended: '播放结束', paused: '已暂停', playing: '',
  }[phase]
  return <section className="tv-player" hidden={phase === 'idle'} onMouseMove={wake}
    onKeyDown={e => {
      wake()
      if (e.target instanceof HTMLButtonElement && ['Enter', ' '].includes(e.key)) return
      if (['Enter', ' ', 'MediaPlayPause', 'OK', 'Select'].includes(e.key)) {
        e.preventDefault()
        if (!e.repeat) toggle()
      } else if (['ArrowLeft', 'ArrowRight', 'MediaRewind', 'MediaFastForward'].includes(e.key)) {
        e.preventDefault()
        jump(e.key === 'ArrowLeft' || e.key === 'MediaRewind' ? -10 : 10)
      } else if (e.key === 'MediaPlay' || e.key === 'MediaPause') {
        apply({ action: e.key === 'MediaPlay' ? 'play' : 'pause' })
      }
    }} tabIndex={-1}>
    <video ref={video} aria-label="电视播放器" playsInline crossOrigin="anonymous"
      onClick={() => { wake(); toggle() }} />
    {message && <div role="status">{message}</div>}
    <div className="tv-controls" hidden={playing && !awake}>
      <div><button aria-label="退出播放" onClick={() => apply({ action: 'stop' })}><ArrowLeft /></button>
        <strong>{title}</strong><span>{label}</span><Fullscreen /></div>
      <div>
        <button aria-label="快退 10 秒" onClick={() => jump(-10)}><RotateCcw /></button>
        <button aria-label={playing ? '暂停' : '播放'} onClick={toggle}>{playing ? <Pause /> : <Play />}</button>
        <button aria-label="快进 10 秒" onClick={() => jump(10)}><RotateCw /></button>
        {clock(position)}
        <input type="range" min={0} max={duration || 1} step="any" value={position}
          aria-label="播放进度" disabled={!duration} onChange={e => apply({ action: 'seek', position: e.target.valueAsNumber })} />
        {duration ? clock(duration) : '--:--'}
      </div>
    </div>
  </section>
}

function Still({ film }: { film: Film }) {
  return <div className="tv-still" data-wide={!!film.backdrop} key={film.id}>
    <Art film={film} wide={!!film.backdrop} />
  </div>
}

function Synopsis({ film }: { film: Film }) {
  return <>
    <h1 className={film.title.length > 9 ? 'tv-long' : ''}>{film.title}</h1>
    <div className="tv-facts">
      {!!film.rating && <b><Star fill="currentColor" />{film.rating.toFixed(1)}</b>}
      {[film.year, tabs[film.kind], ...film.genres.slice(0, 3)].filter(Boolean).join('　·　')}
    </div>
    <p>{film.overview || (film.title !== film.original ? film.original : '')}</p>
  </>
}

function Television() {
  const [tab, setTab] = useState<Tab>(() => new URLSearchParams(location.search).get('section') === 'cloud' ? 'cloud' : 'all')
  const [feed, setFeed] = useState<Feed>()
  const [search, setSearch] = useState(false)
  const [term, setTerm] = useState('')
  const [highlight, setHighlight] = useState('')
  const [film, setFilm] = useState<Film>()
  const remote = useReceiver()
  const watching = remote.screen.phase !== 'idle'
  const local = tab === 'library'
  const cloud = tab === 'cloud'
  const folders = useRef<CloudControl>(null)
  const library = useLibrary(local, term.trim())
  const demo = feed?.source !== 'tmdb'
  const online = !local && !cloud && !demo && !!term.trim()
  const matches = useTitleSearch(online ? term.trim() : '', cloud ? 'all' : tab)
  const waiting = local ? library.status === 'loading' : !feed || (online && matches === undefined)
  const films = local ? library.items : waiting ? [] : matches ?? feed?.items.filter(f =>
    (tab === 'all' || tab === f.kind) &&
    [f.title, f.original].some(value => value.toLowerCase().includes(term.trim().toLowerCase()))) ?? []
  const active = films.find(f => f.id === highlight) ?? films[0]
  const shelf = !local && demo && tab === 'all' && !term ? films.slice(1) : films
  const initial = useRef<HTMLButtonElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const detail = useRef<HTMLElement>(null)

  useEffect(() => {
    if (cloud || feed) return
    let active = true
    const ctrl = new AbortController()
    const timer = window.setTimeout(() => ctrl.abort(), 8500)
    loadTrending(ctrl.signal).catch(() => offlinePreview)
      .then(result => { if (active) setFeed(result) }).finally(() => clearTimeout(timer))
    return () => { active = false; clearTimeout(timer); ctrl.abort() }
  }, [cloud, feed])
  const browseFocus = useRef<HTMLElement | null>(null)
  const detailFocus = useRef<HTMLElement | null>(null)
  const overlay = watching ? 'player' : remote.dialog ? 'pair' : film ? 'detail' : ''

  useLayoutEffect(() => {
    if (overlay === 'player') focus(document.querySelector('.tv-player'))
    else if (overlay === 'pair') focus(document.querySelector('.tv-pair button'))
    else if (overlay === 'detail') {
      focus(detailFocus.current?.isConnected ? detailFocus.current : detail.current?.querySelector('button'))
    } else if (browseFocus.current?.isConnected) focus(browseFocus.current)
    else if (cloud) folders.current?.focus()
    else if (initial.current) focus(initial.current)
  }, [overlay])
  useLayoutEffect(() => {
    if (initial.current && !overlay && document.activeElement === document.body) focus(initial.current)
  }, [active, overlay])
  useLayoutEffect(() => { if (search) focus(input.current) }, [search])
  useLayoutEffect(() => {
    if (!film) return
    const node = detail.current!
    const observer = new MutationObserver(() => {
      const first = node.querySelector<HTMLElement>('button.watch-option')
      if (first && document.activeElement === node.querySelector('button')) focus(first)
      if (first) observer.disconnect()
    })
    observer.observe(node, { childList: true, subtree: true })
    return () => observer.disconnect()
  }, [film])

  function navigate(next: Tab) {
    setSearch(false)
    setTerm('')
    setHighlight('')
    setTab(next)
    if (next === 'library' && local) library.retry()
  }

  function back() {
    if (watching) remote.apply({ action: 'stop' })
    else if (remote.dialog) remote.dismiss()
    else if (film) setFilm(undefined)
    else if (search) {
      navigate(tab)
      focus(document.querySelector('.tv-search-button'))
    } else if (folders.current?.back()) return true
    else if (tab !== 'all') {
      navigate('all')
      focus(document.querySelector('.tv-header nav button'))
    } else return false
    return true
  }

  // Keep one in-page history entry while a panel is open for browser-based remote Back buttons.
  const nested = Boolean(overlay || search || tab !== 'all')
  useEffect(() => {
    if (nested && !history.state?.cinema) history.pushState({ cinema: true }, '')
    if (!nested && history.state?.cinema) history.back()
  }, [nested])
  useEffect(() => {
    function pop() {
      if (!nested || history.state?.cinema) return
      history.pushState({ cinema: true }, '')
      back()
    }
    function key(e: KeyboardEvent) {
      if (e.defaultPrevented || e.isComposing || e.altKey || e.metaKey || e.ctrlKey) return
      const editing = e.target === input.current
      if (['Escape', 'BrowserBack', 'GoBack'].includes(e.key) || (!editing && e.key === 'Backspace')
          || [461, 10009].includes(e.keyCode)) {
        if (back()) e.preventDefault()
      } else if (watching) {
        if (e.key.startsWith('Arrow')) e.preventDefault()
        if (e.key === 'MediaStop') back()
      } else if (e.key.startsWith('Arrow')) {
        if (editing && ['ArrowLeft', 'ArrowRight'].includes(e.key)) return
        e.preventDefault()
        advance(e.key)
      } else if (['OK', 'Select'].includes(e.key)) {
        e.preventDefault()
        if (!e.repeat) (document.activeElement as HTMLElement)?.click()
      }
    }
    window.addEventListener('popstate', pop)
    window.addEventListener('keydown', key)
    return () => { window.removeEventListener('keydown', key); window.removeEventListener('popstate', pop) }
  })

  return <>
    <main onFocusCapture={e => { browseFocus.current = e.target }} inert={!!overlay}>
      {active && <Still film={active} />}
      <header className="tv-header">
        <div><Aperture />家庭影院</div>
        <nav aria-label="影视分类">{(Object.keys(tabs) as Tab[]).map(key =>
          <button key={key} aria-current={key === tab ? 'page' : undefined}
            onClick={() => navigate(key)}>{tabs[key]}</button>)}</nav>
        <button className="tv-search-button" aria-label="搜索" onClick={() => {
          if (search) navigate(tab)
          else setSearch(true)
        }}>{search ? <X /> : <Search />}</button>
        <button className="tv-cast" data-ready={remote.paired} onClick={() => void remote.pair()}>
          <Cast />{remote.paired ? '手机已连接' : '手机投屏'}
        </button>
        <Fullscreen />
      </header>
      {search && <form onSubmit={e => {
        e.preventDefault()
        if (cloud) folders.current?.focus()
        else focus(initial.current)
      }} className="tv-search">
        <Search /><input type="search" ref={input} aria-label={cloud ? '搜索当前目录' : '搜索片名'} maxLength={120}
          placeholder={cloud ? '搜索当前目录' : local ? '搜索家庭片库' : '搜索片名'}
          value={term} onChange={e => { setTerm(e.target.value); setHighlight('') }} />
      </form>}
      {cloud ? <CloudBrowser ref={folders} query={term} clear={() => navigate('cloud')} onPlay={remote.loadCloud} />
        : active ? <>
        <section className="tv-hero">
          <div className="tv-kicker">{local ? 'JELLYFIN' : demo ? '示例片目' : 'TMDB　/　本周精选'}</div>
          <Synopsis film={active} />
          <button ref={initial} className="tv-pill main-action" onClick={() => setFilm(active)}>
            影片详情<ChevronRight />
          </button>
        </section>
        <section className="tv-shelf">
          <div><h2>{term.trim() ? '搜索结果' : local ? '家庭片库' : '本周热门' + (tab === 'all' ? '' : tabs[tab])}</h2>
            <span>{local ? library.total : shelf.length} 部</span>
            <small>方向键选择　 ·　 确定查看　 ·　 返回退出</small>
          </div>
          <div className="tv-grid">
            {shelf.map(item => <button key={item.id} aria-label={'查看' + item.title + '详情'}
              onFocus={() => setHighlight(item.id)}
              onClick={() => setFilm(item)}>
              <span><Art film={item} />{!!item.rating && <b><Star fill="currentColor" />{item.rating.toFixed(1)}</b>}</span>
              <strong>{item.title}</strong>
            </button>)}
          </div>
        </section>
      </> : <section className="tv-empty" role="status">
        <h2>{waiting ? '正在载入…' : local && library.status === 'unconfigured' ? '尚未连接 Jellyfin'
          : local && library.status === 'error' ? '家庭片库暂时不可用' : '没有找到影片'}</h2>
        {local && library.status === 'unconfigured' && <p>配置 Jellyfin 服务地址和 API 密钥后，即可在电视上直接浏览。</p>}
      </section>}
      {!cloud && (matches === null || (!local && feed?.source === 'unavailable')) && <p role="status">TMDB 暂时不可用，当前仅展示已载入的片目。</p>}
      {local && !waiting && <div className="tv-more">
        {library.next !== null && <button className="tv-pill" onClick={library.more}>加载更多</button>}
        <button className="tv-pill" onClick={library.retry}><RefreshCw />刷新片库</button>
      </div>}
    </main>
    {film && <article className="tv-detail" ref={detail} onFocusCapture={e => { detailFocus.current = e.target }} inert={watching || remote.dialog}>
      <Still film={film} />
      <div>
        <button className="tv-pill" onClick={back}><ArrowLeft />返回</button>
        <Synopsis film={film} />
      </div>
      {film.example ? <p>此为示例片目。请前往家庭片库，或接入 TMDB 和播放源后选片。</p>
        : <Sources film={film} onPlay={item => {
          remote.apply({ action: 'load', title: film.title, label: item.label, url: item.url, position: 0 })
        }} />}
    </article>}
    {!watching && remote.dialog && <Pairing remote={remote} />}
    <Transport remote={remote} />
  </>
}

createRoot(document.getElementById('root')!).render(
  <Theme accentColor="amber" grayColor="sand" radius="large" appearance="dark" className="tv"><Television /></Theme>,
)
