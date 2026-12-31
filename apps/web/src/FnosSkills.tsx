import { useEffect, useRef, useState } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import {
  ArrowUp, ChevronDown, ChevronRight, CircleCheck, Cloud, Folder, FolderOpen, FolderSync,
  QrCode, RefreshCw, Sparkles, WandSparkles,
} from 'lucide-react'
import { admin, Alert, type Drive, RequestError } from './setup-client'
import { providers } from './FnosTransfer'
import { FnosDriveLibrary, type DriveLibrary } from './FnosDriveLibrary'
import './fnos-skills.css'

type Props = {
  revision: number; saved: (revision: number, receiving: Drive[]) => void; reload: () => void
  locked: boolean; onBusy: (busy: boolean) => void; drives: Drive[]; legacy: boolean; receiving: Drive[]
}
type Profile = {
  drive: Drive; connected: boolean; app_ready: boolean; installed: boolean; inbox: string; library: string
  web_session: boolean; ai_supported: boolean; destination: string; receiving: boolean; cautious?: boolean
  automatic: boolean; running: boolean; collection?: DriveLibrary
  report?: { message: string; at: number; copied: number; skipped: number }
  receipt?: { message: string; at: number }
}
export type State = { revision: number; ai_enabled: boolean; drives: Profile[] }
type Challenge = { ticket: string; image: string; expires_in: number; interval: number; user_code?: string }
type Poll = { status: 'waiting' | 'scanned' | 'connected'; state?: State; interval: number }
export type Entry = { label: string; ticket: string }
type Listing = { current: Entry; parent: string | null; folders: Entry[]; total?: number; offset?: number; entries?: number }
type Slot = 'inbox' | 'library'
type Action = 'connect' | 'install' | 'cancel' | 'folders' | 'run' | 'save' | 'receive' | 'disconnect'
  | 'collection' | 'collection/correct' | 'collection/group'
type Request = <T>(action: Action, fields?: object) => Promise<T | undefined>
export type Controls = { profile: Profile; ai: boolean; request: Request; update: (state: State) => void }
const endpoint = 'fnos/skills'
const options: Drive[] = ['quark', 'baidu', '115']
const names = { inbox: '待整理', library: '影视库', destination: '保存目录', source: '影视来源', target: '副本目录' }

function Consent() {
  return <p>仅为开启后新增的想看自动转存电影和指定季集，包括追剧新增的集数。系统也会核对手动提供的分享。匹配成功后按片目建文件夹，保留文件名。请确认有权保存这些内容。已有想看和目录里的文件不会批量处理。</p>
}

