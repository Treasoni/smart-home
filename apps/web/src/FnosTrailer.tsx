import { useEffect, useState } from 'react'
import { Button, Dialog, IconButton, Spinner } from '@radix-ui/themes'
import { Play, RefreshCw, X } from 'lucide-react'
import type { Film } from './catalog'

type Video = { site: 'YouTube' | 'Vimeo'; key: string; name: string }
type Result = { status: 'found' | 'empty' | 'unconfigured' | 'error'; items: Video[] }

export function hasTrailer(film: Film) {
  return film.trailer !== false && /^(movie|tv)-[1-9]\d{0,11}$/.test(film.id)
}

function valid(v: Video) {
  return v && typeof v.name === 'string' && typeof v.key === 'string' && (
    v.site === 'YouTube' && /^[\w-]{11}$/.test(v.key) ||
    v.site === 'Vimeo' && /^[1-9]\d{0,11}$/.test(v.key))
}

function Embed({ video }: { video: Video }) {
  const [slow, setSlow] = useState(false)
  const [loaded, setLoaded] = useState(false)
  useEffect(() => {
    if (loaded) return
    const timer = window.setTimeout(() => setSlow(true), 10000)
    return () => clearTimeout(timer)
  }, [loaded])
  // Only load a first-party embed after a deliberate click. The provider needs
  // the embedding origin, but not the page path, filters or query string.
  const src = video.site === 'YouTube'
    ? 'https://www.youtube-nocookie.com/embed/' + video.key + '?autoplay=1&playsinline=1&rel=0'
    : 'https://player.vimeo.com/video/' + video.key + '?autoplay=1&dnt=1'
  return <>
    <div className="ft-frame">
      {!loaded && <Spinner />}
      <iframe src={src} title={video.name || '影片预告'} referrerPolicy="strict-origin-when-cross-origin"
        sandbox="allow-scripts allow-same-origin allow-presentation" allowFullScreen
        allow="autoplay; encrypted-media; fullscreen; picture-in-picture"
        onError={() => setSlow(true)} onLoad={() => setLoaded(true)} />
    </div>
    <p className="ft-provider">{video.site} · {slow && !loaded
      ? '加载时间较长，请检查设备网络或重试。' : '如无法播放，请检查设备能否访问该视频平台。'}</p>
  </>
}

function Player({ id }: { id: string }) {
  const [result, setResult] = useState<Result>()
  const [index, setIndex] = useState(0)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 12000)
    let live = true
    async function load() {
      const response = await fetch('/api/cinema/trailer', {
        method: 'POST', cache: 'no-store', redirect: 'error', signal: controller.signal,
        headers: { 'Content-Type': 'application/json', 'X-Cinema-Action': 'trailer' },
        body: JSON.stringify({ id }),
      })
      if (!response.ok) throw new Error()
      const data: Result = await response.json()
      if (!Array.isArray(data.items)) throw new Error()
      const items = data.status === 'found' ? data.items.filter(valid).slice(0, 5) : []
      if (live) setResult({ status: data.status, items })
    }
    void load().catch(() => { if (live) setResult({ status: 'error', items: [] }) })
      .finally(() => clearTimeout(timeout))
    return () => { live = false; controller.abort(); clearTimeout(timeout) }
  }, [id, retry])

  if (!result) return <div className="ft-notice" role="status"><Spinner />正在查找预告片…</div>
  const video = result.items[index]
  return <>
    {video ? <Embed key={video.site + video.key} video={video} /> :
      <div role="status" className="ft-notice">{result.status === 'unconfigured'
        ? '这部影片需要管理员先连接 TMDB 才能查找预告。'
        : result.status === 'empty' ? '暂时没有可在这里播放的预告片。'
          : '暂时无法载入预告片，请稍后重试。'}</div>}
    <div className="ft-choices">
      {result.items.length > 1 && result.items.map((v, i) =>
        <Button key={i} title={v.name} variant={i === index ? 'solid' : 'soft'}
          aria-pressed={i === index} onClick={() => setIndex(i)}>{v.name || '预告 ' + (i + 1)}</Button>)}
      <Button color="gray" variant="soft" onClick={() => { setIndex(0); setResult(undefined); setRetry(n => n + 1) }}>
        <RefreshCw size={15} />重新加载
      </Button>
    </div>
  </>
}

export function Trailer({ film, change }: { film: Film; change?: (open: boolean) => void }) {
  if (!hasTrailer(film)) return null
  return <Dialog.Root onOpenChange={change}>
    <Dialog.Trigger>
      <button type="button" className="ft-watch" aria-label={'观看' + film.title + '预告片'}>
        <Play size={17} fill="currentColor" />观看预告
      </button>
    </Dialog.Trigger>
    <Dialog.Content className="ft-dialog" maxWidth="920px" aria-describedby={undefined}>
      <div className="ft-top">
        <Dialog.Title>{film.title} · 预告片</Dialog.Title>
        <Dialog.Close>
          <IconButton color="gray" radius="full" variant="soft" aria-label="关闭预告片"><X size={20} /></IconButton>
        </Dialog.Close>
      </div>
      <Player id={film.id} />
    </Dialog.Content>
  </Dialog.Root>
}
