import { useEffect, useRef, useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { AlertDialog, Button, Spinner, Theme } from '@radix-ui/themes'
import {
  Aperture, ArrowLeft, ArrowRight, Check, ChevronDown, ChevronRight, CircleAlert, CircleCheck,
  Cloud, CloudDownload, ExternalLink, Eye, EyeOff, FolderOpen, HardDrive, KeyRound, Library,
  LockKeyhole, LogOut, MonitorPlay, Popcorn, Power, RefreshCw, ShieldCheck, Tv, type LucideIcon,
} from 'lucide-react'
import '@radix-ui/themes/styles.css'
import './setup.css'

type Session = { enabled: boolean; claimed: boolean; authenticated: boolean; bundled: boolean }
type Values = Record<string, string>
type Settings = {
  revision: number; values: Values; secrets: string[]; bundled: boolean
  lan_port?: string; openlist_port?: string; inherited?: string[]
}
type Service = 'builtin' | 'jellyfin' | 'tmdb' | 'tvbox' | 'pansou' | 'webdav' | 'lan' | 'pan115' | 'quark' | 'baidu'
type Field = {
  key: string; label: string; hint?: string; example?: string; secret?: boolean; optional?: boolean
  min?: number; max?: number
}
type Guide = {
  name: string; icon: LucideIcon; description: string; help: string; fields: Field[]
  instructions?: string[]; formatOnly?: boolean
}

const builtinUrl = 'http://jellyfin:8096'
const libraryUrl = '/cinema?section=library'
const secureEntry = location.protocol === 'https:' || ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)
const drives: Service[] = ['pan115', 'quark', 'baidu']

function drive(prefix: string, name: string, hint: string): Guide {
  return {
    name, icon: HardDrive, description: '设置接收目录和账号授权', formatOnly: true,
    help: '仅在已有合法授权时启用。没有可用的授权信息，也可以在影片详情打开分享，手动存到自己的网盘。',
    instructions: [
      '在网盘中先创建专用文件夹。转存会保存选中分享里的全部内容。',
      '为不同账号使用不同标识。只更新同一账号的授权时，保留原标识，避免重复转存。',
      '检查只会核对填写格式。保存后，仍需在网盘核实实际转存结果。',
    ],
    fields: [
      { key: prefix + '_COOKIE', label: '已授权的会话 Cookie', secret: true, hint: '请勿在聊天、截图或共享文档中发送。' },
      { key: prefix + (prefix === 'BAIDU' ? '_FOLDER_PATH' : '_FOLDER_ID'), label: '接收文件夹', hint },
      { key: prefix + '_PROFILE', label: '账号标识', hint: '给这个网盘账号起一个便于区分的名字，例如 home。' },
    ],
  }
}

