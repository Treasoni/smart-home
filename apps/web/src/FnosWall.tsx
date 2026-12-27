import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { Button, Dialog, IconButton, Select, Spinner, TextField, Theme } from '@radix-ui/themes'
import {
  ArrowLeft, Bookmark, BookmarkCheck, Check, ChevronLeft, ChevronRight, CircleCheck,
  CircleHelp, CircleMinus, Info, Library, ListFilter, Play, RefreshCw, Search, Settings, Sparkles, Star, X,
} from 'lucide-react'
import { type Feed, type Film, loadTrending, offlinePreview, readWatchlist } from './catalog'
import { Art, useTitleSearch } from './shelf'
import { Arrivals, FamilyList, Want, useRequests, type Target } from './FnosRequests'
import { FollowPicker } from './FnosFollows'
import { Trailer, hasTrailer } from './FnosTrailer'
import '@radix-ui/themes/styles.css'
import './cinema.css'
import './fnos-wall.css'
import { ModeSwitch, OnlineResults, preferOnline } from './FnosOnline'
import './fnos-discover.css'

const family = document.documentElement.hasAttribute('data-cinema-lan')
const sections = { all: '发现', movie: '电影', tv: '剧集', saved: '想看' }
const states = {
  present: { label: '已入库', Icon: CircleCheck },
  missing: { label: '未入库', Icon: CircleMinus },
  unverified: { label: '片库待核实', Icon: CircleHelp },
}
type Section = keyof typeof sections
type Episode = { season: number; episode: number }
type Result = {
  status: keyof typeof states
  live?: boolean
  wallOnly?: boolean
  home?: string
  detail_path?: string
  play_path?: string
  reason: string
  entry: 'detail' | 'home' | 'none'
  episodes: Episode[]
}
const uncertain: Result = { status: 'unverified', reason: '暂时无法核对飞牛片库，请稍后重试。', entry: 'none', episodes: [] }

function target({ id, kind, title, year }: Film, selection?: Episode): Target {
  return { id, kind, title, year, season: selection?.season, episode: selection?.episode }
}

async function lookup(targets: Target[], signal: AbortSignal): Promise<Result[]> {
  try {
    const response = await fetch('/api/cinema/fnos/availability', {
      method: 'POST', cache: 'no-store', redirect: 'error', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ targets }), signal,
    })
    if (!response.ok) throw new Error()
    const data: { mode: string; configured: boolean; results: Result[]; home_url?: string } = await response.json()
    if (!['simulation', 'live', 'wall'].includes(data.mode) || !Array.isArray(data.results) || data.results.length !== targets.length) throw new Error()
    if (data.configured !== true) return targets.map(() => ({ ...uncertain, reason: '管理员尚未选择共享片库。' }))
    return data.results.map((item, index) => {
      if (!item || !Object.hasOwn(states, item.status) || typeof item.reason !== 'string' ||
          !['detail', 'home', 'none'].includes(item.entry) || !Array.isArray(item.episodes) ||
          item.episodes.some(ep => !Number.isInteger(ep.season) || ep.season < 0 || !Number.isInteger(ep.episode) || ep.episode < 1)) {
        return uncertain
      }
      const row = targets[index]
      const segment = row.kind === 'movie' ? 'movie' : row.episode ? 'tv/episode' : 'tv'
      const id = typeof item.detail_path === 'string' ? item.detail_path.split('/').at(-1) : ''
      const detail = item.status === 'present' && item.entry === 'detail' && id && /^[a-fA-F0-9]{32}$/.test(id)
        && item.detail_path === `/v/${segment}/${id}`
      return {
        ...item, wallOnly: data.mode === 'wall', live: data.mode === 'live', home: data.home_url,
        detail_path: detail ? item.detail_path : undefined,
        play_path: detail && segment !== 'tv' && item.play_path === '/v/video/' + id ? item.play_path : undefined,
      }
    })
  } catch {
    return targets.map(() => uncertain)
  }
}

