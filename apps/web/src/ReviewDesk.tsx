import { useEffect, useRef, useState } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { ChevronDown, ClipboardCheck, RefreshCw } from 'lucide-react'
import { Resources, type Requests, type Subscription } from './FnosRequests'
import { qualityName, type Quality } from './FnosQuality'
import { admin, RequestError } from './setup-client'
import './fnos-desk.css'

const modes = { cautious: '谨慎', smart: '智能', auto: '自动' }
type Mode = keyof typeof modes
const hints = {
  cautious: '继续找片和扫描。暂停自动转存、自动复制和后台 AI 整理，逐项由你确认。',
  smart: '先查库存。仅在已授权的目录自动保存唯一明确匹配的文件。资料冲突或无法确认时等你核对。',
  auto: '按已授权的范围工作。每轮最多补搜三个已确认别名，同一内容的重复副本可合并判断。存疑和画质升级仍由你确认。',
}
const tabs = { todo: '待核对', jobs: '全部订阅', stock: '库存与升级', log: '处理记录' }
type Tab = keyof typeof tabs
type Event = { at: number; message: string }
type Overview = {
  mode: Mode; revision: number; pending: { drive: string; count: number }[]; upgrades: string[]
  history: (Event & { title: string; id: string })[]; folders: number
}
type Edition = { provider: string; quality: Quality | null; size: number; subtitles: string }
type Detail = {
  revision: number; generation: number; aliases: { id: string; name: string }[]; original: string
  events: Event[]; edition: Edition | null; higher: Quality[]; upgrading: boolean; can_verify: boolean
  ai: boolean; tmdb: boolean
}
type StockItem = Edition & { id: string; title: string; year: string; season: number; episode: number
  shared: boolean; higher: Quality[] }
type Stock = { revision: number; items: StockItem[]; total: number }
type Refresh = { requests: Requests; reload: () => void }
const endpoint = 'fnos/desk'
const device: Record<string, string> = { quark: '夸克', baidu: '百度', '115': '115', local: '本机', nas: 'NAS' }
const error = (cause: unknown) => cause instanceof RequestError ? cause.message : '未能读取核对信息，请刷新重试。'
const episode = (item: { season?: number; episode?: number }) => item.episode ? ' · 第 ' + item.season + ' 季第 ' + item.episode + ' 集' : ''
const clock = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })

function EditionInfo({ item }: { item: Edition }) {
  const size = item.size / 1024 ** 2
  return <small>{[device[item.provider] ?? item.provider, item.quality ? qualityName(item.quality) : '画质未标明',
    size >= 1024 ? (size / 1024).toFixed(1) + ' GB' : Math.ceil(size) + ' MB', item.subtitles].filter(Boolean).join(' · ')}</small>
}

function Upgrade({ grades, submit, busy }: { grades: Quality[]; submit: (q: Quality) => void; busy: boolean }) {
  const [grade, set] = useState<Quality>()
  if (!grades.length) return null
  return <div className="fd-line">
    {grade && grades.includes(grade) ? <>
      <span>将新建 {qualityName(grade)} 升级任务。保留原版，找到资源后由你确认转存。</span>
      <Button size="1" radius="full" disabled={busy} onClick={() => submit(grade)}>确认寻找升级版</Button>
      <Button size="1" radius="full" disabled={busy} variant="soft" color="gray" onClick={() => set(undefined)}>返回</Button>
    </> : grades.map(q => <Button key={q} size="1" disabled={busy} radius="full" variant="soft" onClick={() => set(q)}>
      找 {qualityName(q)} 版</Button>)}
  </div>
}

function Timeline({ events }: { events: (Event & { title?: string })[] }) {
  if (!events.length) return <small>还没有处理记录。</small>
  return <div className="fd-log">{events.map((event, i) => <div key={i}>
    <time>{clock.format(event.at * 1000)}</time>
    <span>{event.title && <b>{event.title} · </b>}{event.message}</span>
  </div>)}</div>
}