const guides: Record<Service, Guide> = {
  builtin: {
    name: '使用内置片库', icon: FolderOpen, description: '读取安装目录中的电影',
    help: '内置 Jellyfin 会只读扫描 movies 文件夹，保留原始电影文件。',
    instructions: [
      '把自己的电影放进安装目录下的 movies 文件夹。每部电影单独放一个子文件夹，更容易识别。',
      '内置片库管理员名为 cinema-admin。首次使用请设置独立密码并妥善保存。重新连接时填写原密码。',
    ],
    fields: [{ key: 'PASSWORD', label: '内置片库管理员密码', min: 10, max: 128, secret: true,
      hint: '10–128 个字符。这个密码只用于内置 Jellyfin。' }],
  },
  jellyfin: {
    name: '连接已有 Jellyfin', icon: Library, description: '浏览和播放自己的电影与剧集',
    help: '连接后，打开「片库」就能看片，无需另外配置热门海报或在线片源。',
    instructions: [
      '在 Jellyfin 管理控制台打开「API 密钥」，为家庭影院创建一把专用密钥。',
      '填写服务器能访问的服务根地址。不要粘贴带 /web/ 的播放页面地址。容器内的 127.0.0.1 指向容器自己。',
    ],
    fields: [
      { key: 'JELLYFIN_URL', label: 'Jellyfin 服务地址', example: 'http://192.168.1.20:8096' },
      { key: 'JELLYFIN_API_KEY', label: 'API 密钥', secret: true },
      { key: 'JELLYFIN_USER_ID', label: '片库用户 ID', optional: true,
        hint: '可限定查询使用的用户。留空时，家人能浏览此密钥可访问的内容。' },
    ],
  },
  tmdb: {
    name: '热门海报', icon: Popcorn, description: '用 TMDB 浏览热门影片、搜索片名',
    help: '开启后，发现页会展示真实影片的海报与简介。播放仍需片库或可用片源。',
    fields: [{ key: 'TMDB_READ_TOKEN', label: 'TMDB 读取令牌', secret: true,
      hint: '复制 API Read Access Token，不要添加 Bearer 前缀。' }],
  },
  tvbox: {
    name: '在线片源', icon: MonitorPlay, description: '通过已授权的在线服务查找影片',
    help: '只支持 TVBox 的 type 1 苹果 CMS 接口。开启后，缺片或主动搜索时会将片名发给该服务。',
    fields: [{ key: 'TVBOX_API_URL', label: '采集接口地址', secret: true,
      hint: '填写完整的 JSON 采集地址，可用英文逗号分隔，最多四个。不能使用订阅或脚本链接。' }],
  },
  pansou: {
    name: '网盘搜索', icon: Cloud, description: '通过 PanSou 查找分享，手动保存',
    help: '连接自己的 PanSou 搜索服务。缺片或主动搜索时会发送片名，搜索不会写入你的网盘。',
    fields: [
      { key: 'PANSOU_URL', label: 'PanSou 服务地址', hint: '填写服务根地址，省略末尾的 /api/search。' },
      { key: 'PANSOU_TOKEN', label: '访问令牌', secret: true, optional: true, hint: '服务要求登录时填写，省略 Bearer 前缀。' },
    ],
  },
  webdav: {
    name: '网盘入库', icon: CloudDownload, description: '让 Jellyfin 读取已转存的影片',
    help: '需要 Jellyfin 和只读 WebDAV 服务。请先把转存接收目录映射到同一网盘账号的 WebDAV 路径。',
    instructions: [
      '使用 OpenList 时，给专用账号授予 WebDAV 读取权限，选择本机代理模式。',
      '只填写需要的网盘。每个目录必须唯一，以 / 开头。检查连接不会转存或扫描整盘。',
    ],
    fields: [
      { key: 'CINEMA_DAV_URL', label: 'WebDAV 根地址', example: 'http://192.168.1.20:5244/dav' },
      { key: 'CINEMA_DAV_USER', label: '只读账号' },
      { key: 'CINEMA_DAV_PASSWORD', label: 'WebDAV 密码', secret: true },
      { key: 'PAN115_DAV_PATH', label: '115 接收目录', optional: true, example: '/115/电影' },
      { key: 'QUARK_DAV_PATH', label: '夸克接收目录', optional: true, example: '/夸克/电影' },
      { key: 'BAIDU_DAV_PATH', label: '百度接收目录', optional: true, example: '/百度/电影' },
    ],
  },
  lan: {
    name: '家人观看', icon: Tv, description: '设置手机和电视的观看密码', formatOnly: true,
    help: '同一家庭网络里的设备共用观看账号 cinema。请使用独立的观看密码，只告诉可信家人。',
    fields: [
      { key: 'CINEMA_LAN_PASSWORD', label: '观看密码', secret: true, min: 12, max: 128,
        hint: '12–128 位，可使用英文字母、数字和英文符号。' },
      { key: 'CINEMA_LAN_IP', label: '服务器局域网 IP', optional: true, example: '192.168.1.20',
        hint: '填写电视能访问的 NAS 或电脑的内网地址。' },
    ],
  },
  pan115: drive('PAN115', '115 网盘', '填写已有文件夹的数字编号 cid，根目录为 0。'),
  quark: drive('QUARK', '夸克网盘', '填写已有文件夹的 32 位编号 fid，根目录为 0。'),
  baidu: drive('BAIDU', '百度网盘', '填写以 / 开头的完整路径，例如 /家庭影院。'),
}

class RequestError extends Error {
  constructor(readonly status: number, message: string) { super(message) }
}

