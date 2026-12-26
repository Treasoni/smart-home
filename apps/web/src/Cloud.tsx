import { useEffect, useImperativeHandle, useLayoutEffect, useRef, useState, type Ref } from 'react'
import { Button, Dialog, IconButton, Spinner } from '@radix-ui/themes'
import { ArrowLeft, ChevronRight, Cloud, CloudOff, Folder, FolderOpen, Play, RefreshCw, X } from 'lucide-react'
import { playMedia } from './Playback'
import './cloud.css'

const names = { '115': '115 网盘', quark: '夸克网盘', baidu: '百度网盘' }
type Drive = keyof typeof names
type Item = { id: string; name: string; kind: 'drive' | 'folder' | 'video' }
type Listing = { items: Item[]; error?: string; expired?: boolean }
export type CloudControl = { back: () => boolean; focus: () => void }

async function list(path: Item[], signal: AbortSignal): Promise<Listing> {
  const common = { cache: 'no-store', redirect: 'error', signal } as const
  if (!path.length) {
    const response = await fetch('/api/cinema/cloud', common)
    if (!response.ok) throw new Error()
    const { drives } = await response.json()
    if (!Array.isArray(drives) || !drives.every(key => typeof key === 'string' && Object.hasOwn(names, key))) throw new Error()
    return { items: drives.map((id: Drive) => ({ id, name: names[id], kind: 'drive' })) }
  }
  const response = await fetch('/api/cinema/cloud/list', {
    ...common, method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Smart-Home': '1' },
    body: JSON.stringify({ drive: path[0].id, folder: path.length > 1 ? path.at(-1)!.id : undefined }),
  })
  if (response.status === 410 || response.status === 404) {
    return { items: [], expired: true, error: '目录已过期或发生变化，请重新选择网盘。' }
  }
  if (!response.ok) throw new Error()
  const { items } = await response.json()
  if (!Array.isArray(items) || !items.every(item =>
    item && typeof item.id === 'string' && /^[A-Za-z0-9_-]+$/.test(item.id) &&
    typeof item.name === 'string' && item.name && (item.kind === 'folder' || item.kind === 'video'))) {
    throw new Error()
  }
  return { items }
}

function Player({ item, restore }: { item: Item; restore: () => void }) {
  const video = useRef<HTMLVideoElement>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => playMedia(video.current!, '/api/cinema/cloud/play/' + item.id, () => setFailed(true)),
    [item.id, attempt])
  return <Dialog.Content maxWidth="940px" className="cloud-player"
    onCloseAutoFocus={event => { event.preventDefault(); restore() }}>
    <div>
      <Dialog.Title>{item.name}</Dialog.Title>
      <Dialog.Close><IconButton aria-label="关闭播放" color="gray" radius="full" variant="soft"><X /></IconButton></Dialog.Close>
    </div>
    <Dialog.Description>网盘原文件播放</Dialog.Description>
    <video aria-label="网盘播放器" ref={video} controls playsInline />
    {failed && <div role="alert">
      无法播放。请刷新目录后重试，或换用支持此格式的浏览器。
      <Button variant="soft" radius="full" onClick={() => { setFailed(false); setAttempt(n => n + 1) }}>
        <RefreshCw size={16} />重试播放
      </Button>
    </div>}
  </Dialog.Content>
}

type Props = {
  ref?: Ref<CloudControl>; canManage?: boolean; query: string; clear: () => void
  onPlay?: (title: string, provider: string, id: string) => void
}

