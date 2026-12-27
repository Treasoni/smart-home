import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Button, Dialog, IconButton, Select, Spinner, TextField, Theme } from '@radix-ui/themes'
import {
  Aperture, ArrowLeft, Bookmark, BookmarkCheck, Check, ChevronLeft, ChevronRight, Cloud,
  House, Library, ListFilter, MonitorPlay, RefreshCw, Search, Settings, Star, X,
} from 'lucide-react'
import { checkSetup } from './entry'
import { type Feed, type Film, loadTrending, offlinePreview, readWatchlist } from './catalog'
import { CastButton, CastProvider } from './Cast'
import { Art, useLibrary, useTitleSearch } from './shelf'
import { Playback } from './Playback'
import { CloudBrowser } from './Cloud'
import '@radix-ui/themes/styles.css'
import './cinema.css'

const sections = { all: '发现', movie: '电影', tv: '剧集', library: '片库', cloud: '网盘', saved: '想看' }
type Section = keyof typeof sections

function entrySection(): Section {
  const key = new URLSearchParams(location.search).get('section')
  return key === 'cloud' || key === 'library' ? key : 'all'
}

function Score({ rating }: Pick<Film, 'rating'>) {
  return rating ? <span className="score"><Star size={13} fill="currentColor" />{rating.toFixed(1)}</span> : null
}

function Facts({ film }: { film: Film }) {
  return <div className="facts"><Score rating={film.rating} />
    {[film.year, sections[film.kind], film.genres.slice(0, 3).join(' / ')].filter(Boolean)
      .map(value => <span key={value}>{value}</span>)}
  </div>
}

interface FilmActions {
  saved: boolean
  toggle: () => void
}

function SaveButton({ saved, toggle }: FilmActions) {
  return <Button size="3" radius="full" className="save" variant="soft" color="gray"
    aria-pressed={saved} onClick={toggle}>
    {saved ? <BookmarkCheck size={18} /> : <Bookmark size={18} />}
    {saved ? '已加入' : '想看'}
  </Button>
}

function FilmDialog({ film, actions, children }: {
  film: Film; actions?: FilmActions; children: React.ReactElement
}) {
  const demo = film.example
  return <Dialog.Root>
    <Dialog.Trigger>{children}</Dialog.Trigger>
    <Dialog.Content className="film-detail" maxWidth="660px">
      <Dialog.Close>
        <IconButton aria-label="关闭详情" variant="soft" color="gray" className="dismiss" radius="full"><X size={19} /></IconButton>
      </Dialog.Close>
      <div className="detail-top">
        <div className="poster"><Art film={film} /></div>
        <div>
          <Dialog.Title>{film.title}</Dialog.Title>
          {film.original !== film.title && <p className="original">{film.original}</p>}
          <Facts film={film} />
          {actions && <SaveButton {...actions} />}
        </div>
      </div>
      <Dialog.Description className="story">{film.overview || '暂无中文简介'}</Dialog.Description>
      {demo ? <>
        <h3>观看方式 <small>片源示例，暂未接入播放</small></h3>
        <div className="sources">
          <div><Library />家庭片库<span>{demo.library ? 'Jellyfin · ' + demo.library : '未入库'}</span></div>
          <div><MonitorPlay />在线影视<span>{demo.online ?? '暂无匹配'}</span></div>
          <div><Cloud />网盘资源<span>{demo.drive ?? '暂无匹配'}</span></div>
        </div>
      </> : <Playback film={film} />}
    </Dialog.Content>
  </Dialog.Root>
}

function Spotlight({ films, actionsFor }: { films: Film[]; actionsFor: (film: Film) => FilmActions }) {
  const [index, setIndex] = useState(0)
  const film = films[index]
  const actions = actionsFor(film)
  return <section className="spotlight" aria-label="本周精选">
    <div className="backdrop" data-id={film.id}><Art key={film.id} film={film} wide /></div>
    <div className="wrap feature-inner">
      <div className="feature-copy" aria-live="polite">
        <div className="eyebrow">本周精选</div>
        <h1 className={film.title.length > 8 ? 'long-title' : ''}>{film.title}</h1>
        <Facts film={film} />
        <p>{film.overview || film.original}</p>
      </div>
      <div className="hero-controls">
        <div className="feature-actions">
          <FilmDialog film={film} actions={actions}>
            <Button size="3" radius="full" className="primary-action">影片详情 <ChevronRight size={18} /></Button>
          </FilmDialog>
          <SaveButton {...actions} />
        </div>
        {films.length > 1 && <div className="pager">
          <span className="counter">{String(index + 1).padStart(2, '0')}<i />{String(films.length).padStart(2, '0')}</span>
          <IconButton aria-label="上一部精选" radius="full" onClick={() => setIndex((index + films.length - 1) % films.length)}><ChevronLeft /></IconButton>
          <IconButton aria-label="下一部精选" radius="full" onClick={() => setIndex((index + 1) % films.length)}><ChevronRight /></IconButton>
        </div>}
      </div>
    </div>
  </section>
}

