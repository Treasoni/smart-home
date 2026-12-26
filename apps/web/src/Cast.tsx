import { createContext, useContext, useEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { Button, Dialog, IconButton, Spinner } from '@radix-ui/themes'
import { Cast, ExternalLink, Pause, Play, RotateCcw, RotateCw, Square, Tv, Unplug, X } from 'lucide-react'
import { isLibraryUrl, type WatchItem } from './DriveTransfer'
import './cast.css'

const phases = {
  idle: '等待选片', loading: '正在加载', playing: '正在播放', paused: '已暂停',
  blocked: '请在电视上确认播放', ended: '播放结束', error: '电视播放失败，请更换片源',
}
type Screen = {
  phase: keyof typeof phases; title: string; label: string; position: number; duration: number; online: boolean
}
type Command = 'play' | 'pause' | 'stop' | 'seek'
type PlayerItem = { title: string; item: WatchItem; video: RefObject<HTMLVideoElement | null> }
type Selection = { title: string; item: WatchItem; video?: PlayerItem['video']; position?: number }
type Controls = {
  connected: boolean
  open: () => void
  send: (title: string, item: WatchItem, position?: number) => Promise<boolean>
}
const Context = createContext<(Controls & { cast: (selection: Selection) => Promise<boolean>; busy: boolean }) | null>(null)
const key = 'cinema.cast.controller.v1'
const failures: Record<number, string> = {
  404: '配对码不正确，请核对电视上的六位数字。',
  409: '电视已离线，请保持电视端页面打开。',
  410: '连接已失效，请重新配对。',
  422: '播放地址已失效，请重新选择片源。',
  429: '操作过于频繁，请稍后再试。',
}

function restore() {
  try { return sessionStorage.getItem(key) ?? '' } catch { return '' }
}

function canCast(url: string) {
  if (isLibraryUrl(url)) return true
  try {
    const video = new URL(url)
    return /^https?:$/.test(video.protocol) && !video.username && !video.password
      && /\.(mp4|webm|m3u8)$/i.test(video.pathname)
  } catch { return false }
}

async function post(path: 'join' | 'command' | 'state' | 'close', body: object, controller = new AbortController()) {
  const timer = window.setTimeout(() => controller.abort(), 6500)
  try {
    const response = await fetch('/api/cinema/cast/' + path, {
      method: 'POST', redirect: 'error', cache: 'no-store', signal: controller.signal,
      headers: { 'Content-Type': 'application/json', 'X-Cinema-Action': 'cast' },
      body: JSON.stringify(body),
    })
    if (!response.ok) throw response.status
    const result = await response.json()
    if (path === 'join' && typeof result?.token === 'string' && result.token) return result
    if (path === 'state' && Object.hasOwn(phases, result?.phase) && typeof result.online === 'boolean'
      && typeof result.title === 'string' && typeof result.label === 'string'
      && Number.isFinite(result.position) && Number.isFinite(result.duration)) return result
    if ((path === 'command' || path === 'close') && result?.ok === true) return result
    throw new Error('Invalid response')
  } finally { clearTimeout(timer) }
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
  const { title, label, phase, online, position, duration } = screen
  const playing = phase === 'playing'
  const seekable = duration > 0 && online && ['playing', 'paused', 'ended'].includes(phase)
  const current = preview ?? position

  function seek(value: number) {
    setPreview(null)
    if (seekable && !busy) command('seek', Math.min(duration, Math.max(0, value)))
  }

  return <div className="cast-remote">
    <div role="status" className="cast-phase" data-ok={online && !['blocked', 'error'].includes(phase)}>
      {online ? phases[phase] : '电视已离线，请重新打开电视端'}
    </div>
    {phase === 'idle' ? <p>返回影视墙选择影片和片源，就能在电视上观看。</p> : <>
      <div className="cast-title"><strong>{title}</strong><span>{label}</span></div>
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

export function CastProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState(restore)
  const [opened, setOpened] = useState(false)
  const [screen, setScreen] = useState<Screen | null>(null)
  const [pending, setPending] = useState<Selection | null>(null)
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [unreachable, setUnreachable] = useState(false)
  const [busy, setBusy] = useState(false)
  const returnFocus = useRef<HTMLElement | null>(null)
  const sending = useRef(false)

  function connect(value: string) {
    try {
      if (value) sessionStorage.setItem(key, value)
      else sessionStorage.removeItem(key)
    } catch { /* Keep the pairing in memory if storage is unavailable. */ }
    setToken(value)
    setScreen(null)
    setCode('')
    setUnreachable(false)
  }

  function open() {
    if (!opened && document.activeElement instanceof HTMLElement) returnFocus.current = document.activeElement
    setOpened(true)
  }

  useEffect(() => {
    if (!token || busy) return
    let timer: number
    let active = true
    let controller: AbortController
    async function poll() {
      controller = new AbortController()
      try {
        const next: Screen = await post('state', { token }, controller)
        if (!active) return
        setScreen(next)
        setUnreachable(false)
      } catch (cause) {
        if (!active) return
        if (cause === 410) {
          connect('')
          setError(failures[410])
          return
        }
        setUnreachable(true)
      }
      if (active) timer = window.setTimeout(poll, opened ? 1200 : 15000)
    }
    void poll()
    return () => { active = false; clearTimeout(timer); controller?.abort() }
  }, [token, opened, busy])

  async function perform(task: () => Promise<void>) {
    if (sending.current) return false
    sending.current = true
    setBusy(true)
    setError('')
    try {
      await task()
      return true
    } catch (cause) {
      if (cause === 410) connect('')
      setError(failures[Number(cause)] ?? '无法连接投屏服务，请稍后再试。')
      return false
    } finally {
      setBusy(false)
      sending.current = false
    }
  }

  async function load(id: string, selection: Selection) {
    const { title, item, video } = selection
    if (!canCast(item.url)) throw 422
    const player = video?.current
    const time = player?.currentTime ?? selection.position ?? 0
    const position = Number.isFinite(time) ? Math.max(0, time) : 0
    await post('command', { token: id, action: 'load', title, label: item.label, url: item.url, position })
    player?.pause()
    setScreen({ phase: 'loading', title, label: item.label, position, duration: 0, online: true })
  }

  async function cast(selection: Selection) {
    if (!token) {
      setPending(selection)
      open()
      return false
    }
    const ok = await perform(() => load(token, selection))
    if (!ok) open()
    return ok
  }

  function pair() {
    if (code.length !== 6) return
    void perform(async () => {
      const result = await post('join', { code })
      connect(result.token)
      if (pending) {
        setPending(null)
        await load(result.token, pending)
      }
    })
  }

  function command(action: Command, position?: number) {
    void perform(() => post('command', { token, action, position }))
  }

  function disconnect() {
    void perform(async () => {
      await post('close', { token })
      connect('')
    })
  }

  const controls = {
    connected: Boolean(token), open, busy, cast,
    send: (title: string, item: WatchItem, position = 0) => cast({ title, item, position }),
  }
  return <Context.Provider value={controls}>
    {children}
    <Dialog.Root open={opened} onOpenChange={value => {
      setOpened(value)
      if (!value) { setPending(null); setError(''); setCode('') }
    }}>
      <Dialog.Content className="cast-dialog" maxWidth="404px" onCloseAutoFocus={event => {
        if (returnFocus.current?.isConnected) { event.preventDefault(); returnFocus.current.focus() }
      }}>
        <div className="cast-heading">
          <Cast size={23} aria-hidden="true" />
          <Dialog.Title mb="0" size="5">{token ? '电视遥控' : '连接电视'}</Dialog.Title>
          <Dialog.Close><IconButton variant="soft" color="gray" radius="full" aria-label="关闭投屏面板"><X size={19} /></IconButton></Dialog.Close>
        </div>
        <Dialog.Description size="2" className="cast-hint">
          {token ? '关闭面板后，电视会继续播放。' : '请在同一局域网的电视浏览器打开电视端，输入电视上显示的 6 位配对码。'}
        </Dialog.Description>
        {!token ? <form className="cast-form" onSubmit={event => { event.preventDefault(); pair() }}>
          {pending && <p>准备投屏《{pending.title}》</p>}
          <input aria-label="电视配对码" type="text" inputMode="numeric" autoComplete="one-time-code"
            placeholder="000000" maxLength={6} value={code} disabled={busy}
            onChange={event => { setCode(event.target.value.replace(/\D/g, '')); setError('') }} />
          <Button type="submit" radius="full" size="3" className="cast-primary" disabled={busy || code.length !== 6}>
            {busy && <Spinner />}{pending ? '配对并投屏' : '配对'}
          </Button>
        </form> : unreachable ? <p className="cast-error" role="status">暂时无法获取电视状态，正在重新连接…</p>
          : screen ? <Remote key={screen.title + screen.label} screen={screen} busy={busy} command={command} />
            : <p className="cast-hint" role="status">正在获取电视状态…</p>}
        {error && <p className="cast-error" role="alert">{error}</p>}
        <div className="cast-footer">
          <a href="/cinema/tv" target="_blank" rel="noopener noreferrer"><Tv size={16} />打开电视端<ExternalLink size={13} /></a>
          {token && <Button size="2" radius="full" variant="soft" color="gray" disabled={busy} onClick={disconnect}>
            <Unplug size={15} />断开连接
          </Button>}
        </div>
      </Dialog.Content>
    </Dialog.Root>
  </Context.Provider>
}

export function useCast(): Controls {
  return useContext(Context)!
}

export function CastButton() {
  const { connected, open } = useCast()
  const label = connected ? '电视遥控' : '连接电视'
  return <button type="button" className="cast-trigger" data-connected={connected} onClick={open}
    aria-label={label} aria-haspopup="dialog" title={label}><Cast size={20} /><span>{label}</span></button>
}

export function CastPlayerButton(props: PlayerItem) {
  const { cast, busy, open } = useContext(Context)!
  if (!canCast(props.item.url)) return null
  return <Button type="button" className="cast-player" size="1" radius="full" variant="soft" disabled={busy}
    aria-label="投屏到电视" title="投屏到电视" aria-haspopup="dialog" onClick={async () => {
      if (await cast(props)) open()
    }}><Cast size={16} /><span>投屏</span></Button>
}
