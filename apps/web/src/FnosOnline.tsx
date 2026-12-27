import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Button, IconButton, Spinner } from '@radix-ui/themes'
import { Check, ChevronDown, Cloud, MonitorPlay, Play, RefreshCw, X } from 'lucide-react'
import { admin, Alert, RequestError } from './setup-client'
import type { Film } from './catalog'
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
          <p>在影视墙选「在线观影」，点海报或搜索片名，再选线路和集数。无需连接网盘，也不用申请 TMDB 密钥。</p>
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

type Stream = { label: string; provider: string; url: string }
type Result = { status: 'found' | 'unconfigured' | 'empty' | 'error'; items: Stream[] }
type Title = Pick<Film, 'title'> & Partial<Pick<Film, 'year' | 'original' | 'kind'>>

function playable(item: Stream) {
  try {
    if (!item || typeof item.label !== 'string' || !item.label.trim() || typeof item.provider !== 'string'
        || !item.provider.trim() || typeof item.url !== 'string' || !/^https:\/\/[^\s\\]+$/i.test(item.url)) return false
    const url = new URL(item.url)
    return !url.username && !url.password && !url.hash && /\.(mp4|webm|m3u8)$/i.test(url.pathname)
      && !/(^|\.)(localhost|local|internal)$/i.test(url.hostname)
  } catch { return false }
}

function Video({ stream, close }: { stream: Stream; close: () => void }) {
  const ref = useRef<HTMLVideoElement>(null)
  const [error, setError] = useState(false)
  const [blocked, setBlocked] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let active = true
    let release: (() => void) | undefined
    const video = ref.current!
    video.scrollIntoView({ block: 'nearest' })
    function fail() { if (active) setError(true) }
    void import('./Playback').then(({ playMedia }) => {
      if (active) release = playMedia(video, stream.url, fail, () => setBlocked(true))
    }).catch(fail)
    return () => { active = false; release?.() }
  }, [stream, retry])
  return <div className="fo-playing">
    <div><strong>{stream.label}</strong>
      <IconButton variant="soft" color="gray" radius="full" aria-label="关闭播放器" onClick={close}><X size={16} /></IconButton>
    </div>
    <video aria-label={stream.label} ref={ref} playsInline controls crossOrigin="anonymous" />
    {error ? <div role="alert">此线路暂时无法播放。请切换线路，或检查片源是否允许跨域播放。
      <Button radius="full" size="1" variant="soft" onClick={() => { setBlocked(false); setError(false); setRetry(n => n + 1) }}>
        重试播放
      </Button></div> : blocked && <p role="status">请点击视频中的播放按钮。</p>}
  </div>
}

function Choices({ items }: { items: Stream[] }) {
  const [source, setSource] = useState(items[0].provider)
  const [playing, setPlaying] = useState<Stream>()
  const providers = [...new Set(items.map(item => item.provider))]
  const rows = items.filter(item => item.provider === source)
  return <>
    {playing && <Video key={playing.url} stream={playing} close={() => setPlaying(undefined)} />}
    <div className="fo-toolbar">
      <strong>选择播放{rows.length > 1 ? '内容' : '线路'}</strong>
      {providers.length > 1
        ? <select value={source} aria-label="播放线路" onChange={e => { setSource(e.target.value); setPlaying(undefined) }}>
          {providers.map(name => <option key={name} value={name}>{name}</option>)}</select>
        : <span>{source}</span>}
    </div>
    <div className="fo-episodes">
      {rows.map((item, index) => <button key={index} type="button" aria-label={'播放 ' + item.label}
        aria-pressed={playing === item} onClick={() => setPlaying(item)}>
        <Play size={15} fill="currentColor" /><span>{item.label}</span>
      </button>)}
    </div>
  </>
}

export function OnlineResults({ film, fallback }: { film: Title; fallback?: () => void }) {
  const { title, original, year, kind } = film
  const [retry, setRetry] = useState(0)
  const [data, setData] = useState<Result>()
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
      if (active) setData({ status: result.status, items: result.items.filter(playable) })
    }
    void load().catch(() => { if (active) setData({ status: 'error', items: [] }) })
      .finally(() => clearTimeout(timer))
    return () => { active = false; clearTimeout(timer); controller.abort() }
  }, [title, original, year, kind, retry])

  return <section className="fo-results" aria-label="在线片源">
    {!data ? <p role="status"><Spinner /> 正在查找在线片源…</p>
      : data.status === 'found' && data.items.length ? <Choices items={data.items} />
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