async function admin<T>(path: string, body?: object): Promise<T> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), 75000)
  try {
    const response = await fetch('/api/admin/' + path, {
      signal: controller.signal, credentials: 'same-origin', redirect: 'error', cache: 'no-store',
      ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Smart-Home': '1' },
        body: JSON.stringify(body) } : {}),
    })
    const data = await response.json()
    if (!response.ok) {
      throw new RequestError(response.status, typeof data?.detail === 'string' ? data.detail : '请求未完成，请稍后重试。')
    }
    return data
  } catch (error) {
    if (error instanceof RequestError) throw error
    throw new RequestError(0, '暂时无法确认结果，请检查网络后刷新设置。')
  } finally { clearTimeout(timer) }
}

function Input({ field, saved = false, value, change }: {
  field: Field; saved?: boolean; value: string; change: (next: string) => void
}) {
  const [visible, setVisible] = useState(false)
  const hint = field.key + '-hint'
  return <div className="input-group">
    <label htmlFor={field.key}>{field.label}
      {saved ? <small>已设置，留空保留</small> : field.optional && <small>可选</small>}
    </label>
    <div className="input-shell">
      <input id={field.key} aria-label={field.label} aria-describedby={field.hint ? hint : undefined}
        placeholder={saved ? '如需更新，请输入新值' : field.example} value={value}
        type={field.secret && !visible ? 'password' : 'text'} autoCapitalize="none" spellCheck={false}
        autoComplete={field.key === 'admin-password' ? 'current-password' : 'off'}
        required={!saved && !field.optional} minLength={field.min} maxLength={field.max}
        onChange={e => change(e.target.value)} />
      {field.secret && <button type="button" onClick={() => setVisible(!visible)}
        aria-label={(visible ? '隐藏' : '显示') + field.label}>
        {visible ? <EyeOff size={18} /> : <Eye size={18} />}
      </button>}
    </div>
    {field.hint && <p id={hint}>{field.hint}</p>}
  </div>
}

function Alert({ message }: { message: string }) {
  return <div className="setup-alert" role="alert"><CircleAlert size={17} />{message}</div>
}

function SignIn({ claim, bundled, done }: { claim: boolean; bundled: boolean; done: () => void }) {
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(e: FormEvent) {
    e.preventDefault()
    if (busy) return
    if (claim && password !== confirmation) { setError('两次输入的密码不一致，请再检查一下。'); return }
    setBusy(true)
    setError('')
    try {
      if (claim) await admin('claim', { code: code.trim(), password })
      else await admin('login', { password })
      done()
    } catch (cause) {
      if (claim && cause instanceof RequestError && cause.status === 409) done()
      else setError((cause as Error).message)
    } finally { setBusy(false) }
  }
  return <main className="setup-width welcome">
    <form onSubmit={submit}>
      <div className="kicker">{claim ? <KeyRound size={16} /> : <LockKeyhole size={16} />}
        {claim ? '首次设置' : '影院设置'}
      </div>
      <h1>{claim ? '欢迎使用家庭影院' : '管理员登录'}</h1>
      <p className="intro">{claim ? '先验证安装者身份，再为这台影院创建管理员密码。' : '输入管理员密码，继续管理片库和观看设置。'}</p>
      {claim && bundled && location.protocol === 'https:' &&
        <p className="safety">使用默认证书时，请先核对浏览器中的 SHA-256 证书指纹与安装目录中的 setup-data/tls.sha256 一致，再输入配对码。</p>}
      <fieldset disabled={busy}>
        {claim && <Input field={{ key: 'pairing', label: '一次性配对码', max: 256, secret: true,
          hint: '打开安装目录里的 setup-data 文件夹，复制 pairing.txt 里的配对码。过期后请重新打开文件。' }}
          value={code} change={setCode} />}
        <Input field={{ key: claim ? 'new-password' : 'admin-password', label: '管理员密码',
          secret: true, min: claim ? 10 : 1, max: 128, example: claim ? '设置 10–128 个字符的密码' : '输入管理员密码' }}
          value={password} change={setPassword} />
        {claim && <Input field={{ key: 'confirm-password', label: '确认管理员密码', secret: true, max: 128,
          example: '再次输入密码' }} value={confirmation} change={setConfirmation} />}
      </fieldset>
      {error && <Alert message={error} />}
      <Button type="submit" className="commit" disabled={busy} radius="full" size="3">
        {busy && <Spinner />}{claim ? '创建管理员' : '登录'}<ArrowRight size={18} />
      </Button>
    </form>
  </main>
}

