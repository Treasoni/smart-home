import { useState, type FormEvent } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { ChevronDown, CloudDownload, FileVideo, FolderOpen, ShieldCheck } from 'lucide-react'
import { admin, Alert, type Drive, Input, RequestError } from './setup-client'

const providers = { '115': '115 网盘', quark: '夸克网盘', baidu: '百度网盘' }
export type DriveConfig = { drive: Drive; enabled: boolean; destination: string }
export type Run = (path: string, body: object, message: string) => Promise<boolean>
type Controls = { revision: number; run: Run; busy: boolean }
type FileOption = { ticket: string; name: string; path: string; size: number }
type Inspection = { demo: boolean; destination: string; provider: string; files: FileOption[] }

function DriveSettings({ config, revision, run, busy }: Controls & { config: DriveConfig }) {
  const { drive, enabled } = config
  const [destination, setDestination] = useState(config.destination)
  const [credential, setCredential] = useState('')
  const [disable, setDisable] = useState(false)
  const retained = enabled && destination.trim() === config.destination
  const baidu = drive === 'baidu'
  function save(event: FormEvent) {
    event.preventDefault()
    void run('drives', {
      revision, drive, enabled: !disable, destination: disable ? '' : destination.trim(),
      credential: disable ? '' : credential.trim(),
    }, providers[drive] + (disable ? '已停用' : '转存设置已保存'))
  }
  return <form onSubmit={save}>
    <fieldset disabled={busy} aria-label={providers[drive] + '转存设置'}>
      {!disable && <>
        <Input field={{ key: 'drive-destination', label: baidu ? '接收文件夹路径' : '接收文件夹 ID',
          hint: (baidu ? '从 / 开始填写完整路径。' : drive === '115' ? '填写目录的数字编号。' : '填写目录的 32 位十六进制编号。')
            + '请使用飞牛影视已扫描的专用文件夹，不能选根目录。',
          example: baidu ? '/影视/家庭片库' : drive === '115' ? '123456789' : '0123456789abcdef0123456789abcdef',
          max: baidu ? 512 : drive === '115' ? 20 : 32 }}
          value={destination} change={value => { setDestination(value); setCredential('') }} />
        <Input field={{ key: 'drive-session', label: providers[drive] + '网页会话 Cookie', secret: true,
          max: 16384, hint: (baidu ? '需包含 BDUSS。' : '') +
            (enabled && !retained ? '更换文件夹请重新填写。' : '仅填写本人已授权账号的会话。请像保护密码一样保管。') }}
          saved={retained} value={credential} change={setCredential} />
        <p className="safety">保存只配置转存目的地。核对分享时才会读取网盘，逐个文件确认后才会写入。</p>
      </>}
      {enabled && <label className="fs-check"><input type="checkbox" checked={disable}
        onChange={event => { setDisable(event.target.checked); setCredential('') }} />停用并清除本机保存的网盘会话</label>}
    </fieldset>
    <Button radius="full" className="commit" type="submit" disabled={busy}>
      {disable ? '确认停用' : '保存' + providers[drive] + '设置'}
    </Button>
  </form>
}

export function DrivePanel({ drives, live, ...controls }: Controls & { drives: DriveConfig[]; live: boolean }) {
  const [selected, setSelected] = useState<Drive>('115')
  const config = drives.find(item => item.drive === selected)
  return <section className="fs-box fs-drives">
    <h2><CloudDownload size={20} />网盘转存</h2>
    <p className="safety">{live ? '选择网盘，配置转存到飞牛影视监控的文件夹。每家网盘可单独设置。'
      : '模拟片库不会访问网盘。添加 115、夸克或百度分享后，展开「核对分享」即可演练单文件转存。'}</p>
    {live && <>
      <div className="fs-drive-tabs" role="group" aria-label="选择网盘">
        {drives.map(({ drive, enabled }) => <button key={drive} type="button" aria-pressed={drive === selected}
          disabled={controls.busy} onClick={() => setSelected(drive)}>
          {providers[drive]}<small data-configured={enabled}>{enabled ? '已配置' : '未设置'}</small>
        </button>)}
      </div>
      {config && <DriveSettings key={selected + controls.revision} config={config} {...controls} />}
    </>}
  </section>
}

function size(bytes: number) {
  if (bytes >= 1024 ** 3) return (bytes / 1024 ** 3).toFixed(2) + ' GB'
  if (bytes >= 1024 ** 2) return (bytes / 1024 ** 2).toFixed(1) + ' MB'
  return bytes.toLocaleString('zh-CN') + ' 字节'
}

