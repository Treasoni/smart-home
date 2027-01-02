import { useCallback, useEffect, useEffectEvent, useRef, useState, type FormEvent } from 'react'
import { Button, IconButton, Spinner } from '@radix-ui/themes'
import { Check, ChevronDown, Cloud, MonitorPlay, Play, RefreshCw, SkipBack, SkipForward, X } from 'lucide-react'
import { admin, Alert, Input, RequestError } from './setup-client'
import type { Film } from './catalog'
import { cinemaPath, isCinemaSetup } from './cinemaRoutes'
import {
  candidate, detect, equivalents, identity, playable, preference, qualityLabel, relative, storePreference,
  type Candidate, type Preference, type Stream, type Track,
} from './onlineSources'
import { isRelay } from './onlineProbe'
import { CastControls, useCastTarget } from './Cast'
import './fnos-online.css'

type Props = {
  revision: number; saved: (revision: number) => void
  locked: boolean; onBusy: (busy: boolean) => void; reload: () => void
}
type Config = { revision: number; enabled: boolean; count: number; modes?: { http: boolean; dns: boolean }[] }
type Preview = {
  ticket: string
  reports: { line: number; count: number; notes: string[] }[]
  options: { line: number; label: string; replace?: number }[]
}
const endpoint = 'fnos/online'
const family = document.documentElement.hasAttribute('data-cinema-lan')

function Trial() {
  const [title, setTitle] = useState('')
  const [trial, setTrial] = useState('')
  const [started, setStarted] = useState(false)
  return <>
    <form className="fo-trial" onSubmit={e => {
      e.preventDefault()
      setStarted(false); setTrial(title.trim())
    }}>
      <Input field={{ key: 'fo-title', label: '试播片名或频道名', max: 300, example: '输入片名，或输入“直播”浏览频道' }}
        value={title} change={value => { setTitle(value); setTrial('') }} />
      {trial
        ? <Button type="button" radius="full" onClick={() => setTrial('')}>结束试播</Button>
        : <Button type="submit" radius="full" variant="soft" disabled={!title.trim()}>在本机试播</Button>}
    </form>
    {trial && <div className="fo-test" onTimeUpdateCapture={e => {
      const video = e.target
      if (video instanceof HTMLVideoElement && !video.paused && !video.error &&
          video.currentTime > 0 && video.videoWidth && video.readyState >= 2) setStarted(true)
    }} onEmptiedCapture={() => setStarted(false)} onErrorCapture={() => setStarted(false)}>
      {started && <p role="status"><Check size={16} /> 本机已播放出画面</p>}
      <OnlineResults film={{ title: trial }} />
    </div>}
  </>
}

const slots = (n: number) => Array.from({ length: n }, (_, i) => i)
const toggleSlot = (indexes: number[], index: number) =>
  indexes.includes(index) ? indexes.filter(i => i !== index) : [...indexes, index]

