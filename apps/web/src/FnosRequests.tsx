import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { AlertDialog, Button, IconButton, Spinner } from '@radix-ui/themes'
import { BellPlus, BellRing, Check, Clapperboard, RefreshCw, Tv, X } from 'lucide-react'
import { type Film, offlinePreview } from './catalog'
import { Art } from './shelf'
import { FollowProgress, type Follow, validFollow } from './FnosFollows'
import { isQuality, QualityPicker, QualityResult, type Quality } from './FnosQuality'

export type Target = Pick<Film, 'id' | 'kind' | 'title' | 'year'> & { season?: number; episode?: number; quality?: Quality }
const labels = {
  cloud_saved: '已存到网盘', cloud_check: '请核对网盘',
  queued: '已订阅', checking: '核对片库中', searching: '正在找片', waiting: '等待重试',
  transferring: '正在转存', verifying: '核对网盘', review: '等待核对', submitted: '等待收录', ready: '已入库', cancelled: '已取消',
}
export type Subscription = {
  id: string; target: Target; status: keyof typeof labels; message: string
  attempts: number; next_run: number | null; updated_at: number; managed?: boolean
  qualities?: Quality[]
  other_providers?: string[]
  quality_scope?: 'preferred' | 'alternative'
}
export type Requests = ReturnType<typeof useRequests>
const endpoint = '/api/cinema/requests'
const nextCheck = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
class RequestProblem extends Error {}

function same(a: Target, b: Target) {
  return a.id === b.id && a.kind === b.kind && (a.season ?? null) === (b.season ?? null)
    && (a.episode ?? null) === (b.episode ?? null)
}

function valid(item: Subscription) {
  return item && typeof item.id === 'string' && typeof item.target?.title === 'string'
    && typeof item.target.id === 'string' && Number.isInteger(item.attempts)
    && (item.target.quality == null || isQuality(item.target.quality))
    && (item.qualities === undefined || (Array.isArray(item.qualities) && item.qualities.every(isQuality)))
    && (item.other_providers === undefined || (Array.isArray(item.other_providers)
      && item.other_providers.every(name => ['115 网盘', '夸克网盘', '百度网盘', '阿里云盘'].includes(name))))
    && (item.quality_scope === undefined || item.quality_scope === 'preferred' || item.quality_scope === 'alternative')
    && (item.next_run === null || Number.isFinite(new Date(item.next_run * 1000).getTime()))
    && typeof item.message === 'string' && Object.hasOwn(labels, item.status)
}

async function call(path = '', body?: object, timeoutMs = 9000) {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(endpoint + path, {
      cache: 'no-store', redirect: 'error', signal: controller.signal,
      ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Cinema-Action': 'request' },
        body: JSON.stringify(body) } : {}),
    })
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) throw new RequestProblem('请刷新页面重新登录。')
      if ([404, 409, 422, 429, 503].includes(response.status)) {
        const result = await response.json()
        if (typeof result.detail === 'string') throw new RequestProblem(result.detail)
      }
      throw new Error()
    }
    return await response.json()
  } finally { clearTimeout(timeout) }
}

