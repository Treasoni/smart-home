import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { ArrowLeft, ChevronRight, ExternalLink, Folder, FolderOpen, RefreshCw, ShieldCheck } from 'lucide-react'
import { admin, Alert, Input, RequestError } from './setup-client'

type Baidu = {
  state: 'authorized' | 'unavailable' | 'unknown'; message: string
  total?: number; used?: number
}
type Status = { available: boolean; connected: boolean; origin: string; revision: number; baidu?: Baidu }
type Start = { ticket: string; authorization_url: string; expires_in: number }
type Listing = { folders: { name: string; path: string }[]; more: boolean }
type Cursor = { path: string; page: number }
type Action = '' | '/start' | '/finish' | '/check' | '/folders' | '/disconnect' | '/cancel'

function trustedLogin(address: string, raw: string) {
  try {
    const url = new URL(raw)
    return url.protocol === 'https:' && url.origin === new URL(address).origin && url.pathname === '/signin'
      && !url.username && !url.password && !url.hash
  } catch { return false }
}

function capacity(bytes: number) {
  const units = ['字节', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB']
  const index = Math.min(units.length - 1, Math.floor(Math.log2(Math.max(1, bytes)) / 10))
  return (bytes / 1024 ** index).toLocaleString('zh-CN', { maximumFractionDigits: 2 }) + ' ' + units[index]
}

function validBytes(value?: number): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

function Summary({ baidu }: { baidu: Baidu }) {
  const labels = { authorized: '百度网盘已授权', unavailable: '百度网盘授权不可用', unknown: '暂时无法确认百度网盘状态' }
  const { total, used } = baidu
  // Baidu's "free" field is the free-tier allowance. Subtract raw bytes before rounding.
  const remaining = validBytes(total) && validBytes(used) && total >= used ? total - used : undefined
  const fields = [['总容量', total], ['已用', used], ['剩余', remaining]] as const
  return <div className="fo-status" role="status" data-authorized={baidu.state === 'authorized'}>
    <strong>{labels[baidu.state]}</strong>
    <p>{baidu.message}</p>
    {baidu.state === 'authorized' && <dl>
      {fields.map(([name, bytes]) => {
        if (!validBytes(bytes)) return null
        return <div key={name}><dt>{name}</dt><dd title={bytes.toLocaleString('zh-CN') + ' 字节'}>{capacity(bytes)}</dd></div>
      })}
    </dl>}
    {baidu.state === 'authorized' && remaining == null && <p>容量数据不完整或有异常，暂时无法计算剩余空间。</p>}
  </div>
}

export function FnosOfficial({ back, reload }: { back: () => void; reload: () => void }) {
  const [status, setStatus] = useState<Status>()
  const [origin, setOrigin] = useState('')
  const [consent, setConsent] = useState(false)
  const [challenge, setChallenge] = useState<Start>()
  const [code, setCode] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [listing, setListing] = useState<Listing>()
  const [trail, setTrail] = useState<Cursor[]>([])
  const cursor = trail.at(-1)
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
    setListing(undefined)
    setTrail([])
  }

  function update(data: Status) {
    reset()
    setStatus(data)
    setOrigin(data.origin)
  }

  useEffect(() => {
    window.scrollTo(0, 0)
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
    const body = { revision: status.revision, ticket: challenge.ticket, code: code.trim() }
    // The ticket is single-use. Never retry a failed exchange or put the code in a URL.
    reset()
    void request<Status>('/finish', body, update)
  }

  function cancel(leave: boolean) {
    if (!status || !challenge) { back(); return }
    setCode('')
    void request('/cancel', { ticket: challenge.ticket, revision: status.revision }, () => {
      reset()
      if (leave) back()
      else setNotice('已取消本次授权。请关闭飞牛授权页。')
    })
  }

  function browse(next: Cursor[]) {
    const target = next.at(-1)
    if (!status || !target) return
    void request<Listing>('/folders', { revision: status.revision, ...target }, data => {
      setTrail(next)
      setListing(data)
    })
  }

  const baidu = status?.baidu
  return <main className="setup-width fs-page fo-page">
    <button className="return" disabled={busy} onClick={() => cancel(true)}>
      <ArrowLeft size={16} />返回影视墙设置
    </button>
    <h1>飞牛官方授权</h1>
    <p className="intro">通过飞牛检查百度网盘应用。此连接独立于飞牛影视登录和网盘挂载，不会修改片库。</p>
    {error && <div ref={feedback}><Alert message={error} /></div>}
    {notice && <p className="setup-alert positive" role="status">{notice}</p>}
    {busy && <p className="fs-empty" role="status"><Spinner />
      {processing === '/finish' ? '正在核对授权并检查百度网盘，请稍候…' : '正在处理，请稍候…'}
    </p>}
    {((!status && error) || conflict) && <Button radius="full" variant="soft" disabled={busy}
      onClick={() => { reset(); void request<Status>('', undefined, update) }}>重新加载本地状态</Button>}
    {status && processing !== '/finish' && <fieldset className="fs-box fo-panel" disabled={busy || conflict}>
      {!status.available && <>
        <h2>尚未启用官方授权服务</h2>
        <p>请在原项目目录用 Docker Compose 同时加载基础配置和官方 CLI 配置。已部署 PanSou 时也请保留原有的配置文件。</p>
        <code>docker compose -f deploy/compose.fnos.yaml -f deploy/compose.fnos-cli.yaml up -d --build --wait</code>
        <p>部署后刷新此页。日常使用影视墙无需此服务。</p>
      </>}
      {status.available && !status.connected && !challenge && <form className="fs-fields" onSubmit={start}>
        <h2>1　确认飞牛登录地址</h2>
        <Input field={{ key: 'official-origin', label: '飞牛 HTTPS 地址', example: 'https://nas.example.com:5667',
          hint: '填写自己的飞牛系统入口，保留端口，省略 /v/ 和其他路径。仅在飞牛官方页面登录。', max: 1024 }}
          value={origin} change={value => { setOrigin(value); setConsent(false) }} />
        <div className="fo-access">
          <strong><ShieldCheck size={17} />请先核对授权范围</strong>
          <p>飞牛官方授权包含文件写入、Docker 管理等权限。当前应用只读检查百度网盘状态、容量和文件夹，服务器会加密保存授权会话。</p>
          <p>请先在飞牛的百度网盘应用中登录百度账号。如不接受这些权限，请直接返回。</p>
        </div>
        <label className="fs-check"><input type="checkbox" checked={consent}
          onChange={event => setConsent(event.target.checked)} />我已了解权限范围，将亲自在飞牛确认授权</label>
        <Button type="submit" className="commit" radius="full" disabled={!consent || !origin.trim()}>开始授权</Button>
      </form>}
      {challenge && <form className="fs-fields" method="post" autoComplete="off" onSubmit={finish}>
        <h2>2　在飞牛登录并确认授权</h2>
        <p>请核对地址为 <bdi>{origin.trim()}</bdi>，在新标签页中登录并检查权限。授权后复制一次性授权码，再回到本页。</p>
        <Button asChild radius="full" variant="soft">
          <a href={challenge.authorization_url} target="_blank" rel="noopener noreferrer">
            打开飞牛授权页<ExternalLink size={16} />
          </a>
        </Button>
        <h2>3　回到此页检查百度网盘</h2>
        <Input field={{ key: 'official-code', label: '一次性授权码', secret: true, max: 2048,
          hint: '请在 ' + Math.ceil(challenge.expires_in / 60) + ' 分钟内粘贴授权码。请勿粘贴密码、完整网址或将授权码发送给他人。' }}
          value={code} change={setCode} />
        <Button type="submit" className="commit" radius="full" disabled={!code.trim()}>确认授权并检查</Button>
        <Button type="button" radius="full" color="gray" variant="soft" onClick={() => cancel(false)}>取消授权</Button>
      </form>}
      {status.connected && <>
        <h2>已连接飞牛</h2>
        <p><bdi>{status.origin}</bdi></p>
        {status.available && <>
          {baidu ? <Summary baidu={baidu} /> : <p>已保存本地连接。点击下方按钮读取百度网盘的最新状态和容量。</p>}
          <div className="fs-row">
            <Button radius="full" variant="soft" onClick={() => {
              reset()
              setStatus({ ...status, baidu: undefined })
              void request<Status>('/check', { revision: status.revision }, update)
            }}><RefreshCw size={15} />{baidu ? '重新检查' : '检查百度网盘'}</Button>
            {baidu?.state === 'authorized' && <Button radius="full" variant="soft" onClick={() => {
              if (listing) setListing(undefined)
              else browse([{ path: '/', page: 1 }])
            }}><FolderOpen size={16} />{listing ? '收起文件夹' : '查看文件夹'}</Button>}
          </div>
          {listing && cursor && <section className="fo-folders" aria-label="百度网盘文件夹">
            <p>只显示文件夹，不会打开文件或更改挂载。</p>
            <div className="fs-row">
              {trail.length > 1 && <Button radius="full" variant="soft" color="gray"
                onClick={() => browse(trail.slice(0, -1))}><ArrowLeft size={15} />上一级</Button>}
              <bdi>{cursor.path}</bdi>
            </div>
            {listing.folders.map(folder => <button className="fo-folder" key={folder.path}
              onClick={() => browse([...trail, { path: folder.path, page: 1 }])}>
              <Folder size={16} /><bdi>{folder.name}</bdi><ChevronRight size={15} />
            </button>)}
            {!listing.folders.length && <p>此页没有可显示的文件夹。</p>}
            <div className="fs-row">
              <Button variant="soft" radius="full" disabled={cursor.page <= 1}
                onClick={() => browse([...trail.slice(0, -1), { ...cursor, page: cursor.page - 1 }])}>上一页</Button>
              <span>第 {cursor.page} 页</span>
              <Button variant="soft" radius="full" disabled={!listing.more}
                onClick={() => browse([...trail.slice(0, -1), { ...cursor, page: cursor.page + 1 }])}>下一页</Button>
            </div>
          </section>}
        </>}
        {confirm ? <div className="fo-access">
          <p>将清除本机保存的官方授权会话。撤销飞牛端授权请另到飞牛管理，百度账号和影视片库不受影响。</p>
          <div className="fs-row">
            <Button radius="full" variant="soft" color="gray" onClick={() => setConfirm(false)}>取消</Button>
            <Button radius="full" variant="soft" color="red" onClick={() => {
              void request<Status>('/disconnect', { revision: status.revision }, data => {
                update(data)
                setNotice('已解除本地连接。')
              })
            }}>确认解除</Button>
          </div>
        </div> : <Button className="fo-disconnect" variant="ghost" color="gray" radius="full"
          onClick={() => setConfirm(true)}>解除本地连接</Button>}
      </>}
    </fieldset>}
  </main>
}
