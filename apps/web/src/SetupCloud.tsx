import { useEffect, useRef, useState } from 'react'
import { AlertDialog, Button, Spinner } from '@radix-ui/themes'
import {
  ArrowLeft, ArrowRight, Check, ChevronRight, CircleCheck, Cloud, ExternalLink, Folder, FolderOpen,
  ChevronDown, HardDrive, KeyRound, LockKeyhole, MonitorPlay, Power, QrCode, RefreshCw, Server, ShieldCheck, X,
} from 'lucide-react'
import {
  admin, Alert, Input, RequestError, type Drive, type DriveConnection, type Field, type Notice, type Settings, type Values,
} from './setup-client'
import './setup-cloud.css'

const names = { '115': '115 网盘', quark: '夸克网盘', baidu: '百度网盘' }
const labels = { '115': '115', quark: '夸克', baidu: '百度' }
const drives = Object.keys(names) as Drive[]

function connection(settings: Settings, drive: Drive) {
  return drive === 'baidu' ? settings.baidu_connect : settings.drive_connect?.[drive]
}

export function quickDriveLabels(settings: Settings) {
  return drives.filter(drive => connection(settings, drive)?.available).map(drive => labels[drive]).join('、')
}

function canConnect(settings: Settings, drive: Drive) {
  const option = connection(settings, drive)
  return Boolean(option?.available || option?.resumable)
}

const methods = {
  unified: { title: '扫码连接', icon: QrCode },
  resume: { title: '继续使用已有授权', icon: FolderOpen },
  saved: { title: '使用已保存的连接', icon: FolderOpen },
  qr: { title: '扫码授权', icon: QrCode },
  builtin: { title: '内置 OpenList 已挂载', icon: Server },
  reuse: { title: '沿用网盘入库账号', icon: HardDrive },
  manual: { title: '已有 WebDAV', icon: KeyRound },
}
type Method = keyof typeof methods
type Connection = {
  id: string; status: 'waiting' | 'ready'; image?: string; interval?: number; expires_in?: number; user_code?: string
  verification_uri?: string
}
type FolderPage = { path: string; selectable: boolean; folders: string[]; videos: number }
type Props = { settings: Settings; initialDrive?: Drive; back: () => void; reload: (notice?: Notice, reopen?: Drive) => void }

export function SetupCloud(props: Props) {
  const { settings, back } = props
  const order = [...drives].sort((a, b) => Number(canConnect(settings, b)) - Number(canConnect(settings, a)))
  const [drive, choose] = useState<Drive>(props.initialDrive ?? order[0])
  const [busy, setBusy] = useState(false)
  return <main className="setup-width editor cloud-setup">
    <button className="return" disabled={busy} onClick={back}><ArrowLeft size={17} />返回影院设置</button>
    <div className="editor-layout">
      <section className="guide">
        <Cloud size={32} strokeWidth={1.65} />
        <h1>网盘直放</h1>
        <p className="intro">挑一个文件夹，让家人在手机、电脑和电视上直接看。无需先转存或导入片库。</p>
        <div className="drive-switch" role="group" aria-label="选择网盘">
          {order.map(key => <button key={key} disabled={busy} aria-label={names[key]}
            aria-pressed={key === drive} onClick={() => choose(key)}>
            <span className={'drive-mark mark-' + key}>{key === '115' ? '115' : key === 'baidu' ? '百' : '夸'}</span>
            <span>{names[key]}<small>{settings.cloud?.[key] ? '已共享 ' + settings.cloud[key] : '未共享'}</small></span>
            {key === drive ? <CircleCheck size={18} /> : <ChevronRight size={17} />}
          </button>)}
        </div>
        {settings.cloud?.[drive] && <a href="/cinema?section=cloud"><MonitorPlay size={16} />打开网盘看影片</a>}
        {settings.bundled && !canConnect(settings, drive) && location.protocol === 'https:' && /^\d{1,5}$/.test(settings.openlist_port ?? '') &&
          <div><a href={'https://' + location.hostname + ':' + settings.openlist_port + '/'} target="_blank" rel="noreferrer">
            打开内置 OpenList <ExternalLink size={14} />
          </a></div>}
      </section>
      <ConnectionEditor key={drive} {...props} drive={drive} busy={busy} setBusy={setBusy} />
    </div>
  </main>
}

