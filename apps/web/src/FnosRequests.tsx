import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { AlertDialog, Button, IconButton, Spinner } from '@radix-ui/themes'
import { BellPlus, Check, Clapperboard, RefreshCw, Tv } from 'lucide-react'
import { type Film, offlinePreview } from './catalog'
import { Art } from './shelf'

export type Target = Pick<Film, 'id' | 'kind' | 'title' | 'year'> & { season?: number; episode?: number }
const labels = {
  queued: '已订阅', checking: '核对片库中', searching: '正在找片', waiting: '等待重试',
  review: '等待核对', submitted: '等待收录', ready: '已入库', cancelled: '已取消',
}
type Subscription = {
  id: string; target: Target; status: keyof typeof labels; message: string
  attempts: number; next_run: number | null; updated_at: number
}
type Requests = ReturnType<typeof useRequests>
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
    && (item.next_run === null || Number.isFinite(new Date(item.next_run * 1000).getTime()))
    && typeof item.message === 'string' && Object.hasOwn(labels, item.status)
}

async function call(path = '', body?: object) {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 9000)
  try {
    const response = await fetch(endpoint + path, {
      cache: 'no-store', redirect: 'error', signal: controller.signal,
      ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Cinema-Action': 'request' },
        body: JSON.stringify(body) } : {}),
    })
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) throw new RequestProblem('请刷新页面重新登录。')
      if ([409, 422, 429].includes(response.status)) {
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
      if (own === version.current) accept(data.items)
    } catch (cause) {
      if (own === version.current) {
        setItems(undefined)
        setError(cause instanceof RequestProblem ? cause.message : '暂时无法读取家庭订阅，请刷新重试。')
      }
    } finally {
      if (reading.current === own) reading.current = null
    }
  }, [accept])
  const active = items?.some(row => row.status !== 'ready')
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
      showList || active ? 4500 : 30000)
    return () => clearInterval(timer)
  }, [active, refresh, showList])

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
  return { items, error, busy, refresh, change, revision }
}

export function Want({ requests, target }: { requests: Requests; target: Target }) {
  const { items, busy, error, refresh, change } = requests
  const item = items?.find(row => same(row.target, target))
  const series = target.kind === 'tv' && target.episode == null
  return <div className="fn-want">
    {error ? <><p role="alert">{error}</p>
      <Button radius="full" variant="soft" onClick={refresh}>刷新订阅</Button></>
      : item ? <p role="status"><Check size={17} />已加入家庭订阅 · {labels[item.status]}
        <span>{item.status === 'submitted' ? '已收到模拟回执，尚未确认入库。' : '在「想看」里查看进度。'}</span></p>
        : <>
          <p>{!target.year ? '年份不详，登记后等待核对。'
            : series ? '仅登记这部剧，等待核对季集。' : '家人共享订阅，关掉页面后仍会继续查找。'}
            <span>仅模拟获取，不会下载或转存文件。</span></p>
          <Button radius="full" className="fn-want-action" disabled={!items || busy} onClick={() => change(target)}>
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
        已入库的影片和本机收藏都会保留。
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
  const rows = items?.filter(item => item.target.title.toLowerCase().includes(term))
  return <section className="wrap fn-requests" aria-label="家庭订阅">
    <div className="shelf-header">
      <h2>家庭订阅</h2>
      <span className="source-note">全家共享</span>
      <IconButton radius="full" variant="soft" color="gray" ml="auto" aria-label="刷新订阅" disabled={busy} onClick={refresh}>
        <RefreshCw size={16} />
      </IconButton>
    </div>
    {error ? <p role="alert">{error}</p> : !rows ? <p role="status"><Spinner /> 正在读取订阅</p>
      : rows.length === 0 ? <p>{term ? '家庭订阅中没有匹配的影片。' : '在未入库影片的详情里点「想看」，就能在这里查看找片进度。'}</p>
      : <>
        <p>关掉页面后仍会继续查找。当前使用模拟片库，不会下载或转存真实文件。</p>
        <ul>{rows.map(item => {
          const { title, kind, id, year, season, episode } = item.target
          const film = [...films, ...offlinePreview.items].find(row => row.id === id)
          const ready = item.status === 'ready'
          return <li key={item.id} aria-label={title + (episode ? ' 第' + season + '季第' + episode + '集' : '')}>
            <div className="poster">{film ? <Art film={film} /> : kind === 'movie' ? <Clapperboard /> : <Tv />}</div>
            <div className="fn-request-info">
              <h3>{title}</h3>
              <span>{[year, episode ? '第' + season + '季第' + episode + '集' : kind === 'movie' ? '电影' : '剧集'].filter(Boolean).join(' · ')}</span>
            </div>
            <div className="fn-request-progress">
              <span className="fn-state" data-status={ready ? 'present' : 'unverified'}>{labels[item.status]}</span>
              <p>{item.status === 'submitted' ? '已收到模拟回执，尚未确认入库。' : item.message}</p>
              {!ready && <small>已尝试 {item.attempts} 次{item.next_run != null && ' · 下次检查 ' + nextCheck.format(item.next_run * 1000)}</small>}
            </div>
            <div className="fn-request-actions">
              {ready && preview(item.target)}
              <Cancel item={item} requests={requests} />
            </div>
          </li>
        })}</ul>
      </>}
  </section>
}