function StockList({ reload }: Refresh) {
  const [query, search] = useState('')
  const [filter, submit] = useState('')
  const [page, goto] = useState(0)
  const [data, set] = useState<Stock>()
  const [busy, lock] = useState(false)
  const [issue, fail] = useState('')
  const [saved, done] = useState('')
  useEffect(() => {
    let active = true
    set(undefined)
    fail('')
    admin<Stock>(endpoint + '/stock?page=' + page + '&q=' + encodeURIComponent(filter))
      .then(rows => { if (active) set(rows) }).catch(e => { if (active) fail(error(e)) })
    return () => { active = false }
  }, [filter, page])
  async function upgrade(item: StockItem, grade: Quality) {
    if (!data || busy) return
    lock(true)
    fail('')
    try {
      await admin(endpoint + '/stock', { item: item.id, grade, revision: data.revision, confirmed: true })
      done(item.title + episode(item) + ' 已开始寻找升级版，可在「全部订阅」查看。')
      set({ ...data, items: data.items.map(row => row === item ? { ...row, higher: [] } : row) })
      reload()
    } catch (e) { fail(error(e)) }
    finally { lock(false) }
  }
  return <>
    <form className="fd-line" onSubmit={e => { e.preventDefault(); goto(0); submit(query.trim()) }}>
      <input aria-label="搜索片库库存" maxLength={80} value={query} disabled={busy} placeholder="搜索已识别的影片"
        onChange={e => search(e.target.value)} />
      <Button radius="full" variant="soft" disabled={busy}>查库存</Button>
    </form>
    <small>已共享且有 TMDB 编号的影片可寻找更高画质。画质取自文件标记。</small>
    {issue && <span role="alert">{issue}</span>}
    {saved && <span role="status">{saved}</span>}
    {!data && !issue && <Spinner />}
    {data && <>
      <div className="fd-line">共 {data.total} 个版本
        <Pager page={page} total={data.total} step={24} goto={goto} busy={busy} />
      </div>
      {data.items.map(item => <div key={item.id} className="fd-entry">
        <strong>{item.title} · {item.year}{episode(item)}{!item.shared && ' · 仅自己可见'}</strong>
        <EditionInfo item={item} />
        <Upgrade busy={busy} grades={item.higher} submit={q => void upgrade(item, q)} />
      </div>)}
    </>}
  </>
}

function Pager({ page, total, step, goto, busy }: {
  page: number; total: number; step: number; goto: (page: number) => void; busy: boolean
}) {
  if (total <= step && !page) return null
  return <>
    <Button size="1" variant="soft" radius="full" disabled={!page || busy} onClick={() => goto(page - 1)}>上一页</Button>
    <small>{page + 1} / {Math.max(1, Math.ceil(total / step))}</small>
    <Button size="1" variant="soft" radius="full" disabled={(page + 1) * step >= total || busy}
      onClick={() => goto(page + 1)}>下一页</Button>
  </>
}