function inputs(method: Method, drive: Drive, managed: boolean, verifyAdmin: boolean): Field[] {
  if (method === 'manual') return [
    { key: 'url', label: 'WebDAV 根地址', example: 'https://nas.example.com/dav', hint: '填写影院服务器能访问的地址。OpenList 的地址以 /dav 结尾。' },
    { key: 'username', label: '只读账号' }, { key: 'password', label: 'WebDAV 密码', secret: true },
  ]
  if (method === 'reuse' || method === 'saved') return []
  const simple = method === 'unified' || method === 'resume'
  if (simple && !verifyAdmin) return []
  const fields: Field[] = managed && !verifyAdmin ? [] : [
    { key: 'username', label: 'OpenList 管理员' },
    { key: 'password', label: 'OpenList 管理密码', secret: true,
      hint: verifyAdmin ? '请填写原密码，仅用于本次连接。' :
        method === 'qr' ? '首次使用将按上面的账号创建管理员，请设独立密码，至少 12 位。已有账号请用原密码。' : '只用于本次管理。影院会为所选文件夹创建专用只读账号。' },
  ]
  if (method === 'qr') {
    fields.push({ key: 'client_id', label: drive === '115' ? '115 应用 ID' : '百度应用 API Key' })
    if (drive === 'baidu') fields.push({ key: 'client_secret', label: '百度应用 Secret Key', secret: true })
  }
  return fields
}

function verificationPage(drive: Drive, qr: Connection, service?: DriveConnection) {
  if (drive === 'baidu') return 'https://openapi.baidu.com/device'
  if (drive !== 'quark' || service?.local || !qr.verification_uri || !service?.host) return
  try {
    const url = new URL(qr.verification_uri)
    const expected = new URL('https://' + service.host)
    if (url.protocol === 'https:' && url.origin === expected.origin && !url.username && !url.password &&
        !expected.username && !expected.password && expected.pathname === '/' && !expected.search && !expected.hash) {
      return url.href
    }
  } catch { /* Never link to an unverified destination. */ }
}

function AuthorizationGuide({ drive, service, resume }: { drive: Drive; service: DriveConnection; resume: boolean }) {
  const quark = drive === 'quark'
  if (quark && service.local) return <div className="authorization-guide">
    <p>{resume ? '直接选择要共享的文件夹。登录过期时，请重新扫码。'
      : '用夸克 App 扫码确认登录，影院会自动连接网盘。然后选一个放影片的文件夹。'}</p>
    <div className="authorization-host">
      <ShieldCheck size={18} />
      <div>
        <strong>本机登录<bdi>{service.host}</bdi></strong>
        <p>本机内置的 OpenList 会保存登录状态，可能访问整个网盘。家人在影院里只能看到你确认共享的目录。</p>
      </div>
    </div>
  </div>
  return <div className="authorization-guide">
    <p>{resume ? '已连接' + names[drive] + '，可直接选择要共享的文件夹。'
      : drive === '115' ? '请用 115 App 扫码确认，再选择家人能看到的文件夹。'
      : quark ? '扫码或在这台手机上打开验证页。确认授权后，再选择家人能看到的文件夹。'
      : '扫码或在这台手机上打开百度授权页。确认后，再选择家人能看到的文件夹。'}</p>
    <div className="authorization-host">
      <ShieldCheck size={18} />
      <div>
        <strong>授权服务<bdi>{service.service_host || service.host}</bdi></strong>
        {quark && service.service_host && service.service_host !== service.host &&
          <strong>验证页面<bdi>{service.host}</bdi></strong>}
        <p>{drive === '115' ? '影院主机直接向 115 获取和更新授权令牌，并从网盘读取影片。'
          : quark ? '此连接仅适用于已获许可的夸克合作服务。影院主机会与上方服务交换授权令牌，请核对域名后再继续。'
          : '该服务会接收、交换和刷新你的百度授权令牌。目录和影片由家里的影院主机直接读取。仅在信任该服务时继续。'}</p>
      </div>
    </div>
  </div>
}

