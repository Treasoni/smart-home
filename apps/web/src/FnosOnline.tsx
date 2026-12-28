import { useCallback, useEffect, useEffectEvent, useRef, useState, type FormEvent } from 'react'
import { Button, IconButton, Spinner } from '@radix-ui/themes'
import { Check, ChevronDown, Cloud, MonitorPlay, Play, RefreshCw, SkipBack, SkipForward, X } from 'lucide-react'
import { admin, Alert, RequestError } from './setup-client'
import type { Film } from './catalog'
import {
  candidate, detect, equivalents, identity, playable, preference, qualityLabel, relative, storePreference,
  type Candidate, type Preference, type Stream, type Track,
} from './onlineSources'
import { CastControls, useCastTarget } from './Cast'
import './fnos-online.css'

type Props = {
  revision: number; saved: (revision: number) => void
  locked: boolean; onBusy: (busy: boolean) => void; reload: () => void
}
type Config = { revision: number; enabled: boolean; count: number }
const endpoint = 'fnos/online'
const family = document.documentElement.hasAttribute('data-cinema-lan')

export function OnlineSettings({ revision, saved, locked, onBusy, reload }: Props) {
  const panel = useRef<HTMLDetailsElement>(null)
  const [open, setOpen] = useState(false)
  const [config, setConfig] = useState<Config>()
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const [notice, setNotice] = useState('')
  const [draft, setDraft] = useState('')
  const [clear, setClear] = useState(false)
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState(0)
  const ready = config?.revision === revision

  useEffect(() => {
    if (location.hash === '#online' && panel.current) {
      panel.current.open = true
      panel.current.scrollIntoView({ block: 'start' })
    }
  }, [])

  function fail(cause: unknown) {
    if (cause instanceof RequestError && cause.status === 401) { reload(); return }
    setConflict(cause instanceof RequestError && cause.status === 409)
    setError(cause instanceof Error ? cause.message : '片源设置暂时不可用，请重新加载。')
  }

  useEffect(() => {
    if (!open || ready) return
    let live = true
    setError(''); setNotice(''); setConflict(false); setClear(false); setDraft('')
    admin<Config>(endpoint).then(data => {
      if (!live) return
      if (data.revision !== revision) throw new RequestError(409, '设置已更新，请重新加载。')
      setConfig(data)
    }).catch(cause => { if (live) fail(cause) })
    return () => { live = false }
  }, [open, ready, revision, retry])

  const urls = draft.split(/\r?\n/).map(url => url.trim()).filter(Boolean)
  async function save(event: FormEvent) {
    event.preventDefault()
    if (!ready || locked || busy || conflict || !clear && !urls.length) return
    setNotice(''); setError('')
    if (!clear && (urls.length > 4 || urls.some(url => !/^https:\/\/\S+$/i.test(url)))) {
      setError('请填写 1 至 4 个 HTTPS 地址，每行一个。')
      return
    }
    setBusy(true); onBusy(true)
    try {
      const result = await admin<Config & { message: string }>(endpoint,
        { revision, enabled: !clear, urls: clear ? [] : urls })
      setConfig(result)
      setDraft(''); setClear(false)
      setNotice(result.message || (result.enabled ? '已保存在线片源。' : '已停用在线片源。'))
      saved(result.revision)
    } catch (cause) { fail(cause) }
    finally { setBusy(false); onBusy(false) }
  }

  return <details className="fw-setting" ref={panel} id="online" onToggle={e => {
    setOpen(e.currentTarget.open)
    if (!e.currentTarget.open) {
      setDraft(''); setClear(false); setError(''); setNotice(''); setConfig(undefined)
    }
  }}>
    <summary><MonitorPlay size={21} />在线观影<small>{config?.enabled ? '已启用 ' + config.count + ' 个片源' : 'TVBox · 无需网盘'}</small>
      <ChevronDown size={17} /></summary>
    {open && <div className="fw-block">
      {!ready && !error && <p role="status"><Spinner /> 正在读取片源设置…</p>}
      {ready && <form onSubmit={save}>
        <fieldset disabled={locked || busy || conflict}>
          <p>在影视墙选「在线观影」，点海报或搜索片名。选择画质后点正片或集数，系统会检测线路，播放失败时尝试同一内容的其他线路。无需网盘、AI 或 TMDB 密钥。</p>
          {config.enabled && <p className="fw-ok"><Check size={17} />已启用 {config.count} 个片源，已保存的地址不会回显。</p>}
          {!clear && <>
            <label className="fo-urls">在线片源地址
              <textarea aria-label="在线片源地址" rows={3} value={draft} autoComplete="off" autoCapitalize="none"
                spellCheck={false} placeholder="https://example.com/tvbox.json"
                onChange={e => { setDraft(e.target.value); setError(''); setNotice('') }} />
            </label>
            <p>粘贴有权使用的 TVBox JSON 订阅或苹果 CMS（MacCMS）JSON 接口地址。每行一个，最多四个，只支持公网 HTTPS。</p>
            {config.enabled && <p>保存会替换当前全部片源，请一起填入要保留的地址。</p>}
            <details className="fw-help">
              <summary>什么片源可以播放？<ChevronDown size={16} /></summary>
              <p>可用片源应支持按片名搜索，并返回允许跨域的 MP4、WebM 或 HLS 直链。订阅中只读取兼容的站点，忽略脚本和插件。浏览器直接连接视频服务，不支持需要登录、专用请求头或外部解析器的线路。</p>
            </details>
          </>}
          {config.enabled && <label className="fs-check"><input type="checkbox" checked={clear} onChange={e => {
            setClear(e.target.checked); setDraft(''); setError(''); setNotice('')
          }} />停用并清除全部在线片源，保留网盘设置</label>}
          <Button radius="full" type="submit" className="commit" disabled={!clear && !urls.length}>
            {busy && <Spinner />}{clear ? '确认清除片源' : config.enabled ? '验证并替换全部片源' : '验证并保存片源'}
          </Button>
        </fieldset>
      </form>}
      {notice && <p className="fw-ok" role="status">{notice}</p>}
      {error && <Alert message={error} />}
      {(conflict || error && !ready) && <Button variant="soft" radius="full" onClick={() => {
        if (conflict) reload()
        else setRetry(n => n + 1)
      }}>重新加载设置</Button>}
    </div>}
  </details>
}

