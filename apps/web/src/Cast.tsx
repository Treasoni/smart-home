import { useEffect, useEffectEvent, useRef, useState, type RefObject } from 'react'
import { Button, IconButton, Spinner } from '@radix-ui/themes'
import { Airplay, Cast, ChevronRight, Pause, Play, RefreshCw, RotateCcw, RotateCw, Square, Tv, Unplug } from 'lucide-react'
import type { Track } from './onlineSources'
import './cast.css'

const phases = {
  idle: '等待选片', loading: '正在加载', playing: '正在播放', paused: '已暂停',
  blocked: '请在电视上确认播放', ended: '播放结束', error: '电视播放失败，请更换片源',
}
type Screen = {
  phase: keyof typeof phases; title: string; label: string; position: number; duration: number; online: boolean
  device?: string; resumed?: boolean
}
type Device = { id: string; name: string }
type Replies = {
  devices: { enabled: boolean; devices: Device[] }
  connect: { token: string }
  state: Screen
  command: { ok: true; resumed?: boolean }
  close: { ok: true }
}
type Command = 'play' | 'pause' | 'stop' | 'seek'
const failures: Record<number, string> = {
  401: '登录已过期，请重新打开影视墙。',
  409: '电视已离线，请检查设备和网络连接。',
  410: '连接已失效，请刷新设备列表后重新选择电视。',
  422: '投屏地址已过期或不可用，请重新搜索片源。',
  429: '操作过于频繁，请稍后再试。',
  502: '连接或播放失败，请检查电视是否在线、是否支持该视频格式。',
  503: '连接或播放失败，请检查电视和投屏服务。',
}

async function post<K extends keyof Replies>(path: K, body: object, controller = new AbortController()): Promise<Replies[K]> {
  const timeout = ['devices', 'connect', 'command'].includes(path) ? 15000 : 6500
  const timer = window.setTimeout(() => controller.abort(), timeout)
  try {
    const response = await fetch('/api/cinema/cast/' + path, {
      method: 'POST', redirect: 'error', cache: 'no-store', keepalive: path === 'close', signal: controller.signal,
      headers: { 'Content-Type': 'application/json', 'X-Cinema-Action': 'cast' },
      body: JSON.stringify(body),
    })
    if (!response.ok) throw response.status
    const result = await response.json()
    if (path === 'connect' && typeof result?.token === 'string' && result.token) return result
    if (path === 'devices' && typeof result?.enabled === 'boolean' && Array.isArray(result.devices)
      && result.devices.every((device: Device) => typeof device?.id === 'string' && device.id
        && typeof device.name === 'string' && device.name)) return result
    if (path === 'state' && Object.hasOwn(phases, result?.phase) && typeof result.online === 'boolean'
      && typeof result.title === 'string' && typeof result.label === 'string'
      && (result.device == null || typeof result.device === 'string')
      && Number.isFinite(result.position) && Number.isFinite(result.duration)) return result
    if ((path === 'command' || path === 'close') && result?.ok === true) return result
    throw new Error('Invalid response')
  } finally { clearTimeout(timer) }
}

function Devices({ busy, select }: { busy: boolean; select: (device: Device) => void }) {
  const [scan, setScan] = useState(0)
  const [result, setResult] = useState<Device[] | 'loading' | 'disabled' | 'failed'>('loading')
  useEffect(() => {
    const controller = new AbortController()
    let active = true
    setResult('loading')
    post('devices', {}, controller).then(data => {
      if (active) setResult(data.enabled ? data.devices : 'disabled')
    }).catch(() => { if (active) setResult('failed') })
    return () => { active = false; controller.abort() }
  }, [scan])

  return <section className="cast-devices" aria-label="DLNA 设备">
    <div>
      <strong>DLNA 设备</strong>
      <Button size="1" radius="full" variant="soft" aria-label="刷新设备"
        disabled={busy || result === 'loading'} onClick={() => setScan(value => value + 1)}>
        {result === 'loading' ? <Spinner /> : <RefreshCw size={13} />}刷新
      </Button>
    </div>
    {Array.isArray(result) && result.length ? <div className="cast-list">
      {result.map(device => <Button key={device.id} variant="soft" color="gray"
        disabled={busy} onClick={() => select(device)}>
        <Tv size={18} aria-hidden="true" /><span>{device.name}</span><ChevronRight size={16} aria-hidden="true" />
      </Button>)}
    </div> : <p role="status">
      {result === 'loading' ? '正在查找同一局域网的电视…'
        : result === 'disabled' ? '尚未启用 DLNA 发现，请联系管理员。'
        : result === 'failed' ? '无法查找 DLNA 设备，请刷新重试。'
        : '未发现设备，请检查电视和服务器是否在同一局域网。'}
    </p>}
  </section>
}