// Poll the shared, scoped list. Local bookmarks are never used as subscription input.
export function useRequests(showList: boolean) {
  const [items, setItems] = useState<Subscription[]>()
  const [follows, setFollows] = useState<Follow[]>()
  const [live, setLive] = useState(false)
  const [player, setPlayer] = useState('')
  const [wallOnly, setWallOnly] = useState(false)
  const lastLive = useRef<boolean | undefined>(undefined)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [revision, setRevision] = useState(0)
  const previous = useRef<Subscription[] | undefined>(undefined)
  const version = useRef(0)
  const reading = useRef<number | null>(null)
  const writing = useRef(false)
  const accept = useCallback((rows: Subscription[]) => {
    const before = previous.current
    if (before && rows.some(row => row.status === 'ready' &&
      !before.some(old => old.id === row.id && old.status === 'ready'))) {
      setRevision(n => n + 1)
    }
    previous.current = rows
    setItems(rows)
    setError('')
  }, [])
  const refresh = useCallback(async () => {
    if (writing.current || reading.current === version.current) return
    const own = ++version.current
    reading.current = own
    try {
      const data = await call()
      if (!Array.isArray(data.items) || !data.items.every(valid)) throw new Error()
      if (data.follows !== undefined && (!Array.isArray(data.follows) || !data.follows.every(validFollow))) throw new Error()
      if (own === version.current) {
        setFollows(data.follows)
        const mode = data.live === true
        if (lastLive.current !== undefined && lastLive.current !== mode) setRevision(n => n + 1)
        lastLive.current = mode
        setLive(mode)
        setWallOnly(data.wall_only === true)
        setPlayer(data.player === 'infuse' ? 'Infuse' : data.player === 'filmly' ? '网易爆米花'
          : data.player === 'quark' ? '夸克网盘 App' : data.player === 'fnos' ? '飞牛影视' : '常用播放器')
        accept(data.items)
      }
    } catch (cause) {
      if (own === version.current) {
        setItems(undefined)
        setError(cause instanceof RequestProblem ? cause.message : '暂时无法读取家庭订阅，请刷新重试。')
      }
    } finally {
      if (reading.current === own) reading.current = null
    }
  }, [accept])
  const active = items?.some(row => !['ready', 'cloud_saved', 'cloud_check'].includes(row.status))
    || follows?.some(row => row.status === 'tracking' || row.status === 'checking')
  const looking = items?.some(row => row.status === 'queued' || row.status === 'searching')
  useEffect(() => {
    const update = () => { if (!document.hidden) void refresh() }
    update()
    document.addEventListener('visibilitychange', update)
    return () => {
      document.removeEventListener('visibilitychange', update)
      version.current++
    }
  }, [refresh, showList])
  useEffect(() => {
    const timer = window.setInterval(() => { if (!document.hidden) void refresh() },
      looking ? 1200 : showList || active ? 4500 : 30000)
    return () => clearInterval(timer)
  }, [active, looking, refresh, showList])

  async function change(target: Target, cancelId?: string) {
    if (writing.current) return
    writing.current = true
    version.current++ // A GET started before this change must not undo it.
    setBusy(true)
    try {
      const item: Subscription = await (cancelId
        ? call('/' + encodeURIComponent(cancelId) + '/cancel', {}) : call('', target))
      if (!valid(item) || !same(target, item.target) || (cancelId && item.id !== cancelId)) throw new Error()
      const others = (previous.current ?? []).filter(row => row.id !== item.id && !same(item.target, row.target))
      accept(item.status === 'cancelled' ? others : [item, ...others])
    } catch (cause) {
      setItems(undefined)
      setError(cause instanceof RequestProblem ? cause.message : '操作结果待核实，请刷新订阅查看进度。')
    } finally {
      setBusy(false)
      writing.current = false
    }
  }
  async function lower(item: Subscription, quality: Quality) {
    if (writing.current) return
    writing.current = true
    version.current++
    setBusy(true)
    try {
      const result: Subscription = await call('/' + encodeURIComponent(item.id) + '/quality', { quality })
      if (!valid(result) || result.id !== item.id || result.target.quality !== quality) throw new Error()
      accept((previous.current ?? []).map(row => row.id === result.id ? result : row))
    } catch (cause) {
      setError(cause instanceof RequestProblem ? cause.message : '画质选择待核实，请刷新订阅。')
    } finally {
      setBusy(false)
      writing.current = false
    }
  }
  const episodes = useCallback(async (target: Target) => {
    try {
      const data = await call('/episodes', { target }, 45000)
      if (!data.target || !same(data.target, target) || data.target.title !== target.title || data.target.year !== target.year)
        throw new RequestProblem('影片资料已更新，请重新打开详情。')
      return data.episodes
    } catch (cause) {
      throw cause instanceof RequestProblem ? cause : new RequestProblem('暂时无法读取剧集目录，请稍后重试。')
    }
  }, [])

  async function follow(path: string, body: object) {
    if (writing.current) throw new RequestProblem('其他操作正在提交，请稍后再试。')
    writing.current = true
    version.current++
    setBusy(true)
    try {
      const result = await call('/follows' + path, body, 45000)
      if (path ? result.ok !== true : !validFollow(result)) throw new Error()
    } catch (cause) {
      throw cause instanceof RequestProblem ? cause : new RequestProblem('提交结果待核实，请到「想看」中查看进度。')
    } finally {
      writing.current = false
      await refresh()
      setBusy(false)
    }
  }
  return { items, error, busy, refresh, change, lower, revision, live, wallOnly, player, follows, episodes, follow }
}