function FolderBrowser({ profile, slot, other, request, choose, cancel, create }: {
  profile: Profile; slot: Slot | 'destination' | 'source' | 'target'; other?: string; request: Request
  choose: (entry: Entry) => void; cancel: () => void; create?: () => void
}) {
  const [page, setPage] = useState<Listing>()
  const opened = useRef(false)
  async function browse(ticket?: string, offset = 0) {
    const data = await request<Listing>('folders', { ...(ticket ? { ticket } : {}), ...(offset ? { offset } : {}) })
    if (data) setPage(data)
  }
  useEffect(() => {
    if (opened.current) return
    opened.current = true
    void browse()
  }, [])
  const receiving = slot === 'destination'
  const output = profile.collection?.target
  const sources = profile.collection?.sources?.map(row => row.label) ?? [profile.collection?.source]
  const conflicts = slot === 'source' ? [...sources, output] : slot === 'target'
    ? [...sources, profile.destination, profile.inbox, profile.library]
    : receiving ? [profile.inbox, profile.library, output] : [other, profile.destination, output]
  const path = page?.current.label
  const repeated = path && !!page.current.ticket && conflicts.some(name =>
    name && (name === path || name.startsWith(path + '/') || path.startsWith(name + '/')))
  return <div className="ns-browser">
    <div className="ns-line"><strong>{receiving ? '选择保存目录' : '选择' + names[slot] + '文件夹'}</strong>
      <button className="fw-text" onClick={cancel}>取消</button>
    </div>
    {page && <>
      <div className="ns-path"><FolderOpen size={18} /><bdi>{page.current.label || providers[profile.drive]}</bdi></div>
      {create && !page.current.ticket && <div className="ns-dedicated">
        <strong>推荐使用独立的新片目录</strong>
        <p>在网盘根目录新建「影视墙新片」。同名目录已存在时会停止，旧片不动。</p>
        <Consent />
        <Button radius="full" className="commit" onClick={create}>创建「影视墙新片」并开启转存</Button>
        <small>也可在下方选择已有片库。</small>
      </div>}
      <div className="ns-list" key={page.current.ticket}>
        {page.parent !== null && <button onClick={() => void browse(page.parent ?? undefined)}>
          <ArrowUp size={17} />返回上级
        </button>}
        {page.folders.map(folder => <button key={folder.ticket} onClick={() => void browse(folder.ticket)}>
          <Folder size={17} /><bdi>{folder.label}</bdi><ChevronRight size={16} />
        </button>)}
        {!page.folders.length && <p>没有子文件夹。</p>}
      </div>
      {(page.total ?? 0) > 100 && <div className="ns-line">
        <Button radius="full" disabled={!page.offset} onClick={() => void browse(page.current.ticket, (page.offset ?? 0) - 100)}>上一页</Button>
        <small>{(page.offset ?? 0) + 1}–{(page.offset ?? 0) + page.folders.length} / {page.total}</small>
        <Button radius="full" disabled={(page.offset ?? 0) + 100 >= (page.total ?? 0)}
          onClick={() => void browse(page.current.ticket, (page.offset ?? 0) + 100)}>下一页</Button>
      </div>}
      {repeated ? <p>此目录与另一项整理目录相同或互相包含。请选择独立的文件夹。</p>
        : !page.current.ticket ? <p>请打开一个文件夹，不能使用整个网盘。</p>
          : receiving && <>
            {!!page.entries && <p>当前目录已有 {page.entries} 项，可以继续存入。遇到同名影片目录会跳过，其他位置的旧片可能重复。</p>}
            <Consent />
          </>}
      <Button radius="full" className="commit" disabled={!page.current.ticket || !!repeated}
        onClick={() => choose(page.current)}>
        {receiving ? '确认并开启自动转存' : slot === 'source' ? '只读扫描并预览' : '用作' + names[slot]}
      </Button>
    </>}
  </div>
}

function Receive({ profile, request, update, initial }: Omit<Controls, 'ai'> & { initial: boolean }) {
  const [choosing, setChoosing] = useState(initial)
  const { destination, receiving, receipt } = profile
  async function receive(enabled: boolean, library = '', dedicated = false) {
    const result = await request<State>('receive', { enabled, library, ...(dedicated ? { dedicated } : {}) })
    if (result) { setChoosing(false); update(result) }
  }
  if (choosing) return <FolderBrowser profile={profile} slot="destination" request={request}
    create={() => void receive(true, '', true)}
    choose={entry => void receive(true, entry.ticket)} cancel={() => setChoosing(false)} />
  return <>
    {receiving ? <div className="ns-line">
      <p className="fw-ok"><CircleCheck size={16} />{profile.cautious ? '已设置保存目录，谨慎模式暂停自动转存。' : '已开启自动转存'}</p>
      <Button radius="full" disabled={profile.running} onClick={() => void receive(false)}>暂停自动转存</Button>
    </div> : <p>选择保存目录时可一键创建「影视墙新片」，也可沿用已有片库，无需配置 AI。</p>}
    <div className="ns-paths">
      <button className="ns-path" aria-label="选择保存目录" disabled={receiving || profile.running}
        onClick={() => setChoosing(true)}>
        <Folder size={18} /><strong>保存目录</strong>
        <bdi>{destination || '选择文件夹'}</bdi>
        {!receiving && <ChevronRight size={17} />}
      </button>
    </div>
    {receiving && <p>暂停后可以换目录。更换后旧订阅需重新授权，新片库目录需另行扫描和共享。</p>}
    {!receiving && destination && <>
      <Consent />
      <Button radius="full" className="commit" disabled={profile.running} onClick={() => void receive(true)}>重新开启自动转存</Button>
    </>}
    {receipt && <div className="ns-report" role="status">
      <div className="ns-line"><strong>最近转存</strong><small>{new Date(receipt.at * 1000).toLocaleString('zh-CN')}</small></div>
      <p>{receipt.message}</p>
    </div>}
  </>
}