export function Transfer({ id, revision, run, demo, reload }: {
  id: string; revision: number; run: Run; demo: boolean; reload: () => void
}) {
  const [loading, setLoading] = useState(false)
  const [inspection, setInspection] = useState<Inspection>()
  const [error, setError] = useState('')
  const [ticket, setTicket] = useState('')
  const [authorized, setAuthorized] = useState(false)
  const base = 'candidates/' + encodeURIComponent(id)
  const selected = inspection?.files.find(file => ticket === file.ticket)

  async function inspect() {
    setLoading(true)
    setTicket('')
    setAuthorized(false)
    setInspection(undefined)
    setError('')
    try {
      const result = await admin<Inspection>('fnos/' + base + '/inspect', { revision })
      if (result.demo !== demo) throw new Error('设置已变化，请刷新后重新读取。')
      setInspection(result)
    } catch (cause) {
      if (cause instanceof RequestError && cause.status === 401) { reload(); return }
      setError(cause instanceof Error ? cause.message : '暂时无法读取文件，请重试。')
    } finally { setLoading(false) }
  }

  async function save() {
    if (!selected || !authorized) return
    setAuthorized(false)
    setInspection(undefined)
    await run(base + '/save', { revision, ticket: selected.ticket, authorized: true },
      demo ? '已提交模拟转存，请等待片库核对' : '已提交单文件转存，请在家庭想看里查看进度')
  }

  return <div className="fs-transfer">
    <div className="fs-row">
      <Button type="button" radius="full" variant="soft" disabled={loading} onClick={inspect}>
        {loading ? <><Spinner />读取中</> : <><FolderOpen size={16} />{demo ? '读取模拟文件' : '读取网盘文件'}</>}
      </Button>
      <span>{demo ? '演练全程不访问网盘' : '只读取，不转存'}</span>
    </div>
    {error && <Alert message={error} />}
    {inspection && (inspection.files.length === 0
      ? <p>没有符合片名、年份和季集的文件。可以继续寻找其他分享。</p>
      : <>
        <p>只显示与目标影片相符的视频。请在 5 分钟内选定并确认一个文件。</p>
        <div role="group" className="fs-file-list" aria-label="选择转存文件">
          {inspection.files.map(file => <label key={file.ticket} data-picked={ticket === file.ticket}>
            <FileVideo size={17} />
            <span><bdi>{file.name}</bdi><small>{size(file.size)}
              {file.path && file.path !== file.name && <bdi> · {file.path}</bdi>}</small></span>
            <input type="radio" name={'file-' + id} checked={ticket === file.ticket}
              onChange={() => { setTicket(file.ticket); setAuthorized(false) }} />
          </label>)}
        </div>
        <div className="fs-destination">
          <ChevronDown size={16} />
          <span>保存到{inspection.provider}<bdi>{inspection.destination}</bdi></span>
        </div>
        {selected && <>
          <label className="fs-check"><input type="checkbox" checked={authorized}
            onChange={event => setAuthorized(event.target.checked)} />
            {demo ? '已核对所选文件，开始模拟转存' : '我有权保存此影片，已核对文件和接收目录'}</label>
          <Button type="button" className="commit" radius="full" disabled={!authorized} onClick={save}>
            <ShieldCheck size={16} />{demo ? '确认模拟转存' : '确认转存 1 个文件'}
          </Button>
        </>}
      </>)}
  </div>
}

export type Library = { enabled: boolean; url: string; library: string; home: string }
type LibraryOption = { id: string; name: string }

