import { useEffect, useRef, useState } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { Clapperboard, Film, FolderOpen, Play, RefreshCw, X } from 'lucide-react'
import './fnos-library.css'

type Video = { id: string; title: string; year: string; season: number; episode: number }
type Session = { converted?: boolean; token: string; status: string; message: string }
const base = '/api/cinema/local'

async function call<T>(path: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch(base + path, {
    method: body ? 'POST' : 'GET', body: body ? JSON.stringify(body) : undefined,
    headers: body ? { 'Content-Type': 'application/json', 'X-Cinema-Action': 'local' } : {},
    cache: 'no-store', credentials: 'same-origin', redirect: 'error', signal,
    keepalive: path === '/stop',
  })
  const data = await response.json()
  if (!response.ok) throw new Error(data.detail || '无法连接片库，请重新登录')
  return data
}

function resume(id: string) {
  try { return Number(localStorage.getItem('cinema.local.' + id)) || 0 } catch { return 0 }
}

function Watch({ item, close, next }: { item: Video; close: () => void; next?: () => void }) {
  const video = useRef<HTMLVideoElement>(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [convert, setConvert] = useState(false)
  const [automatic, setAutomatic] = useState(false)
  const [message, setMessage] = useState('')
  const [url, setUrl] = useState('')
  const [finished, setFinished] = useState(false)

  useEffect(() => {
    let stopped = false
    let timer = 0
    let token = ''
    const release = () => { if (token) void call('/stop', { token }).catch(() => {}) }
    setUrl('')
    setError('')
    setMessage('正在打开影片')
    setFinished(false)
    async function open() {
      try {
        const session = await call<Session>('/play', { id: item.id, convert })
        token = session.token
        if (stopped) return release()
        setAutomatic(!!session.converted)
        async function poll(s: Session) {
          if (stopped) return
          if (s.status === 'error') { setMessage(''); setError(s.message); return }
          if (s.status === 'ready') {
            setMessage('')
            setUrl(base + '/video/' + token)
          } else setMessage(s.message + '，可以随时关闭播放器')
          timer = window.setTimeout(() => {
            void call<Session>('/status/' + token).then(poll).catch(() => {
              if (!stopped) { setUrl(''); setMessage(''); setError('播放连接已中断，请重试。') }
            })
          }, s.status === 'ready' ? 240000 : 1800)
        }
        await poll(session)
      } catch (cause) {
        if (!stopped) { setMessage(''); setError(cause instanceof Error ? cause.message : '连接失败，请重试') }
      }
    }
    void open()
    return () => { stopped = true; clearTimeout(timer); release() }
  }, [item.id, attempt, convert])

  function checkpoint(done = false) {
    const seconds = video.current?.currentTime ?? 0
    if (!done && seconds < 1) return
    try { localStorage.setItem('cinema.local.' + item.id, String(done ? 0 : Math.floor(seconds))) } catch { /* private mode */ }
  }

  return <div className="fl-watch">
    <div className="fl-row"><strong>{item.title} {item.episode > 0 && ' · 第 ' + item.season + ' 季第 ' + item.episode + ' 集'}</strong>
      <button aria-label="关闭播放器" onClick={close}><X size={22} /></button></div>
    {message && <p role="status"><Spinner /> {message}</p>}
    {url && !error && <video key={url} aria-label={item.title} src={url} ref={video} playsInline controls autoPlay
      onLoadedMetadata={event => {
        const last = resume(item.id)
        if (last > 0 && last < event.currentTarget.duration - 3) event.currentTarget.currentTime = last
      }} onTimeUpdate={() => checkpoint()} onEnded={() => { checkpoint(true); setFinished(true) }}
      onError={() => {
        if (convert || automatic) setError('此设备无法播放转换后的影片，请检查可用空间或重试。')
        else setConvert(true)
      }} />}
    {error && <p role="alert">{error} <Button radius="full" onClick={() => {
      setConvert(false); setAttempt(n => n + 1)
    }}>重试播放</Button></p>}
    {url && !convert && !automatic && !error && <Button variant="soft" radius="full"
      onClick={() => { checkpoint(); setConvert(true) }}>没有声音或画面？切换兼容播放</Button>}
    {finished && next && <Button radius="full" onClick={next}>播放下一集</Button>}
  </div>
}

export function FnosLibrary({ query }: { query: string }) {
  const [videos, setVideos] = useState<Video[]>()
  const [revision, setRevision] = useState(0)
  const [failed, setFailed] = useState(false)
  const [selected, setSelected] = useState(() => new URLSearchParams(location.search).get('play') || '')
  const focus = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const controller = new AbortController()
    setFailed(false)
    void call<{ items: Video[] }>('', undefined, controller.signal).then(d => setVideos(d.items))
      .catch(() => { if (!controller.signal.aborted) setFailed(true) })
    return () => controller.abort()
  }, [revision])
  useEffect(() => { if (selected) focus.current?.scrollIntoView({ block: 'nearest' }) }, [selected])

  const groups = new Map<string, Video[]>()
  for (const v of videos || []) {
    if (!v.title.toLowerCase().includes(query)) continue
    const key = JSON.stringify([v.title, v.year, !!v.episode])
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push(v)
  }
  const current = videos?.find(i => i.id === selected)
  const episodes = current?.episode ? videos!.filter(i => i.episode && i.title === current.title && i.year === current.year) : []
  const next = current && episodes[episodes.indexOf(current) + 1]

  return <section className="wrap fl-library" aria-label="本地片库">
    <div className="fl-row"><h2>本地片库</h2><Button radius="full" variant="soft" onClick={() => setRevision(n => n + 1)}>
      <RefreshCw size={15} />刷新片库</Button></div>
    {failed ? <p role="alert">读取失败，请检查影视访问权限或重试。</p> : !videos ? <Spinner /> : <>
      {current && <div ref={focus}>
        <Watch key={current.id} item={current} close={() => setSelected('')} next={next ? () => setSelected(next.id) : undefined} />
        {!!episodes.length && <div className="fl-episodes">{episodes.map(v => <button key={v.id}
          aria-pressed={v.id === selected} onClick={() => setSelected(v.id)}>第 {v.season} 季 · 第 {v.episode} 集</button>)}</div>}
      </div>}
      {!groups.size && <div className="fl-empty"><FolderOpen size={40} />
        <p>{query ? '没有匹配到本地影片。' : '还没有影片，请管理员在「本机与 NAS 片库」中添加文件夹。'}</p></div>}
      <div className="fl-titles">{[...groups].map(([key, films]) => {
        const item = [...films].reverse().find(v => resume(v.id) > 0) || films[0]
        const position = resume(item.id)
        return <button key={key} onClick={() => setSelected(item.id)}>
          {item.episode ? <Clapperboard size={24} /> : <Film size={24} />}
          <span><b>{item.title}</b><small>{[item.year, item.episode ? films.length + ' 集' : '电影',
            position ? '续播 · ' + Math.floor(position / 60) + ' 分钟' : ''].filter(Boolean).join(' · ')}</small></span>
          <Play size={19} /></button>
      })}</div>
    </>}
  </section>
}