function configured(settings: Settings, service: Service) {
  const fields = guides[service === 'builtin' ? 'jellyfin' : service].fields
  return fields.some(field => field.secret && settings.secrets.includes(field.key))
    || (service === 'pansou' && !!settings.values.PANSOU_URL)
}

function FamilyAddress({ settings }: { settings: Settings }) {
  if (!settings.bundled || !settings.lan_port || !configured(settings, 'lan')) return null
  const ip = settings.values.CINEMA_LAN_IP || location.hostname
  if (!/^\d+\.\d+\.\d+\.\d+$/.test(ip) || ip.startsWith('127.') || ip === '0.0.0.0') {
    return <p className="lan-address">在「家人观看」中填写局域网 IP，即可查看影院地址。</p>
  }
  const url = 'http://' + ip + ':' + settings.lan_port + '/cinema'
  return <div className="lan-address">
    <strong>家人观看地址</strong>　用户名 cinema
    <div>手机　<code>{url}</code></div>
    <div>电视　<code>{url}/tv</code></div>
  </div>
}

type Notice = { success: boolean; message: string }

function LibraryCheck({ builtin }: { builtin: boolean }) {
  const [message, setMessage] = useState('正在检查片库中的影片…')
  const [retry, setRetry] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    let polls = 0
    setRetry(false)
    setMessage('正在检查片库中的影片…')
    async function check() {
      try {
        const response = await fetch('/api/cinema/library', {
          signal: controller.signal, method: 'POST', redirect: 'error', cache: 'no-store',
          headers: { 'Content-Type': 'application/json' }, body: '{}',
        })
        const result = await response.json()
        if (controller.signal.aborted) return
        if (response.ok && result.status === 'found' && result.items?.length) {
          setMessage('已找到《' + result.items[0].title + '》。打开片库，选一部电影试播。')
          return
        }
        if (response.ok && result.status === 'empty' && !result.total) {
          if (builtin && ++polls < 5) {
            setMessage('片库已连接，正在等待 Jellyfin 扫描电影文件夹…')
            timer = window.setTimeout(check, 3000)
            return
          }
          setMessage(builtin ? '暂时没找到电影。请检查 movies 文件夹里是否有影片，稍后重新检查。'
            : '片库已连接，暂时没有电影。请检查片库是否为空，或该用户能否浏览。')
        } else {
          setMessage('暂时读不到影片。请在「管理片库」中核对服务和账号权限。')
        }
      } catch {
        if (controller.signal.aborted) return
        setMessage('暂时无法访问片库，请检查网络后重试。')
      }
      setRetry(true)
    }
    void check()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [attempt, builtin])
  return <p aria-live="polite">{message}
    {retry && <button className="recheck" onClick={() => setAttempt(n => n + 1)}>重新检查</button>}
  </p>
}

