import { useEffect, useRef, useState } from 'react'
import { Button, IconButton, Spinner } from '@radix-ui/themes'
import { Airplay, ArrowLeft, Cloud, ExternalLink, Library, MonitorPlay, Play, RefreshCw, Search, X } from 'lucide-react'
import type Hls from 'hls.js'
import type { Film } from './catalog'
import { DriveTransfer, isLibraryUrl, type Offer, type WatchItem } from './DriveTransfer'
import { airPlayUrl, CastPlayerButton, useCast } from './Cast'
import './playback.css'

type Channel = 'library' | 'online' | 'drives'
type Choice = WatchItem & { transfer?: Offer | null }
type Source = { status: 'found' | 'empty' | 'unconfigured' | 'error' | 'skipped'; items: Choice[] }
type Resolution = Record<Channel, Source>

const channels = {
  library: { icon: Library, title: '家庭片库' },
  online: { icon: MonitorPlay, title: '在线影视' },
  drives: { icon: Cloud, title: '网盘资源' },
}

// Only the local relay is a library stream. Cloud shares always open outside the player.
export function destination(channel: Channel, url: string) {
  try {
    if (channel === 'library') {
      if (isLibraryUrl(url)) return { host: '', playable: true }
    } else {
      const target = new URL(url)
      if (/^https?:$/.test(target.protocol) && !target.username && !target.password) {
        return { host: target.host, playable: channel === 'online' && /\.(mp4|webm|m3u8)$/i.test(target.pathname) }
      }
    }
  } catch { /* Ignore unusable links without exposing their contents. */ }
}

export function playMedia(video: HTMLVideoElement, url: string, failed: () => void, blocked?: () => void,
  preferredHeight = 0) {
  let active = true
  let hls: Hls | undefined
  const fail = () => { if (active) failed() }
  const start = () => {
    // Some mobile browsers require another tap on the native controls.
    void video.play().catch(error => {
      if (!active || error.name === 'AbortError') return
      if (error.name === 'NotAllowedError') blocked?.()
      else fail()
    })
  }
  async function load() {
    const native = video.canPlayType('application/vnd.apple.mpegurl')
    if (/\.m3u8$/i.test(new URL(url, location.origin).pathname) && (!native || preferredHeight)) {
      const { default: Hls } = await import('hls.js')
      if (!active) return
      if (!Hls.isSupported()) {
        if (!native) return fail()
        video.src = url
        return start()
      }
      hls = new Hls(preferredHeight ? { autoStartLoad: false } : {})
      hls.on(Hls.Events.ERROR, (_, data) => {
        if (data.fatal) { hls?.destroy(); hls = undefined; fail() }
      })
      hls.once(Hls.Events.MANIFEST_PARSED, (_, { levels }) => {
        if (preferredHeight && hls) {
          // Start on the chosen rendition, then let adaptive streaming respond
          // to changing bandwidth. Native HLS manages its own quality.
          const index = levels.findIndex(level => level.height === preferredHeight)
          if (index >= 0) hls.startLevel = index
          hls.startLoad()
        }
        start()
      })
      hls.attachMedia(video)
      hls.loadSource(url)
    } else {
      video.src = url
      start()
    }
  }
  video.addEventListener('error', fail)
  void load().catch(fail)
  return () => {
    active = false
    video.removeEventListener('error', fail)
    hls?.destroy()
    video.pause()
    video.removeAttribute('src')
    video.load()
  }
}

type Video = HTMLVideoElement & {
  webkitShowPlaybackTargetPicker?: () => void
  webkitCurrentPlaybackTargetIsWireless?: boolean
}

