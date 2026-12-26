import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Button, Dialog, IconButton, Select, Spinner, TextField, Theme } from '@radix-ui/themes'
import {
  Aperture, ArrowLeft, Bookmark, BookmarkCheck, Check, ChevronLeft, ChevronRight, Cloud,
  Film as FilmIcon, House, Library, ListFilter, MonitorPlay, RefreshCw, Search, Star, X,
} from 'lucide-react'
import { type Feed, type Film, loadTrending, offlinePreview, readWatchlist, searchTitles } from './catalog'
import { Playback } from './Playback'
import '@radix-ui/themes/styles.css'
import './cinema.css'

const sections = { all: '发现', movie: '电影', tv: '剧集', saved: '想看' }
type Section = keyof typeof sections

function Art({ film, wide = false }: { film: Film; wide?: boolean }) {
  const [failed, setFailed] = useState(false)
  const src = wide ? film.backdrop : film.poster
  if (src && !failed) {
    return <img alt="" src={src} className="art" referrerPolicy="no-referrer"
      onError={() => setFailed(true)} loading={wide ? 'eager' : 'lazy'} />
  }
  if (film.artwork !== undefined) {
    const index = film.artwork
    return <span className="art print" style={{ backgroundPosition:
      (index % 3 * 50) + '% ' + (index < 3 ? '0%' : '100%') }} />
  }
  return <span className="art missing"><FilmIcon size={32} /></span>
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
  film: Film; actions: FilmActions; children: React.ReactElement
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
          <SaveButton {...actions} />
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

function useTitleSearch(term: string, section: Section) {
  const [result, setResult] = useState<{ term: string; section: Section; films: Film[] | null }>()
  useEffect(() => {
    if (!term || section === 'saved') return
    const controller = new AbortController()
    let active = true
    const timeout = window.setTimeout(() => controller.abort(), 8000)
    const debounce = window.setTimeout(() => {
      searchTitles(term, section, controller.signal)
        .then(films => { if (active) setResult({ term, section, films }) })
        .catch(() => { if (active) setResult({ term, section, films: null }) })
        .finally(() => clearTimeout(timeout))
    }, 450)
    return () => {
      active = false
      controller.abort()
      clearTimeout(timeout)
      clearTimeout(debounce)
    }
  }, [term, section])
  return term && result?.term === term && result.section === section ? result.films : undefined
}

function Browse({ feed, retry }: { feed: Feed; retry: () => void }) {
  const demo = feed.source !== 'tmdb'
  const storageKey = demo ? 'cinema.demo.saved.v1' : 'cinema.tmdb.saved.v1'
  const [saved, setSaved] = useState(() => readWatchlist(storageKey))
  const [storageError, setStorageError] = useState(false)
  const [section, setSection] = useState<Section>('all')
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
  const searching = !demo && section !== 'saved' && !!term
  const matches = useTitleSearch(searching ? query.trim() : '', section)
  const waiting = searching && matches === undefined
  const featured = feed.items.filter(item => item.backdrop).slice(0, 3)
  const showHero = section === 'all' && !term && genre === 'all' && featured.length > 0
  const pool = section === 'saved' ? saved : matches ?? feed.items.filter(film => section === 'all' || section === film.kind)
  const genres = Array.from(new Set(pool.flatMap(film => film.genres)))
  const visible = pool.filter(film => {
    if (demo && showHero && film === featured[0]) return false
    return (genre === 'all' || film.genres.includes(genre)) &&
      (matches != null || [film.title, film.original].some(value => value.toLowerCase().includes(term)))
  })

  function navigate(next: Section) {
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
      <div className="wrap bar">
        <button className="brand" onClick={() => navigate('all')}><Aperture />家庭影院</button>
        <nav aria-label="影视分类">
          {(Object.keys(sections) as Section[]).map(key =>
            <button key={key} aria-current={section === key ? 'page' : undefined}
              onClick={() => navigate(key)}>{sections[key]}</button>)}
        </nav>
        <TextField.Root className="film-search" type="search" radius="full" size="3" variant="soft"
          aria-label="搜索片名" placeholder={section === 'saved' ? '在想看中搜索' : '搜索片名'}
          maxLength={120} value={query} onChange={e => { setQuery(e.target.value); setGenre('all') }} onKeyDown={e => {
            if (e.key === 'Escape') navigate(section)
          }}>
          <TextField.Slot><Search size={17} /></TextField.Slot>
          {query && <TextField.Slot side="right"><IconButton aria-label="清空搜索" size="1" variant="ghost"
            onClick={() => navigate(section)}><X size={16} /></IconButton></TextField.Slot>}
        </TextField.Root>
        <a className="home" href="/" aria-label="返回中控"><House size={18} /><span>中控</span></a>
      </div>
    </header>
    <main>
      {showHero && <Spotlight films={featured} actionsFor={actionsFor} />}
      <section className="wrap shelf" aria-labelledby="shelf-title">
        <div className="shelf-header">
          <h2 id="shelf-title">{term ? '搜索结果' : section === 'saved' ? '我的想看'
            : '本周热门' + (section === 'all' ? '' : sections[section])}</h2>
          <span className="source-note">{demo ? '示例片目' : 'TMDB'}</span>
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
        {feed.source === 'unavailable' && <RetryNotice seconds={feed.retryAfter} retry={retry} />}
        {storageError && <p role="status">浏览器存储不可用，想看列表仅本次有效。</p>}
        {matches === null && <p role="status" className="warning">暂时无法搜索 TMDB，正在显示热榜内的匹配。</p>}
        {waiting ? <div className="loading" role="status"><Spinner />正在搜索 TMDB</div>
          : visible.length ? <div className="films">
          {visible.map(film => {
            const actions = actionsFor(film)
            return <div className="film" key={film.id}>
              <FilmDialog film={film} actions={actions}>
                <button className="open-film" aria-label={'查看' + film.title + '详情'}>
                  <span className="poster"><Art film={film} /></span>
                  <span className="caption"><strong>{film.title}</strong><Score rating={film.rating} /></span>
                  <span className="meta">{[film.year, sections[film.kind], film.genres[0]].filter(Boolean).join('  ·  ')}</span>
                </button>
              </FilmDialog>
              <IconButton className="pin" radius="full" aria-label={(actions.saved ? '移出想看 ' : '加入想看 ') + film.title}
                aria-pressed={actions.saved} onClick={actions.toggle}>
                {actions.saved ? <Check size={18} /> : <Bookmark size={17} />}
              </IconButton>
            </div>
          })}
        </div> : <div className="empty" role="status">
          <p>{section === 'saved' && !saved.length ? '还没有想看的影片' : '当前列表里没有匹配的影片'}</p>
          <Button variant="soft" radius="full" onClick={() => navigate(section === 'saved' && !saved.length ? 'all' : section)}>
            <ArrowLeft size={15} />{section === 'saved' && !saved.length ? '去发现' : '清除筛选'}
          </Button>
        </div>}
      </section>
    </main>
    <footer className="wrap">
      <span>{demo ? '演示模式 · 片名、评分与片源均为虚构' : '本周热门 · 影视资料与图片来自 TMDB'}　/　想看仅保存在此浏览器</span>
      <Dialog.Root>
        <Dialog.Trigger><button>关于与数据来源</button></Dialog.Trigger>
        <Dialog.Content maxWidth="440px">
          <Dialog.Title>关于家庭影院</Dialog.Title>
          <Dialog.Description>{demo ? '当前展示原创示例。配置服务端 TMDB_READ_TOKEN 后可浏览真实热榜。' :
            '搜索片名会查询 TMDB。打开详情时优先查找 Jellyfin，未入库或未启用片库时，自动向已配置的在线源和网盘搜索服务发送片名。'}</Dialog.Description>
          <a href="https://www.themoviedb.org/" target="_blank" rel="noreferrer"><img className="tmdb-logo" src="/tmdb.svg" width="110" alt="TMDB" /></a>
          <p className="credits" lang="en">This product uses the TMDB API but is not endorsed or certified by TMDB.</p>
          <Dialog.Close><Button mt="4">关闭</Button></Dialog.Close>
        </Dialog.Content>
      </Dialog.Root>
    </footer>
  </>
}

function Cinema() {
  const [feed, setFeed] = useState<Feed | null>(null)
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 8500)
    let active = true
    loadTrending(controller.signal).then(data => {
      if (active) setFeed(data)
    }).catch(() => {
      if (active) setFeed(offlinePreview)
    }).finally(() => clearTimeout(timeout))
    return () => { active = false; controller.abort(); clearTimeout(timeout) }
  }, [revision])
  return <Theme accentColor="amber" grayColor="sand" radius="large" appearance="dark" className="cinema">
    {feed ? <Browse feed={feed} key={feed.source} retry={() => { setFeed(null); setRevision(r => r + 1) }} /> :
      <div className="loading" role="status"><Spinner />正在载入影视墙</div>}
  </Theme>
}

createRoot(document.getElementById('root')!).render(<Cinema />)