const key = 'cinema.fnos.mode'
export function preferOnline() {
  try { return localStorage.getItem(key) === 'online' } catch { return false }
}

export function ModeSwitch({ online, choose, persist = false }: {
  online: boolean; choose: (online: boolean) => void; persist?: boolean
}) {
  function select(next: boolean) {
    if (persist) {
      try { localStorage.setItem(key, next ? 'online' : 'drive') } catch { /* Use this tab only. */ }
    }
    choose(next)
  }
  return <div className="fo-mode" role="group" aria-label="观影方式">
    <button type="button" aria-pressed={online} onClick={() => select(true)}><MonitorPlay size={16} />在线观影</button>
    <button type="button" aria-pressed={!online} onClick={() => select(false)}><Cloud size={16} />网盘观影</button>
  </div>
}

type Result = { status: 'found' | 'unconfigured' | 'empty' | 'error'; items: Stream[] }
type Title = Pick<Film, 'title'> & Partial<Pick<Film, 'id' | 'year' | 'original' | 'kind'>>

type Progress = { group: string; id: string; seconds: number; done: boolean }
const historyKey = 'cinema.fnos.progress.v1'

// Persist fixed-length identifiers and playback state only. URLs often contain
// short-lived access tokens, and search text and CMS labels can also be private.
async function identifier(fields: unknown[]) {
  try {
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(fields)))
    return Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2, '0')).join('')
  } catch { return '' }
}