function Overview({ settings, notice, edit }: {
  settings: Settings; notice?: Notice; edit: (service: Service) => void
}) {
  const connected = configured(settings, 'jellyfin')
  const builtin = settings.bundled && settings.values.JELLYFIN_URL === builtinUrl
  function row(key: Service) {
    const { name, description, icon: Icon } = guides[key]
    const active = configured(settings, key)
    return <button key={key} className="service-row" onClick={() => edit(key)} aria-label={name}>
      <Icon size={21} />
      <span><strong>{name}</strong><small>{description}</small></span>
      <span className={active ? 'configured' : ''}>{settings.inherited?.includes(key) ? '来自环境' : active ? '已设置' : '未设置'}</span>
      <ChevronRight size={16} />
    </button>
  }
  return <main className="setup-width overview">
    <h1>影院设置</h1>
    {notice && (notice.success ? <div role="status" className="setup-alert positive">
      <CircleCheck size={18} />{notice.message}
    </div> : <Alert message={notice.message} />)}
    <section className="library-banner">
      <div className="kicker"><Library size={17} />家庭片库</div>
      <h2>{connected ? (builtin ? '内置片库已设置' : 'Jellyfin 已设置') : '先接入自己的电影'}</h2>
      {connected ? <LibraryCheck builtin={builtin} /> : <p>{settings.bundled
        ? '把电影放进安装目录的 movies 文件夹，或连接已有的 Jellyfin。其他设置都可以稍后再填。'
        : '连接已有的 Jellyfin，就能直接浏览和播放家里的影片。'}</p>}
      <div className="banner-actions">
        {connected ? <>
          <Button asChild size="3" radius="full" className="commit"><a href={libraryUrl}>
            打开片库<ArrowRight size={18} />
          </a></Button>
          <Button size="3" radius="full" variant="soft" color="gray" onClick={() => edit(builtin ? 'builtin' : 'jellyfin')}>
            管理片库
          </Button>
        </> : <>
          {settings.bundled && <Button className="commit" size="3" radius="full" onClick={() => edit('builtin')}>
            使用内置片库<ArrowRight size={17} />
          </Button>}
          <Button className={settings.bundled ? '' : 'commit'} size="3" radius="full"
            variant={settings.bundled ? 'soft' : 'solid'} color={settings.bundled ? 'gray' : 'amber'}
            onClick={() => edit('jellyfin')}>连接已有 Jellyfin</Button>
        </>}
      </div>
    </section>
    <div className="service-groups">
      <section>
        <h2>发现影片</h2>
        {row('tmdb')}{row('tvbox')}{row('pansou')}
      </section>
      <section>
        <h2>家人与网盘</h2>
        {row('lan')}<FamilyAddress settings={settings} />
        {row('webdav')}
        <details>
          <summary className="service-row">
            <HardDrive size={21} />
            <span><strong>自动转存</strong><small>高级选项，需授权网盘写入</small></span>
            <span>{drives.filter(id => configured(settings, id)).length || 0} / 3</span>
            <ChevronDown size={17} />
          </summary>
          {drives.map(row)}
        </details>
      </section>
    </div>
  </main>
}