function ConnectionEditor({ settings, drive, reload, busy, setBusy }: Props & {
  drive: Drive; busy: boolean; setBusy: (busy: boolean) => void
}) {
  const options: Method[] = []
  const active = settings.cloud?.[drive]
  const service = connection(settings, drive)
  const simple = canConnect(settings, drive)
  const managed = settings.baidu_connect?.managed === true || service?.managed === true
  if (active) options.push('saved')
  if (settings.bundled && drive !== 'quark') options.push('qr')
  if (settings.bundled) options.push('builtin')
  if (settings.secrets.includes('CINEMA_DAV_PASSWORD')) options.push('reuse')
  options.push('manual')
  const first: Method = service?.resumable ? 'resume' : service?.available ? 'unified' : options[0]
  const [method, select] = useState(first)
  const [consent, setConsent] = useState(false)
  const [advanced, expand] = useState(false)
  const [verifyAdmin, askAdmin] = useState(false)
  const [fields, update] = useState<Values>({ username: settings.bundled ? 'admin' : '' })
  const [qr, show] = useState<Connection>()
  const [message, announce] = useState('')
  const [error, report] = useState('')
  const [conflict, refresh] = useState(false)
  const [page, display] = useState<FolderPage>()
  const [query, filter] = useState('')
  const item = useRef('')
  const mounted = useRef(true)
  const { revision } = settings
  const params = { revision, drive }
  const canScan = method === 'qr' || method === 'unified'
  const automatic = method === 'unified' || method === 'resume'
  const localLogin = drive === 'quark' && service?.local === true && method === 'unified'
  const entireDrive = automatic && page?.path === '/'
  const required = inputs(method, drive, managed, verifyAdmin)
  const verifyUrl = qr && verificationPage(drive, qr, service)

  function cancel() {
    if (item.current) void admin('cloud/cancel', { ...params, id: item.current }).catch(() => {})
    item.current = ''
  }
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false; cancel() }
  }, [])

  function reset(next = method) {
    cancel()
    select(next)
    setConsent(false)
    askAdmin(false)
    update({ username: next === 'manual' ? '' : 'admin' })
    show(undefined)
    display(undefined)
    report('')
    filter('')
  }
  function fail(error: unknown) {
    if (!mounted.current) return
    const problem = error as RequestError
    if (problem.status === 401) { reload(); return }
    if (problem.status === 428 && (automatic || (managed && (method === 'builtin' || method === 'qr')))) {
      askAdmin(true)
      update({})
      if (verifyAdmin) report(problem.message)
      return
    }
    if (verifyAdmin) update(old => ({ ...old, password: '' }))
    if (problem.status === 410) reset()
    if (problem.status === 409 || problem.status === 0 || (automatic && problem.status >= 500)) refresh(true)
    report(problem.message)
  }
  async function pending(work: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    report('')
    try { await work() } catch (cause) { fail(cause) }
    finally { if (mounted.current) setBusy(false) }
  }
  async function open(path: string) {
    const id = item.current
    const data = await admin<FolderPage>('cloud/folders', { ...params, id, path })
    if (mounted.current && item.current === id) { display(data); filter('') }
  }
  async function connect() {
    if (localLogin && !consent) return
    cancel()
    const body = Object.fromEntries(required.map(({ key }) => [key, fields[key] || '']))
    const result = await admin<Connection>('cloud/connect', {
      ...params, method, ...body, ...(localLogin ? { local_consent: true } : {}),
    })
    item.current = result.id
    if (!mounted.current) { cancel(); return }
    if (verifyAdmin) update({})
    if (result.status === 'waiting') {
      if (localLogin) {
        setConsent(false)
        if (service.host !== 'pan.quark.cn' || result.verification_uri || result.user_code ||
            !result.image?.startsWith('data:image/png;base64,')) {
          cancel()
          throw new RequestError(422, '无法确认夸克本机登录二维码，请重新生成。')
        }
      } else if (drive === 'quark' && !verificationPage(drive, result, service)) {
        cancel()
        throw new RequestError(422, '夸克验证页与已配置的安全地址不符，请联系管理员核对授权服务。')
      }
      update({})
      announce('等待扫码确认')
      show(result)
    } else {
      await open('/')
      update({})
    }
  }
  useEffect(() => {
    if (!qr) return
    let live = true
    let timer: number
    let interval = qr.interval ?? 3
    const deadline = Date.now() + (qr.expires_in ?? 120) * 1000
    function schedule() { timer = window.setTimeout(poll, Math.max(1, interval) * 1000 + 100) }
    async function poll() {
      let authorized = false
      try {
        if (Date.now() > deadline) throw new RequestError(410, '二维码已过期，请重新生成。')
        const reply = await admin<{ status: string; interval?: number }>('cloud/poll', { ...params, id: qr!.id })
        if (!live) return
        if (reply.status === 'ready') {
          authorized = true
          announce('已授权，正在读取文件夹…')
          await open('/')
          if (live) show(undefined)
        } else {
          if (reply.status === 'scanned') announce('已扫码，请在手机上确认')
          interval = reply.interval || interval
          schedule()
        }
      } catch (error) {
        if (live) {
          reset()
          fail(error)
          if (automatic && authorized) refresh(true)
        }
      }
    }
    schedule()
    return () => { live = false; window.clearTimeout(timer) }
  }, [qr])

  async function finish(disable = false) {
    const action = disable ? 'disable' : 'publish'
    const result = await admin<{ message: string }>('cloud/' + action, disable ? params :
      { ...params, id: item.current, path: page!.path })
    item.current = ''
    reload({ message: result.message, success: true, drive: disable ? undefined : drive })
  }
  const folders = page?.folders.filter(name => name.toLowerCase().includes(query.trim().toLowerCase())) ?? []
  const connectionOptions = <div className="connection-mode">
    {options.map(key => {
      const Icon = methods[key].icon
      return <button type="button" key={key} aria-pressed={method === key} onClick={() => reset(key)}>
        <Icon size={15} />{key === 'qr' && simple ?
          (drive === '115' ? '使用自有 115 应用' : '使用自有百度应用') : methods[key].title}
      </button>
    })}
  </div>
  return <section className="settings-form">
    <div className="step" aria-label="网盘设置步骤">
      <span>{page ? <Check size={15} /> : '1'}</span>连接网盘<i />
      <span data-active={!!page}>2</span>选择文件夹
    </div>
    <h2>{names[drive]}{method === 'resume' && !page && !verifyAdmin &&
      <span className="authorization-saved"><CircleCheck size={14} />已授权</span>}</h2>
    {page ? <>
      <div className="folder-path">
        <button type="button" disabled={busy || conflict || page.path === '/'} aria-label="上一级"
          onClick={() => void pending(() => open(page.path.slice(0, page.path.lastIndexOf('/')) || '/'))}>
          <ArrowLeft size={17} />
        </button>
        <strong>{page.path === '/' ? '根目录' : page.path}</strong>
        <button disabled={busy || conflict} aria-label="刷新目录" onClick={() => void pending(() => open(page.path))}>
          <RefreshCw size={16} />
        </button>
      </div>
      {(page.folders.length > 8) && <div className="input-shell">
        <input aria-label="筛选文件夹" value={query} onChange={e => filter(e.target.value)} placeholder="在这一层筛选文件夹" />
      </div>}
      <div key={page.path} className="folder-list">
        {folders.map(name => <button key={name} disabled={busy || conflict}
          onClick={() => void pending(() => open(page.path.replace(/\/$/, '') + '/' + name))}>
          <Folder size={18} /><span>{name}</span><ChevronRight size={15} />
        </button>)}
        {!folders.length && <p>{query ? '没有匹配的文件夹' : '没有下一级文件夹'}</p>}
      </div>
      <p className="safety">{entireDrive
        ? '请先打开存放影片的文件夹。共享整个网盘会让家人看到所有文件夹和其中的视频。'
        : page.selectable
        ? '这一层有 ' + page.videos + ' 个视频。共享后，家人可以浏览此处和所有子文件夹中的影片。'
        : '请先打开要共享的网盘。'}</p>
      {page.selectable && <AlertDialog.Root>
        <AlertDialog.Trigger>
          <Button className={entireDrive ? 'wide' : 'commit wide'} variant={entireDrive ? 'outline' : 'solid'}
            disabled={busy || conflict} radius="full" size="3">
            <FolderOpen size={17} />{entireDrive ? '共享整个' + names[drive] : '共享此文件夹'}
          </Button>
        </AlertDialog.Trigger>
        <AlertDialog.Content maxWidth="410px">
          <AlertDialog.Title>{entireDrive ? '确认共享整个' + names[drive] + '？'
            : page.path === '/' ? '共享整个可访问的根目录？' : '确认共享此文件夹？'}</AlertDialog.Title>
          <AlertDialog.Description style={{ overflowWrap: 'anywhere' }}>
            {names[drive]} · {page.path} 下的视频和子文件夹将对所有影院观看者开放。{active && '原共享目录将被替换。'}不会移动或删除文件。
          </AlertDialog.Description>
          <div className="confirm-buttons">
            <AlertDialog.Cancel><Button color="gray" variant="soft">取消</Button></AlertDialog.Cancel>
            <AlertDialog.Action><Button onClick={() => void pending(() => finish())}>确认共享</Button></AlertDialog.Action>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Root>}
      <button className="disconnect" disabled={busy} onClick={() => reset()}>重新选择连接方式</button>
    </> : qr ? <div className="scan-area">
      {qr.image?.startsWith('data:image/png;base64,') && <img alt={names[drive] + '授权二维码'} src={qr.image} />}
      <strong role="status">{message}</strong>
      <p className="safety">{localLogin ? '请用夸克 App 扫码，确认是你自己的设备后再登录。' :
        drive === '115' ? '请用 115 App 扫码。' :
        drive === 'quark' ? '请扫码，在合作服务的验证页确认。' : '用另一台设备扫码，在百度官方页确认。'}
        请核对应用和权限，勿转发二维码{qr.user_code ? '或确认码' : ''}。</p>
      {verifyUrl && qr.user_code && <div className="same-phone">
        <span>在这台手机上授权</span>
        <span>确认码 <strong>{qr.user_code}</strong></span>
        {drive === 'quark' && <bdi>{service?.host}</bdi>}
        <a href={verifyUrl} target="_blank" rel="noreferrer">
          {drive === 'quark' ? '打开夸克验证页' : '打开百度授权页'} <ExternalLink size={15} />
        </a>
        <p>输入上面的确认码，授权后回到这里。</p>
      </div>}
      <button className="disconnect" onClick={() => reset()}><X size={16} />取消扫码</button>
    </div> : <form onSubmit={e => { e.preventDefault(); void pending(connect) }}>
      <fieldset disabled={busy || conflict}>
        {(!simple || !automatic) && connectionOptions}
        {automatic && service && <AuthorizationGuide drive={drive} service={service} resume={method === 'resume'} />}
        {localLogin && <label className="login-consent">
          <input type="checkbox" required checked={consent} onChange={e => setConsent(e.target.checked)} />
          <span>我管理这台 NAS 或影院主机，已获准使用夸克本机登录，并同意在此保存登录状态。</span>
        </label>}
        {verifyAdmin && <div className="original-admin" role="status">
          <strong>请验证原 OpenList 账号</strong>
          <p>内置 OpenList 已有管理员。请使用原来的账号和密码，现有配置会保留。</p>
        </div>}
        {method === 'qr' && <div className="safety">
          <p>需使用自己的{drive === '115' ? ' 115 ' : '百度网盘'}开放平台应用。扫码确认后，内置 OpenList 将保存授权并挂载此网盘。选择目录前家人看不到新文件。</p>
          <a href={drive === '115' ? 'https://open.115.com/' : 'https://pan.baidu.com/union/console/applist'}
            target="_blank" rel="noreferrer">前往开放平台 <ExternalLink size={13} /></a>
          <p>没有应用？可直接连接已经挂载的网盘。</p>
        </div>}
        {method === 'builtin' && <p className="safety">
          {drive === 'quark' && '夸克当前采用已有授权。'}请先在内置 OpenList 添加{names[drive]}，将 WebDAV 策略选为「本机代理」，再回来读取目录。
        </p>}
        {method === 'manual' && <p className="safety">先在 OpenList 或其他服务中授权{names[drive]}。请使用只读账号和本机代理播放。</p>}
        {method === 'saved' && <p className="safety">当前已共享 {active}。如需访问其他挂载或更换账号，请重新连接。</p>}
        {method === 'reuse' && <p className="safety">使用「网盘入库」已保存的 WebDAV 连接，单独选择观看目录。</p>}
        {required.map(field => <Input key={method + field.key} field={field} value={fields[field.key] ?? ''}
          change={value => update(old => ({ ...old, [field.key]: value }))} />)}
      </fieldset>
      <Button className="commit" type="submit" disabled={busy || conflict || (localLogin && !consent)} size="3" radius="full">
        {busy ? <Spinner /> : canScan ? <QrCode size={18} /> : <FolderOpen size={18} />}
        {busy ? '正在连接…' : canScan ? '生成授权二维码' : method === 'resume' ? '选择共享文件夹' : '浏览文件夹'}<ArrowRight size={16} />
      </Button>
      {simple && <fieldset className="more-methods" disabled={busy || conflict}>
        {automatic && service?.resumable && service.available &&
          <button type="button" className="switch-auth" onClick={() => reset(method === 'resume' ? 'unified' : 'resume')}>
            {method === 'resume' ? '重新扫码授权' : '使用已有授权'}
          </button>}
        <button type="button" className="toggle-advanced" aria-expanded={advanced} onClick={() => {
          if (advanced) reset(first)
          expand(!advanced)
        }}>{automatic ? '高级选项' : '返回' + labels[drive] + '快捷连接'}<ChevronDown size={15} /></button>
        {advanced && <>
          {automatic && connectionOptions}
          {settings.bundled && location.protocol === 'https:' && /^\d{1,5}$/.test(settings.openlist_port ?? '') &&
            <a className="cloud-watch" href={'https://' + location.hostname + ':' + settings.openlist_port + '/'} target="_blank" rel="noreferrer">
              打开内置 OpenList <ExternalLink size={14} />
            </a>}
        </>}
      </fieldset>}
    </form>}
    {error && <Alert message={error} />}
    {conflict && <button className="disconnect" onClick={() => reload(undefined, automatic ? drive : undefined)}>
      <RefreshCw size={15} />重新加载设置
    </button>}
    {active && !page && !qr && <AlertDialog.Root>
      <AlertDialog.Trigger><button className="disconnect" disabled={busy}><Power size={15} />停止共享</button></AlertDialog.Trigger>
      <AlertDialog.Content maxWidth="410px">
        <AlertDialog.Title>停止共享{names[drive]}？</AlertDialog.Title>
        <AlertDialog.Description>家人将无法再打开这个网盘。已开始的播放可能继续。网盘原文件不受影响，如需撤销账号授权，请在 OpenList 和网盘中单独处理。</AlertDialog.Description>
        <div className="confirm-buttons">
          <AlertDialog.Cancel><Button color="gray" variant="soft">取消</Button></AlertDialog.Cancel>
          <AlertDialog.Action><Button color="red" onClick={() => void pending(() => finish(true))}>确认停止共享</Button></AlertDialog.Action>
        </div>
      </AlertDialog.Content>
    </AlertDialog.Root>}
    {!page && !qr && <p className="drive-note"><LockKeyhole size={14} />共享只用于浏览和播放，自动转存要另行设置。</p>}
  </section>
}
