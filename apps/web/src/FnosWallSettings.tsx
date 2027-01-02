import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import {
  ArrowRight, ChevronDown, CircleCheck, Clapperboard, ExternalLink, FolderSync, Globe,
  MonitorPlay, RefreshCw, Server, SlidersHorizontal, Users, type LucideIcon,
} from 'lucide-react'
import { admin, Alert, Input, RequestError } from './setup-client'
import { PlayerPicker } from './PlayerGuide'
import { FnosOfficial } from './FnosOfficial'
import { FnosSearch } from './FnosSearch'
import { FnosCloud } from './FnosCloud'
import { FnosFolders } from './FnosFolders'
import { FnosSkills } from './FnosSkills'
import { automaticLibreTvAddress, LibreTvLink } from './LibreTvLink'
import { TmdbHelp } from './FnosTmdbHelp'
import type { FnosConfig, WizardProps } from './FnosWizard'
import { cinemaFamilyUrl, cinemaPath } from './cinemaRoutes'

type Props = WizardProps & { advanced: () => void; search: () => void }
type Panel = 'player' | 'proxy' | 'tmdb' | 'family' | 'mode' | 'online' | 'online-password'

function Setting({ title, icon: Icon, children, summary, id }: {
  title: string; icon: LucideIcon; children: ReactNode; summary?: string; id?: string
}) {
  const label = <><Icon size={21} />{title}</>
  return summary === undefined ? <section className="fw-setting" id={id}>
    <h2>{label}</h2>{children}
  </section> : <details className="fw-setting">
    <summary>{label}<small>{summary}</small><ChevronDown size={17} /></summary>
    {children}
  </details>
}

type Organizer = { enabled: boolean; jobs: { id: string; message: string }[] }

function OrganizerHistory({ reload }: Pick<WizardProps, 'reload'>) {
  const [data, setData] = useState<Organizer>()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  async function inspect() {
    setLoading(true)
    setError('')
    try {
      setData(await admin<Organizer>('fnos/organizer'))
    } catch (cause) {
      if (cause instanceof RequestError && cause.status === 401) { reload(); return }
      setError(cause instanceof Error ? cause.message : '暂时无法读取整理记录。')
    } finally { setLoading(false) }
  }
  return <>
    <Button radius="full" variant="soft" onClick={inspect} disabled={loading}>
      {loading ? <Spinner /> : <RefreshCw size={16} />}{data ? '刷新整理记录' : '查看整理记录'}
    </Button>
    {error ? <Alert message={error} /> : data && <div className="fw-history" role="status">
      {!data.enabled ? <p>自动整理未启用，请核对部署并刷新。</p>
        : !data.jobs.length ? <p>暂时没有整理记录。</p> : data.jobs.map(job =>
          <p key={job.id}><bdi className="fw-task">{job.id}</bdi>　{job.message}</p>)}
    </div>}
  </>
}