function Editor({ service, settings, back, edit, reload }: {
  service: Service; settings: Settings; back: () => void
  edit: (id: Service) => void; reload: (notice?: Notice) => void
}) {
  const guide = guides[service]
  const builtin = service === 'builtin'
  const active = configured(settings, service) && (!builtin || settings.values.JELLYFIN_URL === builtinUrl)
  const [draft, setDraft] = useState<Values>(() => Object.fromEntries(guide.fields.map(field =>
    [field.key, field.secret ? '' : settings.values[field.key] ?? (field.key.endsWith('_PROFILE') ? 'home' : '')])))
  const [checked, setChecked] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const result = useRef<HTMLDivElement>(null)
  const secretReset = active && guide.fields.some(({ key }) =>
    (key.endsWith('_URL') || key.endsWith('_PROFILE') || key === 'CINEMA_DAV_USER') &&
    !!settings.values[key] && settings.values[key] !== draft[key].trim())
  const isCheck = !builtin && !checked

  useEffect(() => {
    if (checked || error) result.current?.scrollIntoView({ block: 'nearest' })
  }, [checked, error])

  function update(key: string, next: string) {
    setDraft({ ...draft, [key]: next })
    setChecked('')
    setError('')
  }

  async function run(disable = false) {
    if (busy || conflict) return
    const values: Values = {}
    if (!disable) {
      for (const { key, secret } of guide.fields) {
        if (!secret || draft[key]) values[key] = secret ? draft[key] : draft[key].trim()
      }
    }
    const payload = { service: disable && builtin ? 'jellyfin' : service, revision: settings.revision,
      values, ...(disable ? { disable } : {}) }
    const testing = isCheck && !disable
    setBusy(true)
    setError('')
    try {
      const answer = await admin<{ message: string }>(testing ? 'test' : 'apply', payload)
      if (testing) setChecked(answer.message || '检查通过')
      else reload({ success: true, message: disable ? answer.message : '设置已保存。' + answer.message })
    } catch (cause) {
      const problem = cause as RequestError
      if (problem.status === 401) { reload(); return }
      setError(problem.message)
      setConflict(problem.status === 409 || (!testing && problem.status === 0))
      setChecked('')
    } finally { setBusy(false) }
  }

  const button = isCheck ? (guide.formatOnly ? '检查设置' : '测试连接') :
    builtin ? (active ? '重新连接片库' : '启用内置片库') : '保存设置'
  return <main className="setup-width editor">
    <button className="return" onClick={back} disabled={busy}><ArrowLeft size={17} />返回影院设置</button>
    <div className="editor-layout">
      <div className="guide">
        <guide.icon size={32} strokeWidth={1.65} />
        <h1>{guide.name}</h1>
        <p className="intro">{guide.help}</p>
        {settings.inherited?.includes(builtin ? 'jellyfin' : service) &&
          <p className="safety">当前配置来自环境变量。保存或停用后，影院将优先使用网页设置。</p>}
        {guide.instructions && <ol>{guide.instructions.map(line => <li key={line}>{line}</li>)}</ol>}
        {service === 'webdav' && settings.bundled && <>
          <p className="safety">使用内置 OpenList 时，请本人在管理页完成首次设置，授权并添加网盘存储。按上面的步骤配置代理和只读账号，无需转发 Cookie。</p>
          <div className="openlist-actions">
            {location.protocol === 'https:' && /^\d{1,5}$/.test(settings.openlist_port ?? '') &&
              <a href={'https://' + location.hostname + ':' + settings.openlist_port + '/'} target="_blank" rel="noreferrer">
                打开内置 OpenList <ExternalLink size={14} />
              </a>}
            <button className="switch-library" disabled={busy || conflict}
              onClick={() => update('CINEMA_DAV_URL', 'http://openlist:5244/dav')}>
              使用内置地址 <ArrowRight size={15} />
            </button>
          </div>
        </>}
        {service === 'tmdb' && <a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noreferrer">
          前往 TMDB 账户设置 <ExternalLink size={14} />
        </a>}
        {service === 'lan' && <>
          <FamilyAddress settings={settings} />
          <p className="safety">仅限可信家庭网络。观看入口使用未加密的 HTTP，请勿对外开放或使用管理员密码。{settings.bundled && '家人可以看片，不能管理设置或发起转存。'}</p>
        </>}
        {settings.bundled && (builtin || service === 'jellyfin') &&
          <button className="switch-library" disabled={busy} onClick={() => edit(builtin ? 'jellyfin' : 'builtin')}>
            {builtin ? '改用已有 Jellyfin' : '改用内置片库'} <ArrowRight size={15} />
          </button>}
      </div>
      <form className="settings-form" onSubmit={e => { e.preventDefault(); void run() }}>
        {!builtin && <div className="step" aria-label="设置步骤">
          <span>{checked ? <Check size={15} /> : '1'}</span>填写信息<i />
          <span data-active={!!checked}>2</span>确认保存
        </div>}
        <fieldset disabled={busy || conflict}>
          {guide.fields.map(field => {
            const secret = !!field.secret && settings.secrets.includes(field.key)
            return <Input key={field.key} field={secret && secretReset ? { ...field, optional: false,
              hint: '服务地址或账号已更改，请重新填写凭据。' } : field} saved={secret && !secretReset}
              value={draft[field.key]} change={value => update(field.key, value)} />
          })}
        </fieldset>
        <div ref={result}>
          {checked && <div role="status" className="setup-alert positive">
            <CircleCheck size={17} /><span>{checked}{guide.formatOnly && ' 仅检查格式，尚未验证实际访问权限。'}</span>
          </div>}
          {error && <Alert message={error} />}
        </div>
        {conflict ? <Button className="commit" size="3" radius="full" type="button" onClick={() => reload()}>
          <RefreshCw size={17} />重新加载设置
        </Button> : <Button className="commit" size="3" radius="full" type="submit" disabled={busy}>
          {busy ? <Spinner /> : checked ? <Check size={17} /> : null}
          {busy ? '正在处理…' : button}{!checked && !busy && <ArrowRight size={18} />}
        </Button>}
        {active && <AlertDialog.Root>
          <AlertDialog.Trigger><button type="button" className="disconnect" disabled={busy || conflict}>
            <Power size={15} />停用此服务
          </button></AlertDialog.Trigger>
          <AlertDialog.Content maxWidth="390px">
            <AlertDialog.Title>停用此服务？</AlertDialog.Title>
            <AlertDialog.Description>影院会清除这项连接的配置。原始影片会保留，重新启用时需要再次填写凭据。</AlertDialog.Description>
            <div className="confirm-buttons">
              <AlertDialog.Cancel><Button color="gray" variant="soft">取消</Button></AlertDialog.Cancel>
              <AlertDialog.Action><Button color="red" onClick={() => void run(true)}>确认停用</Button></AlertDialog.Action>
            </div>
          </AlertDialog.Content>
        </AlertDialog.Root>}
      </form>
    </div>
  </main>
}

