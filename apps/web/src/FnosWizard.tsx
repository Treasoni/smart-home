import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import {
  ArrowLeft, ArrowRight, Check, ChevronDown, CircleCheck, Clapperboard, Earth, ExternalLink,
  LibraryBig, LockKeyhole, MonitorPlay, Search, SlidersHorizontal, Users, type LucideIcon,
} from 'lucide-react'
import { admin, Alert, Input, RequestError } from './setup-client'
import { FnosSearch } from './FnosSearch'
import { LibraryPanel } from './FnosTransfer'
import type { Player, PlayerPreferences } from './PlayerGuide'
import { FnosWallSettings } from './FnosWallSettings'
import { TmdbHelp } from './FnosTmdbHelp'
import { cinemaFamilyUrl, cinemaPath } from './cinemaRoutes'
import './fnos-wizard.css'

const scenarios = {
  normal: '正常连接', offline: '片库离线', forbidden: '无访问权限', incompatible: '版本不兼容',
  incomplete: '同步未完成', ambiguous: '同名目录待核对', no_deeplink: '详情链接失效',
}
type Scenario = keyof typeof scenarios
export type FnosConfig = Partial<PlayerPreferences> & {
  player?: Player
  receiving_drives?: PlayerPreferences['player_drives']
  revision: number; configured: boolean; mode: 'simulation' | 'live'; live?: boolean
  libraries: { id: string; name: string; description: string }[]
  library_id: string; scenario: Scenario; imported: boolean
  tmdb_enabled: boolean; family_enabled: boolean; family_port: string; combined?: boolean
  bundled_pansou?: boolean; wall_only?: boolean; proxy?: string; cli_available?: boolean; organizer_enabled?: boolean
  libretv_url?: string; libretv_port?: number | null
  libretv_password_managed?: boolean; libretv_password_configured?: boolean
}
export type WizardProps = { config: FnosConfig; saved: (data: FnosConfig) => void; reload: () => void }
const steps = [
  { name: '共享片库', title: '选择共享片库', hint: '影视墙只在选中的片库查找影片。其他片库对家人不可见。' },
  { name: '影视资料', title: '选择影视资料', hint: '先用示例体验选片，也可以接入 TMDB 看热门电影和剧集。' },
  { name: '家人入口', title: '设置家人入口', hint: '家人可以浏览影视墙、订阅想看和查询收录情况。找片来源和候选分享仅管理员可见。' },
]

function Choice({ title, description, icon: Icon, selected, choose }: {
  title: string; description: string; icon: LucideIcon; selected: boolean; choose: () => void
}) {
  return <label className="fn-choice" data-selected={selected}>
    <Icon size={22} />
    <span><strong>{title}</strong><small>{description}</small></span>
    <input type="radio" name="choice" aria-label={title} checked={selected} onChange={choose} />
  </label>
}