// Results are positional. A previous search or episode can never supply the current action.
function useAvailability(targets: Target[]) {
  const [snapshot, setSnapshot] = useState<{ targets: Target[]; results: Result[] }>()
  useEffect(() => {
    if (!targets.length) return
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 17000)
    let active = true
    const batches = []
    for (let start = 0; start < targets.length; start += 40) {
      batches.push(lookup(targets.slice(start, start + 40), controller.signal))
    }
    Promise.all(batches).then(rows => {
      if (active) setSnapshot({ targets, results: rows.flat() })
    }).finally(() => clearTimeout(timeout))
    return () => { active = false; controller.abort(); clearTimeout(timeout) }
  }, [targets])
  return snapshot?.targets === targets ? snapshot.results : undefined
}

function Status({ value }: { value?: Result }) {
  if (!value) return <span className="fn-state"><Spinner size="1" />查库中</span>
  const { Icon, label } = states[value.status]
  return <span className="fn-state" data-status={value.status}><Icon size={14} />{label}</span>
}

function Score({ film }: { film: Film }) {
  return film.rating ? <span className="score"><Star size={13} fill="currentColor" />{film.rating.toFixed(1)}</span> : null
}

function Facts({ film }: { film: Film }) {
  return <div className="facts">
    <Score film={film} />
    {film.year && <span>{film.year}</span>}<span>{sections[film.kind]}</span>
    {film.genres.length > 0 && <span>{film.genres.slice(0, 3).join(' / ')}</span>}
  </div>
}

// Family links only come from a verified availability lookup. Share URLs never reach this component.
function Preview({ name, result, seriesOnly = false }: { name: string; result: Result; seriesOnly?: boolean }) {
  if (result.live) {
    let url: URL
    try {
      url = new URL(result.home ?? '')
      if (url.protocol !== 'https:' || result.home !== url.origin + '/v/') throw new Error()
    } catch { return <p>请打开飞牛影视，搜索《{name}》。</p> }
    if (result.detail_path) {
      const label = result.detail_path.startsWith('/v/tv/episode/') ? '本集详情'
        : result.detail_path.startsWith('/v/tv/') ? '整剧详情' : '影片详情'
      return <div className="fn-links">
        {result.play_path && <Button asChild className="fn-open" radius="full">
          <a href={url.origin + result.play_path} target="_blank" rel="noreferrer"><Play size={16} />在飞牛播放</a>
        </Button>}
        <Button asChild radius="full" variant="soft" color="gray">
          <a href={url.origin + result.detail_path} target="_blank" rel="noreferrer">{label}<ChevronRight size={16} /></a>
        </Button>
        {!seriesOnly && <a className="fn-home" href={url.href} target="_blank" rel="noreferrer">飞牛首页</a>}
      </div>
    }
    return <Button asChild className="fn-open" radius="full">
      <a href={url.href} target="_blank" rel="noreferrer">打开飞牛影视<ChevronRight size={16} /></a>
    </Button>
  }
  const home = result.entry === 'home'
  return <Dialog.Root>
    <Dialog.Trigger>
      <Button className="fn-open" radius="full">{home ? '打开模拟首页' : '查看模拟详情'}<ChevronRight size={16} /></Button>
    </Dialog.Trigger>
    <Dialog.Content maxWidth="430px" className="fn-preview">
      <Dialog.Title>{home ? '飞牛影视 · 模拟首页' : '飞牛影视 · 模拟详情'}</Dialog.Title>
      <Dialog.Description color="gray" size="2">
        {home ? '详情链接失效，已回到模拟首页。可在飞牛影视中搜索以下片名。' : '已定位到模拟片库中的影片。本次仅预览，不会播放视频。'}
      </Dialog.Description>
      <p><Library size={20} />{name}</p>
      <Dialog.Close><Button radius="full" variant="soft"><ArrowLeft size={16} />返回影片详情</Button></Dialog.Close>
    </Dialog.Content>
  </Dialog.Root>
}

// Keep the demo's known gap selectable while including later releases from the library.
const orbit = [1, 2].flatMap(season => Array.from({ length: 13 }, (_, index) => ({ season, episode: index + 1 })))