function isSourceLine(line: string) {
  const text = line.trim()
  return !!text && !text.startsWith('#') && !/^[“”"']?(?:单仓|多仓)\s*[:：]?[“”"']?$/.test(text)
}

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
  const [preview, setPreview] = useState<Preview>()
  const [selected, setSelected] = useState<number[]>([])
  const [keep, setKeep] = useState<number[]>([])
  const [publicDns, setPublicDns] = useState(false)
  const [httpMode, setHttpMode] = useState<'upgrade' | 'original'>('upgrade')
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const checkVersion = useRef(0)
  const ready = config?.revision === revision
  const replacing = selected.map(i => preview?.options[i]?.replace)
  const total = selected.length + keep.filter(i => !replacing.includes(i)).length
  const dnsHint = preview?.reports.some(r => r.notes.some(note => note.includes('代理虚拟地址')))

  function resetCheck() {
    checkVersion.current++
    setError(''); setNotice(''); setPreview(undefined); setSelected([])
  }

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
    resetCheck(); setConflict(false); setClear(false); setDraft(''); setHttpMode('upgrade'); setPublicDns(false)
    admin<Config>(endpoint).then(data => {
      if (!live) return
      if (data.revision !== revision) throw new RequestError(409, '设置已更新，请重新加载。')
      setConfig(data); setKeep(slots(data.count))
    }).catch(cause => { if (live) fail(cause) })
    return () => { live = false }
  }, [open, ready, revision, retry])

  const urls = draft.split(/\r?\n/)
  const lines = urls.filter(isSourceLine).length

  async function check() {
    if (!ready || locked || busy || conflict || !lines) return
    resetCheck()
    if (lines > 32 || urls.length > 64) {
      setError('一次最多检查 32 条地址，含标题、注释和空行不超过 64 行。请分批粘贴。')
      return
    }
    if (urls.some(line => line.length > 4096)) {
      setError('每行最多 4096 个字符，请检查是否将多个地址粘贴到了同一行。')
      return
    }
    const version = checkVersion.current
    setBusy(true); onBusy(true)
    try {
      const result = await admin<Preview>(endpoint + '/preview', {
        revision, urls, upgrade: httpMode === 'upgrade', ...(httpMode === 'original' && { allow_http: true }),
        ...(publicDns && { public_dns: true }),
      })
      // Closing the panel discards its consent and any outstanding preview.
      if (version !== checkVersion.current) return
      setPreview(result)
      setSelected(slots(result.options.length).filter(i => result.options[i].replace === undefined).slice(0, 4 - keep.length))
    } catch (cause) { if (version === checkVersion.current) fail(cause) }
    finally { setBusy(false); onBusy(false) }
  }

  async function save(event: FormEvent) {
    event.preventDefault()
    if (!ready || locked || busy || conflict) return
    if (!clear && lines && !preview?.ticket) return check()
    if (!clear && (!total || total > 4 || lines && !selected.length)) return
    setNotice(''); setError('')
    setBusy(true); onBusy(true)
    try {
      const result = await admin<Config & { message: string }>(endpoint,
        { revision, enabled: !clear, urls: [], ...(!clear && { ticket: preview?.ticket, selected, keep }) })
      setConfig(result); setKeep(slots(result.count))
      resetCheck(); setDraft(''); setClear(false); setHttpMode('upgrade'); setPublicDns(false); setAdvancedOpen(false)
      setNotice(result.message || (result.enabled ? '已保存在线片源。' : '已停用在线片源。'))
      saved(result.revision)
    } catch (cause) {
      fail(cause)
      if (cause instanceof RequestError && cause.status === 422) { setPreview(undefined); setSelected([]) }
    }
    finally { setBusy(false); onBusy(false) }
  }

  return <details className="fw-setting" ref={panel} id="online" onToggle={e => {
    setOpen(e.currentTarget.open)
    if (!e.currentTarget.open) {
      setDraft(''); setClear(false); resetCheck(); setConfig(undefined); setHttpMode('upgrade'); setPublicDns(false); setAdvancedOpen(false)
    }
  }}>
    <summary><MonitorPlay size={21} />在线观影<small>{config?.enabled ? '已启用 ' + config.count + ' 个片源' : 'TVBox · 无需网盘'}</small>
      <ChevronDown size={17} /></summary>
    {open && <div className="fw-block">
      {!ready && !error && <p role="status"><Spinner /> 正在读取片源设置…</p>}
      {ready && <form onSubmit={save}>
        <fieldset disabled={locked || busy || conflict}>
          {config.enabled && <p className="fw-ok"><Check size={17} />已启用 {config.count} 个片源</p>}
          {!clear && <>
            <label className="fo-urls">在线片源地址
              <textarea aria-label="在线片源地址" rows={3} value={draft} autoComplete="off" autoCapitalize="none"
                spellCheck={false} placeholder="https://example.com/tvbox.json"
                onChange={e => { setDraft(e.target.value); resetCheck() }} />
            </label>
            <p>粘贴有权使用的 TVBox 单仓、多仓、采集接口或直播清单。每行一个地址，最多检查 32 条，可保留「单仓」「多仓」标题和 # 说明。最多保存 4 个站点。</p>
            <details className="fw-help" open={advancedOpen || httpMode === 'original' || publicDns || dnsHint}
              onToggle={e => setAdvancedOpen(e.currentTarget.open)}>
              <summary>高级网络选项<ChevronDown size={16} /></summary>
              <p>HTTP 地址默认先检查同路径的 HTTPS。只有确认来源可信、且确实不支持 HTTPS 时，才启用原址 HTTP。</p>
              <label className="fs-check"><input type="checkbox" checked={httpMode === 'original'}
                onChange={e => { setHttpMode(e.target.checked ? 'original' : 'upgrade'); resetCheck() }} />
                允许按原址读取 HTTP</label>
              {httpMode === 'original' && <p role="status">本次保存的站点可通过 HTTP 读取订阅、搜片和播放。影视墙会中转 HTTP 视频。HTTP 明文传输，搜索词、结果和视频可能被他人看到或篡改。请勿使用带账号、密码或令牌的地址。</p>}
              <label className="fs-check"><input type="checkbox" checked={publicDns}
                onChange={e => { setPublicDns(e.target.checked); resetCheck() }} />
                启用备用 DNS，遇到代理虚拟地址时让 Cloudflare 解析域名</label>
              <p>备用 DNS 只处理代理虚拟地址，不会放行家庭内网或其他非公网地址。</p>
              {config.enabled && <p>修改已有站点的授权时，重新粘贴订阅并检查，勾选要更新的在线源再保存。</p>}
            </details>
            {config.enabled && <div className="fo-options">
              <strong>保留已有片源</strong>
              {slots(config.count).map(i => <label className="fs-check" key={i}>
                <input type="checkbox" checked={replacing.includes(i) || keep.includes(i)} disabled={replacing.includes(i) || total >= 4 && !keep.includes(i)}
                  onChange={() => setKeep(toggleSlot(keep, i))} />
                在线源 {i + 1}{replacing.includes(i) ? ' · 将更新授权' : <>
                  {config.modes?.[i]?.http && ' · HTTP'}{config.modes?.[i]?.dns && ' · 备用 DNS'}</>}
              </label>)}
            </div>}
            {preview && <>
              <div className="fo-check" role="status">
                <strong>{preview.options.length ? '发现 ' + preview.options.length + ' 个新站点' : '没有可添加的站点，原设置已保留'}</strong>
                {preview.reports.map(({ line, count, notes }) => <p key={line}>
                  第 {line} 行 · {count ? count + ' 个站点通过检查' : '未通过'}{notes.length > 0 && ' · ' + notes.join('，')}
                </p>)}
              </div>
              {preview.options.length > 0 && <div className="fo-options">
                <strong>选择要添加的站点 · 共选 {total}/4</strong>
                {preview.options.map((option, i) => <label className="fs-check" key={i}>
                  <input type="checkbox" checked={selected.includes(i)} disabled={total >= 4 && !selected.includes(i) && (option.replace === undefined || !keep.includes(option.replace))}
                    onChange={() => setSelected(toggleSlot(selected, i))} />
                  第 {option.line} 行 · {option.label}{option.replace !== undefined && ' · 更新在线源 ' + (option.replace + 1) + ' 授权'}
                </label>)}
                {total >= 4 && <p>已选满。如需换站点，先取消勾选不再使用的片源。</p>}
              </div>}
            </>}
            <details className="fw-help">
              <summary>什么片源可以播放？<ChevronDown size={16} /></summary>
              <p>只读取公网地址。HTTP 地址默认先按同路径 HTTPS 检查；确认来源可信且确实不支持 HTTPS 时，可在高级网络选项中选择按原址读取。支持苹果 CMS 的 JSON 和 XML、兼容的 T4 接口、M3U 和文本频道清单。部分插件可提取标准采集接口，其他插件会跳过。不会运行订阅里的脚本。</p>
              <p>通过检查说明接口可读。保存后搜片名并选择影片或集数试播。HTTPS 单文件优先直连，跨域失败会尝试由影视墙中转。兼容的 HLS 清单与分片由影视墙中转。支持常见 MP4、WebM 和 HLS，其他格式取决于设备解码能力。</p>
            </details>
          </>}
          {config.enabled && <label className="fs-check"><input type="checkbox" checked={clear} onChange={e => {
            setClear(e.target.checked); setDraft(''); setHttpMode('upgrade'); setPublicDns(false); resetCheck(); setKeep(slots(config.count))
          }} />停用并清除全部在线片源，保留网盘设置</label>}
          <div className="fo-actions">
            {!clear && !!lines && <Button radius="full" type="button" className={preview?.ticket ? '' : 'commit'} onClick={check}>
              {busy && !preview && <Spinner />}{preview ? '重新检查' : '检查片源'}
            </Button>}
            {(clear || preview?.ticket || !lines && keep.length < config.count) &&
              <Button radius="full" type="submit" className="commit"
                disabled={!clear && (!total || total > 4 || !!lines && !selected.length)}>
                {busy && <Spinner />}{clear ? '确认清除片源' : '保存所选片源'}
              </Button>}
          </div>
        </fieldset>
      </form>}
      {notice && <p className="fw-ok" role="status">{notice}</p>}
      {error && <Alert message={error} />}
      {ready && config.enabled && !clear && <Trial key={config.revision} />}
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

type Result = { status: 'found' | 'unconfigured' | 'empty' | 'error' | 'incompatible' | 'partial'; items: Stream[] }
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
  viaRelay?: boolean
  cast: ReturnType<typeof useCastTarget>
  close: () => void; save: (id: string, seconds: number, done: boolean) => void
  position: React.RefObject<number>; previous?: () => void; next?: () => void
  height: number; failed: () => void; retry: () => void; tryAnother: boolean
}

