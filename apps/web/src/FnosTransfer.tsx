import { useState, type FormEvent } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { ChevronDown, CloudDownload, FileVideo, FolderOpen, FolderSync, ShieldCheck } from 'lucide-react'
import { admin, Alert, type Drive, Input, RequestError } from './setup-client'

export const providers = { '115': '115 网盘', quark: '夸克网盘', baidu: '百度网盘' }
export type DriveConfig = { drive: Drive; enabled: boolean; destination: string; staging?: string; mounted?: boolean }
export type Run = (path: string, body: object, message: string) => Promise<boolean>
type Controls = { revision: number; run: Run; busy: boolean }
type FileOption = { ticket: string; name: string; path: string; size: number }
type Inspection = {
  demo: boolean; destination: string; provider: string; files: FileOption[]
  bundle?: { count: number; bytes: number; staging: string }
}

function DriveSettings({ config, revision, run, busy }: Controls & { config: DriveConfig }) {
  const { drive, enabled } = config
  const [destination, setDestination] = useState(config.destination)
  const [staging, setStaging] = useState(config.staging ?? '')
  const [credential, setCredential] = useState('')
  const [disable, setDisable] = useState(false)
  const retained = enabled && destination.trim() === config.destination && staging.trim() === (config.staging ?? '')
  const baidu = drive === 'baidu'
  const max = baidu ? 512 : drive === '115' ? 20 : 32
  function save(event: FormEvent) {
    event.preventDefault()
    void run('drives', {
      revision, drive, enabled: !disable, destination: disable ? '' : destination.trim(),
      ...(staging.trim() || config.staging ? { staging: disable ? '' : staging.trim() } : {}),
      credential: disable ? '' : credential.trim(),
    }, providers[drive] + (disable ? '独立转存已停用' : '转存设置已保存'))
  }
  return <form onSubmit={save}>
    <fieldset disabled={busy} aria-label={providers[drive] + '转存设置'}>
      {!disable && <>
        <Input field={{ key: 'drive-destination', label: baidu ? '接收文件夹路径' : '接收文件夹 ID',
          hint: (baidu ? '从 / 开始填写完整路径。' : drive === '115' ? '填写目录的数字编号。' : '填写目录的 32 位十六进制编号。')
            + '请使用飞牛影视已扫描的专用文件夹，不能选根目录。',
          example: baidu ? '/影视/家庭片库' : drive === '115' ? '123456789' : '0123456789abcdef0123456789abcdef',
          max }}
          value={destination} change={value => { setDestination(value); setCredential('') }} />
        <Input field={{ key: 'drive-staging', label: baidu ? '临时文件夹路径' : '临时文件夹 ID',
          optional: true, max, example: baidu ? '/合集暂存' : drive === '115' ? '987654321' : 'abcdef0123456789abcdef0123456789',
          hint: '仅整包转存需要。请在飞牛扫描范围外新建独立目录，勿与接收目录重叠。此目录由本应用独占，请关闭其他应用对它的同步。' }}
          value={staging} change={value => { setStaging(value); setCredential('') }} />
        <Input field={{ key: 'drive-session', label: providers[drive] + '网页会话 Cookie', secret: true,
          max: 16384, hint: (baidu ? '需包含 BDUSS。' : '') +
            (enabled && !retained ? '更换文件夹请重新填写。' : '仅填写本人已授权账号的会话。请像保护密码一样保管。') }}
          saved={retained} value={credential} change={setCredential} />
        <p className="safety">保存设置后，核对分享时才会读取网盘。每次写入前需确认目标文件和转存方式。</p>
      </>}
      {enabled && <label className="fs-check"><input type="checkbox" checked={disable}
        onChange={event => { setDisable(event.target.checked); setCredential('') }} />停用并清除本机保存的网盘会话</label>}
    </fieldset>
    <Button radius="full" className="commit" type="submit" disabled={busy}>
      {disable ? '确认停用' : '保存' + providers[drive] + '设置'}
    </Button>
  </form>
}

function MountedDrive({ config, ...controls }: Controls & { config: DriveConfig }) {
  const { drive, mounted, enabled } = config
  const { revision, run, busy } = controls
  const [confirmed, setConfirmed] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  return <>
    <div className="fs-mount">
      <h3><FolderSync size={17} />复用飞牛已挂载网盘</h3>
      <p>飞牛负责读取和播放。这里只登记{providers[drive]}，无法验证挂载状态，也不会获取网盘写入权限。</p>
      {mounted
        ? <p>已登记。请在网盘客户端保存影片，再到「家庭想看」跟踪入库。取消登记只更改本页设置。</p>
        : <label className="fs-check">
          <input type="checkbox" checked={confirmed} disabled={busy} onChange={event => setConfirmed(event.target.checked)} />
          我已在飞牛挂载{providers[drive]}，将接收目录加入当前片库并开启自动扫描
        </label>}
      <Button type="button" radius="full" variant={mounted ? 'soft' : 'solid'} disabled={busy || (!mounted && !confirmed)}
        onClick={() => void run('mounts', { revision, drive, enabled: !mounted },
          providers[drive] + (mounted ? '已取消登记' : '已登记，请在保存后跟踪入库'))}>
        {mounted ? '取消登记' : '登记已挂载网盘'}
      </Button>
    </div>
    <details className="fn-advanced" onToggle={event => setAdvanced(event.currentTarget.open)}>
      <summary>独立转存设置 · {enabled ? '已配置' : '可选'}<ChevronDown size={15} /></summary>
      <p>如需让影视墙代为转存，请单独授权写入。此设置和挂载登记互不影响。</p>
      {advanced && <DriveSettings config={config} {...controls} />}
    </details>
  </>
}