function ReadyPreview({ card }: { card: Target }) {
  const [open, setOpen] = useState(false)
  const { id, kind, title, year, season, episode } = card
  const query = useMemo(() => open ? [{ id, kind, title, year, season, episode }] : [],
    [open, id, kind, title, year, season, episode])
  const result = useAvailability(query)?.[0]
  const name = title + (episode ? ' 第' + season + '季第' + episode + '集' : ' ' + year)
  return <Dialog.Root open={open} onOpenChange={setOpen}>
    <Dialog.Trigger><Button radius="full" variant="soft">查看影片</Button></Dialog.Trigger>
    <Dialog.Content maxWidth="420px">
      <Dialog.Title>{name}</Dialog.Title>
      <Dialog.Description color="gray" size="2">{result?.reason ?? '正在重新核对片库…'}</Dialog.Description>
      <div className="fn-request-actions">
        <Dialog.Close><Button radius="full" color="gray" variant="soft">返回订阅</Button></Dialog.Close>
        {result?.status === 'present' && result.entry !== 'none' &&
          <Preview name={name} result={result} />}
      </div>
    </Dialog.Content>
  </Dialog.Root>
}

function EpisodeLookup({ select }: { select: (episode: Episode) => void }) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    select({ season: Number(fields.get('season')), episode: Number(fields.get('episode')) })
  }
  return <details className="fn-lookup">
    <summary>指定季集</summary>
    <form onSubmit={submit}>
      <label>第<input name="season" aria-label="指定季号" type="number" inputMode="numeric" required
        defaultValue={1} min={0} max={9999} />季</label>
      <label>第<input name="episode" aria-label="指定集号" type="number" inputMode="numeric" required
        defaultValue={1} min={1} max={99999} />集</label>
      <Button type="submit" radius="full" variant="soft">核对这集</Button>
    </form>
  </details>
}

function Connection({ film, requests, collection }: Item) {
  const [selected, setSelected] = useState<Episode>()
  const [retry, setRetry] = useState(0)
  // The administrator may have changed which library is shared since this card loaded.
  const whole = useMemo(() => [target(film)], [film, retry, requests.revision])
  const title = useAvailability(whole)?.[0]
  const episodes = film.kind === 'tv' && title?.status === 'present' ? film.id === 'sample-orbit'
    ? [...orbit, ...title.episodes.filter(ep => ep.season > 2 || ep.episode > 13)] : title.episodes : []
  const trackable = !collection && film.kind === 'tv' && requests.follows !== undefined && !!film.year
    && !((title?.live || requests.live) && film.id.startsWith('sample-'))
  const explicit = film.id.startsWith('tv-') && selected && !episodes.some(ep =>
    ep.season === selected.season && ep.episode === selected.episode)
  const current = selected ?? episodes[0]
  const targets = useMemo(() => current ? [target(film, current)] : [], [film, current, retry, requests.revision])
  const episode = useAvailability(targets)?.[0]
  const result = current ? episode : title
  const name = film.title + (current ? ' 第' + current.season + '季第' + current.episode + '集' : ' ' + film.year)
  const canOpen = result?.status === 'present' && result.entry !== 'none' && (film.kind === 'movie' || current || result.live)
  if (requests.wallOnly || title?.wallOnly) return <section className="fn-connection" aria-label="找片">
    {trackable ? <FollowPicker requests={requests} film={film} /> : <Want requests={requests} target={target(film)} />}
  </section>
  return <section className="fn-connection" aria-label="飞牛影视">
    <div className="fn-heading">
      <h3>飞牛影视<small>{result?.live || requests.live ? '家庭片库' : '模拟片库'}</small></h3>
      <span role="status"><Status value={result} /></span>
    </div>
    {film.id.startsWith('tv-') && title && <EpisodeLookup select={setSelected} />}
    {explicit && <p className="fn-chosen">正在查看第 {selected.season} 季第 {selected.episode} 集
      <Button radius="full" color="gray" variant="soft" onClick={() => setSelected(undefined)}>返回剧集</Button>
    </p>}
    {current && !explicit && <div className="fn-episodes">
      <select aria-label="季号" value={current.season} onChange={event =>
        setSelected(episodes.find(ep => ep.season === Number(event.target.value)))}>
        {Array.from(new Set(episodes.map(ep => ep.season))).map(season =>
          <option key={season} value={season}>第 {season} 季</option>)}
      </select>
      <select aria-label="集号" value={current.episode} onChange={event =>
        setSelected({ season: current.season, episode: Number(event.target.value) })}>
        {episodes.filter(ep => ep.season === current.season).map(ep =>
          <option key={ep.episode} value={ep.episode}>第 {ep.episode} 集</option>)}
      </select>
      {title?.live && title.detail_path && <Preview name={film.title} result={title} seriesOnly />}
    </div>}
    {result && <div className="fn-result">
      <p>{result.reason}</p>
      {canOpen && <Preview key={name} name={name} result={result} />}
      {result.status === 'unverified' && <Button radius="full" variant="soft" onClick={() => setRetry(r => r + 1)}>
        <RefreshCw size={15} />重新核对
      </Button>}
    </div>}
    {trackable && <FollowPicker requests={requests} film={film} preferred={selected?.season} />}
    {result && result.status !== 'present' && !(result.live && film.id.startsWith('sample-'))
      && (!trackable || current) && <Want requests={requests} target={target(film, current)} />}
  </section>
}