function readHistory(): Progress[] {
  try {
    const rows = JSON.parse(localStorage.getItem(historyKey) || '[]')
    const valid = (id: unknown) => typeof id === 'string' && /^[0-9a-f]{64}$/.test(id)
    return rows.slice(0, 100).filter((row: Progress) => row && valid(row.group) && valid(row.id)
      && Number.isSafeInteger(row.seconds) && row.seconds >= 0 && row.seconds <= 604800 && typeof row.done === 'boolean')
      .map(({ group, id, seconds, done }: Progress) => ({ group, id, seconds, done }))
  } catch { return [] }
}

function clock(seconds: number) {
  const pad = (n: number) => String(n).padStart(2, '0')
  return (seconds >= 3600 ? Math.floor(seconds / 3600) + ':' : '') + pad(Math.floor(seconds / 60) % 60) + ':' + pad(seconds % 60)
}

type Selection = { stream: Track; start: number }
type VideoProps = Selection & {
  cast: ReturnType<typeof useCastTarget>
  close: () => void; save: (id: string, seconds: number, done: boolean) => void
  position: React.RefObject<number>; previous?: () => void; next?: () => void
  height: number; failed: () => void; retry: () => void; tryAnother: boolean
}

function Video({ stream, start, close, save, position, previous, next, height, failed, retry, tryAnother, cast }: VideoProps) {
  const onTV = !!cast.target
  const handedOff = useRef(false)
  const ref = useRef<HTMLVideoElement>(null)
  const reportFailure = useEffectEvent(failed)
  const [blocked, setBlocked] = useState(false)
  const [finished, setFinished] = useState(false)
  const [missed, setMissed] = useState(false)
  const [error, setError] = useState(false)
  useEffect(() => { position.current = start }, [start, position])
  useEffect(() => {
    if (onTV) {
      handedOff.current = true
      setMissed(false)
      setFinished(false)
      setBlocked(false)
      setError(false)
      return
    }
    let active = true
    let started = false
    let stopped = false
    let needsTap = handedOff.current
    let timer = 0
    let last = -1
    let release: (() => void) | undefined
    const video = ref.current!
    let target = position.current
    video.scrollIntoView({ block: 'nearest' })
    function seek() {
      if (target > 0 && target < video.duration && Number.isFinite(video.duration)) {
        try { video.currentTime = target } catch { if (tryAnother) fail() }
      } else if (tryAnother && target > 0 && video.duration > 0 && video.duration <= target) {
        fail()
      }
    }
    function remember(force: boolean) {
      if (!started || stopped || video.error || video.ended || !Number.isFinite(video.currentTime)) return
      // Some direct links ignore range requests. Don't overwrite a good
      // checkpoint with the opening seconds of a failed seek.
      if (target && video.currentTime + 2 < target) return
      if (target) { target = 0; setMissed(false) }
      position.current = Math.floor(video.currentTime)
      if (last !== position.current && (force || Math.abs(position.current - last) >= 5)) {
        last = position.current
        save(stream.id, last, false)
      }
    }
    const checkpoint = () => remember(true)
    const progress = () => remember(false)
    function pause() {
      unwatch()
      checkpoint()
    }
    function play() {
      if (stopped) return
      needsTap = false
      started = true
      unwatch()
      setMissed(target > video.currentTime + 2)
      setBlocked(false); setFinished(false)
      checkpoint()
    }
    function end() {
      unwatch()
      if (!started || stopped || target > video.currentTime + 2) return
      started = false
      target = 0
      position.current = 0
      last = -1
      save(stream.id, 0, true)
      setMissed(false)
      setFinished(true)
    }
    function fail() {
      if (!active || stopped || video.ended) return
      stopped = true
      clearTimeout(timer)
      video.pause()
      setError(true)
      if (!needsTap) reportFailure()
    }
    // The media element can emit many stalled events for one outage. Keep the
    // first deadline and check for real progress before giving up on a line.
    function watch() {
      if (timer || stopped || needsTap || video.ended || document.hidden) return
      const time = video.currentTime
      timer = window.setTimeout(() => {
        timer = 0
        if (!active || stopped || needsTap || document.hidden || video.ended || (started && video.paused)) return
        if (video.currentTime > time + 0.1) {
          if (video.readyState < HTMLMediaElement.HAVE_FUTURE_DATA) watch()
        } else fail()
      }, 12000)
    }
    function unwatch() { clearTimeout(timer); timer = 0 }
    function visibility() {
      if (document.hidden) unwatch()
      else if (!started || !video.paused) watch()
    }
    function blockedPlay() {
      needsTap = true
      unwatch()
      setBlocked(true)
    }
    watch()
    document.addEventListener('visibilitychange', visibility)
    video.addEventListener('waiting', watch)
    video.addEventListener('stalled', watch)
    video.addEventListener('loadedmetadata', seek)
    video.addEventListener('playing', play)
    video.addEventListener('pause', pause)
    video.addEventListener('seeked', checkpoint)
    video.addEventListener('timeupdate', progress)
    video.addEventListener('ended', end)
    window.addEventListener('pagehide', checkpoint)
    void import('./Playback').then(({ playMedia }) => {
      if (active && !stopped) release = playMedia(video, stream.url, fail, blockedPlay, height, !handedOff.current)
    }).catch(fail)
    return () => {
      active = false
      checkpoint()
      unwatch()
      document.removeEventListener('visibilitychange', visibility)
      video.removeEventListener('waiting', watch)
      video.removeEventListener('stalled', watch)
      video.removeEventListener('loadedmetadata', seek)
      video.removeEventListener('playing', play)
      video.removeEventListener('pause', pause)
      video.removeEventListener('seeked', checkpoint)
      video.removeEventListener('timeupdate', progress)
      video.removeEventListener('ended', end)
      window.removeEventListener('pagehide', checkpoint)
      release?.()
    }
  }, [stream, start, height, position, save, tryAnother, onTV])
  return <div className="fo-playing">
    <div><strong>{stream.label}</strong>
      <IconButton variant="soft" color="gray" radius="full" aria-label="关闭播放器" onClick={close}><X size={16} /></IconButton>
    </div>
    <video aria-label={stream.label} hidden={onTV} ref={ref} playsInline controls crossOrigin="anonymous" />
    <CastControls cast={cast} video={ref} stream={stream} start={start} position={position} failed={failed}
      progress={(seconds, done) => {
        position.current = seconds
        setFinished(done)
        save(stream.id, seconds, done)
      }} />
    {missed && !error && <p role="status">这条线路未能跳到上次的位置，已保留原进度。</p>}
    {error ? <div role="alert">此线路暂时无法播放。请切换线路，或检查片源是否允许跨域播放。
      <Button radius="full" size="1" variant="soft" onClick={retry}>
        重试播放
      </Button></div> : blocked && <p role="status">请点击视频中的播放按钮。</p>}
    {(previous || next || finished) && <div className="fo-skip">
      {previous && <Button radius="full" variant="soft" color="gray" onClick={previous}><SkipBack size={15} />上一集</Button>}
      {finished && <span role="status">已播完</span>}
      {next && <Button radius="full" variant={finished ? 'solid' : 'soft'} onClick={next}>下一集<SkipForward size={15} /></Button>}
    </div>}
  </div>
}