function Ready({ config, edit, search }: { config: FnosConfig; edit: () => void; search: () => void }) {
  const url = cinemaFamilyUrl(config.family_port)
  const example = config.library_id === 'animation'
    ? (config.tmdb_enabled ? '千与千寻' : '夏日慢车')
    : (config.tmdb_enabled ? '盗梦空间' : '潮汐邮局')
  return <section className="fn-wizard-body">
    <p className="fn-ready"><CircleCheck size={18} /> 设置已保存</p>
    <h1>影视墙已就绪</h1>
    <p className="intro">{config.live ? '已连接飞牛影视。打开「管理自动找片」可登记已挂载的网盘，或单独授权转存。'
      : <>试着搜索《{example}》，打开详情查看模拟片库的收录状态。</>}</p>
    <dl className="fn-summary">
      <div><dt>共享片库</dt><dd>{config.live ? '已连接飞牛影视' : config.libraries.find(item => item.id === config.library_id)?.name}</dd></div>
      <div><dt>影视资料</dt><dd>{config.tmdb_enabled ? 'TMDB' : '示例影片'}</dd></div>
      {!config.live && <div><dt>模拟场景</dt><dd>{scenarios[config.scenario]}{config.imported && ' · 已模拟补集'}</dd></div>}
      <div><dt>家人入口</dt><dd>{config.combined ? '由中枢管理' : config.family_enabled ? '已开放' : '仅管理员使用'}</dd></div>
    </dl>
    {!config.combined && config.family_enabled && <div className="lan-address">
      <strong>家人访问地址</strong>
      <a href={url} target="_blank" rel="noreferrer">{url}<ExternalLink size={14} /></a>
      使用账号 <strong>cinema</strong> 和观看密码登录。请勿分享管理员密码。
      {['localhost', '127.0.0.1', '[::1]'].includes(location.hostname) &&
        <p>家人使用其他设备时，请将地址中的 {location.hostname} 换为这台设备的局域网地址。</p>}
    </div>}
    <div className="fn-actions">
      <Button radius="full" variant="soft" color="gray" onClick={edit}>修改设置</Button>
      <Button radius="full" className="commit" asChild>
        <a href={cinemaPath('watch')}>打开影视墙<ArrowRight size={17} /></a>
      </Button>
    </div>
    <Button variant="ghost" radius="full" className="fn-manage-search" onClick={search}>
      <Search size={16} />管理自动找片
    </Button>
  </section>
}