export function DrivePanel({ drives, live, ...controls }: Controls & { drives: DriveConfig[]; live: boolean }) {
  const [selected, setSelected] = useState<Drive>(drives[0]?.drive ?? '115')
  const config = drives.find(item => item.drive === selected)
  return <section className="fs-box fs-drives">
    <h2><CloudDownload size={20} />网盘转存</h2>
    <p className="safety">{live ? '请选择接收影片的网盘。每家网盘可单独设置。'
      : '模拟片库不会访问网盘。添加 115、夸克或百度分享后，展开「核对分享」即可演练单文件转存或合集提取。'}</p>
    {live && <>
      <div className="fs-drive-tabs" role="group" aria-label="选择网盘">
        {drives.map(({ drive, enabled, mounted }) => <button key={drive} type="button" aria-pressed={drive === selected}
          disabled={controls.busy} onClick={() => setSelected(drive)}>
          {providers[drive]}<small data-configured={enabled || mounted}>{mounted ? '已登记' : enabled ? '已配置' : '未设置'}</small>
        </button>)}
      </div>
      {config && (typeof config.mounted === 'boolean'
        ? <MountedDrive key={selected + controls.revision} config={config} {...controls} />
        : <DriveSettings key={selected + controls.revision} config={config} {...controls} />)}
    </>}
  </section>
}

export function size(bytes: number) {
  if (bytes >= 1024 ** 3) return (bytes / 1024 ** 3).toFixed(2) + ' GB'
  if (bytes >= 1024 ** 2) return (bytes / 1024 ** 2).toFixed(1) + ' MB'
  return bytes.toLocaleString('zh-CN') + ' 字节'
}