// Store opaque IDs only. Acknowledging a notice on one device does not hide it from another.
const readKey = 'cinema.fnos.read.v1'
function readNotices(): string[] {
  try {
    const ids = JSON.parse(localStorage.getItem(readKey) || '[]')
    return Array.isArray(ids) ? ids.filter(id => typeof id === 'string').slice(-500) : []
  } catch { return [] }
}

export function Arrivals({ requests, view }: { requests: Requests; view: () => void }) {
  const [read, setRead] = useState(readNotices)
  useEffect(() => {
    const sync = (event: StorageEvent) => { if (event.key === readKey) setRead(readNotices()) }
    window.addEventListener('storage', sync)
    return () => window.removeEventListener('storage', sync)
  }, [])
  // Keep the notification window within the local acknowledgement budget for long series.
  const fresh = requests.items?.filter(item => item.status === 'ready' || item.status === 'cloud_saved').slice(0, 500)
    .filter(item => !read.includes(item.id)) ?? []
  if (!fresh.length) return null
  const { title, episode, season } = fresh[0].target
  function dismiss() {
    const ids = [...new Set([...read, ...readNotices(), ...fresh.map(row => row.id)])].slice(-500)
    setRead(ids)
    try { localStorage.setItem(readKey, JSON.stringify(ids)) } catch { /* Current page only. */ }
  }
  return <div className="fn-arrivals" role="status">
    <BellRing size={19} />
    <div>
      <strong>{requests.wallOnly ? '已存到网盘 · ' + fresh.length + ' 项'
        : (requests.live ? '飞牛影视' : '模拟片库') + ' · ' + (fresh.length === 1 ? '新入库' : fresh.length + ' 项新入库')}</strong>
      <p>{title}{episode && ' 第' + season + '季第' + episode + '集'}</p>
    </div>
    <Button variant="soft" radius="full" onClick={() => { dismiss(); view() }}>查看订阅</Button>
    <IconButton radius="full" color="gray" variant="ghost" aria-label="关闭入库提醒" onClick={dismiss}><X size={17} /></IconButton>
  </div>
}

function progress(item: Subscription, requests: Requests) {
  return item.status === 'submitted' && !requests.live && !requests.wallOnly ? '已收到模拟回执，尚未确认入库。' : item.message
}

export function Want({ requests, target }: { requests: Requests; target: Target }) {
  const { items, busy, error, refresh, change } = requests
  const [quality, setQuality] = useState<Quality>()
  const item = items?.find(row => same(row.target, target))
  const series = target.kind === 'tv' && target.episode == null
  return <div className="fn-want">
    {error ? <><p role="alert">{error}</p>
      <Button radius="full" variant="soft" onClick={refresh}>刷新订阅</Button></>
      : item ? <><p role="status"><Check size={17} />已加入家庭订阅 · {labels[item.status]}
        <span>{progress(item, requests)}</span></p>
        <QualityResult item={item} requests={requests} /></>
        : <>
          {!requests.wallOnly && <p>{!target.year ? '年份不详，登记后等待核对。'
            : series ? '仅登记这部剧，等待核对季集。' : '家人共享订阅，关掉页面后仍会继续查找。'}
            <span>{requests.live ? '管理员确认转存后，片库会自动核对收录。' : '仅模拟获取，不会下载或转存文件。'}</span></p>}
          <QualityPicker value={quality} set={setQuality} disabled={busy} />
          <Button radius="full" className="fn-want-action" disabled={!items || busy} onClick={() => change({ ...target, quality })}>
            {!items || busy ? <Spinner /> : <BellPlus size={16} />}{target.episode ? '想看这集' : '想看'}
          </Button>
        </>}
  </div>
}