function WizardForm({ config, saved, reload, cancel, direct, chooseDirect }: WizardProps & {
  cancel: () => void; direct: boolean; chooseDirect: (value: boolean) => void
}) {
  const [step, setStep] = useState(0)
  const [library, setLibrary] = useState(config.library_id || config.libraries[0]?.id)
  const [scenario, setScenario] = useState(config.scenario)
  const [imported, setImported] = useState(config.imported)
  const [tmdb, setTmdb] = useState(config.tmdb_enabled)
  const [bundled, setBundled] = useState(false)
  const [token, setToken] = useState('')
  const [family, setFamily] = useState(config.family_enabled)
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const live = useRef(true)
  useEffect(() => () => { live.current = false }, [])
  useEffect(() => {
    heading.current?.focus({ preventScroll: true })
    window.scrollTo(0, 0)
  }, [step])

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy || conflict) return
    setError('')
    if (step === 1 && (tmdb || direct) && !token.trim() && !config.tmdb_enabled) {
      setError(direct ? '连接飞牛影视需要 TMDB 读取令牌。' : '请填写 TMDB 读取令牌，或先选择示例影片。')
      return
    }
    if (step < 2) { setStep(step + 1); return }
    if (family && (password || !config.family_enabled) &&
        (!/^[ -~]{12,128}$/.test(password) || !password.trim())) {
      setError('观看密码需要 12–128 位，请使用英文字母、数字或英文符号。')
      return
    }
    if (direct) { setStep(3); return }
    await save()
  }

  async function save(connect?: object) {
    setBusy(true)
    setError('')
    try {
      const result = await admin<FnosConfig>('fnos/config', {
        revision: config.revision, library_id: library, scenario, imported,
        tmdb_enabled: tmdb || direct, tmdb_token: tmdb || direct ? token.trim() : '',
        family_enabled: family, family_password: family ? password : '',
        ...(connect ? { connect, bundled } : {}),
      })
      if (live.current) saved(result)
      return true
    } catch (cause) {
      if (!live.current) return false
      if (cause instanceof RequestError && cause.status === 401) { reload(); return false }
      if (cause instanceof RequestError && cause.message.includes('TMDB')) setStep(1)
      setConflict(cause instanceof RequestError && cause.status === 409)
      setError((cause as Error).message)
      return false
    } finally { if (live.current) setBusy(false) }
  }

  const labels = direct ? ['模式', '资料', '家人', '片库'] : steps.map(item => item.name)
  const progress = <ol className="fn-progress" aria-label="设置进度">
    {labels.map((name, index) => <li key={name} aria-current={index === step ? 'step' : undefined}
      data-visited={index <= step}>
      <span>{index < step ? <Check size={14} /> : index + 1}</span>{name}
    </li>)}
  </ol>
  if (step === 3) return <section className="fn-wizard-body">
    {progress}
    <h1 ref={heading} tabIndex={-1}>连接片库</h1>
    <p className="intro">核对成功后才保存设置。家人播放时使用各自的飞牛账号。</p>
    {config.bundled_pansou && <label className="fs-check">
      <input type="checkbox" checked={bundled} disabled={busy} onChange={e => setBundled(e.target.checked)} />
      启用配套 PanSou
    </label>}
    <p className="safety">{bundled ? '缺片时会向外部来源发送片名。保存前只检查服务健康状态。'
      : '暂时只接收手动提供的分享。以后可以在「管理自动找片」开启联网搜索。'}</p>
    {error && <Alert message={error} />}
    {conflict ? <Button radius="full" onClick={reload}>重新加载</Button> : <>
      <LibraryPanel initial live={{ enabled: false, library: '', home: '', url: '' }}
        tmdb demo={false} revision={config.revision} busy={busy} reload={reload} run={(_, body) => save(body)} />
      <div className="fn-actions">
        <Button radius="full" color="gray" variant="soft" disabled={busy}
          onClick={() => { setError(''); setStep(2) }}><ArrowLeft size={16} />上一步</Button>
      </div>
    </>}
  </section>

  return <form className="fn-wizard-body" onSubmit={submit}>
    {progress}
    <h1 ref={heading} tabIndex={-1}>{steps[step].title}</h1>
    <p className="intro">{direct && step === 1 ? '影视墙用 TMDB 展示海报和周榜，再按影片编号核对飞牛片库。' : steps[step].hint}</p>
    <fieldset key={step} disabled={busy || conflict} aria-label={steps[step].name}>
      {step === 0 && (config.live ? <p className="intro">使用已连接的飞牛片库。要切换片库，请打开「管理自动找片」。</p> : <>
        {!config.configured && <Choice title="连接家里的飞牛影视" description="使用已有的飞牛片库。准备好 TMDB 令牌和飞牛影视账号，最后一步登录选库。"
          icon={MonitorPlay} selected={direct} choose={() => chooseDirect(true)} />}
        {config.libraries.map(item => <Choice key={item.id} title={item.name}
          description={'模拟体验 · ' + item.description} icon={LibraryBig} selected={!direct && item.id === library}
          choose={() => { chooseDirect(false); setLibrary(item.id) }} />)}
        {!direct && <details className="fn-advanced" open={config.scenario !== 'normal' || config.imported}>
          <summary><SlidersHorizontal size={16} />高级模拟设置<ChevronDown size={15} /></summary>
          <label htmlFor="fn-scenario">模拟场景</label>
          <select id="fn-scenario" value={scenario} onChange={e => setScenario(e.target.value as Scenario)}>
            {Object.entries(scenarios).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
          <label><input type="checkbox" checked={imported} onChange={e => setImported(e.target.checked)} />
            模拟第 2 季第 13 集已入库</label>
          <p>补集仅影响家庭片库中的示例剧集《回声航线》。模拟设置会改变家人看到的查库结果。</p>
        </details>}
      </>)}
      {step === 1 && <>
        {!config.live && !direct && <Choice icon={Clapperboard} title="示例影片" description="使用内置片单，无需注册或联网。"
          selected={!tmdb} choose={() => { setTmdb(false); setToken('') }} />}
        <Choice icon={Earth} title="TMDB" description="联网获取中文周榜、海报和搜索结果。"
          selected={tmdb || direct} choose={() => setTmdb(true)} />
        {tmdb || direct ? <div className="fn-wizard-input">
          <Input field={{ key: 'tmdb-token', label: 'TMDB 读取令牌', secret: true,
            hint: '可填写 API Key 或 API Read Access Token，任选一种。' }}
            saved={config.tmdb_enabled} value={token} change={setToken} />
          <TmdbHelp />
        </div> : config.tmdb_enabled && <p className="safety">保存后会清除已存的 TMDB 令牌。</p>}
      </>}
      {step === 2 && config.combined && <p>请在中枢的「成员管理」中为家人开启「影视访问」。开通后，家人登录中枢即可点「影视」观看。</p>}
      {step === 2 && !config.combined && <>
        <Choice icon={LockKeyhole} title="仅管理员使用" description="从管理页进入影视墙，暂不分享。"
          selected={!family} choose={() => { setFamily(false); setPassword('') }} />
        <Choice icon={Users} title="开放给家人" description="家人使用账号 cinema 和独立的观看密码登录。"
          selected={family} choose={() => setFamily(true)} />
        {family ? <div className="fn-wizard-input">
          <Input field={{ key: 'family-password', label: '观看密码', secret: true, min: 12, max: 128,
            hint: '请使用 12–128 位英文字母、数字或英文符号，避免与管理员密码相同。' }}
            saved={config.family_enabled} value={password} change={setPassword} />
        </div> : config.family_enabled && <p className="safety">保存后会关闭家人入口并清除观看密码。</p>}
      </>}
    </fieldset>
    {error && <Alert message={error} />}
    <div className="fn-actions">
      {conflict ? <Button type="button" radius="full" className="commit" onClick={reload}>重新加载</Button> : <>
        {(step > 0 || config.configured) && <Button type="button" radius="full" color="gray" variant="soft"
          disabled={busy} onClick={() => { setError(''); if (step > 0) setStep(step - 1); else cancel() }}>
          <ArrowLeft size={16} />{step > 0 ? '上一步' : '取消修改'}
        </Button>}
        <Button type="submit" className="commit" radius="full" disabled={busy || !library}>
          {busy ? <><Spinner />检查中</> : step < 2 || direct ? <>下一步<ArrowRight size={17} /></> : <><Check size={17} />检查并保存</>}
        </Button>
      </>}
    </div>
  </form>
}

