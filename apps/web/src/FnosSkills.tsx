import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import {
  ArrowUp, ChevronDown, ChevronRight, CircleCheck, Download, ExternalLink, Folder, FolderOpen, FolderSync,
  QrCode, RefreshCw, Sparkles, WandSparkles,
} from 'lucide-react'
import { admin, Alert, type Drive, Input, RequestError } from './setup-client'
import { providers } from './FnosTransfer'
import './fnos-skills.css'

type Props = {
  revision: number; saved: (revision: number) => void; reload: () => void
  locked: boolean; onBusy: (busy: boolean) => void; drives: Drive[]
}
type Profile = {
  drive: Drive; app_ready: boolean; installed: boolean; connected: boolean; inbox: string; library: string
  automatic: boolean; running: boolean
  report?: { message: string; at: number; copied: number; skipped: number }
}
type State = { revision: number; ai_enabled: boolean; drives: Profile[] }
type Challenge = { ticket: string; image: string; expires_in: number; interval: number; user_code?: string }
type Poll = { status: 'waiting' | 'scanned' | 'connected'; state?: State; interval: number }
type Entry = { label: string; ticket: string }
type Listing = { current: Entry; parent: string | null; folders: Entry[] }
type Slot = 'inbox' | 'library'
type Action = 'install' | 'start' | 'cancel' | 'poll' | 'folders' | 'run' | 'save' | 'disconnect'
type Request = <T>(action: Action, fields?: object) => Promise<T | undefined>
const endpoint = 'fnos/skills'
const options: Drive[] = ['quark', 'baidu', '115']
const names = { inbox: '待整理', library: '影视库' }

function Authorize({ profile, start }: { profile: Profile; start: (fields: object) => void }) {
  const [app, setApp] = useState('')
  const [secret, setSecret] = useState('')
  const { drive, app_ready } = profile
  const needApp = drive !== 'quark' && !app_ready
  const baidu = drive === 'baidu'
  function submit(event: FormEvent) {
    event.preventDefault()
    start(needApp ? { client_id: app.trim(), ...(baidu && { client_secret: secret.trim() }) } : {})
    setSecret('')
  }
  return <form className="fs-fields" onSubmit={submit} method="post" autoComplete="off">
    {needApp && <>
      <p>服务器尚未预设应用。请先在{providers[drive]}开放平台申请支持设备授权、读取目录和复制文件的应用。填入应用凭据后再扫码。</p>
      <a href={baidu ? 'https://pan.baidu.com/union/console/applist' : 'https://open.115.com/'}
        target="_blank" rel="noreferrer">打开{providers[drive]}开放平台<ExternalLink size={14} /></a>
      <Input field={{ key: 'skill-app', label: baidu ? '百度 API Key' : '115 App ID', max: baidu ? 128 : 32 }}
        value={app} change={value => { setApp(value); setSecret('') }} />
      {baidu && <Input field={{ key: 'skill-secret', label: '百度 Secret Key', max: 128, secret: true }}
        value={secret} change={setSecret} />}
    </>}
    <p>{drive === 'quark' ? '夸克接入为实验功能。用夸克 App 扫码登录网页版，网页接口变化后可能需要重新连接。' : '用' + providers[drive] + ' App 扫码。'}
      确认后，影视墙会在本机加密保存授权，用于读取目录和同盘复制。</p>
    <Button className="commit" radius="full" type="submit" disabled={needApp && (baidu
      ? !app.trim() || !secret.trim() : !/^[0-9]+$/.test(app.trim()))}>
      <QrCode size={17} />扫码授权{providers[drive]}
    </Button>
  </form>
}