export function Transfer({ id, revision, run, demo, reload, staging }: {
  id: string; revision: number; run: Run; demo: boolean; reload: () => void; staging?: string
}) {
  const [loading, setLoading] = useState<'file' | 'bundle'>()
  const [inspection, setInspection] = useState<Inspection>()
  const [error, setError] = useState('')
  const [ticket, setTicket] = useState('')
  const [authorized, setAuthorized] = useState(false)
  const base = 'candidates/' + encodeURIComponent(id)
  const selected = inspection?.files.find(file => ticket === file.ticket)
  const bundle = inspection?.bundle

  async function inspect(whole: boolean) {
    setLoading(whole ? 'bundle' : 'file')
    setTicket('')
    setAuthorized(false)
    setInspection(undefined)
    setError('')
    try {
      const result = await admin<Inspection>('fnos/' + base + '/inspect', { revision, ...(whole ? { bundle: true } : {}) })
      if (result.demo !== demo || !!result.bundle !== whole) throw new Error('转存方式或设置有变化，请刷新后重新读取。')
      if (result.bundle && (!result.bundle.staging || (!demo && result.bundle.staging !== staging)
        || !Number.isInteger(result.bundle.count) || result.bundle.count < Math.max(2, result.files.length)
        || !Number.isSafeInteger(result.bundle.bytes) || result.bundle.bytes <= 0)) {
        throw new Error('合集清单不完整，请重新读取。')
      }
      setInspection(result)
    } catch (cause) {
      if (cause instanceof RequestError && cause.status === 401) { reload(); return }
      setError(cause instanceof Error ? cause.message : '暂时无法读取文件，请重试。')
    } finally { setLoading(undefined) }
  }

  async function save() {
    if (!selected || !authorized) return
    setAuthorized(false)
    setInspection(undefined)
    await run(base + '/save', { revision, ticket: selected.ticket, authorized: true, ...(bundle ? { bundle: true } : {}) },
      bundle ? (demo ? '已提交模拟提取' : '已提交合集提取') + '，请在临时转存中查看进度'
        : demo ? '已提交模拟转存，请等待片库核对' : '已提交单文件转存，请在家庭想看里查看进度')
  }

  return <div className="fs-transfer">
    <div className="fs-row">
      <Button type="button" radius="full" variant="soft" disabled={!!loading} onClick={() => inspect(false)}>
        {loading === 'file' ? <><Spinner />读取中</> : <><FolderOpen size={16} />{demo ? '读取模拟文件' : '读取网盘文件'}</>}
      </Button>
      {(demo || staging) && <Button type="button" radius="full" variant="soft" color="gray"
        disabled={!!loading} onClick={() => inspect(true)}>
        {loading === 'bundle' ? <><Spinner />读取中</> : <><FolderSync size={16} />{demo ? '检查模拟合集' : '检查合集'}</>}
      </Button>}
    </div>
    <p>{demo ? '演练全程不访问网盘。' : '检查时仅读取清单。'}优先单独保存目标文件。
      {demo || staging ? '仅在无法单独保存时检查合集。' : '若只能整包转存，请先在网盘设置中填写临时文件夹。'}</p>
    {error && <Alert message={error} />}
    {inspection && (inspection.files.length === 0
      ? <p>没有符合片名、年份和季集的文件。可以继续寻找其他分享。</p>
      : <>
        {bundle && <div className="fs-bundle-plan">
          <div className="fs-row"><strong>{demo ? '模拟整包转存' : '整包转存'} · {bundle.count} 个文件</strong>
            <span>预计占用 {size(bundle.bytes)}</span></div>
          <p>临时目录　<bdi>{bundle.staging}</bdi></p>
          <p>整包存入独立子目录，仅将选中的视频移入接收目录。核对成功后自动清理本次暂存的其余文件。</p>
          {!demo && <p>{inspection.provider === providers.baidu && '百度网盘按路径操作。'}临时目录需由本应用独占，转存和清理期间请勿修改目录或同时写入文件。</p>}
        </div>}
        <p>{bundle ? '下列为匹配视频的保存名称，可能与原名不同。' : '只显示与目标影片相符的视频。'}请在 5 分钟内选定并确认一个文件。</p>
        <div role="group" className="fs-file-list" aria-label="选择转存文件">
          {inspection.files.map(file => <label key={file.ticket} data-picked={ticket === file.ticket}>
            <FileVideo size={17} />
            <span><bdi>{file.name}</bdi><small>{size(file.size)}
              {file.path && file.path !== file.name && <bdi>{bundle ? ' · 原文件 ' : ' · '}{file.path}</bdi>}</small></span>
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
            {bundle ? (demo ? '已核对目标，同意模拟整包转存、保留所选文件并清理其余临时文件'
              : '我有权保存此合集，同意整包转存、保留所选文件并清理其余临时文件')
              : demo ? '已核对所选文件，开始模拟转存' : '我有权保存此影片，已核对文件和接收目录'}</label>
          <Button type="button" className="commit" radius="full" disabled={!authorized} onClick={save}>
            <ShieldCheck size={16} />{bundle ? (demo ? '确认模拟提取' : '确认整包转存并提取') : demo ? '确认模拟转存' : '确认转存 1 个文件'}
          </Button>
        </>}
      </>)}
  </div>
}

export type Library = { enabled: boolean; url: string; library: string; home: string }
type LibraryOption = { id: string; name: string }

export function LibraryPanel({ live, revision, busy, run, reload, tmdb, demo, initial }: Controls & {
  live: Library; reload: () => void; tmdb: boolean; demo: boolean; initial?: boolean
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
    {!initial && <h2>飞牛影视<span className="fs-badge" data-configured={live.enabled}>{live.enabled ? '已接入' : '模拟片库'}</span></h2>}
    {blocked && !live.enabled
      ? <p className="safety">要连接家里的 NAS，请先在影视墙设置中启用 TMDB，再将找片来源保存为 PanSou 或「仅手动提供」。</p>
      : <details className="fn-advanced" open={initial}>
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
                  hint: '请使用有权查看家庭片库的飞牛影视账号。请勿填写 NAS 管理员账号。' }} value={username} change={setUsername} />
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
              <p>请在飞牛影视中将接收目录加入所选片库，并开启自动扫描。影视墙会定期查收录结果，家人播放时仍需有片库访问权限。</p>
              {live.enabled && <p>切换地址或片库会清除挂载登记、网盘会话和接收目录设置，家人只能看到新片库的订阅。</p>}
            </>}
            {live.enabled && <label className="fs-check"><input type="checkbox" checked={disconnect}
              onChange={event => { setDisconnect(event.target.checked); reset() }} />切回模拟片库</label>}
            {disconnect && <p>切回演示会清除挂载登记、网盘会话和接收目录设置。已提交的网盘转存无法撤回。</p>}
          </fieldset>
          <Button radius="full" type="submit" className="commit" disabled={busy || loading || (!disconnect && blocked)}>
            {loading && <Spinner />}
            {disconnect ? '确认切回演示' : advanced || ticket && libraries?.length ? '核对并连接片库' : '登录并读取片库'}
          </Button>
        </form>
      </details>}
  </section>
}
