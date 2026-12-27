import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { BookOpen, ChevronDown, CircleCheck, ExternalLink } from 'lucide-react'
import { admin, Alert, Input, RequestError } from './setup-client'

type Status = { available: boolean; connected: boolean; origin: string; revision: number }
type Start = { ticket: string; authorization_url: string; expires_in: number }
type Action = '' | '/start' | '/finish' | '/disconnect' | '/cancel'

function trustedLogin(address: string, raw: string) {
  try {
    const url = new URL(raw)
    return url.protocol === 'https:' && url.origin === new URL(address).origin && url.pathname === '/signin'
      && !url.username && !url.password && !url.hash
  } catch { return false }
}

export function DeploymentHelp() {
  return <details className="fw-help">
    <summary>如何安装配套服务？<ChevronDown size={16} /></summary>
    <p>只需要影视墙和 PanSou，可在项目根目录运行</p>
    <code>docker compose -f deploy/compose.fnos.yaml -f deploy/compose.fnos-pansou.yaml up -d --build --wait</code>
    <p>如需飞牛官方 CLI、同版本 Skill 和 PanSou，用下面的命令。升级时请保留原数据卷和自定义配置，完成后刷新此页。</p>
    <code>docker compose -f deploy/compose.fnos-easy.yaml up -d --build --wait</code>
  </details>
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
    const address = origin.trim()
    void request<Start>('/start', { origin: address, revision: status.revision }, data => {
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
      {processing === '/finish' ? '正在确认授权…' : '正在读取飞牛连接…'}
    </p>}
    {((!status && error) || conflict) && <Button radius="full" variant="soft" disabled={busy}
      onClick={() => { reset(); void request<Status>('', undefined, update) }}>重新加载本地状态</Button>}
    {status && processing !== '/finish' && <fieldset disabled={busy || conflict}>
      {!status.available && <>
        <p>当前部署缺少飞牛官方 CLI，仍可直接浏览影视墙。</p>
        <DeploymentHelp />
      </>}
      {status.available && !status.connected && !challenge && <form className="fs-fields" onSubmit={start}>
        <Input field={{ key: 'official-origin', label: '飞牛 HTTPS 地址', example: 'https://nas.example.com:5667',
          hint: '填写飞牛系统入口，保留端口，无需添加 /v/。一键部署已包含官方 CLI 和配套 Skill。', max: 1024 }}
          value={origin} change={value => { setOrigin(value); setConsent(false) }} />
        <label className="fs-check"><input type="checkbox" checked={consent}
          onChange={event => setConsent(event.target.checked)} />
          <span>我已了解权限范围，会在飞牛核对文件写入、Docker 管理等权限。授权会话将加密保存。</span>
        </label>
        <div className="fs-row">
          <Button type="submit" className="commit" radius="full" disabled={!consent || !origin.trim()}>开始授权</Button>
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