function Folders({ profile, ai, request, update }: {
  profile: Profile; ai: boolean; request: Request; update: (state: State) => void
}) {
  const [picker, setPicker] = useState<{ slot: Slot; page: Listing }>()
  const [draft, setDraft] = useState<Partial<Record<Slot, Entry>>>({})
  const [consent, setConsent] = useState(false)
  const [disconnect, setDisconnect] = useState(false)
  const { inbox, library, automatic, running, report } = profile
  const dirty = !!(draft.inbox || draft.library)
  const configured = !!(inbox && library)
  const unique = draft.inbox && draft.library && draft.inbox.label !== draft.library.label
  const blocked = running || automatic
  async function browse(slot: Slot, ticket?: string) {
    setConsent(false)
    const page = await request<Listing>('folders', ticket ? { ticket } : {})
    if (page) setPicker({ slot, page })
  }
  async function act(action: 'save' | 'run' | 'disconnect', enable = false) {
    setConsent(false)
    setDisconnect(false)
    const result = await request<State>(action, action === 'save' ? {
      inbox: draft.inbox?.ticket ?? '', library: draft.library?.ticket ?? '', automatic: enable,
    } : {})
    if (result) {
      setDraft({})
      update(result)
    }
  }
  if (disconnect) return <>
    <p>断开后会清除本机的{providers[profile.drive]}授权和目录设置，保留已安装的 Skill、网盘原件和副本。需要撤销权限时，请在网盘内操作。</p>
    <div className="fs-row">
      <Button radius="full" color="red" disabled={running} onClick={() => void act('disconnect')}>确认断开</Button>
      <button className="fw-text" onClick={() => setDisconnect(false)}>取消</button>
    </div>
  </>
  if (!profile.installed) return <>
    <p role="status">整理工具需要更新，请重新安装。已保存的授权和文件夹会保留。</p>
    <button className="fw-text" disabled={running} onClick={() => setDisconnect(true)}>断开{providers[profile.drive]}</button>
  </>
  if (picker) {
    const { slot, page } = picker
    const other = slot === 'inbox' ? 'library' : 'inbox'
    const repeated = draft[other]?.label === page.current.label
    return <div className="ns-browser">
      <div className="ns-line"><strong>选择{names[slot]}文件夹</strong>
        <button className="fw-text" onClick={() => setPicker(undefined)}>取消</button>
      </div>
      <div className="ns-path"><FolderOpen size={18} /><bdi>{page.current.label || providers[profile.drive]}</bdi></div>
      <div className="ns-list">
        {page.parent !== null && <button onClick={() => void browse(slot, page.parent ?? undefined)}>
          <ArrowUp size={17} />返回上级
        </button>}
        {page.folders.map(folder => <button key={folder.ticket} onClick={() => void browse(slot, folder.ticket)}>
          <Folder size={17} /><bdi>{folder.label}</bdi><ChevronRight size={16} />
        </button>)}
        {!page.folders.length && <p>没有子文件夹。</p>}
      </div>
      {repeated ? <p>已用作{names[other]}，请选择另一个文件夹。</p>
        : !page.current.ticket && <p>请打开一个文件夹，不能使用整个网盘。</p>}
      <Button radius="full" className="commit" disabled={!page.current.ticket || repeated || blocked}
        onClick={() => { setDraft({ ...draft, [slot]: page.current }); setPicker(undefined) }}>
        用作{names[slot]}
      </Button>
    </div>
  }
  return <>
    {(!configured || dirty) && <p>在同一网盘准备两个独立文件夹，分别存放待整理的视频和整理后的副本。两个文件夹不能互相包含。</p>}
    <div className="ns-paths">
      {(['inbox', 'library'] as const).map(slot => <button className="ns-path" key={slot}
        aria-label={'选择' + names[slot] + '文件夹'} disabled={blocked} onClick={() => void browse(slot)}>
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
      {running ? <p role="status" className="fw-ok"><Spinner />正在整理，离开页面后仍会继续。</p> :
        automatic ? <div className="ns-line">
          <p className="fw-ok"><CircleCheck size={16} />每 30 分钟自动整理，暂停后可换目录。</p>
          <Button radius="full" onClick={() => void act('save')}>暂停自动整理</Button>
        </div> : ai && <>
          {profile.drive === 'quark' && <p>夸克复制为实验功能。请先用一段测试视频试用，整理期间不要让其他工具同时写入新目录。</p>}
          <label className="fs-check"><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} />
            <span>同意将「待整理」第一层的视频文件名发给个人 AI，并在同一网盘复制到「影视库」。每次最多处理 20 个视频，可能产生模型费用并占用网盘空间。开启自动整理会立即运行首批。</span>
          </label>
          <div className="fs-row">
            <Button className="commit" radius="full" disabled={!consent} onClick={() => void act('run')}>
              <WandSparkles size={16} />立即整理一次
            </Button>
            <Button radius="full" disabled={!consent} onClick={() => void act('save', true)}>开启每 30 分钟自动整理</Button>
          </div>
        </>}
      {!running && report && <div role="status" className="ns-report">
        <div className="ns-line"><strong>上次整理</strong><small>{new Date(report.at * 1000).toLocaleString('zh-CN')}</small></div>
        <p>复制 {report.copied} 项，跳过 {report.skipped} 项。{report.message}</p>
      </div>}
    </>}
    {!dirty && !running && <button className="fw-text" onClick={() => { setDisconnect(true); setConsent(false) }}>
      断开{providers[profile.drive]}
    </button>}
  </>
}