function Video({ stream, viaRelay, start, close, save, position, previous, next, height, failed, retry, tryAnother, cast }: VideoProps) {
  const url = viaRelay && isRelay(stream.relay) ? stream.relay : stream.url
  const relayed = isRelay(url)
  const onTV = !isRelay(stream.url) && !!cast.target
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
      if (active && !stopped) release = playMedia(video, url, fail, blockedPlay, height, !handedOff.current)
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
  }, [stream, start, height, position, save, tryAnother, onTV, url])
  return <div className="fo-playing">
    <div><strong>{stream.label}</strong>
      <IconButton variant="soft" color="gray" radius="full" aria-label="关闭播放器" onClick={close}><X size={16} /></IconButton>
    </div>
    <video aria-label={stream.label} hidden={onTV} ref={ref} playsInline controls disableRemotePlayback={relayed} crossOrigin="anonymous" />
    {relayed && !onTV && <p role="status">正在通过影视墙中转播放</p>}
    {!isRelay(stream.url) && <CastControls disableAirPlay={relayed} cast={cast} video={ref} stream={stream} start={start} position={position} failed={failed}
      progress={(seconds, done) => {
        position.current = seconds
        setFinished(done)
        save(stream.id, seconds, done)
      }} />}
    {missed && !error && <p role="status">这条线路未能跳到上次的位置，已保留原进度。</p>}
    {error ? <div role="alert">此线路暂时无法播放。片源可能已失效，或设备不支持此格式。请切换线路或重新查找。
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
    if (!remaining.length || isRelay(remaining[0].stream.url)) cast.setTarget(null)
    setQueue({ remaining, start: resume, minimum: manualLine ? 0 : quality, switched: false, generation: run })
  }

  function fail() {
    if (!queue || !current || request.current?.signal.aborted) return
    // Keep the same identity and seek position. A relay is tried once per line.
    if (first && !first.viaRelay && isRelay(current.relay) && !cast.target) {
      setQueue({ ...queue, start: position.current, remaining: [{ ...first, viaRelay: true }, ...queue.remaining.slice(1)] })
      return
    }
    setTested(old => [...old.filter(row => row.stream !== current), { ...candidate(current), status: 'failed' }])
    const remaining = queue.remaining.slice(1)
    if (!remaining.length) return // Keep the failed player and its retry controls.
    if (isRelay(remaining[0].stream.url)) cast.setTarget(null)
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
      <Video cast={cast} key={[queue.generation, queue.remaining.length, first.viaRelay].join(':')}
        stream={first.stream} viaRelay={first.viaRelay} start={queue.start}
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
      if (!Array.isArray(result?.items) || !['found', 'empty', 'unconfigured', 'error', 'incompatible', 'partial'].includes(result.status)) throw new Error()
      const group = await identifier(id ? [id] : [title, original, year, kind])
      const rows = result.items.filter(playable).slice(0, 800)
      const counts = new Map<string, number>()
      const key = (row: Stream) => JSON.stringify([row.provider, row.label])
      for (const row of rows) counts.set(key(row), (counts.get(key(row)) ?? 0) + 1)
      const items = await Promise.all(rows.map(async row => {
        const uniqueLabel = counts.get(key(row)) === 1
        const stream = { label: row.label, provider: row.provider, url: row.url, quality: row.quality,
          relay: !isRelay(row.url) && isRelay(row.relay) ? row.relay : undefined }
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
            : data.status === 'partial' ? '部分片源暂时无法连接，其余片源没有匹配的影片。'
            : data.status === 'incompatible' ? '找到了影片，但当前片源没有可在影视墙播放的线路。请换个片源再试。'
              : data.status === 'empty' ? '暂未找到这部影片，试试其他片名。' : '没有可在影视墙中播放的片源。'}</p>
          <div className="fo-actions">
            {!family && ['unconfigured', 'incompatible', 'partial', 'error'].includes(data.status) && !isCinemaSetup() && <Button asChild radius="full">
              <a href={cinemaPath('manage') + '#online'}>设置在线片源</a>
            </Button>}
            <Button radius="full" variant="soft" onClick={() => setRetry(n => n + 1)}><RefreshCw size={15} />重新查找</Button>
            {fallback && <Button radius="full" variant="soft" onClick={fallback}><Cloud size={16} />改用网盘观影</Button>}
          </div>
        </>}
  </section>
}