type Item = { film: Film; collection: boolean; online: boolean; result?: Result; saved: boolean; toggle: () => void; requests: ReturnType<typeof useRequests> }
function Save({ saved, toggle }: Item) {
  return <Button className="save" radius="full" color="gray" variant="soft" aria-pressed={saved}
    title={saved ? '移出本机收藏' : '仅收藏到本机'} onClick={toggle}>
    {saved ? <BookmarkCheck size={18} /> : <Bookmark size={18} />}{saved ? '已收藏' : '收藏'}
  </Button>
}

function Details({ item, children }: { item: Item; children: React.ReactElement }) {
  const { film } = item
  const [visible, setVisible] = useState(false)
  const [mode, setMode] = useState<boolean>()
  const [preview, setPreview] = useState(false)
  const online = mode ?? item.online
  return <Dialog.Root onOpenChange={open => {
    setVisible(open)
    if (open) { setMode(undefined); setPreview(false) }
  }}>
    <Dialog.Trigger>{children}</Dialog.Trigger>
    <Dialog.Content className="film-detail fn-detail" maxWidth="640px">
      <Dialog.Close>
        <IconButton aria-label="关闭详情" radius="full" className="dismiss"><X size={18} /></IconButton>
      </Dialog.Close>
      <div className="detail-top">
        <div className="poster"><Art film={film} /></div>
        <div>
          <Dialog.Title>{film.title}</Dialog.Title>
          {film.original !== film.title && <p className="original">{film.original}</p>}
          <Facts film={film} />
          <div className="fn-detail-actions"><Trailer film={film} change={setPreview} /><Save {...item} /></div>
        </div>
      </div>
      <Dialog.Description className="story">{film.overview || '暂无中文简介'}</Dialog.Description>
      <ModeSwitch online={online} choose={setMode} />
      {online ? visible && !preview && <OnlineResults film={film} /> : <Connection {...item} />}
    </Dialog.Content>
  </Dialog.Root>
}

function Card({ item, wide = false }: { item: Item; wide?: boolean }) {
  const { film, result } = item
  return <div className="film">
    <Details item={item}>
      <button className="open-film" aria-label={'查看' + film.title + '详情'}>
        <span className="poster"><Art film={film} wide={wide && !!film.backdrop} lazy />
          {result?.status === 'present' && <Status value={result} />}
        </span>
        <span className="caption"><strong>{film.title}</strong><Score film={film} /></span>
        <span className="meta">{[film.year, ...(film.genres.length ? film.genres.slice(0, 2) : [sections[film.kind]])].filter(Boolean).join(' · ')}</span>
      </button>
    </Details>
    <IconButton className="pin" radius="full" aria-label={(item.saved ? '移出本机收藏 ' : '加入本机收藏 ') + film.title}
      aria-pressed={item.saved} onClick={item.toggle}>
      {item.saved ? <Check size={15} /> : <Bookmark size={14} />}
    </IconButton>
  </div>
}