type Queue = { remaining: Candidate[]; start: number; minimum: number; switched: boolean; generation: number }

function Choices({ items, group }: { items: Track[]; group: string }) {
  const cast = useCastTarget()
  const [records, setRecords] = useState(() => readHistory().filter(row => row.group === group))
  const [temporary, setTemporary] = useState(false)
  const [manual, setManual] = useState(false)
  const [pinned, setPinned] = useState(false)
  const [preferred, setPreferred] = useState(() => preference())
  const [checking, setChecking] = useState(false)
  const [queue, setQueue] = useState<Queue>()
  const [tested, setTested] = useState<Candidate[]>([])
  const request = useRef<AbortController | null>(null)
  const generation = useRef(0)
  useEffect(() => () => request.current?.abort(), [])
  const last = records.find(row => items.some(item => item.id === row.id))
  const recent = last && items.find(item => item.id === last.id)
  const [source, setSource] = useState(recent?.provider ?? items[0].provider)
  const position = useRef(0)
  const providers = [...new Set(items.map(item => item.provider))]
  const rows = items.filter(item => item.provider === source)
  const compact = rows.length > 1 && rows.every(row => row.part && row.part.series === rows[0].part?.series)
    && new Set(rows.map(row => row.part?.number)).size === rows.length
  const sorted = compact ? [...rows].sort((a, b) => a.part!.number - b.part!.number) : rows
  const first = queue?.remaining[0]
  const offering = first && queue && first.height < queue.minimum
  const current = first?.stream
  function adjacent(offset: number) {
    if (!current?.part) return
    const local = relative(rows, current, offset)
    if (local || pinned) return local
    // A backup may contain only this episode. Keep navigation to neighbours
    // available via lines on which the current episode is also unambiguous.
    for (const other of equivalents(items, current).slice(1)) {
      const adjacent = relative(items.filter(row => row.provider === other.provider), other, offset)
      if (adjacent) return adjacent
    }
  }
  const previous = adjacent(-1)
  const next = adjacent(1)
  const save = useCallback((id: string, seconds: number, done: boolean) => {
    if (!group || !id || !Number.isSafeInteger(seconds) || seconds < 0 || seconds > 604800) {
      setTemporary(true); return
    }
    const other = readHistory().filter(row => row.group !== group || row.id !== id)
    const updated = [{ group, id, seconds, done }, ...other].slice(0, 100)
    setRecords(updated.filter(row => row.group === group))
    try { localStorage.setItem(historyKey, JSON.stringify(updated)) } catch { setTemporary(true) }
  }, [group])

  function clear() {
    try {
      const other = readHistory().filter(row => row.group !== group)
      if (other.length) localStorage.setItem(historyKey, JSON.stringify(other))
      else localStorage.removeItem(historyKey)
      setRecords([])
    } catch { setTemporary(true) }
  }

  function stop() {
    cast.setTarget(null)
    reset()
  }

  function reset() {
    request.current?.abort()
    setQueue(undefined)
    setChecking(false)
    setTested([])
  }

  async function play(stream: Track, start?: number, manualLine = pinned, quality = preferred) {
    reset()
    setManual(false)
    setPinned(manualLine)
    setSource(stream.provider)
    const tracks = equivalents(items, stream)
    const resume = start ?? records.find(row => tracks.some(item => item.id && item.id === row.id))?.seconds ?? 0
    const controller = request.current = new AbortController()
    const run = ++generation.current
    let options: Candidate[]
    if (manualLine || tracks.length === 1 && !quality) {
      // A single line can be checked by the player itself. A manual selection
      // always means this particular line, regardless of the stored preference.
      options = [candidate(stream)]
    } else {
      setChecking(true)
      try {
        options = await detect(tracks, quality, controller.signal)
      } catch {
        options = tracks.slice(0, 8).map(candidate)
      }
      if (controller.signal.aborted) return
      setChecking(false)
      setTested(options)
    }
    const remaining = options.filter(row => row.status !== 'failed')
    if (remaining.length) setSource(remaining[0].stream.provider)
    else cast.setTarget(null)
    setQueue({ remaining, start: resume, minimum: manualLine ? 0 : quality, switched: false, generation: run })
  }

  function fail() {
    if (!queue || !current || request.current?.signal.aborted) return
    setTested(old => [...old.filter(row => row.stream !== current), { ...candidate(current), status: 'failed' }])
    const remaining = queue.remaining.slice(1)
    if (!remaining.length) return // Keep the failed player and its retry controls.
    setSource(remaining[0].stream.provider)
    setQueue({ ...queue, remaining, start: position.current, switched: true })
  }

  function changeLine(provider: string) {
    const resume = offering ? queue?.start : position.current
    setSource(provider)
    setPinned(true)
    if (!current) return stop()
    const same = equivalents(items, current).find(row => row.provider === provider)
    if (same) void play(same, resume, true)
    else { stop(); setManual(true) }
  }

  function automatic(value: Preference) {
    setPinned(false)
    setManual(false)
    if (current) void play(current, offering ? queue?.start : position.current, false, value)
    else stop()
  }

  function describe(provider: string) {
    const test = tested.find(row => row.stream.provider === provider)
    if (test?.status === 'failed') return provider + ' · 不可用'
    const height = test?.height ?? items.find(row => row.provider === provider)?.quality
    return height ? provider + ' · ' + qualityLabel(height) : provider
  }

  return <>
    <div className="fo-toolbar fo-preference">
      <div>
        <strong>{pinned ? '手动选源' : '智能选源'}</strong>
        {pinned ? <Button radius="full" variant="soft" size="1" onClick={() => automatic(preferred)}>恢复智能选源</Button>
          : <span>{providers.length} 条线路</span>}
      </div>
      <label>优先画质
        <select aria-label="优先画质" value={preferred || 'auto'} onChange={e => {
          const value = preference(e.target.value)
          setPreferred(value)
          storePreference(value)
          automatic(value)
        }}>
          <option value="auto">自动</option>
          <option value="2160">4K</option>
          <option value="1080">1080p</option>
          <option value="720">720p</option>
        </select>
      </label>
    </div>
    {checking && <div className="fo-toolbar" role="status">
      <span><Spinner /> 正在检测可播放的线路…</span>
      <Button radius="full" size="1" variant="ghost" onClick={stop}>取消检测</Button>
    </div>}
    {queue && !first && <div className="fo-toolbar fo-offer" role="alert">
      <span>检测到的线路均无法播放。可以重试或手动选择线路。</span>
      <Button radius="full" size="1" onClick={() => play(tested[0].stream, queue.start)}>重新检测</Button>
    </div>}
    {queue && first && (offering ? <div className="fo-toolbar fo-offer" role="status">
      <span>暂无可用的 {qualityLabel(queue.minimum)} 或更高画质线路。
        {first.height ? '可改用 ' + qualityLabel(first.height) + '。' : '备选线路未标明画质。'}
        {queue.start > 0 && '将从 ' + clock(queue.start) + ' 继续。'}</span>
      <Button radius="full" onClick={() => setQueue({ ...queue, minimum: first.height })}>使用备选画质</Button>
      <Button radius="full" variant="ghost" onClick={stop}>暂不播放</Button>
    </div> : <>
      {!pinned && !tested.some(row => row.stream === current && row.status === 'failed') && <span className="fo-selected" role="status">
        {queue.switched ? '已自动换源' : '已选'} · {first.stream.provider}
        {first.height > 0 && ' · ' + qualityLabel(first.height)}
        {queue.switched && queue.start > 0 && ' · 从 ' + clock(queue.start) + ' 继续'}
      </span>}
      <Video cast={cast} key={queue.generation + ':' + queue.remaining.length} stream={first.stream} start={queue.start}
        height={first.height} close={stop} tryAnother={queue.switched && queue.remaining.length > 1}
        save={save} failed={fail} retry={() => play(first.stream, position.current)}
        position={position} previous={previous && (() => play(previous))} next={next && (() => play(next))} />
    </>)}
    {!queue && !checking && records.length > 0 && <div className="fo-toolbar fo-resume">
      {recent && last && !last.done && last.seconds > 0 && !manual && recent.provider === source
        ? <Button radius="full" onClick={() => play(recent)}><Play size={15} fill="currentColor" />
          <span>继续观看 · {recent.label} · {clock(last.seconds)}</span></Button>
        : <span>{last?.done && recent?.provider === source ? '上次已播完' : '本机有观看记录'}</span>}
      <Button radius="full" color="gray" variant="ghost" onClick={clear}>清除进度</Button>
    </div>}
    {manual && <p role="status">新线路没有唯一匹配的内容，请手动选择。</p>}
    {temporary && <p role="status">浏览器无法保存观看进度。</p>}
    <div className="fo-toolbar">
      <strong>{compact ? rows[0].label.slice(0, rows[0].label.lastIndexOf(' · ')) : rows.length > 1 ? '选择播放内容' : '播放线路'}</strong>
      {providers.length > 1
        ? <select value={source} aria-label="播放线路" onChange={e => changeLine(e.target.value)}>
          {providers.map(name => <option key={name} value={name}>{describe(name)}</option>)}</select>
        : <span>{source}</span>}
    </div>
    <div className="fo-episodes" data-compact={compact} data-single={rows.length === 1}>
      {sorted.map((item, index) => <button key={index} type="button" aria-label={'播放 ' + item.label}
        aria-pressed={current === item} onClick={() => { if (current !== item) play(item) }}>
        {(!compact || current === item) && <Play size={15} fill="currentColor" />}
        <span>{compact ? item.label.slice(item.label.lastIndexOf(' · ') + 3) : item.label}</span>
      </button>)}
    </div>
  </>
}