function Player({ title, choice, stop }: { title: string; choice: Choice; stop: () => void }) {
  const ref = useRef<Video>(null)
  const [failed, setFailed] = useState(false)
  const [airPlay, setAirPlay] = useState<'hidden' | 'preparing' | 'ready' | 'unavailable'>('hidden')
  const [wireless, setWireless] = useState(false)
  const [pickerError, setPickerError] = useState(false)

  useEffect(() => {
    const video = ref.current!
    setFailed(false)
    setPickerError(false)
    video.scrollIntoView({ block: 'nearest' })
    const local = () => playMedia(video, choice.url, () => setFailed(true))
    if (typeof video.webkitShowPlaybackTargetPicker !== 'function') return local()

    const change = () => {
      setWireless(video.webkitCurrentPlaybackTargetIsWireless === true)
      setPickerError(false)
    }
    change()
    video.addEventListener('webkitcurrentplaybacktargetiswirelesschanged', change)
    const controller = new AbortController()
    let release: (() => void) | undefined
    let active = true
    function fallback() {
      if (!active) return
      release?.()
      setAirPlay('unavailable')
      release = local()
    }
    if (isLibraryUrl(choice.url)) {
      // Prepare the receiver's URL before the user gesture. The picker itself must run synchronously.
      setAirPlay('preparing')
      airPlayUrl(choice.url, controller).then(url => {
        if (!active) return
        setAirPlay('ready')
        release = playMedia(video, url, fallback)
      }).catch(fallback)
    } else {
      setAirPlay('ready')
      release = local()
    }
    return () => {
      active = false
      controller.abort()
      video.removeEventListener('webkitcurrentplaybacktargetiswirelesschanged', change)
      release?.()
    }
  }, [choice])

  function pickAirPlay() {
    setPickerError(false)
    try { ref.current?.webkitShowPlaybackTargetPicker?.() }
    catch { setPickerError(true) }
  }

  return <div className="watch-player">
    <div><strong>{choice.label}</strong>
      <CastPlayerButton title={title} item={choice} video={ref} preparing={airPlay === 'preparing'} />
      {airPlay !== 'hidden' && <Button type="button" className="cast-airplay" size="1" radius="full" variant="soft"
        aria-label="AirPlay" aria-pressed={wireless} title="AirPlay" disabled={airPlay !== 'ready'} onClick={pickAirPlay}>
        {airPlay === 'preparing' ? <Spinner /> : <Airplay size={16} />}<span>AirPlay</span>
      </Button>}
      <IconButton size="1" radius="full" variant="soft" color="gray" aria-label="关闭播放器" onClick={stop}><X size={15} /></IconButton>
    </div>
    <video ref={ref} aria-label={choice.label} controls playsInline crossOrigin="anonymous" />
    {airPlay === 'unavailable' ? <p role="status">AirPlay 暂不可用，已切回本机播放。</p>
      : pickerError ? <p role="status">无法打开 AirPlay，请重试或使用系统播放控件。</p>
      : wireless && <p role="status">正在使用 AirPlay</p>}
    {failed && <p role="alert">播放失败，可能是格式不兼容或片源不可用。请重新选择或换一个来源。</p>}
  </div>
}

function Options({ channel, source, play }: { channel: Channel; source: Source; play: (item: Choice) => void }) {
  const { title, icon: Icon } = channels[channel]
  if (source.status === 'skipped') return null
  const links = source.items.map((item, i) => {
    const target = destination(channel, item.url)
    if (!target) return null
    const detail = [item.provider, target.host].filter(Boolean).join(' · ')
    const text = <span>{item.label}{detail && <small>{detail}</small>}</span>
    return target.playable
      ? <button key={i} type="button" className="watch-option" onClick={() => play({ ...item })}>
          {text}<span className="watch-go"><Play size={14} fill="currentColor" />播放</span>
        </button>
      : <div key={i}>
          <a className="watch-option" href={item.url} target="_blank" rel="noopener noreferrer">
            {text}{item.code && <span className="watch-code">提取码 {item.code}</span>}<ExternalLink size={16} aria-label="在新窗口打开" />
          </a>
          {channel === 'drives' && item.transfer &&
            <DriveTransfer key={item.transfer.ticket} offer={item.transfer} provider={item.provider} play={play} />}
        </div>
  }).filter(Boolean)
  return <section className="watch-group" aria-label={title}>
    <div className="watch-heading"><Icon size={16} />{title}
      <span>{source.status === 'error' ? '暂时无法连接' : source.status === 'unconfigured' ? '未配置'
        : source.status === 'empty' ? '暂无匹配' : links.length ? links.length + ' 项' : '暂无可用链接'}</span>
    </div>
    {source.status === 'found' && links.length > 0 && <div className="watch-choices">{links}</div>}
  </section>
}