function RetryNotice({ seconds = 0, retry }: { seconds?: number; retry: () => void }) {
  const [remaining, setRemaining] = useState(seconds)
  useEffect(() => {
    if (!remaining) return
    const timer = window.setTimeout(() => setRemaining(s => s - 1), 1000)
    return () => clearTimeout(timer)
  }, [remaining])
  return <div className="warning">
    <span role="status">热榜暂时不可用，当前为示例。热榜恢复后可查看原来的想看列表。</span>
    <Button variant="ghost" onClick={retry} disabled={remaining > 0}>
      <RefreshCw size={14} />{remaining > 0 ? remaining + ' 秒后可重试' : '重新加载'}
    </Button>
  </div>
}

function LibraryActions({ library, searching, clear }: {
  library: ReturnType<typeof useLibrary>; searching: boolean; clear: () => void
}) {
  if (library.status === 'loading') return <><Spinner />正在加载片库</>
  if (library.status === 'unconfigured') return <>尚未连接家庭片库，请先配置 Jellyfin。</>
  if (library.status === 'error') return <>
    暂时无法加载片库
    <Button variant="soft" radius="full" onClick={library.retry}><RefreshCw size={15} />重试</Button>
  </>
  if (library.next !== null) return <Button variant="soft" radius="full" onClick={library.more}>加载更多</Button>
  if (library.items.length) return null
  return searching ? <>
    片库里没有匹配的影片
    <Button variant="soft" radius="full" onClick={clear}>查看全部</Button>
  </> : <>片库里暂无可播放的影片</>
}

