import { useEffect, useRef, useState } from 'react'
import {
  ArrowUpCircle, CircleAlert, CircleCheck, Clapperboard, House, LoaderCircle, RotateCw, WifiOff,
} from 'lucide-react'
import { Alert } from './Auth'
import { ApiError, request } from './http'

const phases = {
  idle: '已是最新版本', checking: '正在检查更新', downloading: '正在下载更新', backup: '正在备份数据',
  installing: '正在安装更新', verifying: '正在检查服务', rollback: '升级未完成，正在自动回退',
  success: '升级成功', restored: '升级未完成，已恢复原版本', failed: '更新未完成', attention: '需要人工处理',
}

type Status = {
  enabled: true
  phase: keyof typeof phases
  current: string
  latest: string | null
  notes: string
  changes: ('hub' | 'cinema')[]
  checkedAt: string | null
  available: boolean
  taskId: string | null
  message: string
}
type Result = Status | { enabled: false }
type Action = 'check' | 'apply'

function running(phase: Status['phase']) {
  return ['checking', 'downloading', 'backup', 'installing', 'verifying', 'rollback'].includes(phase)
}

/** The daemon owns the job. A tab may reconnect, but must never replay a POST. */
export function useSystemUpdates(admin: boolean, accountOpen: boolean) {
  const [result, setResult] = useState<Result>()
  const [pending, setPending] = useState<Action>()
  const [offline, setOffline] = useState(false)
  const [error, setError] = useState('')
  const disabled = result?.enabled === false
  const status = result?.enabled ? result : undefined
  const busy = !!pending || !!status && running(status.phase)

  useEffect(() => {
    if (!admin || disabled || pending) return
    let stopped = false
    let reading = false
    let timer: number
    async function poll() {
      if (reading || document.hidden) return
      reading = true
      window.clearTimeout(timer)
      let delay = 3000
      try {
        const next = await request<Result>('updates')
        if (stopped) return
        setResult(next)
        setOffline(false)
        if (!next.enabled) return
        if (next.phase !== 'idle') setError('')
        delay = running(next.phase) ? 1800 : accountOpen ? 10000 : 60000
      } catch (err) {
        if (stopped) return
        if (err instanceof ApiError && [401, 403, 404].includes(err.status)) {
          setResult({ enabled: false })
          return
        }
        setOffline(true)
      } finally {
        reading = false
      }
      timer = window.setTimeout(poll, delay)
    }
    void poll()
    window.addEventListener('online', poll)
    document.addEventListener('visibilitychange', poll)
    return () => {
      stopped = true
      window.clearTimeout(timer)
      window.removeEventListener('online', poll)
      document.removeEventListener('visibilitychange', poll)
    }
  }, [admin, accountOpen, disabled, pending])

  async function send(action: Action) {
    if (!admin || !status || busy || offline || status.phase === 'attention') return
    if (action === 'apply' && (!status.available || !status.latest)) return
    setError('')
    setPending(action)
    try {
      const body = action === 'apply' ? { version: status.latest } : undefined
      setResult(await request<Status>('updates/' + action, 'POST', body))
    } catch (err) {
      if (err instanceof ApiError && err.status > 0 && err.status < 500) setError(err.message)
      else {
        setOffline(true)
        setError(action === 'apply' ? '未收到升级确认，请先核对当前版本和升级状态。' : '未收到检查结果，请稍后重试。')
      }
    } finally {
      setPending(undefined)
    }
  }

  if (!admin || disabled || (!status && !offline)) return null
  const badge = status?.phase === 'attention' ? '需处理'
    : busy && status?.phase !== 'checking' && pending !== 'check' ? '升级中'
    : status?.phase === 'restored' ? '已回退'
    : status?.available ? '有新版本' : ''
  return { status, busy, pending, offline, error, badge, send }
}

export type Updates = ReturnType<typeof useSystemUpdates>

export function SystemUpdates({ updates, unsaved, back }: {
  updates: NonNullable<Updates>; unsaved: boolean; back: () => void
}) {
  const { status, busy, pending, offline, error, send } = updates
  const phase = status?.phase ?? 'idle'
  const attention = phase === 'attention'
  const warning = attention || ['failed', 'restored', 'rollback'].includes(phase)
  const available = status?.available && status.latest && !attention
  const canApply = available && !busy && !offline
  const checked = status?.checkedAt && new Date(status.checkedAt).toLocaleString('zh-CN', {
    month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit',
  })
  const title = offline ? '正在重新连接更新服务' : pending === 'apply' ? '正在提交升级'
    : pending === 'check' ? phases.checking : phase !== 'idle' ? phases[phase]
    : available ? '发现新版本' : checked ? phases.idle : '等待首次检查'
  const Icon = offline ? WifiOff : busy ? LoaderCircle : warning ? CircleAlert : available ? ArrowUpCircle : CircleCheck

  // Refresh new frontend assets only while this panel is still visible.
  const original = useRef(status?.current)
  const reload = phase === 'success' && original.current && original.current !== status?.current && !unsaved && !offline
  useEffect(() => {
    if (!reload) return
    const timer = window.setTimeout(() => window.location.reload(), 4000)
    return () => window.clearTimeout(timer)
  }, [reload])

  return <div className="system-updates">
    <div className="update-summary" role="status">
      <Icon className={busy && !offline ? 'update-spinner' : ''} size={26} />
      <div><strong>{title}</strong>
        {status && <p>当前版本 {status.current}{status.latest && status.latest !== status.current &&
          <> · 最新版本 {status.latest}</>}</p>}
      </div>
    </div>
    {offline ? <p>连接恢复后会自动显示最新进度。请保持设备通电，无需重复操作。若长时间无法恢复，请联系维护人员。</p>
      : status?.message && <p>{status.message}</p>}
    {reload && <p>页面即将自动刷新。</p>}
    {!offline && attention && <p>请保留设备上的备份并联系维护人员，暂时不要再次升级。</p>}
    {status && (available || (busy && phase !== 'checking')) && <>
      {status.changes.length > 0 && <div className="update-products">
        {status.changes.map(product => <span key={product}>{product === 'hub'
          ? <><House />智能家居</> : <><Clapperboard />影视墙与 LibreTV</>}</span>)}
      </div>}
      {status.notes && <p className="update-notes">{status.notes}</p>}
      <p className="account-note">升级期间中枢、影视墙与 LibreTV 会短暂停止服务。请保持设备通电，升级失败时系统会尝试自动回退。</p>
    </>}
    {canApply && unsaved && <p role="alert">请先保存户型，再进行升级。</p>}
    {!offline && error && <Alert message={error} />}
    <div className="update-check">
      <span>{checked ? '上次检查 ' + checked : '系统会自动检查更新'}</span>
      <button disabled={busy || offline || attention} onClick={() => void send('check')}>
        <RotateCw size={15} />检查更新
      </button>
    </div>
    <div className="actions">
      <button className="secondary" onClick={back}>返回</button>
      {available && <button className="primary" disabled={!canApply || unsaved} onClick={() => void send('apply')}>
        <ArrowUpCircle />一键升级
      </button>}
    </div>
  </div>
}
