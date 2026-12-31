import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { BookOpen, ChevronDown, CircleCheck, ExternalLink } from 'lucide-react'
import { admin, Alert, Input, RequestError } from './setup-client'

type Status = { available: boolean; connected: boolean; origin: string; revision: number }
type Start = { ticket: string; authorization_url: string; expires_in: number }
type Action = '' | '/start' | '/finish' | '/disconnect' | '/cancel'

function nasAddress(address: string) {
  // Check the literal host too. URL alone would turn abbreviated or hex input into a private IP.
  const match = /^https?:\/\/([a-z0-9.\[\]:-]+)(?:\/v)?\/?$/i.exec(address)
  if (!match) return
  try {
    const url = new URL(address)
    if (url.port === '0' || !['/', '/v', '/v/'].includes(url.pathname)) return
    if (url.protocol === 'http:') {
      const host = match[1].replace(/:\d+$/, '')
      if (host !== url.hostname || !/^(?:10\.\d+|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d+\.\d+$/.test(host)) return
    }
    return url
  } catch { return }
}

function trustedLogin(address: URL, raw: string) {
  try {
    const url = new URL(raw)
    return /^https?:\/\/[a-z0-9.\[\]:-]+\/signin(?:\?[^\s#\\]*)?$/i.test(raw)
      && url.origin === address.origin && url.pathname === '/signin'
  } catch { return false }
}

function DriveGuide() {
  return <details className="fw-help">
    <summary><BookOpen size={17} />如何在飞牛连接 115、夸克和百度网盘？<ChevronDown size={16} /></summary>
    <ol>
      <li>在飞牛桌面打开「文件管理 → 远程挂载 → 挂载网盘」。</li>
      <li>选择 115、夸克或百度网盘，按提示登录或扫码授权。可选网盘以当前版本为准。需要百度网盘应用时，在飞牛「应用中心」安装并登录。回到文件管理，打开挂载目录确认能看到影片。</li>
      <li>在飞牛中给「影视」应用授予目标文件夹的访问权限。打开「飞牛影视」，把文件夹添加到对应媒体库，启用扫描和优先读取本地 NFO。远程目录若不能实时监控，可以设置定时扫描。</li>
    </ol>
    <p>网盘账号在飞牛中管理。无需在影视墙填写网盘密码或 Cookie。</p>
    <div className="fs-row">
      <a href="https://help.fnnas.com/articles/v1/media/media_install" target="_blank" rel="noreferrer">飞牛建库教程<ExternalLink size={13} /></a>
      <a href="https://help.fnnas.com/articles/v1/media/filepath" target="_blank" rel="noreferrer">找不到文件夹？<ExternalLink size={13} /></a>
    </div>
  </details>
}

export function FnosOfficial({ reload }: { reload: () => void }) {
  const [status, setStatus] = useState<Status>()
  const [origin, setOrigin] = useState('')
  const plainHttp = /^http:\/\//i.test(origin.trim())
  const [consent, setConsent] = useState(false)
  const [challenge, setChallenge] = useState<Start>()
  const [code, setCode] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [processing, setProcessing] = useState<Action>()
  const busy = processing !== undefined
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [conflict, setConflict] = useState(false)
  const feedback = useRef<HTMLDivElement>(null)
  const pending = useRef(false)
  const active = useRef(true)

  async function request<T>(action: Action, body: object | undefined, receive: (data: T) => void) {
    if (pending.current) return
    pending.current = true
    setProcessing(action)
    setError('')
    setNotice('')
    setConflict(false)
    try {
      const result = await admin<T>('fnos/official' + action, body)
      if (active.current) receive(result)
    } catch (cause) {
      if (!active.current) return
      if (cause instanceof RequestError && cause.status === 401) { reload(); return }
      setConflict(cause instanceof RequestError && cause.status === 409)
      setError(cause instanceof Error ? cause.message : '请求失败，请重新核对。')
    } finally {
      pending.current = false
      if (active.current) setProcessing(undefined)
    }
  }

  function reset() {
    setCode('')
    setChallenge(undefined)
    setConsent(false)
    setConfirm(false)
  }

  function update(data: Status) {
    reset()
    setStatus(data)
    setOrigin(data.origin)
  }

  useEffect(() => {
    active.current = true
    void request<Status>('', undefined, update)
    const clear = () => setCode('')
    window.addEventListener('pagehide', clear)
    return () => { active.current = false; window.removeEventListener('pagehide', clear) }
  }, [])
  useEffect(() => { if (error) feedback.current?.scrollIntoView({ block: 'nearest' }) }, [error])
  useEffect(() => {
    if (!challenge) return
    const timer = window.setTimeout(() => {
      reset()
      setError('本次授权已过期，请重新开始。')
    }, challenge.expires_in * 1000)
    return () => clearTimeout(timer)
  }, [challenge])

  function start(event: FormEvent) {
    event.preventDefault()
    if (!status || !consent || pending.current) return
    const address = nasAddress(origin.trim())
    if (!address) {
      setError(plainHttp ? 'HTTP 只支持局域网 IPv4 地址，例如 http://192.168.1.20:5666。请去掉账号、参数和页面路径。'
        : '请填写以 http:// 或 https:// 开头的飞牛桌面地址，保留端口，去掉账号、参数和页面路径。')
      return
    }
    const body = { origin: origin.trim(), revision: status.revision, ...(plainHttp && { allow_http: true }) }
    void request<Start>('/start', body, data => {
      if (!trustedLogin(address, data.authorization_url) || !(data.expires_in > 0)) {
        setError('授权地址与飞牛入口不符或已过期，请核对后重新开始。')
        return
      }
      setChallenge(data)
    })
  }

  function finish(event: FormEvent) {
    event.preventDefault()
    if (!status || !challenge || !code.trim() || pending.current) return
    if (!/^[!-~]{1,2048}$/.test(code.trim()) || /^(-|https?:\/\/)/i.test(code.trim())) {
      setCode('')
      setError('请只粘贴飞牛页面显示的一次性授权码，不要粘贴网址或说明文字。')
      return
    }
    const body = { revision: status.revision, ticket: challenge.ticket, code: code.trim(), skip_baidu: true }
    // The ticket is single-use. Never retry a failed exchange or put the code in a URL.
    reset()
    void request<Status>('/finish', body, update)
  }

  function cancel() {
    if (!status || !challenge) return
    setCode('')
    void request('/cancel', { ticket: challenge.ticket, revision: status.revision }, () => {
      reset()
      setNotice('已取消本次授权。请关闭飞牛授权页。')
    })
  }

  return <div className="fw-block" id="fnos-official">
    {error && <div ref={feedback}><Alert message={error} /></div>}
    {notice && <p className="setup-alert positive" role="status">{notice}</p>}
    {busy && <p className="fs-empty" role="status"><Spinner />
      {processing === '/start' ? '影视墙正在检查飞牛地址…' : processing === '/finish' ? '正在确认授权…' : '正在读取飞牛连接…'}
    </p>}
    {((!status && error) || conflict) && <Button radius="full" variant="soft" disabled={busy}
      onClick={() => { reset(); void request<Status>('', undefined, update) }}>重新加载本地状态</Button>}
    {status && processing !== '/finish' && <fieldset disabled={busy || conflict}>
      {!status.available && <>
        <p>此安装尚未准备好飞牛授权。请更新原安装后重新检测，已保存的设置会保留。</p>
        <Button type="button" radius="full" variant="soft" onClick={() => void request<Status>('', undefined, update)}>
          重新检测飞牛授权
        </Button>
      </>}
      {status.available && !status.connected && !challenge && <form className="fs-fields" method="post" autoComplete="off" onSubmit={start}>
        <Input field={{ key: 'official-origin', label: '飞牛桌面地址', example: 'http://192.168.1.20:5666',
          hint: '填写平时打开飞牛桌面的地址，保留端口。支持 HTTPS，也可用局域网 IP 通过 HTTP 连接。', max: 1024 }}
          value={origin} change={value => { setOrigin(value); setConsent(false); setError(''); setNotice('') }} />
        {plainHttp && <div className="setup-alert" role="status">
          HTTP 不加密传输，登录密码、授权码和令牌可能被他人读取或篡改。请只在可信的家庭局域网内使用。
        </div>}
        <label className="fs-check"><input type="checkbox" checked={consent}
          onChange={event => setConsent(event.target.checked)} />
          <span>我已了解权限范围，会在飞牛核对文件写入、Docker 管理等权限。授权会话将加密保存。
            {plainHttp && '我信任此局域网，同意使用 HTTP 明文连接。'}</span>
        </label>
        <div className="fs-row">
          <Button type="submit" className="commit" radius="full" disabled={!consent || !origin.trim()}>连接飞牛</Button>
          <a href="https://help.fnnas.com/articles/v1/settings/authorize" target="_blank" rel="noreferrer">查看权限说明<ExternalLink size={13} /></a>
        </div>
      </form>}
      {challenge && <form className="fs-fields" method="post" autoComplete="off" onSubmit={finish}>
        <p>核对地址 <bdi>{origin.trim()}</bdi>，前往飞牛登录并按需授权。复制一次性授权码，回到这里完成连接。</p>
        <Button asChild radius="full" className="commit">
          <a href={challenge.authorization_url} target="_blank" rel="noopener noreferrer">
            打开飞牛授权页<ExternalLink size={16} />
          </a>
        </Button>
        <Input field={{ key: 'official-code', label: '一次性授权码', secret: true, max: 2048,
          hint: '请在 ' + Math.ceil(challenge.expires_in / 60) + ' 分钟内粘贴授权码。请勿粘贴密码或完整网址。' }}
          value={code} change={setCode} />
        <div className="fs-row">
          <Button type="submit" className="commit" radius="full" disabled={!code.trim()}>确认授权</Button>
          <Button type="button" radius="full" color="gray" variant="soft" onClick={cancel}>取消授权</Button>
        </div>
      </form>}
      {status.connected && <>
        <strong className="fw-ok"><CircleCheck size={17} />{status.available ? '已连接飞牛' : '已保存授权'}</strong>
        <bdi>{status.origin}</bdi>
        {confirm ? <div className="fw-block">
          <p>将清除本机保存的官方授权会话。撤销飞牛端授权请到飞牛管理，网盘账号和影视片库不受影响。</p>
          <div className="fs-row">
            <Button radius="full" variant="soft" color="gray" onClick={() => setConfirm(false)}>取消</Button>
            <Button radius="full" variant="soft" color="red" onClick={() => {
              void request<Status>('/disconnect', { revision: status.revision }, data => {
                update(data)
                setNotice('已解除本地连接。')
              })
            }}>确认解除</Button>
          </div>
        </div> : <button type="button" className="fw-text" onClick={() => setConfirm(true)}>解除本地连接</button>}
      </>}
    </fieldset>}
    <DriveGuide />
  </div>
}