function Spotlight({ items, collection }: { items: Item[]; collection: boolean }) {
  const [index, setIndex] = useState(0)
  const gesture = useRef<{ x: number; y: number } | null>(null)
  const list = items.filter(i => i.film.backdrop).slice(0, 5)
  if (!list.length) return null
  const current = index < list.length ? index : 0
  const item = list[current]
  const { film } = item
  const move = (by: number) => setIndex((current + by + list.length) % list.length)
  const trailer = hasTrailer(film)
  return <section className="fn-focus" aria-label="焦点推荐"
    onTouchStart={event => {
      const touch = event.touches[0]
      gesture.current = event.touches.length === 1 ? { x: touch.clientX, y: touch.clientY } : null
    }}
    onTouchEnd={event => {
      const start = gesture.current
      gesture.current = null
      if (!start) return
      const dx = start.x - event.changedTouches[0].clientX
      const dy = start.y - event.changedTouches[0].clientY
      if (Math.abs(dx) > Math.max(55, Math.abs(dy) * 1.6)) move(dx > 0 ? 1 : -1)
    }}>
    <div key={film.id} className="fn-scene" aria-hidden="true"><Art film={film} wide /></div>
    <div className="wrap fn-billboard">
      <div className="fn-copy" aria-live="polite" aria-atomic="true">
        <span className="fn-eyeline"><Sparkles size={15} />{collection ? '编辑精选' : '热门推荐'}</span>
        <h1 className={film.title.length > 9 ? 'long-title' : ''}>{film.title}</h1>
        <Facts film={film} />
        {film.overview && <p>{film.overview}</p>}
      </div>
      <div className="fn-focus-bottom">
        <div className="fn-focus-actions">
          <Trailer key={'preview-' + film.id} film={film} />
          <Details key={film.id} item={item}>
            <button className="fn-more" data-primary={!trailer} type="button">
              <Info size={18} />{item.online ? film.kind === 'movie' ? '选择片源' : '在线选集' : '影片详情'}
            </button>
          </Details>
          <button type="button" className="fn-save" aria-pressed={item.saved}
            aria-label={item.saved ? '取消收藏推荐影片' : '收藏推荐影片'} title={item.saved ? '移出本机收藏' : '收藏到本机'}
            onClick={item.toggle}>{item.saved ? <BookmarkCheck size={20} /> : <Bookmark size={20} />}</button>
        </div>
        {list.length > 1 && <div className="fn-stills" role="group" aria-label="切换推荐"
          onKeyDown={event => {
            if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return
            event.preventDefault()
            const next = (current + (event.key === 'ArrowLeft' ? -1 : 1) + list.length) % list.length
            setIndex(next)
            event.currentTarget.querySelectorAll('button')[next]?.focus()
          }}>
          {list.map(({ film: pick }, i) =>
            <button key={pick.id} type="button" title={pick.title} aria-label={'推荐 ' + pick.title}
              aria-pressed={i === current} onClick={() => setIndex(i)}><Art film={pick} wide lazy /></button>)}
        </div>}
      </div>
    </div>
  </section>
}