function Folders({ profile, ai, request, update }: Controls) {
  const [picker, setPicker] = useState<Slot>()
  const [draft, setDraft] = useState<Partial<Record<Slot, Entry>>>({})
  const [consent, setConsent] = useState(false)
  const { inbox, library, automatic, running, report } = profile
  const dirty = !!(draft.inbox || draft.library)
  const configured = !!(inbox && library)
  const unique = draft.inbox && draft.library && draft.inbox.label !== draft.library.label
  const blocked = running || automatic
  async function act(action: 'save' | 'run', enable = false) {
    setConsent(false)
    const result = await request<State>(action, action === 'save' ? {
      inbox: draft.inbox?.ticket ?? '', library: draft.library?.ticket ?? '', automatic: enable,
    } : {})
    if (result) {
      setDraft({})
      update(result)
    }
  }
  if (picker) return <FolderBrowser slot={picker} profile={profile} request={request}
    other={draft[picker === 'library' ? 'inbox' : 'library']?.label}
    choose={entry => { setDraft({ ...draft, [picker]: entry }); setPicker(undefined) }}
    cancel={() => setPicker(undefined)} />
  return <>
    {(!configured || dirty) && <p>在同一网盘准备两个独立文件夹，分别存放待整理的视频和整理后的副本。两者和自动转存的保存目录不能相同或互相包含。</p>}
    <div className="ns-paths">
      {(['inbox', 'library'] as const).map(slot => <button className="ns-path" key={slot}
        aria-label={'选择' + names[slot] + '文件夹'} disabled={blocked} onClick={() => { setConsent(false); setPicker(slot) }}>
        <Folder size={18} /><strong>{names[slot]}</strong>
        <bdi>{draft[slot]?.label ?? (!dirty && profile[slot] || '选择文件夹')}</bdi>
        {!blocked && <ChevronRight size={17} />}
      </button>)}
    </div>
    {dirty && <div className="fs-row">
      <Button radius="full" className="commit" disabled={!unique || blocked} onClick={() => void act('save')}>保存目录</Button>
      <button className="fw-text" onClick={() => setDraft({})}>取消选择</button>
      {configured && !unique && <p>更改目录时请重新选择两个文件夹。</p>}
    </div>}
    {configured && !dirty && <>
      {running ? <p role="status" className="fw-ok"><Spinner />{profile.collection?.running ? '请等待网盘扫描完成。' : '正在整理，离开页面后仍会继续。'}</p> :
        automatic ? <div className="ns-line">
          <p className="fw-ok"><CircleCheck size={16} />{profile.cautious ? '谨慎模式下，后台 AI 整理已暂停。' : '每 30 分钟自动整理，暂停后可换目录。'}</p>
          <Button radius="full" onClick={() => void act('save')}>暂停自动整理</Button>
        </div> : ai && <>
          {profile.drive === 'quark' && <p>夸克复制为实验功能。请先用一段测试视频试用，整理期间不要让其他工具同时写入新目录。</p>}
          <label className="fs-check"><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} />
            <span>{profile.cautious && '谨慎模式仅允许手动整理。 '}同意将「待整理」第一层的视频文件名发给个人 AI，并在同一网盘复制到「影视库」。每次最多处理 20 个视频，可能产生模型费用并占用网盘空间。开启自动整理会立即运行首批。</span>
          </label>
          <div className="fs-row">
            <Button className="commit" radius="full" disabled={!consent} onClick={() => void act('run')}>
              <WandSparkles size={16} />立即整理一次
            </Button>
            <Button radius="full" disabled={!consent || profile.cautious} onClick={() => void act('save', true)}>开启每 30 分钟自动整理</Button>
          </div>
        </>}
      {!running && report && <div role="status" className="ns-report">
        <div className="ns-line"><strong>上次整理</strong><small>{new Date(report.at * 1000).toLocaleString('zh-CN')}</small></div>
        <p>复制 {report.copied} 项，跳过 {report.skipped} 项。{report.message}</p>
      </div>}
    </>}
  </>
}

