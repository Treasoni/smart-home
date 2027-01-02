import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowUpRight, ChevronRight, CircleHelp, HouseWifi, PackageOpen, Radar, RefreshCw, Search, X } from 'lucide-react'
import { ApiError } from './http'
import { ha, type HAState } from './ha'
import { devicesApi, type Binding } from './devices'
import type { Room } from './rooms'
import {
  baseline, brandChoices, links, matchModel, modelMatches, onboarding, pendingJourney, remember, routeFor, sourceName,
  xiaomiDocs, type Assignment, type Guidance, type Selection, type Step,
} from './onboarding'
import { projects } from './marketplace'
import { ImportResults } from './ImportResults'
import './onboarding.css'

function ChooseDevice({ info, state, query, setQuery, choose }: {
  info: Guidance | null; state: HAState; query: string; setQuery: (query: string) => void; choose: (selection: Selection) => void
}) {
  const [expanded, setExpanded] = useState(false)
  const model = matchModel(query)
  const choices = brandChoices(query)
  const term = query.trim().toLowerCase()
  const matches = term && info ? state.devices.filter(item => modelMatches(item, info.sources[item.id], term)) : []
  const candidates = info?.discoveries
  return <>
    <section className="add-search">
      <h2>查找设备</h2>
      <div className="search">
        <Search size={19} />
        <input aria-label="搜索品牌或准确型号" autoComplete="off" maxLength={100} value={query}
          onChange={event => setQuery(event.target.value)} placeholder="输入品牌或准确型号，如米家、L530E" />
        {query && <button className="icon-button" aria-label="清空搜索" onClick={() => setQuery('')}><X /></button>}
      </div>
      {term && <div className="add-matches">
        {matches.length > 0 && <button className="add-option" onClick={() => choose({ domain: '', model: term })}>
          <span><strong>已在 HA 中 · {matches.length} 台</strong><small>{matches.slice(0, 3).map(item => item.name).join('、')} · 查看清单并分配房间</small></span>
          <ChevronRight /></button>}
        {model && <button className="add-option" onClick={() => choose({ domain: model.domain, model: model.code })}>
          <span><strong>{model.name} · {model.code}</strong><small>Home 待验证 · {sourceName(model.domain)} · {model.capability}</small></span>
          <ChevronRight /></button>}
        {!model && !choices.length && !matches.length && <div className="add-empty" role="status">
          <strong>暂无接入记录</strong><p>请核对设备铭牌上的完整型号，或只输入品牌。也可以先在品牌 App 或网关中添加，再检查 HA 清单。</p>
        </div>}
      </div>}
    </section>
    {!term && info && <section className="add-section" aria-label="附近的设备">
      <div className="add-section-heading"><h2><Radar />附近发现</h2></div>
      {candidates?.length ? candidates.map((candidate, i) =>
        <button className="add-option" key={i} onClick={() => choose({ domain: candidate.domain, discovery: true })}>
          <span><strong>{candidate.name || sourceName(candidate.domain)}</strong>
            <small>{sourceName(candidate.domain)} · 在 HA 确认配对</small></span><ChevronRight />
        </button>) : <p className="add-note">{candidates === null
          ? '当前连接无法读取发现列表。可以按品牌接入，或同步已有设备。'
          : 'HA 暂时没有发现待配对的设备。请检查电源和网络，或从下方选择品牌。'}</p>}
    </section>}
    {!model && choices.length > 0 && <section className="add-section">
      <div className="add-section-heading"><h2>按品牌接入</h2>
        {!term && <button className="add-link" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          {expanded ? '收起' : '全部品牌'} <ChevronRight /></button>}
      </div>
      <div className="add-brands">{choices.slice(0, expanded || term ? choices.length : 6).map(choice =>
        <button key={choice.brand} className="add-option" onClick={() => choose({ domain: choice.domain })}>
          <span><strong>{choice.brand}</strong><small>{choice.via}</small></span><ChevronRight /></button>)}</div>
    </section>}
    {info && <button className="add-option add-existing" onClick={() => choose({ domain: '' })}>
      <HouseWifi /><span><strong>同步已有设备</strong><small>HA 已识别 {state.devices.length} 台 · 核对来源并批量分配房间</small></span><ChevronRight />
    </button>}
  </>
}

