import { useEffect, useState } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { Check, FolderDown, Play, RefreshCw } from 'lucide-react'

type Phase = 'ready' | 'running' | 'saved' | 'submitted' | 'unknown' | 'failed'
type Action = 'start' | 'status' | 'rescan'
type Problem = 'offline' | 'expired' | 'busy'
type Ingest = 'mounting' | 'scanning' | 'ready' | 'mount_failed' | 'no_match' | 'scan_failed' | 'timeout'
export type WatchItem = { label: string; url: string; provider: string; code: string }
type State = { status: Phase; reason?: string; ingest?: Ingest | null; playback?: WatchItem[] | null }
export type Offer = State & { ticket: string; destination: string }
type View = { data: State; pending?: Action; problem?: Problem; checked?: boolean }

export function isLibraryUrl(url: string) {
  return typeof url === 'string' && /^\/api\/cinema\/play\/[A-Za-z0-9_-]{1,128}$/.test(url)
}

const errors: Record<string, string> = {
  auth: '网盘登录已失效，请更新服务端登录信息。',
  code: '提取码缺失或不正确，请打开分享核对。',
  expired: '分享已失效，请选择其他结果。',
  conflict: '已有同名内容，请到目标目录核对。',
  limit: '容量或转存数量受限，请在网盘内处理。',
  service: '网盘暂时无法处理，请稍后重试。',
  invalid: '分享信息不完整，请打开原链接。',
  blocked: '网盘需要验证，请打开分享手动处理。',
  network: '未能连接网盘，请稍后重试。',
  destination: '请检查服务端配置的转存目录。',
  empty: '分享中没有可转存的内容。',
}

const messages = {
  saved: '已转存',
  running: '正在转存…',
  submitted: '网盘已受理，完成情况请到网盘查看。',
  unknown: '结果未确认，请先到网盘核对，避免重复转存。',
  expired: '转存入口已过期，请重新打开影片详情。',
  offline: '未获取到最新状态，请先查询进度。',
  busy: '任务较多，请稍后查询进度。',
  ready: '',
}

const ingestMessages = {
  mounting: '正在挂载网盘文件…',
  scanning: '正在刷新 Jellyfin 片库…',
  ready: '已入库',
  mount_failed: '挂载失败，请检查网盘目录和连接。',
  no_match: '未找到匹配的视频，请核对网盘文件。',
  scan_failed: '片库刷新失败，请检查 Jellyfin 连接。',
  timeout: '暂未确认入库，稍后可重试。',
}

const waiting = { start: '正在提交…', status: '正在查询进度…', rescan: '正在重新入库…' }

function feedback({ data, pending, problem, checked }: View, missing: boolean) {
  if (pending) return waiting[pending]
  if (problem) return messages[problem]
  const { status, ingest, reason } = data
  if (ingest) {
    const prefix = status === 'saved' ? '已转存 · ' : status === 'submitted' ? '网盘已受理 · ' : ''
    if (missing) return prefix + (checked ? '已入库，暂未获取到播放入口。' : '正在获取播放入口…')
    return prefix + ingestMessages[ingest]
  }
  if (status === 'failed') return errors[reason ?? ''] ?? '未能转存，请打开分享手动保存。'
  return messages[status]
}

async function request(ticket: string, action: Action, current: State, controller = new AbortController()): Promise<View> {
  const timeout = window.setTimeout(() => controller.abort(), 8000)
  const retry = action === 'start' && current.status === 'failed'
  try {
    const response = await fetch('/api/cinema/transfers/' + action, {
      method: 'POST', cache: 'no-store', redirect: 'error', signal: controller.signal,
      headers: { 'Content-Type': 'application/json', 'X-Cinema-Action': 'transfer' },
      body: JSON.stringify(retry ? { ticket, retry } : { ticket }),
    })
    if (response.status === 410) return { data: current, problem: 'expired' }
    if (response.status === 429) return { data: current, problem: 'busy' }
    if (response.ok) {
      const data: State = await response.json()
      if (['ready', 'running', 'saved', 'submitted', 'unknown', 'failed'].includes(data.status)
          && (data.ingest == null || Object.hasOwn(ingestMessages, data.ingest))) {
        // Offers omit playback tickets. Refresh a ready receipt once, then leave retries to the user.
        return { data, checked: action === 'status' && current.ingest === 'ready' }
      }
    }
  } catch { /* Query the receipt instead of resending an uncertain write. */ }
  finally { clearTimeout(timeout) }
  return { data: current, problem: 'offline' }
}

export function DriveTransfer({ offer, provider, play }: {
  offer: Offer; provider: string; play: (item: WatchItem) => void
}) {
  const [view, setView] = useState<View>({ data: offer })
  const { data, problem, pending } = view
  const { status, ingest } = data
  const items = ingest === 'ready' && Array.isArray(data.playback)
    ? data.playback.filter(item => isLibraryUrl(item?.url) && typeof item.label === 'string' && item.label.trim())
    : []
  const missing = ingest === 'ready' && !items.length
  const loading = missing && !view.checked
  const polling = status === 'running' || ingest === 'mounting' || ingest === 'scanning' || loading

  useEffect(() => {
    if (!polling || pending || problem) return
    let active = true
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      const latest = await request(offer.ticket, 'status', data, controller)
      if (active) setView(latest)
    }, loading ? 0 : 1300)
    return () => { active = false; controller.abort(); clearTimeout(timer) }
  }, [data, offer.ticket, loading, polling, pending, problem])

  const working = Boolean(pending || (!problem && polling))
  let action: Action | undefined
  if (!working && problem !== 'expired') {
    if (problem || missing) action = 'status'
    else if (ingest && ingest !== 'ready') action = 'rescan'
    else if (!ingest && (status === 'ready' || status === 'failed')) action = 'start'
  }
  const completed = items.length > 0 || (!ingest && status === 'saved')
  const appearance = working ? 'running' : problem || action === 'rescan' || missing || status === 'failed'
    ? 'failed' : completed ? 'saved' : status
  const button = action === 'status' ? '查询进度' : action === 'rescan' ? '重试入库'
    : status === 'failed' ? '重试转存' : '一键转存'
  const destination = offer.destination.replace(/^(文件夹 ID .{4}).{8,}(.{4})$/, '$1…$2')

  async function submit() {
    if (!action) return
    setView({ data, pending: action })
    setView(await request(offer.ticket, action, data))
  }

  return <>
    <div className="drive-save" data-status={appearance}>
      <div>
        <span className="drive-folder" title={offer.destination}>整份分享存入 {destination}</span>
        <span role="status" className="drive-state">
          {working && <Spinner size="1" />}
          {appearance === 'saved' && <Check size={15} aria-hidden="true" />}
          {feedback(view, missing)}
        </span>
      </div>
      {action && <Button size="1" radius="full" variant="soft" onClick={submit} aria-label={button + ' · ' + provider}>
        {action === 'start' && status === 'ready' ? <FolderDown size={15} /> : <RefreshCw size={14} />}
        {button}
      </Button>}
    </div>
    {items.length > 0 && <div className="drive-play" role="group" aria-label={provider + ' · Jellyfin 播放'}>
      {items.map((item, index) => <Button key={index} size="2" radius="full" variant="soft"
        onClick={() => play({ ...item })}>
        <Play size={14} fill="currentColor" aria-hidden="true" />播放 {item.label}
      </Button>)}
    </div>}
  </>
}