function Connected({ profile, ai, request, update, showModel, legacy, initial, revision }: Controls & {
  showModel: () => void; legacy: boolean; initial: boolean; revision: number
}) {
  const [disconnect, setDisconnect] = useState(false)
  const [advanced, setAdvanced] = useState(profile.automatic || (profile.running && !profile.collection?.running) || !profile.web_session)
  if (disconnect) return <>
    <p>断开后会清除本机的{providers[profile.drive]}授权和目录设置，停止后续自动处理，保留网盘原件和副本。需要撤销登录时，请在网盘 App 内操作。</p>
    <div className="fs-row">
      <Button radius="full" color="red" disabled={profile.running} onClick={async () => {
        const result = await request<State>('disconnect')
        if (result) update(result)
      }}>确认断开</Button>
      <button className="fw-text" onClick={() => setDisconnect(false)}>取消</button>
    </div>
  </>
  return <>
    <strong className="fw-ok"><CircleCheck size={16} />已连接{providers[profile.drive]}</strong>
    {profile.installed === false ? <>
      <p>网盘组件需要更新。修复会保留授权和目录，请重新确认是否开启自动任务。</p>
      <Button radius="full" disabled={profile.running} onClick={async () => {
        const result = await request<State>('install')
        if (result) update(result)
      }}>修复连接</Button>
    </> : legacy ? <>
      <p>当前启用了飞牛片库查找。要改用网盘自动转存，请先按「飞牛片库」里的提示暂停查库。</p>
      {profile.receiving && <Receive profile={profile} request={request} update={update} initial={false} />}
    </> : profile.web_session ? <Receive profile={profile} request={request} update={update} initial={initial} />
        : <p>当前开放平台授权可继续整理已有影片。如需自动转存分享，请先记录原有目录、断开此网盘，再扫码连接。</p>}
    {profile.installed !== false && <FnosDriveLibrary profile={profile} request={request}
      update={update} revision={revision}
      picker={(slot, choose, cancel) => <FolderBrowser profile={profile} request={request}
        slot={slot} choose={choose} cancel={cancel} />} />}
    {profile.installed !== false && profile.ai_supported !== false && <details className="fw-help ns-advanced" open={advanced}
      onToggle={event => setAdvanced(event.currentTarget.open)}>
      <summary><FolderSync size={17} />用 AI 整理已有影片
        {profile.automatic && <small>自动整理中</small>}<ChevronDown size={16} />
      </summary>
      <div className="fw-block">
        <div className="ns-line ns-model">
          <span><Sparkles size={16} />个人 AI {ai ? '已设置' : '待设置'}</span>
          {!ai && <button className="fw-text" onClick={showModel}>去配置模型<ChevronRight size={15} /></button>}
        </div>
        <Folders key={revision} profile={profile} ai={ai} request={request} update={update} />
      </div>
    </details>}
    <button className="fw-text" disabled={profile.running} onClick={() => setDisconnect(true)}>
      断开{providers[profile.drive]}
    </button>
  </>
}