function clock(seconds: number) {
  const n = Math.max(0, Math.floor(seconds))
  const part = (value: number) => String(value).padStart(2, '0')
  return (n >= 3600 ? Math.floor(n / 3600) + ':' : '') + part(Math.floor(n / 60) % 60) + ':' + part(n % 60)
}

function Remote({ screen, busy, command }: {
  screen: Screen; busy: boolean; command: (action: Command, position?: number) => void
}) {
  const [preview, setPreview] = useState<number | null>(null)
  const { phase, online, position, duration } = screen
  const playing = phase === 'playing'
  const seekable = duration > 0 && online && ['playing', 'paused', 'ended'].includes(phase)
  const current = preview ?? position

  function seek(value: number) {
    setPreview(null)
    if (seekable && !busy) command('seek', Math.min(duration, Math.max(0, value)))
  }

  return <div className="cast-remote">
    <div role="status" className="cast-phase" data-ok={online && !['blocked', 'error'].includes(phase)}>
      {online ? phases[phase] : failures[409]}
    </div>
    {phase !== 'idle' && <>
      {screen.resumed === false && <p role="status">电视不支持续播，已从头播放。</p>}
      <input aria-label="电视播放进度" type="range" min={0} max={duration || 1} step="any"
        disabled={!seekable || busy} value={current} aria-valuetext={clock(current)}
        onChange={event => setPreview(event.target.valueAsNumber)}
        onPointerUp={event => seek(event.currentTarget.valueAsNumber)}
        onKeyUp={event => { if (preview !== null) seek(event.currentTarget.valueAsNumber) }}
        onPointerCancel={() => setPreview(null)} onBlur={() => setPreview(null)} />
      <div className="cast-time"><span>{clock(current)}</span><span>{duration ? clock(duration) : '--:--'}</span></div>
      <div className="cast-controls">
        <IconButton radius="full" variant="soft" color="gray" disabled={busy || !seekable}
          aria-label="快退 10 秒" onClick={() => seek(position - 10)}><RotateCcw size={21} /><span>10</span></IconButton>
        <IconButton radius="full" className="cast-primary" aria-label={playing ? '暂停' : '播放'}
          disabled={busy || !online || phase === 'loading' || phase === 'error'}
          onClick={() => command(playing ? 'pause' : 'play')}>
          {playing ? <Pause fill="currentColor" /> : <Play fill="currentColor" />}
        </IconButton>
        <IconButton radius="full" variant="soft" color="gray" disabled={busy || !seekable}
          aria-label="快进 10 秒" onClick={() => seek(position + 10)}><RotateCw size={21} /><span>10</span></IconButton>
      </div>
      <Button radius="full" variant="soft" color="gray" disabled={busy || !online} onClick={() => command('stop')}>
        <Square size={13} fill="currentColor" />停止播放
      </Button>
    </>}
  </div>
}

type Target = { token: string; name: string }
type AirPlayVideo = HTMLVideoElement & {
  webkitShowPlaybackTargetPicker?: () => void
  webkitCurrentPlaybackTargetIsWireless?: boolean
}

function release(token: string) {
  // Disconnect the controller only. Stopping playback is a separate, explicit command.
  void post('close', { token }).catch(() => {})
}

export function useCastTarget() {
  const [target, setTarget] = useState<Target | null>(null)
  useEffect(() => {
    if (!target) return
    const onHide = (event: PageTransitionEvent) => { if (!event.persisted) release(target.token) }
    window.addEventListener('pagehide', onHide)
    return () => {
      window.removeEventListener('pagehide', onHide)
      release(target.token)
    }
  }, [target])
  return { target, setTarget }
}

type Props = {
  disableAirPlay?: boolean
  cast: ReturnType<typeof useCastTarget>
  video: RefObject<HTMLVideoElement | null>
  stream: Track
  start: number
  position: RefObject<number>
  progress: (seconds: number, done: boolean) => void
  failed: () => void
}

function message(error: unknown) {
  return failures[Number(error)] ?? '无法连接电视，请检查网络后重试。'
}

function load(token: string, stream: Track, position: number) {
  // Keep the exact search result, including any signed query. The video element
  // itself may contain a MediaSource blob or a URL after a redirect.
  const label = stream.label.slice(0, 512)
  const title = label.split(' · ')[0]
  return post('command', { token, action: 'load', title, label, url: stream.url, position })
}