function JobTools({ item, requests, reload }: Refresh & { item: Subscription }) {
  const [data, set] = useState<Detail>()
  const [busy, lock] = useState(false)
  const [issue, fail] = useState('')
  const [notice, tell] = useState('')
  const [alias, type] = useState('')
  const [choices, suggest] = useState<string[]>([])
  const [consent, ask] = useState(false)
  const [version, refresh] = useState(0)
  const path = endpoint + '/' + encodeURIComponent(item.id)
  useEffect(() => {
    let active = true
    fail('')
    admin<Detail>(path).then(row => { if (active) set(row) }).catch(e => { if (active) fail(error(e)) })
    return () => { active = false }
  }, [path, version, item.updated_at, item.status])

  async function run(action: string, value = '') {
    if (!data || busy) return
    lock(true)
    fail('')
    tell('')
    try {
      const result = await admin<{ names?: string[] }>(path, { revision: data.revision, generation: data.generation,
        action, value, confirmed: true })
      if (result.names) {
        suggest(result.names)
        ask(false)
        if (!result.names.length) tell('暂未找到其他别名。')
      } else {
        if (action === 'alias') { type(''); suggest([]) }
        tell(action === 'alias' ? '已记住别名。' : action === 'restore' ? '已停止升级，原版保留。' : '已更新。')
        refresh(n => n + 1)
        reload()
      }
    } catch (e) { fail(error(e)); set(undefined) }
    finally { lock(false) }
  }
  const pending = ['queued', 'waiting', 'review', 'searching'].includes(item.status)
  return <div className="fd-tools">
    {item.status === 'review' && <Resources item={item} requests={requests} />}
    {issue && <div role="alert">{issue} <Button variant="soft" size="1" onClick={() => refresh(n => n + 1)}>刷新核对信息</Button></div>}
    {notice && <span role="status">{notice}</span>}
    {(!data && !issue || busy) && <Spinner />}
    {data && <>
      {data.edition && <div><strong>已有版本 · </strong><EditionInfo item={data.edition} /></div>}
      <Upgrade busy={busy} grades={data.higher} submit={q => void run('upgrade', q)} />
      <div className="fd-line">
        {data.upgrading && <strong>正在升级 · 原版保留</strong>}
        {data.upgrading && (pending || item.status === 'cloud_check' && !data.can_verify) &&
          <Button size="1" variant="soft" disabled={busy} onClick={() => void run('restore')}>停止升级并保留原版</Button>}
        {pending && <Button size="1" variant="soft" disabled={busy} onClick={() => void run('retry')}>重新找片</Button>}
        {data.can_verify && <Button size="1" disabled={busy} onClick={() => void run('reconcile')}>只核对到达情况</Button>}
      </div>
      <details>
        <summary>搜索别名 · 已确认 {data.aliases.length} 个</summary>
        <div className="fd-tools">
          <small>常规搜索未命中时，会把确认的别名发给 PanSou 补搜。仅靠别名匹配的文件需人工核对。</small>
          {data.original && <small>原片名 · {data.original}</small>}
          {data.aliases.map(a => <div className="fd-line" key={a.id}>
            <bdi>{a.name}</bdi><Button disabled={busy} size="1" variant="soft" color="gray"
              onClick={() => void run('forget', a.id)}>移除别名</Button>
          </div>)}
          <div className="fd-line">
            {data.tmdb && <Button variant="soft" size="1" disabled={busy} onClick={() => void run('translations')}>查看 TMDB 别名</Button>}
            {data.ai && <Button variant="soft" size="1" disabled={busy} onClick={() => ask(!consent)}>AI 建议别名</Button>}
          </div>
          {consent && <div className="fd-line">
            仅本次将片名、年份、类型发送给个人模型，可能产生费用。
            <Button size="1" disabled={busy} onClick={() => void run('suggest')}>同意本次发送</Button>
          </div>}
          {!!choices.length && <div className="fd-line">选择后请核对
            {choices.map(name => <Button key={name} variant="soft" size="1" disabled={busy} onClick={() => type(name)}>{name}</Button>)}
          </div>}
          <div className="fd-line">
            <input value={alias} aria-label="片名别名" placeholder="输入别名或缩写" maxLength={64}
              disabled={busy} onChange={e => type(e.target.value)} />
            <Button size="1" radius="full" disabled={busy || !alias.trim()} onClick={() => void run('alias', alias.trim())}>确认并记住</Button>
          </div>
        </div>
      </details>
      <details><summary>本片处理记录</summary><Timeline events={data.events} /></details>
    </>}
  </div>
}

function Jobs({ todo, data, requests, reload }: Refresh & { todo: boolean; data: Overview }) {
  const [page, goto] = useState(0)
  const [term, search] = useState('')
  const [id, expand] = useState('')
  const rows = (requests.items || []).filter(row => (!todo || waiting(row)) &&
    row.target.title.toLowerCase().includes(term.trim().toLowerCase()))
  const index = Math.min(page, Math.max(0, Math.ceil(rows.length / 12) - 1))
  return <>
    {todo && <div className="fd-line">
      <a href="/setup#drive-library">网盘待识别 {data.pending.reduce((n, p) => n + p.count, 0)} 项</a>
      <a href="/setup#folder-library">核对本机与 NAS · {data.folders} 个目录</a>
    </div>}
    <div className="fd-line">
      <input value={term} aria-label="筛选订阅" placeholder="按片名筛选，含追剧单集" onChange={e => { search(e.target.value); goto(0) }} />
      <Pager page={index} total={rows.length} step={12} goto={goto} busy={requests.busy} />
    </div>
    {!rows.length && <small>{term ? '未找到匹配的影片。' : todo ? '暂时没有等待核对的订阅。' : '还没有订阅。'}</small>}
    {rows.slice(index * 12, index * 12 + 12).map(item => <div className="fd-entry" key={item.id}>
      <button type="button" className="fd-open" aria-expanded={id === item.id}
        onClick={() => expand(id === item.id ? '' : item.id)}>
        <span><strong>{item.target.title}{episode(item.target)}{data.upgrades.includes(item.id) && ' · 正在升级'}</strong>
          <small>{item.message}</small></span><ChevronDown size={17} />
      </button>
      {id === item.id && <JobTools item={item} requests={requests} reload={reload} />}
    </div>)}
  </>
}