function Panel({ drives, receiving, legacy, revision, saved, reload, locked, onBusy }: Props) {
  const [state, setState] = useState<State>()
  const order = [...new Set([...drives, ...receiving, ...options])]
  const [drive, select] = useState<Drive>(order[0])
  const [fresh, setFresh] = useState(false)
  const [action, setAction] = useState<Action>()
  const [qr, setQR] = useState<Challenge & { expires: number; scanned?: boolean; oauth: boolean }>()
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const requested = useRef(0)
  const mounted = useRef(false)
  const pending = useRef(false)
  const cancel = useRef<object | undefined>(undefined)
  const valid = state?.revision === revision ? state : undefined
  const profile = valid?.drives.find(item => item.drive === drive)
  const presets = valid?.drives.filter(item => item.drive !== 'quark' && item.app_ready && !item.connected)
  const disabled = !!action || locked || conflict
  const running = profile?.running

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      onBusy(false)
      if (cancel.current) void admin(endpoint + '/cancel', cancel.current).catch(() => {})
    }
  }, [onBusy])
  useEffect(() => onBusy(!!action || !!qr), [action, qr, onBusy])
  useEffect(() => {
    cancel.current = qr && { revision, drive, ticket: qr.ticket }
  }, [qr, drive, revision])

  function fail(cause: unknown) {
    if (cause instanceof RequestError && cause.status === 401) { reload(); return }
    if (cause instanceof RequestError && cause.status === 409) setConflict(true)
    setError(cause instanceof Error ? cause.message : '读取失败，请重新加载。')
  }
  function update(data: State) {
    setState(data)
    if (revision !== data.revision) saved(data.revision, data.drives.filter(item => item.receiving).map(item => item.drive))
  }
  useEffect(() => {
    if (locked || action || qr || conflict || (valid && !running && requested.current === refresh)) return
    let live = true
    async function load() {
      try {
        const result = await admin<State>(endpoint)
        if (!live || pending.current) return
        if (revision !== result.revision) throw new RequestError(409, '设置已变化，请重新加载。')
        if (!state && location.hash === '#drive-library') {
          const saved = result.drives.find(item => item.connected && item.destination)
            ?? result.drives.find(item => item.connected)
          if (saved) select(saved.drive)
        }
        requested.current = refresh
        setState(result)
        setError('')
      } catch (cause) { if (live) fail(cause) }
    }
    const timer = window.setTimeout(load, running ? 2500 : 0)
    return () => { live = false; clearTimeout(timer) }
  }, [revision, locked, refresh, running, conflict, state, action, qr])

  async function request<T>(path: Action, fields: object = {}, target = drive) {
    if (!profile || disabled || pending.current) return
    pending.current = true
    setAction(path)
    setError('')
    try {
      const data = await admin<T>(endpoint + '/' + path, { drive: target, revision, ...fields })
      if (mounted.current) return data
      if (path === 'connect') {
        const { ticket } = data as Challenge
        if (ticket) void admin(endpoint + '/cancel', { revision, drive: target, ticket }).catch(() => {})
      }
    } catch (cause) {
      if (mounted.current) fail(cause)
    } finally {
      pending.current = false
      if (mounted.current) setAction(undefined)
    }
  }

  async function start(option: Drive, oauth = false) {
    select(option)
    setFresh(false)
    const data = await request<Challenge>('connect', oauth ? { oauth } : {}, option)
    if (!data) return
    if (!/^data:image\/png;base64,[a-zA-Z0-9+/]+=*$/.test(data.image) || !(data.expires_in > 0)) {
      setError('未拿到有效的授权二维码，请重新开始。')
      return
    }
    setQR({ ...data, oauth, expires: Date.now() + data.expires_in * 1000 })
  }

  useEffect(() => {
    if (!qr || disabled) return
    let live = true
    const remaining = qr.expires - Date.now()
    const timer = window.setTimeout(async () => {
      if (Date.now() >= qr.expires) {
        setQR(undefined)
        setError('本次授权已过期，请重新扫码。')
        return
      }
      // Waiting for a phone confirmation must leave the cancel button usable.
      try {
        const reply = await admin<Poll>(endpoint + '/poll', { drive, revision, ticket: qr.ticket })
        if (!live || pending.current) return
        if (reply.status === 'waiting' || reply.status === 'scanned') {
          setQR({ ...qr, interval: reply.interval, scanned: reply.status === 'scanned' || qr.scanned })
        } else {
          setQR(undefined)
          if (reply.status === 'connected' && reply.state) {
            setFresh(true)
            update(reply.state)
          }
        }
      } catch (cause) {
        if (!live || pending.current) return
        setQR(undefined)
        fail(cause)
      }
    }, Math.min(remaining, Math.max(1, qr.interval || 3) * 1000))
    return () => { live = false; clearTimeout(timer) }
  }, [qr, disabled, drive, revision])

  function showModel() {
    const section = document.querySelector<HTMLDetailsElement>('#fnos-model')
    if (!section) { setError('请先重新加载「AI 模型 API」设置。'); return }
    section.open = true
    section.scrollIntoView({ block: 'start' })
    section.querySelector('input')?.focus({ preventScroll: true })
  }
  return <div className="fw-block ns-panel">
    <p>用网盘 App 扫码确认网页登录。登录信息只在本机加密保存。选好目录并确认后才会自动转存，不删除或改动已有文件。</p>
    {profile && valid && <>
      <div className="ns-drives" role="group" aria-label="网盘连接">
        {order.map(option => {
          const item = valid.drives.find(row => row.drive === option)
          if (!item) return null
          const active = drive === option && (item.connected || !!qr || action === 'connect')
          return <div key={option} data-selected={active}>
            {item.connected ? <button type="button" disabled={disabled || !!qr} aria-pressed={active}
              aria-label={'管理' + providers[option]} onClick={() => { select(option); setError(''); setFresh(false) }}>
              <strong>{providers[option]}</strong>
              <small>{item.receiving ? '自动转存中' : item.running ? '整理中' : item.automatic || item.collection?.automatic ? '自动整理中' : '已连接'}</small>
              <span>管理<ChevronRight size={16} /></span>
            </button> : <>
              <strong className="ns-name">{providers[option]}</strong>
              <Button type="button" radius="full" className="commit"
                disabled={disabled || !!qr} aria-label={'扫码连接' + providers[option]}
                onClick={() => void start(option)}>
                {action === 'connect' && drive === option ? <Spinner /> : <QrCode size={16} />}扫码连接
              </Button>
            </>}
          </div>
        })}
      </div>
      {(qr || profile.connected) && <fieldset disabled={disabled} aria-label={providers[drive] + '连接设置'}>
        {qr ? <div className="ns-qr">
          <img src={qr.image} alt={providers[drive] + '授权二维码'} />
          <div>
            <strong role="status">{qr.scanned ? '已扫码，请在手机上确认' :
              '用' + (drive === 'quark' ? '夸克' : providers[drive]) + ' App 扫码'}</strong>
            {drive === 'baidu' && qr.scanned && <p>正在等待百度返回登录结果，手机确认后请留在此页。</p>}
            {qr.user_code && <p>确认码 <bdi>{qr.user_code}</bdi></p>}
            <p>请核对账号和权限，不要转发二维码。{drive === '115' && !qr.oauth && '登录后可能会退出其他网页端的 115 账号。'}</p>
            <Button radius="full" onClick={async () => {
              await request('cancel', { ticket: qr.ticket })
              setQR(undefined)
            }}>取消授权</Button>
          </div>
        </div> : <Connected key={drive} profile={profile} ai={valid.ai_enabled} request={request}
          update={update} revision={revision} legacy={legacy} initial={fresh} showModel={showModel} />}
      </fieldset>}
      {!qr && !!presets?.length && <details className="fw-help ns-advanced">
        <summary>高级选项 · 开放平台授权<ChevronDown size={16} /></summary>
        <p>使用管理员预设的应用整理已有和新下载的影片。要自动转存分享，请使用上方的「扫码连接」。</p>
        <div className="fs-row">
          {presets.map(item => <Button key={item.drive} radius="full" disabled={disabled}
            onClick={() => void start(item.drive, true)}>授权{providers[item.drive]}整理</Button>)}
        </div>
      </details>}
    </>}
    {(!valid && !error || action) && <p role="status" className="fs-empty"><Spinner />正在处理…</p>}
    {error && <Alert message={error} />}
    {error && !conflict && !qr && drive === 'baidu' && profile && !profile.connected &&
      <Button type="button" radius="full" disabled={disabled} onClick={() => void start('baidu')}>
        <QrCode size={16} />重新获取百度二维码
      </Button>}
    {(error || profile?.connected && !running) && <button type="button" className="fw-text"
      disabled={!!action || locked} onClick={() => {
        if (conflict) reload()
        else { setError(''); setRefresh(i => i + 1) }
      }}>
      <RefreshCw size={14} />{conflict ? '重新加载设置' : '刷新状态'}
    </button>}
  </div>
}

export function FnosSkills(props: Props) {
  const [open, setOpen] = useState(false)
  useEffect(() => {
    const jump = () => {
      if (location.hash !== '#drive-library') return
      const section = document.getElementById('drive-library')
      if (section instanceof HTMLDetailsElement) {
        section.open = true
        section.scrollIntoView({ block: 'start' })
      }
    }
    jump()
    window.addEventListener('hashchange', jump)
    return () => window.removeEventListener('hashchange', jump)
  }, [])
  return <details id="drive-library" className="fw-setting" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary><Cloud size={21} />连接网盘<small>{props.receiving.length
      ? props.receiving.length + ' 个网盘已开启自动转存' : '夸克 · 百度 · 115'}</small><ChevronDown size={17} /></summary>
    {open && <Panel {...props} />}
  </details>
}