export function CastControls({ disableAirPlay, cast: { target, setTarget }, video, stream, start, position, progress, failed }: Props) {
  const [open, setOpen] = useState(false)
  const [wireless, setWireless] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [screen, setScreen] = useState<Screen>()
  const [loaded, setLoaded] = useState(false)
  const mounted = useRef(false)
  const reported = useRef(false)
  const airplay = !disableAirPlay && typeof (HTMLVideoElement.prototype as AirPlayVideo).webkitShowPlaybackTargetPicker === 'function'

  useEffect(() => {
    mounted.current = true
    const media = video.current as AirPlayVideo
    const changed = () => {
      setWireless(!!media.webkitCurrentPlaybackTargetIsWireless)
      setOpen(false)
      setError('')
    }
    changed()
    media.addEventListener('webkitcurrentplaybacktargetiswirelesschanged', changed)
    return () => {
      mounted.current = false
      media.removeEventListener('webkitcurrentplaybacktargetiswirelesschanged', changed)
    }
  }, [video])

  function picker() {
    setError('')
    setOpen(false)
    try { (video.current as AirPlayVideo).webkitShowPlaybackTargetPicker!() }
    catch { setError('无法打开 AirPlay，请在 Safari 的视频控件中选择电视。') }
  }

  async function connect(device: Device) {
    setBusy(true)
    setError('')
    let token = ''
    try {
      token = (await post('connect', { id: device.id })).token
      if (!mounted.current || (video.current as AirPlayVideo).webkitCurrentPlaybackTargetIsWireless) return
      await load(token, stream, position.current)
      if (!mounted.current) return
      // Keep playing locally until the receiver actually accepts the URL.
      reported.current = false
      setScreen(undefined)
      setLoaded(true)
      setTarget({ token, name: device.name })
      token = ''
      setOpen(false)
    } catch (cause) {
      if (mounted.current) setError(message(cause))
    } finally {
      if (token) release(token)
      if (mounted.current) setBusy(false)
    }
  }

  const update = useEffectEvent((next: Screen) => {
    if (!next.online) return
    if (next.phase === 'error' && !reported.current) {
      reported.current = true
      failed()
    }
    // A TV can report STOPPED after a remote-control stop as well as at the
    // end of a film. Don't discard a valid checkpoint on an ambiguous stop.
    if (next.phase === 'ended' && next.duration > 0 && position.current > 0 &&
        Math.max(next.position, position.current) >= next.duration - 3) progress(0, true)
    if (next.phase === 'playing' || next.phase === 'paused') {
      const seconds = Math.floor(next.position)
      if (next.resumed === false && seconds < position.current) return
      if (seconds >= 0 && seconds <= 604800 && seconds !== position.current) progress(seconds, false)
    }
  })

  useEffect(() => {
    if (!target || busy) return
    let active = true
    let timer = 0
    const { token } = target
    let controller: AbortController | undefined
    async function poll() {
      controller = new AbortController()
      try {
        const next = await post('state', { token }, controller)
        if (!active) return
        setScreen(next)
        update(next)
      } catch (cause) {
        if (!active) return
        if (cause === 410 || cause === 401) {
          setTarget(null)
          setError(message(cause))
          return
        }
        setScreen(previous => ({ phase: 'error', position: 0, duration: 0, label: '', title: '', ...previous, online: false }))
      }
      timer = window.setTimeout(poll, 2500)
    }
    if (!loaded) {
      // The same TV remains selected across episode and line changes.
      load(token, stream, start).then(() => {
        if (active) setLoaded(true)
      }).catch(cause => {
        if (!active) return
        setError(message(cause))
        setTarget(null)
      })
    } else void poll()
    return () => { active = false; clearTimeout(timer); controller?.abort() }
  }, [target, busy, loaded, stream, start, setTarget])

  async function command(action: Command, value?: number) {
    if (!target || busy) return
    setError('')
    setBusy(true)
    try {
      await post('command', { token: target.token, action, position: value })
      if (mounted.current && action === 'stop') setTarget(null)
    } catch (cause) {
      if (mounted.current) {
        if (cause === 410 || cause === 401) setTarget(null)
        setError(message(cause))
      }
    } finally {
      if (mounted.current) setBusy(false)
    }
  }

  return <aside className="fo-cast" aria-label="电视投屏">
    {target ? <>
      <div className="cast-bar">
        <strong><Tv size={17} />{target.name}</strong>
        <Button radius="full" size="1" variant="soft" color="gray" disabled={busy}
          onClick={() => { setTarget(null); setError('') }}><Unplug size={14} />断开连接</Button>
      </div>
      {screen ? <Remote screen={screen} command={command} busy={busy} />
        : <p role="status"><Spinner /> 正在连接电视…</p>}
      <p>断开连接或关闭播放器后，电视会继续播放。</p>
    </> : <>
      <div className="cast-bar">
        <Button radius="full" size="2" variant="soft" disabled={busy || wireless} aria-expanded={open}
          onClick={() => { setOpen(!open); setError('') }}>
          {busy ? <Spinner /> : <Cast size={16} />}{busy ? '正在投屏…' : 'DLNA 投屏'}
        </Button>
        {airplay && <Button radius="full" size="2" variant="soft" disabled={busy} onClick={picker}
          aria-pressed={wireless}><Airplay size={16} />{wireless ? 'AirPlay 投屏中' : 'AirPlay'}</Button>}
      </div>
      {open && <Devices busy={busy} select={connect} />}
    </>}
    {error && <p role="alert">{error}</p>}
  </aside>
}