function Strip({ title, items, controls, wide = false }: {
  title: string; items: Item[]; controls?: React.ReactNode; wide?: boolean
}) {
  const content = useRef<HTMLDivElement>(null)
  const [edges, setEdges] = useState({ start: true, end: false })
  const key = items.map(i => i.film.id).join(',')
  useEffect(() => {
    const el = content.current
    if (!el) return
    el.scrollLeft = 0
    const measure = () => setEdges({ start: el.scrollLeft < 2, end: el.scrollLeft + el.clientWidth >= el.scrollWidth - 2 })
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    el.addEventListener('scroll', measure)
    measure()
    return () => { observer.disconnect(); el.removeEventListener('scroll', measure) }
  }, [key])
  function scroll(direction: number) {
    const el = content.current
    if (el) el.scrollBy({ left: direction * el.clientWidth * .8,
      behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' })
  }
  if (!items.length) return null
  return <section className={'fn-strip' + (wide ? ' fn-wide' : '')} aria-label={title}>
    <div className="fn-strip-title">
      <h2>{title}</h2>{controls}
      {!(edges.start && edges.end) && <div className="fn-shift">
        <button aria-label={'上一页' + title} disabled={edges.start} onClick={() => scroll(-1)}><ChevronLeft size={18} /></button>
        <button aria-label={'下一页' + title} disabled={edges.end} onClick={() => scroll(1)}><ChevronRight size={18} /></button>
      </div>}
    </div>
    <div ref={content} className="fn-rail" data-end={edges.end}>
      {items.map(item => <Card item={item} key={item.film.id} wide={wide} />)}
    </div>
  </section>
}

function Discover({ items, collection, week, switchWeek, busy }: {
  items: Item[]; collection: boolean; week: boolean; switchWeek: (next: boolean) => void; busy: boolean
}) {
  const movies = items.filter(({ film }) => film.kind === 'movie')
  const shows = items.filter(({ film }) => film.kind === 'tv')
  const sort = (rows: Item[]) => collection && week
    ? [...rows].sort((a, b) => b.film.year.localeCompare(a.film.year)) : rows
  const period = <div className="fn-toggle" role="group" aria-label={collection ? '片单排序' : '榜单时间'}>
    <button aria-pressed={!week} disabled={busy} onClick={() => switchWeek(false)}>{collection ? '推荐' : '今日'}</button>
    <button aria-pressed={week} disabled={busy} onClick={() => switchWeek(true)}>{collection ? '按年份' : '本周'}</button>
  </div>
  return <>
    <Spotlight items={items} collection={collection} />
    <Strip title={collection ? '精选电影' : '热门电影'} items={sort(movies)} controls={period} />
    <Strip title={collection ? '精选剧集' : '热门剧集'} wide items={sort(shows)}
      controls={movies.length ? undefined : period} />
  </>
}

const waitingFeed: Feed = { source: 'unavailable', items: [] }

function Browse({ feed = waitingFeed, reload }: { feed?: Feed; reload: () => void }) {
  const loading = feed === waitingFeed
  const collection = feed.source === 'collection'
  const demo = feed.source === 'unconfigured'
  const unavailable = feed.source === 'unavailable'
  const [mode, setMode] = useState<boolean | undefined>(() => preferOnline() || undefined)
  const online = mode ?? (!loading && unavailable)
  const [submitted, setSubmitted] = useState('')
  const [week, setWeek] = useState(false)
  const [weekly, setWeekly] = useState<Film[]>()
  const [loadingWeek, setLoadingWeek] = useState(false)
  const [failedWeek, setFailedWeek] = useState(false)
  async function switchWeek(next: boolean) {
    setFailedWeek(false)
    if (!next || collection || weekly) { setWeek(next); return }
    setLoadingWeek(true)
    try {
      const data = await loadTrending(AbortSignal.timeout(8500), 'week')
      if (data.source !== 'tmdb') throw new Error()
      setWeekly(data.items)
      setWeek(true)
    } catch { setFailedWeek(true) }
    finally { setLoadingWeek(false) }
  }
  const [section, setSection] = useState<Section>(() => new URLSearchParams(location.search).get('section') === 'saved' ? 'saved' : 'all')
  const requests = useRequests(section === 'saved')
  const [query, setQuery] = useState('')
  const [genre, setGenre] = useState('all')
  const storageKey = demo ? 'cinema.demo.saved.v1' : 'cinema.tmdb.saved.v1'
  const [saved, setSaved] = useState(() => readWatchlist(storageKey))
  const [temporary, setTemporary] = useState(false)
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    if (loading) return
    setSaved(readWatchlist(storageKey))
    function sync(event: StorageEvent) {
      if (event.key !== null && event.key !== storageKey) return
      setSaved(readWatchlist(storageKey))
      setGenre('all')
    }
    window.addEventListener('storage', sync)
    return () => window.removeEventListener('storage', sync)
  }, [storageKey, loading])
  const term = query.trim().toLowerCase()
  const searching = !online && feed.source === 'tmdb' && section !== 'saved' && !!term
  const matches = useTitleSearch(searching ? query.trim() : '', section)
  const waiting = searching && matches === undefined
  const pool = matches ?? (section === 'saved' ? saved : unavailable ? waitingFeed.items : week && weekly ? weekly : feed.items)
  const targets = useMemo(() => online ? [] : pool.map(film => target(film)), [online, pool, revision, requests.revision])
  const results = useAvailability(targets)
  const items: Item[] = pool.map((film, i) => {
    const active = saved.some(other => other.id === film.id)
    return { film, collection, online, result: results?.[i], saved: active, requests, toggle() {
      const latest = temporary ? saved : readWatchlist(storageKey)
      const rest = latest.filter(other => other.id !== film.id)
      const next = active ? rest : [film, ...rest]
      setSaved(next)
      if (section === 'saved' && !next.some(row => row.genres.includes(genre))) setGenre('all')
      try {
        localStorage.setItem(storageKey, JSON.stringify(next))
        setTemporary(false)
      } catch { setTemporary(true) }
    } }
  })
  const discover = section === 'all' && !term && !demo && !unavailable
  const direct = online && section !== 'saved' && !!term
  const candidates = items.filter(({ film }) =>
    (section === 'all' || section === 'saved' || section === film.kind) &&
    (matches != null || [film.title, film.original].some(title => title.toLowerCase().includes(term))))
  const genres = Array.from(new Set(candidates.flatMap(({ film }) => film.genres)))
  const visible = candidates.filter(item =>
    (genre === 'all' || item.film.genres.includes(genre)))
  function navigate(next: Section) {
    const url = new URL(location.href)
    if (next === 'saved') url.searchParams.set('section', 'saved')
    else url.searchParams.delete('section')
    history.replaceState(null, '', url)
    setSection(next)
    setQuery('')
    setSubmitted('')
    setGenre('all')
  }
  function chooseMode(next: boolean) {
    setMode(next)
    if (online === next) return
    setSubmitted('')
    setGenre('all')
    if (section === 'saved') navigate('all')
  }

  return <>
    <header className={discover && items.some(i => i.film.backdrop) ? 'fn-overlay' : ''}>
      <div className="wrap bar">
        <button className="brand" aria-label="家庭影视墙" onClick={() => navigate('all')}>
          <svg viewBox="0 0 40 34" aria-hidden="true" fill="currentColor">
            <path d="M7 5Q7.6 2 11 2H16L9 32H5Q1 32 2 28Z" />
            <path d="M19 3Q19.7 0 23 2L38 14Q41 17 37 20L16 32Q11 34 12 30Z" />
          </svg><span>影视墙</span>
        </button>
        <nav aria-label="影视分类">
          {(Object.keys(sections) as Section[]).map(key =>
            <button key={key} aria-current={section === key ? 'page' : undefined}
              onClick={() => navigate(key)}>{sections[key]}</button>)}
        </nav>
        <ModeSwitch online={online} choose={chooseMode} persist />
        <TextField.Root className="film-search" type="search" radius="full" size="3" variant="soft"
          aria-label="搜索片名" placeholder={section === 'saved' ? '在想看中搜索' : online ? '搜索在线片源' : collection ? '搜索精选片名' : '搜索片名'}
          enterKeyHint="search" maxLength={120} value={query}
          onChange={event => { setQuery(event.target.value); setSubmitted(''); setGenre('all') }}
          onKeyDown={event => {
            if (event.key === 'Escape') navigate(section)
            if (direct && event.key === 'Enter' && !event.nativeEvent.isComposing) setSubmitted(query.trim())
          }}>
          <TextField.Slot><Search size={17} /></TextField.Slot>
          {query && <TextField.Slot side="right"><IconButton aria-label="清空搜索" size="1" variant="ghost"
            onClick={() => navigate(section)}><X size={16} /></IconButton></TextField.Slot>}
        </TextField.Root>
        {!family && <a className="home" href="/setup" aria-label="影院设置" title="影院设置"><Settings size={18} /></a>}
      </div>
    </header>
    <main>
      {!loading && !online && <Arrivals requests={requests} view={() => { navigate('saved'); window.scrollTo(0, 0) }} />}
      {direct ? <section className="wrap fo-search" aria-label="在线搜索">
        <h2>{query.trim()}</h2>
        {submitted ? <OnlineResults key={submitted} film={{ title: submitted }} fallback={() => chooseMode(false)} />
          : <Button radius="full" onClick={() => setSubmitted(query.trim())}><Search size={16} />搜索在线片源</Button>}
      </section> : loading ? <div className="loading" role="status"><Spinner />正在载入影视墙</div>
      : unavailable && section !== 'saved' ? <div className="loading" role="status">
        {online ? '影视墙暂时无法载入，可直接搜索在线片源。' : '暂时无法载入影视墙'}
        <Button onClick={reload}><RefreshCw size={14} />重新加载</Button>
      </div> : <>
      {discover && <>
        <Discover key={week ? 'week' : 'day'} items={items} collection={collection} week={week}
          switchWeek={switchWeek} busy={loadingWeek} />
        {(failedWeek || feed.offline) && <p className="fn-network" role="status">{failedWeek ? '本周趋势暂不可用' : '热榜暂不可用，先看看精选片单'}
          <button onClick={reload}>重新加载</button></p>}
      </>}
      {section === 'saved' && <FamilyList requests={requests} films={feed.items} term={term}
        preview={card => <ReadyPreview card={card} />} />}
      {!discover && <section className="wrap shelf" aria-labelledby="shelf-title">
        <div className="shelf-header">
          <h2 id="shelf-title">{section === 'saved' ? '本机收藏' : term ? '搜索结果'
            : section === 'all' ? '示例片目' : sections[section]}</h2>
          <span className="source-note">{demo ? '模拟片库' : collection ? '精选' : 'TMDB'}</span>
          {!online && !requests.wallOnly && <IconButton aria-label="刷新片库" title="刷新片库" ml="auto" radius="full" color="gray" variant="soft"
            disabled={waiting || !pool.length || !results} onClick={() => setRevision(r => r + 1)}><RefreshCw size={16} /></IconButton>}
          {!waiting && genres.length > 0 && <Select.Root value={genre} onValueChange={setGenre} size="2">
            <Select.Trigger ml="auto" className="genre" aria-label="筛选类型" radius="full" variant="soft">
              <ListFilter size={16} />{genre === 'all' ? '全部类型' : genre}
            </Select.Trigger>
            <Select.Content>
              <Select.Item value="all">全部类型</Select.Item>
              {genres.map(g => <Select.Item key={g} value={g}>{g}</Select.Item>)}
            </Select.Content>
          </Select.Root>}
        </div>
        {temporary && <p role="status" className="warning">浏览器存储不可用，本机收藏仅本次有效。</p>}
        {matches === null && <p role="status" className="warning">暂时无法搜索 TMDB，当前仅显示热榜内的匹配。</p>}
        {waiting ? <div className="loading" role="status"><Spinner />正在搜索 TMDB</div>
          : visible.length ? <div className="films">
            {visible.map(item => <Card key={item.film.id} item={item} />)}
          </div> : <div className="empty" role="status">
            <p>{section === 'saved' && !saved.length ? '还没有本机收藏' : '当前列表里没有匹配的影片'}</p>
            <Button variant="soft" radius="full" onClick={() => navigate(section === 'saved' && !saved.length ? 'all' : section)}>
              <ArrowLeft size={15} />{section === 'saved' && !saved.length ? '去发现' : '清除筛选'}
            </Button>
          </div>}
      </section>}
      </>}
    </main>
    <footer className="wrap">
      <span>{demo ? '示例影片与评分均为虚构' : '影视资料与图片来自 TMDB'}</span>
      <Dialog.Root>
        <Dialog.Trigger><button>关于与数据来源</button></Dialog.Trigger>
        <Dialog.Content maxWidth="440px">
          <Dialog.Title>关于影视墙</Dialog.Title>
          <Dialog.Description>{demo ? '当前使用原创示例影片。' : collection ? '当前为精选片单。' : '热榜与片名搜索由 TMDB 提供。'}
            在线观影使用管理员配置的片源，浏览器直接播放，不会自动订阅。
            {requests.live ? '收录状态来自已连接的飞牛影视。' : requests.wallOnly ? '请在常用播放器中观看已保存的影片。' : '收录状态和详情来自飞牛模拟片库。'}
            「想看」会发起家庭订阅，后台持续找片。本机收藏不会自动订阅。</Dialog.Description>
          <a href="https://www.themoviedb.org/" target="_blank" rel="noreferrer"><img className="tmdb-logo" src="/tmdb.svg" width="110" alt="TMDB" /></a>
          <p className="credits" lang="en">This product uses the TMDB API but is not endorsed or certified by TMDB.</p>
          <Dialog.Close><Button mt="4">关闭</Button></Dialog.Close>
        </Dialog.Content>
      </Dialog.Root>
    </footer>
  </>
}

function FnosWall() {
  const [feed, setFeed] = useState<Feed>()
  useEffect(() => {
    if (feed) return
    let active = true
    const controller = new AbortController()
    const timer = window.setTimeout(() => controller.abort(), 8500)
    loadTrending(controller.signal).then(data => {
      if (active) setFeed(data)
    }).catch(() => {
      if (active) setFeed(offlinePreview)
    }).finally(() => clearTimeout(timer))
    return () => { active = false; controller.abort(); clearTimeout(timer) }
  }, [feed])
  return <Theme accentColor="amber" grayColor="sand" radius="large" appearance="dark" className="cinema fn-wall">
    <Browse feed={feed} reload={() => setFeed(undefined)} />
  </Theme>
}

createRoot(document.getElementById('root')!).render(<FnosWall />)