function Browse({ feed, retry, hasSetup, section, setSection }: {
  feed: Feed; retry: () => void; hasSetup: boolean; section: Section; setSection: (section: Section) => void
}) {
  const demo = feed.source !== 'tmdb'
  const storageKey = demo ? 'cinema.demo.saved.v1' : 'cinema.tmdb.saved.v1'
  const [saved, setSaved] = useState(() => readWatchlist(storageKey))
  const [storageError, setStorageError] = useState(false)
  const [query, setQuery] = useState('')
  const [genre, setGenre] = useState('all')
  useEffect(() => {
    function sync(event: StorageEvent) {
      if (event.key !== null && event.key !== storageKey) return
      const latest = readWatchlist(storageKey)
      setSaved(latest)
      if (section === 'saved' && !latest.some(item => item.genres.includes(genre))) setGenre('all')
    }
    window.addEventListener('storage', sync)
    return () => window.removeEventListener('storage', sync)
  }, [storageKey, section, genre])
  const term = query.trim().toLowerCase()
  const inLibrary = section === 'library'
  const inCloud = section === 'cloud'
  useEffect(() => {
    function syncSection() {
      const next = entrySection()
      if ((inCloud || next === 'cloud') && section !== next) {
        setSection(next)
        setQuery('')
        setGenre('all')
      }
    }
    window.addEventListener('popstate', syncSection)
    return () => window.removeEventListener('popstate', syncSection)
  }, [section, inCloud, setSection])
  const library = useLibrary(inLibrary, query)
  const searching = !inLibrary && !inCloud && !demo && section !== 'saved' && !!term
  const matches = useTitleSearch(searching ? query.trim() : '', inCloud ? 'all' : section)
  const waiting = searching && matches === undefined
  const featured = feed.items.filter(item => item.backdrop).slice(0, 3)
  const showHero = section === 'all' && !term && genre === 'all' && featured.length > 0
  const pool = inLibrary ? library.items : section === 'saved' ? saved :
    matches ?? feed.items.filter(film => section === 'all' || section === film.kind)
  const genres = inLibrary ? [] : Array.from(new Set(pool.flatMap(film => film.genres)))
  const visible = inLibrary ? pool : pool.filter(film => {
    if (demo && showHero && film === featured[0]) return false
    return (genre === 'all' || film.genres.includes(genre)) &&
      (matches != null || [film.title, film.original].some(value => value.toLowerCase().includes(term)))
  })

  function navigate(next: Section) {
    if (next !== section && (inCloud || next === 'cloud' || entrySection() === 'library')) {
      const url = new URL(location.href)
      url.searchParams.delete('drive')
      if (next === 'cloud' || next === 'library') url.searchParams.set('section', next)
      else url.searchParams.delete('section')
      history.replaceState(null, '', url)
    }
    setSection(next)
    setQuery('')
    setGenre('all')
  }

  function actionsFor(film: Film): FilmActions {
    const active = saved.some(item => item.id === film.id)
    return { saved: active, toggle() {
      const latest = storageError ? saved : readWatchlist(storageKey)
      const others = latest.filter(item => item.id !== film.id)
      const next = active ? others : [film, ...others]
      setSaved(next)
      if (section === 'saved' && !next.some(item => item.genres.includes(genre))) setGenre('all')
      try {
        localStorage.setItem(storageKey, JSON.stringify(next))
        setStorageError(false)
      } catch { setStorageError(true) }
    } }
  }

  return <>
    <header className={showHero ? 'floating' : ''}>
      <div className={hasSetup ? 'wrap bar with-setup' : 'wrap bar'}>
        <button className="brand" aria-label="家庭影院" onClick={() => navigate('all')}>
          <Aperture /><span>家庭影院</span>
        </button>
        <nav aria-label="影视分类">
          {(Object.keys(sections) as Section[]).map(key =>
            <button key={key} aria-current={section === key ? 'page' : undefined}
              onClick={() => navigate(key)}>{sections[key]}</button>)}
        </nav>
        <TextField.Root className="film-search" type="search" radius="full" size="3" variant="soft"
          aria-label={inCloud ? '搜索当前目录' : '搜索片名'}
          placeholder={inCloud ? '搜索当前目录' : inLibrary ? '在片库中搜索' : section === 'saved' ? '在想看中搜索' : '搜索片名'}
          maxLength={120} value={query} onChange={e => { setQuery(e.target.value); setGenre('all') }} onKeyDown={e => {
            if (e.key === 'Escape') navigate(section)
          }}>
          <TextField.Slot><Search size={17} /></TextField.Slot>
          {query && <TextField.Slot side="right"><IconButton aria-label="清空搜索" size="1" variant="ghost"
            onClick={() => navigate(section)}><X size={16} /></IconButton></TextField.Slot>}
        </TextField.Root>
        <CastButton />
        {hasSetup && <a className="home" href="/setup" aria-label="影院设置" title="影院设置"><Settings size={18} /></a>}
        {!document.documentElement.matches('[data-cinema-lan], [data-cinema-only]') &&
          <a className="home" href="/" aria-label="返回中控"><House size={18} /><span>中控</span></a>}
      </div>
    </header>
    {inCloud ? <main>
      <CloudBrowser canManage={hasSetup} query={query} clear={() => setQuery('')} />
    </main> : <>
    <main>
      {showHero && <Spotlight films={featured} actionsFor={actionsFor} />}
      <section className="wrap shelf" aria-labelledby="shelf-title">
        <div className="shelf-header">
          <h2 id="shelf-title">{inLibrary ? (term ? '片库搜索结果' : '家庭片库')
            : term ? '搜索结果' : section === 'saved' ? '我的想看'
            : '本周热门' + (section === 'all' ? '' : sections[section])}</h2>
          <span className="source-note">{inLibrary ? 'Jellyfin' : demo ? '示例片目' : 'TMDB'}</span>
          {inLibrary && library.status !== 'error' && <IconButton aria-label="刷新片库" title="刷新片库"
            ml="auto" radius="full" color="gray" variant="soft" disabled={library.status === 'loading'}
            onClick={library.retry}><RefreshCw size={16} /></IconButton>}
          {!waiting && genres.length > 0 && <Select.Root value={genre} onValueChange={setGenre} size="2">
            <Select.Trigger className="genre" aria-label="筛选类型" radius="full" variant="soft">
              <ListFilter size={16} />{genre === 'all' ? '全部类型' : genre}
            </Select.Trigger>
            <Select.Content>
              <Select.Item value="all">全部类型</Select.Item>
              {genres.map(g => <Select.Item key={g} value={g}>{g}</Select.Item>)}
            </Select.Content>
          </Select.Root>}
        </div>
        {!inLibrary && feed.source === 'unavailable' && <RetryNotice seconds={feed.retryAfter} retry={retry} />}
        {!inLibrary && storageError && <p role="status">浏览器存储不可用，想看列表仅本次有效。</p>}
        {matches === null && <p role="status" className="warning">暂时无法搜索 TMDB，正在显示热榜内的匹配。</p>}
        {waiting ? <div className="loading" role="status"><Spinner />正在搜索 TMDB</div>
          : visible.length ? <div className="films">
          {visible.map(film => {
            const actions = inLibrary ? undefined : actionsFor(film)
            return <div className="film" key={film.id}>
              <FilmDialog film={film} actions={actions}>
                <button className="open-film" aria-label={'查看' + film.title + '详情'}>
                  <span className="poster"><Art film={film} /></span>
                  <span className="caption"><strong>{film.title}</strong><Score rating={film.rating} /></span>
                  <span className="meta">{[film.year, sections[film.kind], film.genres[0]].filter(Boolean).join('  ·  ')}</span>
                </button>
              </FilmDialog>
              {actions && <IconButton className="pin" radius="full" aria-label={(actions.saved ? '移出想看 ' : '加入想看 ') + film.title}
                aria-pressed={actions.saved} onClick={actions.toggle}>
                {actions.saved ? <Check size={18} /> : <Bookmark size={17} />}
              </IconButton>}
            </div>
          })}
        </div> : inLibrary ? null : <div className="empty" role="status">
          <p>{section === 'saved' && !saved.length ? '还没有想看的影片' : '当前列表里没有匹配的影片'}</p>
          <Button variant="soft" radius="full" onClick={() => navigate(section === 'saved' && !saved.length ? 'all' : section)}>
            <ArrowLeft size={15} />{section === 'saved' && !saved.length ? '去发现' : '清除筛选'}
          </Button>
        </div>}
        {inLibrary && <div className="library-actions" role="status">
          <LibraryActions library={library} searching={!!term} clear={() => navigate('library')} />
          {hasSetup && library.status === 'unconfigured' && <Button asChild variant="soft" radius="full">
            <a href="/setup">连接家庭片库</a>
          </Button>}
        </div>}
      </section>
    </main>
    <footer className="wrap">
      {inLibrary ? <span>影视资料与图片来自家庭片库 · 搜索仅查询 Jellyfin</span> :
        <span>{demo ? '演示模式 · 片名、评分与片源均为虚构' : '本周热门 · 影视资料与图片来自 TMDB'}　/　想看仅保存在此浏览器</span>}
      <Dialog.Root>
        <Dialog.Trigger><button>关于与数据来源</button></Dialog.Trigger>
        <Dialog.Content maxWidth="440px">
          <Dialog.Title>关于家庭影院</Dialog.Title>
          <Dialog.Description>{inLibrary ? '片库中的搜索和播放只使用已连接的 Jellyfin 服务。' : demo ?
            (hasSetup ? '当前展示原创示例。在影院设置中开启「热门海报」后可浏览真实热榜。' : '当前展示原创示例。配置服务端 TMDB_READ_TOKEN 后可浏览真实热榜。') :
            '搜索片名会查询 TMDB。打开详情时优先查找 Jellyfin，未入库或未启用片库时，自动向已配置的在线源和网盘搜索服务发送片名。'}</Dialog.Description>
          <a href="https://www.themoviedb.org/" target="_blank" rel="noreferrer"><img className="tmdb-logo" src="/tmdb.svg" width="110" alt="TMDB" /></a>
          <p className="credits" lang="en">This product uses the TMDB API but is not endorsed or certified by TMDB.</p>
          <Dialog.Close><Button mt="4">关闭</Button></Dialog.Close>
        </Dialog.Content>
      </Dialog.Root>
    </footer>
    </>}
  </>
}

function Cinema() {
  const [section, setSection] = useState<Section>(entrySection)
  const cloud = section === 'cloud'
  const [hasSetup, setHasSetup] = useState(false)
  useEffect(() => checkSetup(setHasSetup), [])
  const [feed, setFeed] = useState<Feed | null>(null)
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    if (cloud || feed) return
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 8500)
    let active = true
    loadTrending(controller.signal).then(data => {
      if (active) setFeed(data)
    }).catch(() => {
      if (active) setFeed(offlinePreview)
    }).finally(() => clearTimeout(timeout))
    return () => { active = false; controller.abort(); clearTimeout(timeout) }
  }, [revision, cloud, feed])
  return <Theme accentColor="amber" grayColor="sand" radius="large" appearance="dark" className="cinema">
    <CastProvider>
      {feed || cloud ? <Browse feed={feed ?? offlinePreview} hasSetup={hasSetup} key={feed?.source}
        section={section} setSection={setSection} retry={() => { setFeed(null); setRevision(r => r + 1) }} /> :
        <div className="loading" role="status"><Spinner />正在载入影视墙</div>}
    </CastProvider>
  </Theme>
}

createRoot(document.getElementById('root')!).render(<Cinema />)