function Panel({ drives, revision, saved, reload, locked, onBusy }: Props) {
  const [state, setState] = useState<State>()
  const order = [...new Set([...drives, ...options])]
  const [drive, select] = useState<Drive>(order[0])
  const [action, setAction] = useState<Action>()
  const [qr, setQR] = useState<Challenge & { expires: number; scanned?: boolean }>()
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const requested = useRef(0)
  const mounted = useRef(false)
  const pending = useRef(false)
  const cancel = useRef<object | undefined>(undefined)
  const valid = state?.revision === revision ? state : undefined
  const profile = valid?.drives.find(item => item.drive === drive)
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
    if (revision !== data.revision) saved(data.revision)
  }
  useEffect(() => {
    if (locked || action || qr || conflict || (valid && !running && requested.current === refresh)) return
    let live = true
    async function load() {
      try {
        const result = await admin<State>(endpoint)
        if (!live || pending.current) return
        if (revision !== result.revision) throw new RequestError(409, '设置已变化，请重新加载。')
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
    } catch (cause) {
      if (mounted.current) fail(cause)
    } finally {
      pending.current = false
      if (mounted.current) setAction(undefined)
    }
  }

  async function install(option: Drive) {
    select(option)
    const result = await request<State>('install', {}, option)
    if (result) update(result)
  }

  async function start(fields: object) {
    const data = await request<Challenge>('start', fields)
    if (!data) return
    if (!/^data:image\/png;base64,[a-zA-Z0-9+/]+=*$/.test(data.image) || !(data.expires_in > 0)) {
      setError('未拿到有效的授权二维码，请重新开始。')
      return
    }
    setQR({ ...data, expires: Date.now() + data.expires_in * 1000 })
  }

  useEffect(() => {
    if (!qr || disabled) return
    const remaining = qr.expires - Date.now()
    const timer = window.setTimeout(async () => {
      if (Date.now() >= qr.expires) {
        setQR(undefined)
        setError('本次授权已过期，请重新扫码。')
        return
      }
      const reply = await request<Poll>('poll', { ticket: qr.ticket })
      if (!mounted.current) return
      if (reply?.status === 'waiting' || reply?.status === 'scanned') {
        setQR({ ...qr, interval: reply.interval, scanned: reply.status === 'scanned' })
      } else {
        setQR(undefined)
        if (reply?.status === 'connected' && reply.state) update(reply.state)
      }
    }, Math.min(remaining, Math.max(1, qr.interval || 3) * 1000))
    return () => clearTimeout(timer)
  }, [qr, disabled])

  function showModel() {
    const section = document.querySelector<HTMLDetailsElement>('#fnos-model')
    if (!section) { setError('请先重新加载上方的「AI 模型 API」设置。'); return }
    section.open = true
    section.scrollIntoView({ block: 'start' })
    section.querySelector('input')?.focus({ preventScroll: true })
  }
  return <div className="fw-block ns-panel">
    <p>点「安装 Skill」，再扫码授权、选文件夹。安装时不会访问网盘。</p>
    {profile && valid && <>
      <div className="ns-drives" role="group" aria-label="原生整理网盘">
        {order.map(option => {
          const item = valid.drives.find(row => row.drive === option)
          if (!item) return null
          const actionName = item.connected ? '重新安装' : '安装'
          return <div key={option} data-selected={drive === option}>
            <button type="button" disabled={disabled || !!qr} aria-pressed={drive === option}
              onClick={() => { select(option); setError('') }}>
              <strong>{providers[option]}</strong>
              <small>{item.running ? '整理中' : item.automatic ? '自动整理中' : item.connected
                ? '已授权' : item.installed ? '待授权' : item.app_ready ? '支持直接扫码' : '需开放平台应用'}</small>
              {item.installed && <span><CircleCheck size={15} />已安装<ChevronRight size={16} /></span>}
            </button>
            {!item.installed && <Button type="button" radius="full" className="commit"
              disabled={disabled || !!qr} aria-label={actionName + providers[option] + ' Skill'}
              onClick={() => void install(option)}>
              {action === 'install' && drive === option ? <Spinner /> : <Download size={15} />}{actionName} Skill
            </Button>}
          </div>
        })}
      </div>
      {profile.installed && !profile.connected && !qr && <p className="fw-ok" role="status">
        <CircleCheck size={16} />{providers[drive]} Skill 已安装，请完成授权。
      </p>}
      {(profile.installed || profile.connected) && <fieldset disabled={disabled} aria-label={providers[drive] + '原生整理'}>
        {qr ? <div className="ns-qr">
          <img src={qr.image} alt={providers[drive] + '授权二维码'} />
          <div>
            <strong role="status">{qr.scanned ? '已扫码，请在手机上确认' :
              '用' + (drive === 'quark' ? '夸克' : providers[drive]) + ' App 扫码'}</strong>
            {qr.user_code && <p>确认码 <bdi>{qr.user_code}</bdi></p>}
            <p>请核对账号和权限，不要转发二维码。</p>
            <Button radius="full" onClick={async () => {
              await request('cancel', { ticket: qr.ticket })
              setQR(undefined)
            }}>取消授权</Button>
          </div>
        </div> : <>
          {profile.installed && <div className="ns-line ns-model">
            <span><Sparkles size={16} />个人 AI {valid.ai_enabled ? '已设置' : '待设置'}</span>
            {!valid.ai_enabled && <button className="fw-text" onClick={showModel}>去配置模型<ChevronRight size={15} /></button>}
          </div>}
          {profile.connected
            ? <Folders key={drive + '-' + revision} profile={profile} ai={valid.ai_enabled} request={request} update={update} />
            : <Authorize key={drive} profile={profile} start={start} />}
        </>}
      </fieldset>}
    </>}
    {(!valid && !error || action && action !== 'poll') && <p role="status" className="fs-empty"><Spinner />正在处理…</p>}
    {error && <Alert message={error} />}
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
  return <details className="fw-setting" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary><FolderSync size={21} />网盘自动整理<small>一键安装 Skill</small><ChevronDown size={17} /></summary>
    {open && <Panel {...props} />}
  </details>
}