export function FnosWizard({ config, saved, reload }: WizardProps) {
  const [advanced, setAdvanced] = useState(false)
  const [editing, setEditing] = useState(!config.configured)
  const [direct, chooseDirect] = useState(!config.configured)
  const [searching, setSearching] = useState(false)
  function finish() { setEditing(false); chooseDirect(false); window.scrollTo(0, 0) }
  if (!advanced && !searching) return <FnosWallSettings config={config} saved={saved} reload={reload}
    advanced={() => { setAdvanced(true); window.scrollTo(0, 0) }}
    search={() => setSearching(true)} />
  if (searching) return <FnosSearch revision={config.revision} reload={reload}
    saved={(revision, live) => saved({ ...config, revision, live })}
    back={() => { setSearching(false); window.scrollTo(0, 0) }} />
  return <>
    <div className="setup-width">
      <button className="return" onClick={() => { setAdvanced(false); window.scrollTo(0, 0) }}>
        <ArrowLeft size={16} />返回影视墙设置
      </button>
    </div>
    <main className="setup-width fn-wizard">
      <aside>
        <div className="kicker"><MonitorPlay size={18} />飞牛影视 · {config.live || direct ? '家庭片库' : '模拟片库'}</div>
        <h2>从影视墙到片库</h2>
        <p>选中影片后，影视墙会核对片名和季集。{config.live || direct
          ? '已收录的影片可以从飞牛影视入口观看。' : '当前只预览模拟详情，无需连接 NAS，也不会播放真实视频。'}</p>
      </aside>
      {editing ? <WizardForm config={config} direct={direct} chooseDirect={chooseDirect}
        saved={data => { saved(data); finish() }} reload={reload} cancel={finish} />
        : <Ready config={config} edit={() => setEditing(true)} search={() => setSearching(true)} />}
    </main>
  </>
}