export function LibraryPanel({ live, revision, busy, run, reload, tmdb, demo }: Controls & {
  live: Library; reload: () => void; tmdb: boolean; demo: boolean
}) {
  const [url, setUrl] = useState(live.url)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [advanced, setAdvanced] = useState(false)
  const [ticket, setTicket] = useState('')
  const [token, setToken] = useState('')
  const [library, setLibrary] = useState(live.library)
  const [libraries, setLibraries] = useState<LibraryOption[]>()
  const [loading, setLoading] = useState(false)
  const [disconnect, setDisconnect] = useState(false)
  const [error, setError] = useState('')
  const retained = live.enabled && url.trim() === live.url && live.library === library
  const blocked = !tmdb || demo
  function reset() {
    setError('')
    setTicket('')
    setLibraries(undefined)
    setLibrary('')
    setToken('')
    setUsername('')
    setPassword('')
  }

  async function list() {
    setLoading(true)
    setError('')
    try {
      const result = await admin<{ libraries: LibraryOption[]; ticket: string }>('fnos/libraries',
        { revision, url: url.trim(), username: username.trim(), password })
      setTicket(result.libraries.length ? result.ticket : '')
      setLibraries(result.libraries)
      if (!result.libraries.length) setError('没有可用片库，请检查账号的访问权限。')
      if (!result.libraries.some(item => item.id === library)) setLibrary('')
    } catch (cause) {
      if (cause instanceof RequestError && cause.status === 401) { reload(); return }
      setError(cause instanceof Error ? cause.message : '无法读取片库，请重试。')
    } finally { setLoading(false); setPassword('') }
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!disconnect && !advanced && !ticket) { void list(); return }
    void run('live', disconnect ? { revision, enabled: false } :
      { revision, enabled: true, url: url.trim(), library: library.trim(),
        ...(advanced ? { token: token.trim() } : { ticket }) },
      disconnect ? '已切换到模拟片库' : '已保存飞牛片库连接')
  }

  return <section className="fs-box fs-drives">
    <h2>飞牛影视<span className="fs-badge" data-configured={live.enabled}>{live.enabled ? '已接入' : '模拟片库'}</span></h2>
    {blocked && !live.enabled
      ? <p className="safety">要连接家里的 NAS，请先在影视墙设置中启用 TMDB，再将找片来源保存为 PanSou 或「仅手动提供」。</p>
      : <details className="fn-advanced">
        <summary>{live.enabled ? '管理连接' : '连接已有飞牛影视'}<ChevronDown size={15} /></summary>
        <form onSubmit={submit}>
          <fieldset disabled={busy || loading} aria-label="连接飞牛影视">
            {!disconnect && <>
              <Input field={{ key: 'live-url', label: '飞牛影视地址', example: 'https://nas.example.com/v/', max: 1024,
                hint: '填写家人和服务器都能访问的 HTTPS 地址。飞牛影视需已开启 Emby 兼容服务。' }}
                value={url} change={value => { setUrl(value); reset() }} />
              {advanced ? <>
                <Input field={{ key: 'live-token', label: 'Emby 兼容访问令牌', secret: true, max: 4096,
                  hint: '更换地址或片库后需要重新填写令牌。' }}
                  value={token} saved={retained} change={setToken} />
                <Input field={{ key: 'live-library', label: '片库 GUID', max: 128 }}
                  value={library} change={setLibrary} />
              </> : ticket && libraries?.length ? <>
                <label className="fs-library">共享片库
                  <select required value={library} onChange={event => setLibrary(event.target.value)}>
                    <option value="">选择片库</option>
                    {libraries.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
                  </select>
                </label>
                <p>请在 5 分钟内保存设置。若连接失败，请重新登录。</p>
                <Button radius="full" variant="soft" type="button" onClick={reset}>重新登录</Button>
              </> : <>
                <Input field={{ key: 'live-user', label: '飞牛影视用户名', max: 128,
                  hint: '请使用仅能访问家庭片库的账号。' }} value={username} change={setUsername} />
                <Input field={{ key: 'live-password', label: '飞牛影视密码', max: 256, secret: true,
                  hint: '密码只用于本次登录。保存设置后仅在服务器加密保留会话令牌。' }}
                  value={password} change={setPassword} />
              </>}
              {error && <Alert message={error} />}
              <label className="fs-check"><input type="checkbox" checked={advanced}
                onChange={event => {
                  reset()
                  setAdvanced(event.target.checked)
                  if (url.trim() === live.url) setLibrary(live.library)
                }} />高级设置 · 使用访问令牌</label>
              <p>请先在飞牛影视中将网盘接收目录加入这个片库，开启自动扫描。</p>
              {live.enabled && <p>切换地址或片库会清除网盘会话和接收目录设置，家人只能看到新片库的订阅。</p>}
            </>}
            {live.enabled && <label className="fs-check"><input type="checkbox" checked={disconnect}
              onChange={event => { setDisconnect(event.target.checked); reset() }} />切回模拟片库</label>}
            {disconnect && <p>切回演示会清除所有网盘会话和接收目录设置。已提交的网盘转存无法撤回。</p>}
          </fieldset>
          <Button radius="full" type="submit" className="commit" disabled={busy || loading || (!disconnect && blocked)}>
            {loading && <Spinner />}
            {disconnect ? '确认切回演示' : advanced || ticket && libraries?.length ? '核对并连接片库' : '登录并读取片库'}
          </Button>
        </form>
      </details>}
  </section>
}