export function CloudBrowser({ ref, canManage, query, clear, onPlay }: Props) {
  const [path, setPath] = useState<Item[]>([])
  const [page, setPage] = useState<Listing>()
  const [playing, setPlaying] = useState<Item>()
  const container = useRef<HTMLElement>(null)
  const restore = useRef('')
  const requested = useRef(onPlay ? null : new URLSearchParams(location.search).get('drive'))
  const source = useRef<HTMLButtonElement | null>(null)
  const current = path.at(-1)
  const term = query.trim().toLowerCase()
  const visible = page?.items.filter(item => item.name.toLowerCase().includes(term)) ?? []

  function change(next: Item[]) {
    restore.current = next.length < path.length ? path[next.length].name : ''
    setPlaying(undefined)
    clear()
    setPage(undefined)
    setPath(next)
    window.scrollTo(0, 0)
  }
  function back() {
    if (playing) setPlaying(undefined)
    else if (path.length) change(path.slice(0, -1))
    else return false
    return true
  }
  function focus() {
    const root = container.current
    if (!root || root.closest('[inert]')) return
    const children = root.querySelectorAll<HTMLButtonElement>('.cloud-item')
    const target = [...children].find(node => node.title === restore.current)
      ?? children[0] ?? root.querySelector<HTMLButtonElement>('.cloud-status button, .cloud-back, .cloud-refresh')
    if (!target) return
    target.focus({ preventScroll: true })
    target.scrollIntoView({ block: 'nearest' })
    restore.current = ''
  }
  useImperativeHandle(ref, () => ({ back, focus }))

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => controller.abort(), 20000)
    let active = true
    list(path, controller.signal)
      .then(result => {
        if (!active) return
        // A shortcut can only open a drive from this installation's published list.
        if (!path.length && requested.current !== null) {
          const match = result.items.find(item => item.id === requested.current)
          if (match) { setPath([match]); return }
          requested.current = null
          const root = new URL(location.href)
          root.searchParams.delete('drive')
          history.replaceState(null, '', root)
        }
        setPage(result)
      })
      .catch(() => { if (active) setPage({ items: [], error: '暂时无法读取目录，请重试或联系管理员检查网盘授权。' }) })
      .finally(() => clearTimeout(timer))
    return () => { active = false; clearTimeout(timer); controller.abort() }
  }, [path])

  useLayoutEffect(() => {
    if (page && onPlay && (document.activeElement === document.body ||
        document.activeElement?.matches('.tv-header [aria-current], .cloud-browser button'))) focus()
  }, [page])

  // Keep private directory names and short-lived playback identifiers out of browser history.
  useEffect(() => {
    if (onPlay) return
    // Commit a "watch now" shortcut only after its drive has rendered. An
    // intervening render with an empty path must not navigate back to the list.
    if (current && requested.current !== null) {
      requested.current = null
      if (!history.state?.cloud) {
        const url = new URL(location.href)
        const root = new URL(url)
        root.searchParams.delete('drive')
        history.replaceState(null, '', root)
        history.pushState({ cloud: true }, '', url)
      }
    }
    if (current && !history.state?.cloud) history.pushState({ cloud: true }, '')
    if (!current && requested.current === null && history.state?.cloud) history.back()
    function pop() {
      if (!current || history.state?.cloud) return
      history.pushState({ cloud: true }, '')
      back()
    }
    function escape(e: KeyboardEvent) {
      if (e.key === 'Escape' && !playing && !e.defaultPrevented && !(e.target instanceof HTMLInputElement) &&
          !document.querySelector('[role="dialog"]')) back()
    }
    window.addEventListener('popstate', pop)
    window.addEventListener('keydown', escape)
    return () => { window.removeEventListener('popstate', pop); window.removeEventListener('keydown', escape) }
  })

  const refresh = () => change([...path])
  return <section ref={container} className="wrap cloud-browser" aria-labelledby="cloud-title">
    <div className="cloud-heading">
      {current && <button className="cloud-back" aria-label="返回上一级" onClick={back}><ArrowLeft /></button>}
      <div>
        <h2 id="cloud-title" title={current?.name}>{current?.name ?? '家庭网盘'}</h2>
        <p>{current ? path.length > 1 ? path.slice(0, -1).map(item => item.name).join('  /  ') : '共享目录'
          : '浏览家人共享的文件夹，选择影片直接播放。'}</p>
      </div>
      {page && !page.error && <button className="cloud-refresh" aria-label="刷新目录" onClick={refresh}>
        <RefreshCw />
      </button>}
    </div>
    {visible.length ? <div className="cloud-grid" data-drives={!current}>
      {visible.map(item => <button className="cloud-item" data-kind={item.kind} data-drive={path[0]?.id ?? item.id}
        key={item.id} title={item.name}
        aria-label={(item.kind === 'video' ? '播放 ' : item.kind === 'folder' ? '打开 ' : '') + item.name}
        onClick={e => {
          if (item.kind !== 'video') return change([...path, item])
          if (onPlay) return onPlay(item.name, path[0].name, item.id)
          source.current = e.currentTarget
          setPlaying(item)
        }}>
        <span className="cloud-symbol">{item.kind === 'drive' ? <Cloud /> :
          item.kind === 'folder' ? <Folder /> : <Play fill="currentColor" />}</span>
        <span className="cloud-caption"><strong>{item.name}</strong>
          <small>{item.kind === 'drive' ? '打开网盘' : item.kind === 'folder' ? '文件夹' : '播放视频'}</small></span>
        <ChevronRight />
      </button>)}
    </div> : <div className="cloud-status" role="status">
      {!page ? <><Spinner size="3" />正在读取网盘…</> : page.error ?
        <><CloudOff /><p>{page.error}</p>{page.expired ?
          <button onClick={() => change([])}><ArrowLeft />返回网盘列表</button> :
          <button onClick={refresh}><RefreshCw />重试</button>}</>
        : page.items.length ? <><FolderOpen />当前目录中没有匹配的名称<button onClick={clear}>清除搜索</button></>
        : current ? <><FolderOpen />这个目录里还没有可播放的视频或文件夹</>
        : <><Cloud /><p>还没有共享的网盘</p>
          {canManage ? <a href="/setup">设置网盘<ChevronRight /></a> : <small>请管理员在影院设置中选择共享目录。</small>}</>}
    </div>}
    {playing && <Dialog.Root open onOpenChange={open => { if (!open) setPlaying(undefined) }}>
      <Player item={playing} restore={() => source.current?.focus()} />
    </Dialog.Root>}
  </section>
}