function Cancel({ item, requests }: { item: Subscription; requests: Requests }) {
  const { title, season, episode } = item.target
  return <AlertDialog.Root>
    <AlertDialog.Trigger>
      <Button radius="full" color="gray" variant="soft" disabled={requests.busy}>取消订阅</Button>
    </AlertDialog.Trigger>
    <AlertDialog.Content maxWidth="400px">
      <AlertDialog.Title>取消家庭订阅？</AlertDialog.Title>
      <AlertDialog.Description size="2">
        《{title}》{episode && '第' + season + '季第' + episode + '集'}会从全家的订阅列表移除。
        已入库的影片和本机收藏都会保留。{(requests.live || requests.wallOnly) && '已提交的网盘转存无法撤回。'}
      </AlertDialog.Description>
      <div className="fn-request-actions">
        <AlertDialog.Cancel><Button radius="full" variant="soft" color="gray">保留订阅</Button></AlertDialog.Cancel>
        <AlertDialog.Action><Button radius="full" color="red"
          onClick={() => requests.change(item.target, item.id)}>确认取消</Button></AlertDialog.Action>
      </div>
    </AlertDialog.Content>
  </AlertDialog.Root>
}

export function FamilyList({ requests, films, term, preview }: {
  requests: Requests; films: Film[]; term: string; preview: (target: Target) => ReactNode
}) {
  const { items, error, refresh, busy } = requests
  const follows = requests.follows?.filter(item => item.target.title.toLowerCase().includes(term)) ?? []
  const rows = items?.filter(item => !item.managed && item.target.title.toLowerCase().includes(term))
  return <section className="wrap fn-requests" aria-label="家庭订阅">
    <div className="shelf-header">
      <h2>家庭订阅</h2>
      <span className="source-note">全家共享</span>
      <IconButton radius="full" variant="soft" color="gray" ml="auto" aria-label="刷新订阅" disabled={busy} onClick={refresh}>
        <RefreshCw size={16} />
      </IconButton>
    </div>
    {error ? <p role="alert">{error}</p> : !rows ? <p role="status"><Spinner /> 正在读取订阅</p>
      : !rows.length && !follows.length ? <p>{term ? '家庭订阅中没有匹配的影片。' : requests.follows
        ? '在影片详情里点「想看」或「智能追剧」，就能在这里查看进度。'
        : '在未入库影片的详情里点「想看」，就能在这里查看找片进度。'}</p>
      : <>
        <p>关掉页面后仍会继续查找。{requests.wallOnly ? '保存到网盘后，请用「' + requests.player + '」打开影片。'
          : requests.live ? '飞牛确认收录后会在这里提醒你。' : '当前使用模拟片库，不会下载或转存真实文件。'}</p>
        {requests.wallOnly && requests.player === '网易爆米花' && <p>若播放器里没有对应网盘，可直接用网盘 App 观看。</p>}
        {follows.map(item => <FollowProgress key={item.id} rule={item} requests={requests} preview={preview}
          film={[...films, ...offlinePreview.items].find(row => row.id === item.target.id)} />)}
        {!!rows.length && <ul>{rows.map(item => {
          const { title, kind, id, year, season, episode } = item.target
          const film = [...films, ...offlinePreview.items].find(row => row.id === id)
          const ready = item.status === 'ready' || item.status === 'cloud_saved'
          return <li key={item.id} aria-label={title + (episode ? ' 第' + season + '季第' + episode + '集' : '')}>
            <div className="poster">{film ? <Art film={film} /> : kind === 'movie' ? <Clapperboard /> : <Tv />}</div>
            <div className="fn-request-info">
              <h3>{title}</h3>
              <span>{[year, episode ? '第' + season + '季第' + episode + '集' : kind === 'movie' ? '电影' : '剧集'].filter(Boolean).join(' · ')}</span>
            </div>
            <div className="fn-request-progress">
              <span className="fn-state" data-status={ready ? 'present' : 'unverified'}>{labels[item.status]}</span>
              <p>{progress(item, requests)}</p>
              <QualityResult item={item} requests={requests} />
              {!ready && <small>已尝试 {item.attempts} 次{item.next_run != null && ' · 下次检查 ' + nextCheck.format(item.next_run * 1000)}</small>}
            </div>
            <div className="fn-request-actions">
              {item.status === 'ready' && preview(item.target)}
              <Cancel item={item} requests={requests} />
            </div>
          </li>
        })}</ul>}
      </>}
  </section>
}