const waiting = (item: Subscription) => ['review', 'cloud_check'].includes(item.status)

export function ReviewDesk({ requests }: { requests: Requests }) {
  const [open, show] = useState(false)
  const [tab, navigate] = useState<Tab>('todo')
  const [data, set] = useState<Overview>()
  const [draft, select] = useState<Mode>()
  const [issue, fail] = useState('')
  const [busy, lock] = useState(false)
  const serial = useRef(0)
  if (!document.documentElement.hasAttribute('data-fnos') || document.documentElement.hasAttribute('data-cinema-lan')) return null

  async function load(next?: Mode) {
    if (busy) return
    const version = ++serial.current
    fail('')
    lock(true)
    try {
      const value = next && data ? await admin<Overview>(endpoint + '/mode',
        { mode: next, confirmed: true, revision: data.revision }) : await admin<Overview>(endpoint)
      if (serial.current !== version) return
      set(value)
      select(undefined)
      if (next) void requests.refresh()
    } catch (e) { if (serial.current === version) fail(error(e)) }
    finally { if (serial.current === version) lock(false) }
  }
  const reload = () => { void requests.refresh(); void load() }
  const count = requests.items?.filter(waiting).length || 0
  return <div className="fd-desk">
    <button type="button" className="fd-open" aria-expanded={open} onClick={() => { if (!open) void load(); show(!open) }}>
      <ClipboardCheck size={18} /><strong>审核中心</strong>
      <small>{count} 项待核对 · {data ? modes[data.mode] + '模式' : '管理找片模式与画质升级'}</small>
      <ChevronDown size={17} />
    </button>
    {open && <div className="fd-panel">
      {issue && <span role="alert">{issue} <Button size="1" onClick={reload}>刷新审核中心</Button></span>}
      {!data && busy && <Spinner />}
      {data && <>
        <div className="fd-line">
          <label>找片模式 <select disabled={busy} value={draft ?? data.mode} onChange={e => select(e.target.value as Mode)}>
            {Object.entries(modes).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
          </select></label>
          <Button size="1" variant="soft" radius="full" color="gray" disabled={busy} onClick={reload}><RefreshCw size={14} />刷新</Button>
        </div>
        <small>{hints[draft ?? data.mode]}</small>
        {draft && data.mode !== draft && <div className="fd-line">
          {data.mode === 'cautious' && <small>切换后会恢复此前已授权的自动任务。</small>}
          <Button size="1" disabled={busy} onClick={() => void load(draft)}>确认切换至{modes[draft]}模式</Button>
          <Button size="1" disabled={busy} variant="soft" color="gray" onClick={() => select(undefined)}>取消切换</Button>
        </div>}
        <div className="fd-line" role="group" aria-label="审核分类">
          {(Object.keys(tabs) as Tab[]).map(k => <Button radius="full" key={k} aria-pressed={tab === k}
            size="1" variant={tab === k ? 'solid' : 'soft'} onClick={() => navigate(k)}>{tabs[k]}</Button>)}
        </div>
        {tab === 'stock' ? <StockList requests={requests} reload={reload} />
          : tab === 'log' ? <Timeline events={data.history} />
          : <Jobs key={tab} requests={requests} data={data} todo={tab === 'todo'} reload={reload} />}
      </>}
    </div>}
  </div>
}