function Setup() {
  const [session, setSession] = useState<Session>()
  const [settings, setSettings] = useState<Settings>()
  const [selected, setSelected] = useState<Service>()
  const [notice, setNotice] = useState<Notice>()
  const [revision, setRevision] = useState(0)
  const [error, setError] = useState('')
  const [leaving, setLeaving] = useState(false)

  function edit(service?: Service) {
    setSelected(service)
    setNotice(undefined)
    window.scrollTo(0, 0)
  }

  function reload(note?: Notice) {
    edit()
    setSettings(undefined)
    setSession(undefined)
    setNotice(note)
    setError('')
    setRevision(n => n + 1)
  }

  useEffect(() => {
    let live = true
    async function start() {
      try {
        const next = await admin<Session>('session')
        const saved = secureEntry && next.authenticated ? await admin<Settings>('settings') : undefined
        if (live) { setSession(next); setSettings(saved) }
      } catch (cause) {
        if (live) setError((cause as Error).message)
      }
    }
    function restored(event: PageTransitionEvent) {
      if (event.persisted) reload()
    }
    window.addEventListener('pageshow', restored)
    void start()
    return () => { live = false; window.removeEventListener('pageshow', restored) }
  }, [revision])

  async function logout() {
    setLeaving(true)
    try {
      await admin('logout', {})
      reload()
    } catch (cause) {
      if (cause instanceof RequestError && cause.status === 401) reload()
      else setNotice({ success: false, message: (cause as Error).message })
    } finally { setLeaving(false) }
  }
  const welcome = session?.enabled && !settings
  const canEnter = !!session && (!session.bundled || !!settings)
  return <Theme appearance="dark" accentColor="amber" grayColor="sand" radius="large"
    className={'setup' + (welcome ? ' sign-in' : '')}>
    <header className="setup-width">
      <a className="cinema-brand" href={canEnter ? '/cinema' : undefined}><Aperture size={28} />家庭影院</a>
      {settings && !selected ? <button disabled={leaving} onClick={logout}>
        <LogOut size={16} />退出登录
      </button> : canEnter && <a href="/cinema">进入影院<ArrowRight size={16} /></a>}
    </header>
    {error ? <main className="setup-status">
      <Alert message={error} /><Button onClick={() => reload()}><RefreshCw size={15} />重新加载</Button>
    </main> : !session ? <main className="setup-status" role="status"><Spinner />正在读取影院设置…</main> :
      !session.enabled ? <main className="setup-status">
        <ShieldCheck size={32} /><h1>网页设置尚未启用</h1><p>请使用支持网页向导的家庭影院安装包，或联系安装管理员。</p>
      </main> : !secureEntry ? <main className="setup-status">
        <ShieldCheck size={32} /><h1>请使用安全管理入口</h1><p>从其他设备管理影院时，请打开安装时提供的 HTTPS 地址。</p>
      </main> : !settings ? <SignIn claim={!session.claimed} bundled={session.bundled} done={() => reload()} /> :
      selected ? <Editor key={selected} service={selected} settings={settings} back={() => edit()} edit={edit} reload={reload} /> :
      <Overview settings={settings} notice={notice} edit={edit} />}
  </Theme>
}

createRoot(document.getElementById('root')!).render(<Setup />)