export function OnlineResults({ film, fallback }: { film: Title; fallback?: () => void }) {
  const { title, original, year, kind, id } = film
  const [retry, setRetry] = useState(0)
  const [data, setData] = useState<{ status: Result['status']; items: Track[]; group: string }>()
  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => controller.abort(), 20000)
    let active = true
    setData(undefined)
    async function load() {
      const response = await fetch('/api/cinema/online', {
        method: 'POST', cache: 'no-store', redirect: 'error', signal: controller.signal,
        headers: { 'Content-Type': 'application/json', 'X-Cinema-Action': 'online' },
        body: JSON.stringify({ title, original, year, kind }),
      })
      if (!response.ok) throw new Error()
      const result: Result = await response.json()
      if (!Array.isArray(result?.items) || !['found', 'empty', 'unconfigured', 'error'].includes(result.status)) throw new Error()
      const group = await identifier(id ? [id] : [title, original, year, kind])
      const rows = result.items.filter(playable).slice(0, 800)
      const counts = new Map<string, number>()
      const key = (row: Stream) => JSON.stringify([row.provider, row.label])
      for (const row of rows) counts.set(key(row), (counts.get(key(row)) ?? 0) + 1)
      const items = await Promise.all(rows.map(async row => {
        const uniqueLabel = counts.get(key(row)) === 1
        const stream = { label: row.label, provider: row.provider, url: row.url, quality: row.quality }
        return { ...stream, ...identity(row.label, kind), id: uniqueLabel ? await identifier([row.provider, row.label]) : '' }
      }))
      if (active) setData({ status: result.status, items, group })
    }
    void load().catch(() => { if (active) setData({ status: 'error', items: [], group: '' }) })
      .finally(() => clearTimeout(timer))
    return () => { active = false; clearTimeout(timer); controller.abort() }
  }, [title, original, year, kind, id, retry])

  return <section className="fo-results" aria-label="在线片源">
    {!data ? <p role="status"><Spinner /> 正在查找在线片源…</p>
      : data.status === 'found' && data.items.length ? <Choices items={data.items} group={data.group} />
        : <>
          <p role="status">{data.status === 'unconfigured'
            ? family ? '还没有在线片源，请联系管理员添加。' : '请先在影院设置中添加在线片源。'
            : data.status === 'error' ? '暂时无法连接在线片源，请稍后重试。'
              : data.status === 'empty' ? '暂未找到这部影片，试试其他片名。' : '没有浏览器可以直接播放的 HTTPS 片源。'}</p>
          <div className="fo-actions">
            {!family && data.status === 'unconfigured' && <Button asChild radius="full">
              <a href="/setup#online">设置在线片源</a>
            </Button>}
            <Button radius="full" variant="soft" onClick={() => setRetry(n => n + 1)}><RefreshCw size={15} />重新查找</Button>
            {fallback && <Button radius="full" variant="soft" onClick={fallback}><Cloud size={16} />改用网盘观影</Button>}
          </div>
        </>}
  </section>
}
