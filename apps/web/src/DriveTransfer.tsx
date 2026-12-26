import { useEffect, useState } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { Check, FolderDown, RefreshCw } from 'lucide-react'

type Phase = 'ready' | 'running' | 'saved' | 'submitted' | 'unknown' | 'failed'
type State = { status: Phase; reason?: string }
export type Offer = State & { ticket: string; destination: string }
type View = State | { status: 'offline' | 'expired' | 'sending' | 'busy' }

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
  sending: '正在提交…',
  submitted: '网盘已受理，完成情况请到网盘查看。',
  unknown: '结果未确认，请先到网盘核对，避免重复转存。',
  expired: '转存入口已过期，请重新打开影片详情。',
  offline: '未获取到最新状态，请先查询进度。',
  busy: '该网盘正在转存其他分享，请稍后再试。',
  ready: '',
}

async function request(ticket: string, action: 'start' | 'status', retry = false): Promise<View> {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 8000)
  try {
    const response = await fetch('/api/cinema/transfers/' + action, {
      method: 'POST', cache: 'no-store', signal: controller.signal,
      headers: { 'Content-Type': 'application/json', 'X-Cinema-Action': 'transfer' },
      body: JSON.stringify(retry ? { ticket, retry } : { ticket }),
    })
    if (response.status === 410) return { status: 'expired' }
    if (response.status === 429) return { status: 'busy' }
    if (response.ok) {
      const data: State = await response.json()
      if (['ready', 'running', 'saved', 'submitted', 'unknown', 'failed'].includes(data.status)) return data
    }
  } catch { /* Query the receipt instead of resending an uncertain write. */ }
  finally { clearTimeout(timeout) }
  return { status: 'offline' }
}

export function DriveTransfer({ offer, provider }: { offer: Offer; provider: string }) {
  const [state, setState] = useState<View>(offer)
  const { status } = state
  useEffect(() => {
    if (state.status !== 'running') return
    let active = true
    const timer = window.setTimeout(async () => {
      const latest = await request(offer.ticket, 'status')
      if (active) setState(latest)
    }, 1300)
    return () => { active = false; clearTimeout(timer) }
  }, [state, offer.ticket])

  const canStart = status === 'ready' || status === 'failed' || status === 'busy'
  const working = status === 'running' || status === 'sending'
  const destination = offer.destination.replace(/^(文件夹 ID .{4}).{8,}(.{4})$/, '$1…$2')
  const message = state.status === 'failed'
    ? errors[state.reason ?? ''] ?? '未能转存，请打开分享手动保存。'
    : messages[state.status]
  async function submit() {
    setState({ status: 'sending' })
    setState(await request(offer.ticket, status === 'offline' ? 'status' : 'start', status === 'failed'))
  }

  return <div className="drive-save" data-status={status}>
    <div>
      <span className="drive-folder" title={offer.destination}>整份分享存入 {destination}</span>
      <span role="status" className="drive-state">
        {working && <Spinner size="1" />}
        {status === 'saved' && <Check size={15} />}
        {message}
      </span>
    </div>
    {(canStart || status === 'offline') && <Button size="1" radius="full" variant="soft" onClick={submit}
      aria-label={(status === 'offline' ? '查询进度' : status === 'failed' ? '重试转存' : '一键转存') + ' · ' + provider}>
      {status === 'ready' ? <FolderDown size={15} /> : <RefreshCw size={14} />}
      {status === 'offline' ? '查询进度' : status === 'failed' ? '重试转存' : '一键转存'}
    </Button>}
  </div>
}
