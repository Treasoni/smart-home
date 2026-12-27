import { useState, type FormEvent, type ReactNode } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import {
  ArrowRight, ChevronDown, CircleCheck, Clapperboard, ExternalLink, FolderSync, Globe,
  Cloud, RefreshCw, Server, SlidersHorizontal, Users, type LucideIcon,
} from 'lucide-react'
import { admin, Alert, Input, RequestError } from './setup-client'
import { PlayerGuide, PlayerPicker } from './PlayerGuide'
import { FnosOfficial } from './FnosOfficial'
import { FnosSearch } from './FnosSearch'
import { FnosCloud } from './FnosCloud'
import { FnosSkills } from './FnosSkills'
import type { FnosConfig, WizardProps } from './FnosWizard'

type Props = WizardProps & { advanced: () => void; search: () => void }
type Panel = 'player' | 'proxy' | 'tmdb' | 'family' | 'mode'

function Setting({ title, icon: Icon, children, summary }: {
  title: string; icon: LucideIcon; children: ReactNode; summary?: string
}) {
  const label = <><Icon size={21} />{title}</>
  return summary === undefined ? <section className="fw-setting">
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
  const [result, setResult] = useState<{ panel: Panel; error?: string; conflict?: boolean }>()
  const familyUrl = 'https://' + location.hostname + ':' + config.family_port + '/cinema'

  async function save(event: FormEvent, panel: Panel, update: object) {
    event.preventDefault()
    if (pending || searchBusy) return
    setPending(panel)
    setResult(undefined)
    try {
      const data = await admin<FnosConfig>('fnos/wall', { revision: config.revision, ...update })
      saved(data)
      if (panel === 'proxy') setProxy(data.proxy ?? '')
      if (panel === 'tmdb') { setToken(''); setClear(false) }
      if (panel === 'family') setPassword('')
      if (panel === 'mode') setConfirmMode(false)
      setResult({ panel })
    } catch (cause) {
      if (cause instanceof RequestError && cause.status === 401) { reload(); return }
      setResult({ panel, error: cause instanceof Error ? cause.message : '保存失败，请重试。',
        conflict: cause instanceof RequestError && cause.status === 409 })
    } finally { setPending(undefined) }
  }

  function actions(panel: Panel, label: string, disabled = false) {
    return <>
      {result?.panel === panel && (result.error ? <Alert message={result.error} /> :
        <p className="fw-ok" role="status"><CircleCheck size={16} />已保存</p>)}
      {result?.panel === panel && result.conflict
        ? <Button type="button" radius="full" onClick={reload}>重新加载设置</Button>
        : <Button className="commit" radius="full" type="submit" disabled={disabled || !!pending || searchBusy}>
          {pending === panel ? <Spinner /> : label}
        </Button>}
    </>
  }

  return <main className="setup-width fw-settings">
    <div className="fw-title">
      <h1>影视墙设置</h1>
      <Button className="commit" radius="full" asChild>
        <a href="/cinema">打开影视墙<ArrowRight size={16} /></a>
      </Button>
    </div>
    <Setting title="你有哪些网盘？" icon={Cloud}>
      <div className="fw-block">
        <PlayerPicker player={player} preferences={config} legacy={config.wall_only === false}
          disabled={!!pending || searchBusy || !!(result?.panel === 'player' && result.conflict)}
          save={(event, changes) => void save(event, 'player', changes)} />
        {result?.panel === 'player' && result.error && <Alert message={result.error} />}
        {result?.panel === 'player' && result.conflict &&
          <Button onClick={reload}>重新加载设置</Button>}
        {config.wall_only === false && <p>先在高级设置切换到纯影视墙，再选择其他播放器。</p>}
        {config.organizer_enabled && <p>只有选中飞牛影视时才运行 NAS 本地整理。切换会保留原来的授权、文件和想看记录。</p>}
        <PlayerGuide player={player} />
      </div>
    </Setting>
    {player === 'fnos' && <Setting title="飞牛官方授权" icon={Server}>
      <FnosOfficial reload={reload} />
    </Setting>}
    <FnosSearch key={String(config.wall_only)} revision={config.revision} reload={reload}
      locked={!!pending || cloudBusy || skillBusy} onBusy={setFinding} saved={revision => saved({ ...config, revision })} />
    <FnosSkills revision={config.revision} drives={config.player_drives ?? []}
      locked={!!pending || finding || cloudBusy} onBusy={setSkillBusy} reload={reload}
      saved={revision => saved({ ...config, revision })} />
    <Setting title="网盘自动整理" icon={FolderSync} summary="高级 · WebDAV">
      <FnosCloud revision={config.revision} drives={config.player_drives ?? []}
        locked={!!pending || finding || skillBusy} onBusy={setCloudBusy} reload={reload}
        saved={revision => saved({ ...config, revision })} />
    </Setting>
    <Setting title="网络代理" icon={Globe} summary={config.proxy || '直连'}>
      <form className="fs-fields" onChange={() => setResult(undefined)}
        onSubmit={event => save(event, 'proxy', { proxy: proxy.trim() })}>
        <Input field={{ key: 'wall-proxy', label: 'HTTP 代理地址', example: '192.168.1.20:7890', optional: true,
          hint: '填写服务器可访问的 IPv4，可加端口，默认 7890。用于 TMDB、补充网站和 AI 模型，不改变飞牛、网盘整理或 PanSou 的网络。留空保存恢复直连。', max: 128 }}
          value={proxy} change={setProxy} />
        {actions('proxy', '保存代理')}
      </form>
    </Setting>
    <Setting title="TMDB 影视资料" icon={Clapperboard} summary={config.tmdb_enabled ? '已连接' : '可选'}>
      <form className="fs-fields" onChange={() => setResult(undefined)}
        onSubmit={event => save(event, 'tmdb', clear ? { clear_token: true } : { tmdb_token: token.trim() })}>
        {!clear && <Input field={{ key: 'wall-tmdb', label: 'TMDB API Key 或读取令牌', secret: true, max: 4096,
          hint: '不填也可看精选、选电影、登记整部剧。连接后可更新榜单并搜索更多影片。请去掉 Bearer 前缀。' }}
          saved={config.tmdb_enabled} value={token} change={setToken} />}
        <a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noreferrer">
          前往 TMDB 获取凭据<ExternalLink size={14} />
        </a>
        {config.tmdb_enabled && <label className="fs-check"><input type="checkbox" checked={clear}
          onChange={e => { setClear(e.target.checked); setToken('') }} />清除已保存的 TMDB 凭据</label>}
        {actions('tmdb', clear ? '确认清除' : '保存 TMDB', !clear && !token.trim())}
      </form>
    </Setting>
    <Setting title="家人入口" icon={Users} summary={config.family_enabled ? '已开放' : '仅管理员'}>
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
    </Setting>
    {player === 'fnos' && <Setting title="NAS 本地整理" icon={FolderSync} summary={config.organizer_enabled ? '已启用' : '未启用'}>
      <div className="fw-block">
        {!config.organizer_enabled && <>
          <p>准备两个独立目录，已有的专用收件目录 FNOS_INBOX_DIR（只读）和片库目录 FNOS_MEDIA_DIR（可写）。</p>
          <p>在 compose.fnos.yaml 基础配置上保留 CLI 和 PanSou 等已用文件，追加 -f deploy/compose.fnos-organize.yaml。</p>
        </>}
        <p>把已下载完成的视频放进收件目录，也可用任务号建子目录，每个子目录只放一个视频。文件名包含片名、年份和画质，剧集加上季集编号，如 S01E01。整理时保留原文件，不覆盖片库已有内容。电影目录会生成 movie.nfo，由飞牛影视读取。</p>
        <p>在飞牛影视里将目标目录下的 Movies 和 Shows 分别添加到对应媒体库。</p>
        {config.organizer_enabled && <OrganizerHistory key={String(config.wall_only)} reload={reload} />}
      </div>
    </Setting>}
    <Setting title="高级设置" icon={SlidersHorizontal} summary="">
      <fieldset disabled={!!pending || searchBusy}>
        <div className="fs-row">
          <Button radius="full" variant="soft" onClick={search}>管理自动找片</Button>
          {!config.wall_only && <Button radius="full" variant="soft" onClick={advanced}>旧版片库设置</Button>}
        </div>
        {config.configured && config.live && <p>如需切换到纯影视墙，请先在「管理自动找片」中断开旧片库的兼容连接。</p>}
        {player === 'fnos' && config.configured && !config.live && config.wall_only != null && <>
          <p>当前使用{config.wall_only ? '纯影视墙' : '旧版片库'}模式。</p>
          {confirmMode ? <form className="fs-fields"
            onSubmit={event => save(event, 'mode', { wall_only: !config.wall_only })}>
            <p>切换后，当前模式的任务将暂停并保留，原有文件不会删除。切换回来即可继续。</p>
            {actions('mode', '确认切换')}
            <button className="fw-text" type="button" onClick={() => setConfirmMode(false)}>取消</button>
          </form> : <button className="fw-text" type="button" onClick={() => { setResult(undefined); setConfirmMode(true) }}>
            {config.wall_only ? '切回旧版片库' : '切换到纯影视墙'}
          </button>}
        </>}
      </fieldset>
    </Setting>
  </main>
}