export function FnosWallSettings({ config, saved, reload, advanced, search }: Props) {
  const player = config.player ?? 'fnos'
  const [showOfficial, setShowOfficial] = useState(false)
  const [libreTv, setLibreTv] = useState(config.libretv_url ?? '')
  const automaticAddress = automaticLibreTvAddress(config.libretv_port)
  const libreTvAddress = config.libretv_url || automaticAddress
  const passwordManaged = config.libretv_password_managed && !config.libretv_url
  const passwordConfigured = config.libretv_password_configured
  const [onlinePassword, setOnlinePassword] = useState('')
  const [onlineConfirmation, setOnlineConfirmation] = useState('')
  const onlinePanel = useRef<HTMLDetailsElement>(null)
  const [proxy, setProxy] = useState(config.proxy ?? '')
  const [token, setToken] = useState('')
  const [clear, setClear] = useState(false)
  const [family, setFamily] = useState(config.family_enabled)
  const [password, setPassword] = useState('')
  const [confirmMode, setConfirmMode] = useState(false)
  const [finding, setFinding] = useState(false)
  const [cloudBusy, setCloudBusy] = useState(false)
  const [skillBusy, setSkillBusy] = useState(false)
  const searchBusy = finding || cloudBusy || skillBusy
  const [pending, setPending] = useState<Panel>()
  const [testing, setTesting] = useState(false)
  const [result, setResult] = useState<{ panel: Panel; message?: string; error?: string; conflict?: boolean }>()
  const familyUrl = cinemaFamilyUrl(config.family_port)

  useEffect(() => {
    if (location.hash !== '#online' || !onlinePanel.current) return
    onlinePanel.current.open = true
    onlinePanel.current.scrollIntoView({ block: 'start' })
  }, [])

  async function save(event: FormEvent, panel: Panel, update: object, test = false) {
    event.preventDefault()
    if (pending || searchBusy) return
    if (panel === 'online-password' && onlinePassword !== onlineConfirmation) {
      setResult({ panel, error: '两次输入的密码不一致。' })
      return
    }
    setPending(panel)
    setTesting(test)
    setResult(undefined)
    try {
      if (test) {
        const check = await admin<{ message: string }>('fnos/tmdb/test', { revision: config.revision, ...update })
        setResult({ panel, message: check.message + (token.trim() ? '。请点「保存 TMDB」使新凭据生效。' : '。') })
        return
      }
      if (panel === 'online-password') {
        const { configured } = await admin<{ configured: boolean }>('fnos/libretv/password', update)
        saved({ ...config, libretv_password_configured: configured })
        setOnlinePassword('')
        setOnlineConfirmation('')
        setResult({ panel, message: passwordConfigured ? '观看密码已更新，请用新密码登录 LibreTV。' : '观看密码已保存。' })
        return
      }
      const data = await admin<FnosConfig>('fnos/wall', { revision: config.revision, ...update })
      saved(data)
      if (panel === 'online') {
        setLibreTv(data.libretv_url ?? '')
        setOnlinePassword('')
        setOnlineConfirmation('')
      }
      if (panel === 'proxy') setProxy(data.proxy ?? '')
      if (panel === 'tmdb') { setToken(''); setClear(false) }
      if (panel === 'family') setPassword('')
      if (panel === 'mode') setConfirmMode(false)
      setResult({ panel })
    } catch (cause) {
      if (cause instanceof RequestError && cause.status === 401) { reload(); return }
      setResult({ panel, error: cause instanceof Error ? cause.message : '保存失败，请重试。',
        conflict: cause instanceof RequestError && cause.status === 409 })
    } finally { setPending(undefined); setTesting(false) }
  }

  function actions(panel: Panel, label: string, disabled = false) {
    return <>
      {result?.panel === panel && (result.error ? <Alert message={result.error} /> :
        <p className="fw-ok" role="status"><CircleCheck size={16} />{result.message || '已保存'}</p>)}
      {result?.panel === panel && result.conflict
        ? <Button type="button" radius="full" onClick={reload}>重新加载设置</Button>
        : <div className="tmdb-actions">
          <Button className="commit" radius="full" type="submit" disabled={disabled || !!pending || searchBusy}>
            {pending === panel && !testing ? <Spinner /> : label}
          </Button>
          {panel === 'tmdb' && !clear && <Button type="button" radius="full" variant="soft"
            disabled={!!pending || searchBusy || (!token.trim() && !config.tmdb_enabled)}
            onClick={event => void save(event, 'tmdb', { tmdb_token: token.trim() }, true)}>
            {testing ? <Spinner /> : '测试连接'}
          </Button>}
        </div>}
    </>
  }

  return <main className="setup-width fw-settings">
    <div className="fw-title">
      <h1>影视墙设置</h1>
      <Button className="commit" radius="full" asChild>
        <a href={cinemaPath('watch')}>打开影视墙<ArrowRight size={16} /></a>
      </Button>
    </div>
    <details className="fw-setting" id="online" ref={onlinePanel}>
      <summary><MonitorPlay size={21} />在线观影<small>LibreTV</small><ChevronDown size={17} /></summary>
      {passwordManaged && <form className="fs-fields" method="post" onChange={() => setResult(undefined)}
        onSubmit={event => save(event, 'online-password', { password: onlinePassword, confirmation: onlineConfirmation })}>
        <p>{passwordConfigured ? '家人使用独立的观看密码登录 LibreTV。' : '请为 LibreTV 设置独立的观看密码以开启在线观影。'}</p>
        <fieldset disabled={pending === 'online-password'}>
          <Input field={{ key: 'libretv-password', label: 'LibreTV 观看密码', secret: true, autoComplete: 'new-password',
            hint: '使用 12–128 个可打印字符。' }} value={onlinePassword} change={setOnlinePassword} />
          <Input field={{ key: 'libretv-confirmation', label: '确认 LibreTV 观看密码', secret: true, autoComplete: 'new-password' }}
            value={onlineConfirmation} change={setOnlineConfirmation} />
        </fieldset>
        {actions('online-password', passwordConfigured ? '修改观看密码' : '设置观看密码', !onlinePassword || !onlineConfirmation)}
      </form>}
      <form className="fs-fields" onChange={() => setResult(undefined)}
        onSubmit={event => save(event, 'online', { libretv_url: libreTv.trim() })}>
        <fieldset disabled={pending === 'online'}>
          <Input field={{ key: 'wall-libretv', label: 'LibreTV 网页地址',
            example: automaticAddress || 'https://libretv.example.com/', optional: true,
            hint: automaticAddress
              ? '点击「在线观影」时会打开自动填写的地址。如需改用其他地址，可在此填写。'
              : '点击「在线观影」时会打开这个网页。清空并保存可恢复部署默认地址。',
            max: 2048 }} value={libreTv} change={setLibreTv} />
        </fieldset>
        {!passwordManaged && <p>LibreTV 使用独立的观看密码。片源在 LibreTV 中管理。</p>}
        {actions('online', '保存地址', libreTv.trim() === (config.libretv_url ?? ''))}
        {libreTvAddress && (!passwordManaged || passwordConfigured) && <div className="tmdb-actions">
          <Button radius="full" variant="soft" asChild><LibreTvLink url={libreTvAddress}>
            打开 LibreTV<ExternalLink size={14} />
          </LibreTvLink></Button>
        </div>}
      </form>
    </details>
    <section className="fm-organize" aria-label="智能整理">
      <div>
        <h2>智能整理</h2>
        <p>选好文件夹，先预览已有影片。片名或集数有误可以纠正，开启自动扫描后还会跟进新下载。</p>
      </div>
      <div className="fl-row">
        <Button radius="full" variant="soft" onClick={() =>
          document.getElementById('folder-library')?.scrollIntoView({ block: 'start' })}>本机或 NAS</Button>
        <Button radius="full" variant="soft" onClick={() => {
          const section = document.getElementById('drive-library')
          if (section instanceof HTMLDetailsElement) section.open = true
          section?.scrollIntoView({ block: 'start' })
        }}>整理网盘影片</Button>
      </div>
    </section>
    <Setting id="folder-library" title="本机与 NAS 片库" icon={FolderSync}>
      <FnosFolders revision={config.revision} reload={reload} locked={!!pending || searchBusy}
        saved={revision => saved({ ...config, revision })}>
        {config.organizer_enabled && <details className="fw-help"><summary>旧版 NAS 本地整理<ChevronDown size={16} /></summary>
          <OrganizerHistory key={String(config.wall_only)} reload={reload} /></details>}
      </FnosFolders>
    </Setting>
    <FnosSkills revision={config.revision} drives={config.player_drives ?? []} legacy={config.wall_only === false}
      receiving={config.receiving_drives ?? []}
      locked={!!pending || finding || cloudBusy} onBusy={setSkillBusy} reload={reload}
      saved={(revision, receiving_drives) => saved({ ...config, revision, receiving_drives })} />
    <Setting title="飞牛官方授权" icon={Server}>
      {player === 'fnos' || showOfficial ? <FnosOfficial reload={reload} /> :
        <div className="fw-block"><Button radius="full" variant="soft" onClick={() => setShowOfficial(true)}>连接飞牛</Button></div>}
    </Setting>
    <FnosSearch key={String(config.wall_only)} revision={config.revision} reload={reload}
      locked={!!pending || cloudBusy || skillBusy} onBusy={setFinding} saved={revision => saved({ ...config, revision })} />
    <Setting title="网盘偏好" icon={MonitorPlay}>
      <div className="fw-block">
        <PlayerPicker player={player} preferences={config} receiving={config.receiving_drives ?? []} legacy={config.wall_only === false}
          disabled={!!pending || searchBusy || !!(result?.panel === 'player' && result.conflict)}
          save={(event, changes) => void save(event, 'player', changes)} />
        {result?.panel === 'player' && result.error && <Alert message={result.error} />}
        {result?.panel === 'player' && result.conflict &&
          <Button onClick={reload}>重新加载设置</Button>}
        {config.wall_only === false && <p>如需改用其他播放器，请先在「飞牛片库」暂停片库查找。</p>}
        {config.organizer_enabled && <p>只有选中飞牛影视时才运行旧版整理。新片库独立运行。切换会保留原来的授权、文件和想看记录。</p>}
      </div>
    </Setting>
    <Setting title="网络代理" icon={Globe} summary={config.proxy || '直连'}>
      <form className="fs-fields" onChange={() => setResult(undefined)}
        onSubmit={event => save(event, 'proxy', { proxy: proxy.trim() })}>
        <Input field={{ key: 'wall-proxy', label: 'HTTP 代理地址', example: '192.168.1.20:7890', optional: true,
          hint: '输入服务器能访问的代理 IPv4，默认端口 7890。用于 TMDB、补充网站和 AI 模型。留空保存恢复直连。', max: 128 }}
          value={proxy} change={setProxy} />
        {actions('proxy', '保存代理')}
      </form>
    </Setting>
    <Setting title="TMDB 影视资料" icon={Clapperboard} summary={config.tmdb_enabled ? '已连接' : '可选'}>
      <form className="fs-fields" onChange={() => setResult(undefined)}
        onSubmit={event => save(event, 'tmdb', clear ? { clear_token: true } : { tmdb_token: token.trim() })}>
        {!clear && <>
          <TmdbHelp />
          <fieldset disabled={pending === 'tmdb'}>
            <Input field={{ key: 'wall-tmdb', label: 'TMDB API Key 或读取令牌', secret: true, max: 4096,
              hint: '任选一种即可。测试只检查连接，不会保存或覆盖原设置。' }}
              saved={config.tmdb_enabled} value={token} change={setToken} />
          </fieldset>
        </>}
        {proxy.trim() !== (config.proxy ?? '') && <p>正在使用已保存的网络设置。要使用新代理，请先保存代理。</p>}
        {config.tmdb_enabled && <label className="fs-check"><input type="checkbox" checked={clear}
          disabled={pending === 'tmdb'} onChange={e => { setClear(e.target.checked); setToken('') }} />清除已保存的 TMDB 凭据</label>}
        {actions('tmdb', clear ? '确认清除' : '保存 TMDB', !clear && !token.trim())}
      </form>
    </Setting>
    {config.combined ? <Setting title="家人入口" icon={Users} summary="由中枢管理">
      <div className="fw-block">
        <p>在智能家居中枢点头像，打开「成员管理」，选择家人并开启「影视访问」。</p>
        <p>家人登录中枢后点「影视」即可观看。原来的共用观看密码在合装时停用。</p>
      </div>
    </Setting> : <Setting title="家人入口" icon={Users} summary={config.family_enabled ? '已开放' : '仅管理员'}>
      <form className="fs-fields" onChange={() => setResult(undefined)}
        onSubmit={event => save(event, 'family', { family_enabled: family, family_password: family ? password : '' })}>
        <label className="fs-check"><input type="checkbox" checked={family}
          onChange={e => { setFamily(e.target.checked); setPassword('') }} />开放给家人</label>
        {family ? <Input field={{ key: 'wall-password', label: '观看密码', secret: true, min: 12, max: 128,
          hint: '使用 12–128 位英文字母、数字或英文符号，请与管理员密码区分。' }}
          value={password} saved={config.family_enabled} change={setPassword} />
          : config.family_enabled && <p>保存后会关闭家人入口并清除观看密码。</p>}
        {actions('family', '保存家人入口')}
        {family && config.family_enabled && <>
          <a href={familyUrl} target="_blank" rel="noreferrer">{familyUrl}<ExternalLink size={14} /></a>
          <p>家人使用账号 cinema 和观看密码登录。其他设备访问时，请把本机地址替换为 NAS 的局域网地址。</p>
        </>}
      </form>
    </Setting>}
    {player === 'fnos' && (config.configured || config.wall_only == null) &&
    <Setting title="飞牛片库" icon={Server} summary={config.wall_only ? '已暂停' : '管理连接'}>
      <fieldset disabled={!!pending || searchBusy}>
        {!config.wall_only && <Button radius="full" variant="soft" onClick={advanced}>管理飞牛片库</Button>}
        {config.live && <p>如需暂停查库，请在「管理自动找片」中断开片库连接。</p>}
        {player === 'fnos' && config.configured && !config.live && config.wall_only != null && <>
          <p>{config.wall_only ? '片库查找已暂停。' : '查找资源前先核对已配置的片库。'}</p>
          {confirmMode ? <form className="fs-fields"
            onSubmit={event => save(event, 'mode', { wall_only: !config.wall_only })}>
            <p>切换后，当前模式的任务将暂停并保留，原有文件不会删除。切换回来即可继续。</p>
            {actions('mode', '确认切换')}
            <button className="fw-text" type="button" onClick={() => setConfirmMode(false)}>取消</button>
          </form> : <button className="fw-text" type="button" onClick={() => { setResult(undefined); setConfirmMode(true) }}>
            {config.wall_only ? '恢复片库查找' : '暂停片库查找'}
          </button>}
        </>}
      </fieldset>
    </Setting>}
    <Setting title="高级设置" icon={SlidersHorizontal} summary="">
      <div className="fw-block">
        <Button disabled={!!pending || searchBusy} radius="full" variant="soft" onClick={search}>管理自动找片</Button>
        <details className="fw-help fw-webdav">
          <summary><FolderSync size={17} />WebDAV 手动整理<ChevronDown size={16} /></summary>
          <FnosCloud revision={config.revision} drives={config.player_drives ?? []}
            locked={!!pending || finding || skillBusy} onBusy={setCloudBusy} reload={reload}
            saved={revision => saved({ ...config, revision })} />
        </details>
      </div>
    </Setting>
  </main>
}