function ModelDetails({ code }: { code?: string }) {
  const record = code && matchModel(code)
  if (!record) return null
  return <div className="add-model">
    <a className="add-link" href={record.source} target="_blank" rel="noopener noreferrer"
      aria-label={'查看型号依据 · ' + record.name + ' · ' + record.code + ' · Home 待验证'}>
      <strong>{record.name} · {record.code} · Home 待验证</strong><ArrowUpRight />
    </a>
    <p>{record.requirement}{record.capability}，以实际返回的实体为准。</p>
  </div>
}

function RouteGuide({ state, info, selection, current, launch, choose, busy }: {
  state: HAState; info: Guidance; selection: Selection; current?: Step
  launch: (step: Step) => void; choose: (next: Selection) => void; busy: boolean
}) {
  const { domain, model, discovery } = selection
  const route = routeFor(domain)
  const xiaomi = domain === 'xiaomi_home'
  const project = projects.find(item => item.domain === domain)
  const projectName = xiaomi ? '小米官方集成' : project?.name
  const docs = xiaomi ? xiaomiDocs : project ? 'https://github.com/' + project.repository :
    'https://www.home-assistant.io/integrations/' + domain + '/'
  const paths = links(state, info, domain)
  const configs = info.configurations && Object.hasOwn(info.configurations, domain) ? info.configurations[domain] : []
  const reauth = info.reauth.includes(domain)
  const configured = configs.length > 0
  const retrying = configs.includes('setup_retry')
  const broken = configs.some(value => value !== 'loaded')
  const hasDevices = state.devices.some(device => info.sources[device.id]?.domain === domain)
  const discovered = discovery && info.discoveries?.some(item => item.domain === domain)
  const manage = configured || reauth || hasDevices
  const install = project && !manage && !discovered && info.installed[domain] !== true
  const setup = !manage && !discovered && !install && paths.setup
  const step = discovered ? 'discover' : manage ? 'manage' : install ? 'install' : 'configure'
  const destination = (install && paths.project) || setup || paths.dashboard
  const action = discovered ? '在 HA 确认发现的设备' : reauth ? '在 HA 重新授权' : manage ? '在 HA 管理设备'
    : install && paths.project ? (xiaomi ? '打开小米官方项目' : '打开 ' + project.name + ' 项目') : !setup ? '打开设备与服务'
    : xiaomi ? '在 HA 配置米家' : '去 HA 配置'
  // Marketplace can start a user flow in the original tab immediately after
  // installation. HA's discovery list doesn't expose that flow to Home.
  const resumeSetup = setup && (current === 'install' || current === 'configure')
  const open = destination && <a className={manage && !broken && !reauth && !discovered ? 'secondary' : 'primary'}
    target="_blank" rel="noopener noreferrer" href={destination} onClick={() => launch(step)}>
    {action} <ArrowUpRight /></a>
  const title = reauth ? '账号需要重新授权' : discovered ? '确认发现的设备'
    : broken ? (retrying ? 'HA 正在重试连接' : '检查集成状态')
    : manage ? '已在 HA 中接入' : install ? (info.installed[domain] === false ? '安装' : '核对') + projectName
    : resumeSetup ? '回到原 HA 页面继续' : xiaomi ? '选择要导入的米家家庭' : '连接' + (route?.name ?? '设备')

  return <section className="add-section add-guide">
    <div className="add-section-heading"><h2>{title}</h2>
      {route && <a className="add-link" target="_blank" rel="noopener noreferrer"
        href={docs}>{project && !xiaomi ? '项目说明' : '官方说明'} <ArrowUpRight /></a>}
    </div>
    {!manage && !current && <ModelDetails code={model} />}
    {current && !manage && <p className="add-progress" role="status">
      {install ? '尚未确认 HA 已加载集成。请回到项目页检查安装进度，完成后再检查新设备。'
        : current === 'install' ? (xiaomi ? '已识别米家集成。若 HA 已弹出小米配置向导，请直接在原页面继续，无需再次添加。'
          : '已识别集成。若 HA 已打开配置向导，请直接在原页面继续，无需再次添加。')
        : discovery ? '还没有读到配对结果。请在 HA 核对设备。'
        : xiaomi ? '等待授权和家庭选择。请回到原 HA 页面完成配置。若已取消，可重新开始。'
        : '还没有读到配置结果。请回到 HA 完成配置，随后检查新设备。'}</p>}
    {discovered ? <p>在“已发现”中核对设备名称，点击“添加”。{route?.configure}</p>
      : manage ? <p>{reauth ? '打开“设备与服务”，按提示重新登录原账号。已有的房间绑定会保留。'
        : broken ? '在 HA 检查该集成是否被停用、账号过期或网关离线。恢复后检查新设备。'
        : xiaomi ? '同一账号无需再次登录。米家新增设备后，可在 HA 的 Xiaomi Home 配置中更新设备列表。'
        : domain === 'tuya' ? '新设备请先加入品牌 App，再在 HA 重新加载涂鸦集成。重新加载期间相关设备可能短暂离线。'
        : '直接使用下方已读到的设备。新设备先加到品牌应用或网关，再检查新设备。'}</p>
      : !current && <p>{route?.prepare || '先确认设备联网并处于可配对状态。'}</p>}
    {install && <>
      <p>先备份 HA，认准 {project.name}（{project.repository}）。社区代码可访问家庭数据，请阅读风险提示并核对版本。</p>
      {paths.project ? <p>安装后若自动打开配置向导，请在原页继续。仅在 HA 提示时重启，期间设备可能短暂离线。</p>
        : <p className="stale-note">此连接未确认 Marketplace 可用。请让安装方核对 HA 版本和管理员权限，或按项目说明安装。已有设备仍可同步。</p>}
    </>}
    {!install && !manage && !discovered && <p>{route?.configure || '在“设置 → 设备与服务”中选择设备，按 HA 提示完成配对。'}</p>}
    {xiaomi && (!manage || reauth) && <p className="add-network">授权前用手机确认 <code>http://homeassistant.local:8123</code> 能打开这台 HA。账号只在小米或 HA 页面填写。</p>}
    {resumeSetup && <details key={current} inert={busy}>
      <summary><ChevronRight />没看到配置向导，或已经关闭</summary>
      <p>先点「检查新设备」。如果还没完成配置，确认原页面没有进行中的步骤后再打开。</p>
      <div className="add-buttons">{open}</div>
    </details>}
    <div className="add-buttons" inert={busy}>
      {!resumeSetup && open}
      {!manage && <button className="add-link" onClick={() => choose({ domain: '' })}>同步已有设备</button>}
    </div>
    {install && paths.project && <details>
      <summary><CircleHelp />第一次打开看到了英文风险提示</summary>
      <p>“I understand the risks and agree” 是“我已了解风险并同意”。社区代码可能控制家中设备、联网和共享数据。</p>
      <p>请先阅读提示。确认信任后才勾选并点「继续」，拿不准就点「返回」。继续后还要核对项目和版本才能安装。</p>
    </details>}
    <details>
      <summary><CircleHelp />找不到我的设备</summary>
      <p>请用 HA 管理员账号打开同一个实例，检查“设置 → 设备与服务”。若手机打不开此地址，请确认在家庭网络内并核对安装方提供的访问地址。</p>
      <p>{xiaomi ? '核对米家账号地区、家庭、网关和设备筛选。若已安装，请确认配置的是小米官方 xiaomi_home。内置 xiaomi_miio 是另一种接入方式。'
        : '检查网关、配对模式和集成状态。新加入设备可能需要在 HA 手动刷新集成。'}</p>
      <p>这里仅显示可核实来源的 HA 设备。找不到时请查看完整清单，包括独立实体。</p>
      {paths.dashboard && <a className="add-link" href={paths.dashboard} target="_blank" rel="noopener noreferrer"
        onClick={() => launch('manage')}>打开设备与服务 <ArrowUpRight /></a>}
    </details>
  </section>
}

export function AddDevices({ userId, initial, start, rooms, createRoom, leave, lostAccess, onOpenRoom }: {
  userId: string; initial: HAState; start: string; rooms: Room[]; createRoom?: () => void
  leave: (changed?: boolean) => void; lostAccess: (error: unknown) => boolean; onOpenRoom: (room: string) => void
}) {
  const version = initial.config_version
  const [resume] = useState(() => start === 'resume' ? pendingJourney(userId) : undefined)
  const [journey, setJourney] = useState(resume)
  const [selection, setSelection] = useState<Selection | undefined>(resume?.selection ??
    (projects.some(project => project.domain === start) ? { domain: start } : undefined))
  const [origin, setOrigin] = useState({ before: resume?.before ?? initial.devices.map(d => d.id), previous: resume?.previous ?? [] })
  const [state, setState] = useState(initial)
  const [guidance, setGuidance] = useState<Guidance | null>(null)
  const [bindings, setBindings] = useState<Binding[]>()
  const [busy, setBusy] = useState<'check' | 'save' | null>(version ? 'check' : null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [query, setQuery] = useState('')
  const running = useRef(false)
  const active = useRef(false)
  const heading = useRef<HTMLHeadingElement>(null)

  const check = useCallback(async () => {
    if (!version || running.current || document.hidden) return
    running.current = true
    setBusy('check')
    setNotice('')
    setError('')
    let checkingBindings = false
    try {
      const result = await onboarding.check(version)
      if (!active.current) return
      if (result.state.config_version !== version) return leave(true)
      setState(result.state)
      setGuidance(result.guidance)
      if (!result.guidance) return
      setBindings(undefined)
      checkingBindings = true
      const rows = await devicesApi.bindings(version)
      if (active.current) setBindings(rows)
    } catch (err) {
      if (!active.current || lostAccess(err)) return
      if (err instanceof ApiError && err.status === 409) {
        const current = await ha.read().catch(() => undefined)
        if (!active.current) return
        if (current && current.config_version !== version) return leave(true)
      }
      if (!checkingBindings) setGuidance(null)
      setError(err instanceof ApiError ? err.message : '检查未完成，请重试。')
    } finally {
      running.current = false
      if (active.current) setBusy(null)
    }
  }, [leave, version, lostAccess])

  useEffect(() => {
    if (resume && resume.version !== version) return leave(true)
    active.current = true
    void check()
    return () => { active.current = false }
  }, [check, leave, resume, version])

  useEffect(() => {
    let timer = 0
    const returned = () => {
      clearTimeout(timer)
      if (!document.hidden) timer = window.setTimeout(check, 180)
    }
    window.addEventListener('focus', returned)
    window.addEventListener('pageshow', returned)
    document.addEventListener('visibilitychange', returned)
    return () => {
      window.removeEventListener('focus', returned)
      window.removeEventListener('pageshow', returned)
      document.removeEventListener('visibilitychange', returned)
      clearTimeout(timer)
    }
  }, [check])

  useEffect(() => {
    if (state.status !== 'offline') return
    const timer = window.setInterval(check, 15000)
    return () => window.clearInterval(timer)
  }, [check, state.status])

  useEffect(() => {
    if (!guidance || !selection) return
    const observed = new Set(origin.previous)
    for (const item of state.devices) {
      if (!selection.domain || guidance.sources[item.id]?.domain === selection.domain) observed.add(item.id)
    }
    if (observed.size === origin.previous.length) return
    const previous = [...observed]
    setOrigin({ before: origin.before, previous })
    if (journey) {
      const updated = { ...journey, previous }
      setJourney(updated)
      remember(userId, updated)
    }
  }, [guidance, selection, state.devices, origin, journey, userId])

  useEffect(() => {
    heading.current?.focus({ preventScroll: true })
    window.scrollTo(0, 0)
  }, [selection])

  function choose(next?: Selection) {
    remember(userId)
    setJourney(undefined)
    setSelection(next)
    setNotice('')
    setError('')
    if (next && guidance) {
      if (next.domain) setOrigin(baseline(state, guidance, next))
      else {
        const ids = initial.devices.map(item => item.id)
        setOrigin({ before: ids, previous: ids })
      }
    }
  }

  function launch(step: Step) {
    if (!selection || !guidance) return
    const base = journey ?? baseline(state, guidance, selection)
    const next = { ...base, step, version, selection, started: Date.now() }
    setOrigin(next)
    setJourney(next)
    remember(userId, next)
  }

  async function save(assignments: Assignment[]) {
    if (running.current) return
    running.current = true
    setBusy('save')
    setError('')
    setNotice('')
    try {
      const updated = await onboarding.assign(version, assignments)
      if (!active.current) return
      setBindings(updated)
      setNotice('已分配 ' + assignments.length + ' 台设备，可进入房间查看。')
    } catch (err) {
      if (!active.current || lostAccess(err)) return
      setBindings(undefined)
      setError((err instanceof ApiError ? err.message : '未能确认保存结果。') + ' 请检查新设备后核对房间。')
    } finally {
      running.current = false
      if (active.current) setBusy(null)
    }
  }

  const domain = selection?.domain ?? ''
  const title = !selection ? '添加设备' : domain ? sourceName(domain) : '同步已有设备'
  const back = () => selection ? choose() : leave()
  const offline = !!version && state.status !== 'connected'
  const local = !guidance && !busy
  const route = routeFor(domain)
  const refresh = <button className="secondary" onClick={() => void check()} disabled={!!busy}>
    <RefreshCw className={busy === 'check' ? 'rotating' : ''} />{busy === 'check' ? '正在检查…' : '检查新设备'}</button>
  return <main className="container device-center add-devices">
    <div className="add-nav">
      <button className="add-link" disabled={busy === 'save'} onClick={back}><ArrowLeft />{selection ? '添加设备' : '设备中心'}</button>
      {selection && <button className="add-link" disabled={busy === 'save'} onClick={() => leave()}>返回设备中心</button>}
    </div>
    <div className="device-heading">
      <h1 ref={heading} tabIndex={-1}>{title}</h1>{!!version && refresh}
    </div>
    {error && <div className="stale-note" role="alert">{error}</div>}
    {offline && <div className="stale-note" role="alert"><PackageOpen />
      <div>{state.status === 'auth_failed' ? 'HA 令牌已失效。请返回设备中心更新令牌，已有绑定会保留。'
        : journey && state.status === 'offline' ? '等待 HA 恢复连接。若正在重启，请稍候，恢复后会自动检查。'
        : state.error || '无法连接 HA，请检查网络。'}</div>
    </div>}
    {busy === 'check' && !guidance && <p className="add-empty" role="status">正在读取 HA 设备和接入方式…</p>}
    {local && !selection && <p className="add-note">可以先查品牌和型号。连接 HA 后可查看附近发现、同步设备和分配房间。</p>}
    {local && selection && !journey && <section className="add-section add-guide">
      <h2>{route?.via || '同步已有设备'}</h2>
      <ModelDetails code={selection.model} />
      <p>{route?.prepare}</p>
      <p>连接 Home Assistant 后就能检查集成和已有设备，再按提示接入。</p>
      <button className="primary" onClick={() => leave()}>{version ? '检查连接' : '去连接'}</button>
    </section>}
    {(guidance || local) && !selection && <ChooseDevice info={guidance} state={state} query={query} setQuery={setQuery} choose={choose} />}
    {guidance && selection && <>
      {domain && <RouteGuide state={state} info={guidance} selection={selection}
        current={journey?.step} launch={launch} choose={choose} busy={!!busy} />}
      {notice && <p className="add-progress" role="status">{notice}</p>}
      {domain && guidance.configurations === null && <p className="stale-note">当前 HA 未提供设备来源。请同步已有设备并核对型号，无法判断本次品牌导入数量。</p>}
      {(!domain || guidance.configurations !== null) && <ImportResults key={domain} state={state} guidance={guidance}
        domain={domain} filterModel={!domain ? selection.model : undefined} {...origin} bindings={bindings} rooms={rooms} busy={!!busy} save={save}
        showInventory={() => leave()} openRoom={id => { leave(); onOpenRoom(id) }} createRoom={createRoom} />}
    </>}
  </main>
}