export function Playback({ film }: { film: Film }) {
  const cast = useCast()
  return <Sources film={film} onPlay={cast.connected ? choice => {
    void cast.send(film.title, choice).then(sent => { if (sent) cast.open() })
  } : undefined} />
}

export function Sources({ film, onPlay }: { film: Film; onPlay?: (item: WatchItem) => void }) {
  const [request, setRequest] = useState({ external: false })
  const [result, setResult] = useState<Resolution | 'failed' | null>(null)
  const [playing, setPlaying] = useState<Choice | null>(null)
  const play = onPlay ?? setPlaying
  const { kind, id, title, original, year } = film
  const local = id.startsWith('library-')

  useEffect(() => {
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 18_000)
    let active = true
    async function resolve() {
      const response = await fetch(local ? '/api/cinema/library/select' : '/api/cinema/resolve', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(local ? { id } : { kind, tmdb_id: Number(id.split('-')[1]), title, original, year,
          external_only: request.external || undefined }),
        signal: controller.signal, cache: 'no-store',
      })
      if (!response.ok) throw new Error('Unavailable')
      const value = await response.json()
      const skipped: Source = { status: 'skipped', items: [] }
      const data: Resolution = local ? { library: value, online: skipped, drives: skipped } : value
      if (![data.library, data.online, data.drives].every(s => Array.isArray(s?.items))) throw new Error('Invalid response')
      if (active) setResult(data)
    }
    void resolve().catch(() => { if (active) setResult('failed') }).finally(() => clearTimeout(timeout))
    return () => { active = false; controller.abort(); clearTimeout(timeout) }
  }, [kind, id, title, original, year, request, local])

  function search(external: boolean) {
    setPlaying(null)
    setResult(null)
    setRequest({ external })
  }

  const data = result === 'failed' ? null : result
  const libraryOnly = !local && data && !request.external && ['found', 'error'].includes(data.library.status)
  const unconfigured = data && Object.values(data).every(s => ['skipped', 'unconfigured'].includes(s.status))
  const retry = result === 'failed' || (data && Object.values(data).some(s => s.status === 'error'))
  return <section className="playback" aria-label="观看方式">
    <div className="watch-toolbar">
      <h3>观看方式</h3>
      {retry && <Button size="1" variant="ghost" onClick={() => search(request.external)}><RefreshCw size={14} />重试</Button>}
      {request.external && <Button size="1" variant="ghost" onClick={() => search(false)}><ArrowLeft size={14} />返回片库</Button>}
    </div>
    {result === null && <div className="watch-wait" role="status"><Spinner />正在查找片源…</div>}
    {result === 'failed' && <p role="alert">{local ? '片库链接可能已过期，请返回片库刷新后再试。' : '暂时无法获取片源，请稍后重试。'}</p>}
    {playing && <Player title={title} key={playing.url} choice={playing} stop={() => setPlaying(null)} />}
    {unconfigured && <p role="status">暂未关联播放源。请按 README 配置 Jellyfin、TVBox 或 PanSou。</p>}
    {data && !unconfigured && <>
      {!request.external && <Options channel="library" source={data.library} play={play} />}
      {libraryOnly ? <>
        {data.library.status === 'error' && <p role="status">未能确认片库中是否有这部影片，尚未向其他来源发送片名。</p>}
        <Button radius="full" variant="soft" className="watch-search" onClick={() => search(true)}>
          <Search size={15} />搜索在线与网盘
        </Button>
      </> : <>
        <Options channel="online" source={data.online} play={play} />
        <Options channel="drives" source={data.drives} play={play} />
      </>}
    </>}
  </section>
}
