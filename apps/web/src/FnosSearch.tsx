import { Fragment, useEffect, useRef, useState, type FormEvent } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import {
  ArrowLeft, Check, ChevronDown, CircleCheck, Cloud, Copy, FlaskConical, FolderSync, Globe, ListPlus, Plus, RefreshCw, Search as SearchIcon, Server, Sparkles,
} from 'lucide-react'
import { DrivePanel, LibraryPanel, providers, size, Transfer, type DriveConfig, type Library, type Run } from './FnosTransfer'
import type { Follow } from './FnosFollows'
import { Assistant, BackupSources, type Discovery } from './FnosSources'
import { qualityName, type Quality } from './FnosQuality'
import { admin, Alert, type Drive, Input, RequestError } from './setup-client'

const modes = {
  demo: { name: '离线演示', Icon: FlaskConical, hint: '先模拟查无结果，稍后再次查找，匹配后生成模拟回执。' },
  pansou: { name: 'PanSou', Icon: Cloud, hint: '优先查自管 PanSou，没找到合适的分享时再查下方已启用的来源。' },
  sites: { name: '仅用已启用网站', Icon: Globe, hint: '无需 PanSou。先在下方「补充来源」试搜并启用一个网站，再选此项。' },
  manual: { name: '仅手动提供', Icon: ListPlus, hint: '不向外搜索。你可以在任务里添加分享链接。' },
}
type Mode = keyof typeof modes
const bundled = { name: '配套 PanSou', Icon: Server, hint: '使用随影视墙部署的服务，免填地址和令牌。搜索时会向资源网站发送片名。' }
const states = {
  cloud_saved: '已存到网盘', cloud_check: '请核对网盘',
  queued: '排队中', checking: '核对片库', searching: '正在查找', waiting: '等待复查',
  transferring: '正在转存', verifying: '核对网盘', review: '待核对', submitted: '等待模拟收录', ready: '已入库', cancelled: '已取消',
}
type Candidate = {
  id: string; drive?: string; provider: string; label: string; reason: string; files: string[]; qualities?: Quality[]
  url: string; code: string; expires_at: number; source?: string; recommendation?: string
  preference?: 'preferred' | 'alternative'
}
type Item = {
  id: string; status: keyof typeof states; message: string; attempts: number; next_run: number | null
  managed?: boolean; trace?: string[]; watching?: boolean
  target: { kind: 'movie' | 'tv'; title: string; year: string; season?: number; episode?: number; quality?: Quality }
  candidates: Candidate[]
}
const phases = {
  queued: '等待复查', creating: '准备临时目录', saving: '整包转存中', renaming: '整理文件名',
  moving: '提取目标', cleaning: '清理中', done: '清理完成', paused: '已暂停',
}
type Bundle = {
  id: string; title: string; provider: string; demo: boolean; phase: keyof typeof phases; message: string
  folder: string; name: string; count: number; bytes: number; removed: number; retryable?: boolean
}
type Impact = { pending: number; follows: number; receiving: boolean; external: boolean; websites: boolean }
type Companion = {
  enabled: boolean; paused: boolean; running: boolean | null; ready: boolean; impact: Impact
  films: { id: string; title: string }[]
}
type Search = {
  companion?: Companion | null
  revision: number; mode: Mode; url: string; has_token: boolean; items: Item[]
  player_drives?: Drive[]
  wall_only?: boolean; bundled_pansou?: boolean; using_bundled?: boolean; search_configured?: boolean
  bundles?: Bundle[]; discovery?: Discovery
  follows?: (Follow & { release?: number })[]
  drives?: DriveConfig[]; live?: Library; tmdb_enabled?: boolean
}
type Props = {
  revision: number; saved: (revision: number, live: boolean) => void; reload: () => void
  back?: () => void; onBusy?: (busy: boolean) => void; locked?: boolean
}
type Context = Pick<Search, 'wall_only' | 'revision' | 'drives' | 'live' | 'mode'> & { run: Run; reload: () => void }

function time(seconds: number) {
  return new Date(seconds * 1000).toLocaleString('zh-CN', {
    month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit',
  })
}

function Sources({ current, run, busy, simple = false }: { current: Search; run: Run; busy: boolean; simple?: boolean }) {
  const managed = !!current.companion
  const external = current.mode === 'pansou' && !current.using_bundled
  const choices = !managed && (current.bundled_pansou || current.using_bundled)
    ? { bundled, ...modes, pansou: { ...modes.pansou, name: '外接 PanSou' } } : modes
  const firstSetup = current.search_configured === false || (current.search_configured == null && current.mode === 'demo' && !current.url)
  const [mode, setMode] = useState<Mode | 'bundled' | 'choose'>(managed || (simple && (firstSetup || current.mode !== 'pansou'))
    ? 'choose' : current.using_bundled || (firstSetup && current.bundled_pansou) ? 'bundled' : current.mode)
  const [url, setUrl] = useState(current.using_bundled ? '' : current.url)
  const [token, setToken] = useState('')
  const [clear, setClear] = useState(false)
  const retained = !current.using_bundled && current.has_token && url.trim().replace(/\/+$/, '') === current.url
  const hasSite = current.discovery?.sources.some(row => row.enabled && row.kind !== 'plugin')
  const unavailable = mode === 'bundled' && !current.bundled_pansou
  function save(event: FormEvent) {
    event.preventDefault()
    if (busy || unavailable || mode === 'choose' || (mode === 'pansou' && !url.trim())) return
    void run('search', mode === 'bundled' ? { revision: current.revision, mode: 'pansou', bundled: true } : {
      revision: current.revision, mode, url: mode === 'pansou' ? url.trim() : '',
      token: mode === 'pansou' && !clear ? token.trim() : '',
      ...(mode === 'pansou' && retained && clear ? { clear_token: true } : {}),
    }, '已保存找片来源')
  }
  const select = (next: typeof mode) => {
    setMode(next)
    setToken('')
    setClear(false)
    if (managed) setUrl(external ? current.url : '')
  }
  return <form className={simple ? 'fw-block' : 'fs-box fs-sources'} onSubmit={save}>
    {!simple && <h2>{managed ? '更改找片来源' : '找片来源'}</h2>}
    {!!current.player_drives?.length && <p>自动找片会优先搜索 {current.player_drives.map(key => providers[key]).join('、')}。
      找不到符合要求的资源时，再提示其他网盘的备选。</p>}
    <fieldset disabled={busy} aria-label="找片来源">
      {simple && managed ? null : simple ? <>
        <strong>已有 PanSou 吗？</strong>
        <div className="fw-options">
          {(['pansou', 'bundled'] as const).map(next => <label key={next} data-selected={mode === next}>
            <input type="radio" name="mode" checked={mode === next} onChange={() => select(next)} />
            {next === 'pansou' ? '有，接入现有服务' : '没有，使用配套服务'}
          </label>)}
        </div>
        {mode === 'choose' && <p>{current.mode === 'sites' ? '当前仅使用已启用的网站。' : '选择并保存后，影视墙会先用 PanSou 查找片名。'}</p>}
      </> : Object.entries(choices).map(([key, { name, Icon, hint }]) => {
        if ((key === 'sites' && !current.discovery) || (key === 'demo' && current.wall_only)
            || (managed && key === 'pansou')) return null
        return <label key={key} className="fn-choice" data-selected={mode === key}>
          <Icon size={20} /><span><strong>{name}</strong><small>{key === 'bundled' && !current.bundled_pansou
            ? '当前部署缺少配套服务。请更新原安装，或选择其他找片来源。' : hint}</small></span>
          <input type="radio" name="mode" aria-label={name} checked={mode === key}
            disabled={(key === 'demo' && current.live?.enabled) || (key === 'sites' && !hasSite)
              || (key === 'bundled' && !current.bundled_pansou)}
            onChange={() => select(key as typeof mode)} />
        </label>
      })}
      {managed && <Button type="button" variant="soft" radius="full" aria-expanded={mode === 'pansou'}
        onClick={() => select(mode === 'pansou' ? 'choose' : 'pansou')}>
        {mode === 'pansou' ? '取消编辑' : external ? '管理外接 PanSou' : '切换到外接 PanSou'}
      </Button>}
      {mode === 'pansou' ? <>
        {managed && !external && <p>仅在已有其他 PanSou 服务时填写。检查成功后会切换到外接服务。</p>}
        <Input field={{ key: 'pan-url', label: 'PanSou 服务地址', max: 1024, example: 'https://pansou.example.com',
          hint: '填写 NAS 能访问的可信服务地址，无需加 /api/search。' }}
          value={url} change={next => { setUrl(next); setToken(''); setClear(false) }} />
        {!clear && <Input field={{ key: 'pan-token', label: 'PanSou 令牌', optional: true, secret: true, max: 4096,
          hint: current.has_token && !retained ? '地址已更改，原令牌不会发送到新地址。' : '服务启用认证时填写，无需加 Bearer。' }}
          saved={retained} value={token} change={setToken} />}
        {retained && <label className="fs-check"><input type="checkbox" checked={clear}
          onChange={e => { setClear(e.target.checked); setToken('') }} />清除已保存的令牌</label>}
        {current.mode === 'pansou' && (current.using_bundled || url.trim().replace(/\/+$/, '') !== current.url) &&
          <p className="safety">更改服务地址后，原有插件需重新试搜并启用。</p>}
      </> : mode === 'bundled' ? <>
        {simple && (unavailable ? <>
          <p>此版本没有配套找片服务。更新原安装后即可启用，也可以接入已有服务。</p>
        </> : <p>配套 PanSou 已随影视墙安装。{current.using_bundled ? '当前正在使用。' : '保存后会向资源网站发送片名。'}</p>)}
        {!simple && current.mode !== 'pansou' && <p className="safety">当前使用「{modes[current.mode].name}」。检查并保存后才会切换到配套服务。</p>}
        {current.mode === 'pansou' && !current.using_bundled &&
          <p className="safety">保存后会移除外接服务的地址和令牌，原有插件需重新试搜并启用。</p>}
      </> : mode !== 'choose' && (current.using_bundled || external) && <p className="safety">{external
        ? '保存后会移除外接 PanSou 地址和令牌，停用原有插件。' : '保存后将停用配套 PanSou 和原有插件。'}</p>}
    </fieldset>
    {mode !== 'choose' && (!simple || !unavailable) &&
      <Button radius="full" className="commit" type="submit"
        disabled={busy || unavailable || (mode === 'sites' && !hasSite) || (mode === 'pansou' && !url.trim())}>
        <Check size={17} />{managed && mode === 'pansou' && !external ? '检查并切换到外接服务'
          : simple && mode === 'bundled' && !current.using_bundled ? '启用配套 PanSou' : '检查并保存'}
      </Button>}
  </form>
}

function CompanionControls({ service, busy, toggle, probe }: {
  service: Companion; busy: boolean
  toggle: (action: 'enable' | 'pause', confirm?: Impact) => void
  probe: (film: string, show: (message: string) => void, reject: (message: string) => void) => Promise<boolean>
}) {
  const [confirm, setConfirm] = useState(false)
  const [film, setFilm] = useState('')
  const [result, setResult] = useState('')
  const [probeError, setProbeError] = useState('')
  const [probing, setProbing] = useState(false)
  const { impact, running, enabled, ready, paused } = service
  const check = !enabled && (impact.pending || impact.follows || impact.external || impact.websites)
  const connected = enabled && ready
  const stopping = !enabled && running === true
  return <div className="fw-block">
    <p>内置 PanSou 已随影视墙安装，无需填写服务地址或令牌。</p>
    {connected ? <p className="fw-ok" role="status"><CircleCheck size={16} />自动找片已启用</p>
      : enabled ? <p>暂时连不上自动找片，已保留设置。</p>
      : impact.external ? <p>正在使用外接 PanSou。也可以切换到内置服务。</p>
      : impact.websites ? <p>目前只搜索已启用的网站。</p>
      : paused ? <p>自动找片已暂停。恢复后可继续查找。</p>
      : <p>开启后，点「想看」就能自动查找网盘分享。在线观影使用单独的片源。</p>}
    {running === null && !enabled && <p>暂时联系不上内置组件，请稍后重试。</p>}
    {stopping && <p>已停止新查询，正在等待找片程序退出。</p>}
    {!enabled && <p>搜索时会向外部来源发送片名。网盘转存需单独授权。</p>}
    {confirm && check ? <div className="fw-block">
      {impact.external && <p>切到内置服务后，将移除原服务地址和令牌。原有插件需重新试搜。</p>}
      {impact.websites && <p>开启后会先搜索网盘分享，未命中时再查已启用的网站。</p>}
      {!!(impact.pending || impact.follows) && <p>将继续查找 {impact.pending} 项待办和 {impact.follows} 项追剧。
        {impact.receiving && '有转存授权的任务匹配成功后可能自动保存到网盘。'}</p>}
      <div className="fs-row">
        <Button type="button" radius="full" disabled={busy} onClick={() => toggle('enable', impact)}>
          确认启用
        </Button>
        <Button type="button" radius="full" variant="soft" disabled={busy} onClick={() => setConfirm(false)}>取消</Button>
      </div>
    </div> : <div className="fs-row">
      {!connected && <Button type="button" radius="full" className="commit" disabled={busy}
        onClick={() => check ? setConfirm(true) : toggle('enable')}>
        {enabled ? '重试连接' : impact.external ? '切换到内置服务' : paused ? '恢复自动找片' : '启用自动找片'}
      </Button>}
      {(enabled || stopping) && <Button type="button" radius="full" variant="soft" disabled={busy}
        onClick={() => toggle('pause')}>{stopping ? '重试停用' : '暂停自动找片'}</Button>}
    </div>}
    {enabled && <p>点「想看」后，系统会按片名搜索，再核对年份、季集和最低画质。无需配置 AI。</p>}
    {enabled && <p>暂停后保留设置，网盘授权仍在「连接网盘」中管理。</p>}
    {connected && <div className="fs-fields">
      <label htmlFor="companion-film">试搜一部</label>
      <select id="companion-film" value={film} disabled={busy} onChange={event => { setFilm(event.target.value); setResult(''); setProbeError('') }}>
        <option value="">选择有权访问的影片</option>
        {service.films.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
      </select>
      <p>只发送这部影片的片名给外部来源，不会订阅或转存。</p>
      <Button type="button" radius="full" variant="soft" disabled={!film || busy}
        onClick={async () => {
          setResult('')
          setProbeError('')
          setProbing(true)
          try { await probe(film, setResult, setProbeError) } finally { setProbing(false) }
        }}>{probing ? <><Spinner />正在试搜…</> : <><SearchIcon size={15} />试搜</>}</Button>
      {probeError && <Alert message={probeError} />}
      {result && <p role="status">{result}</p>}
    </div>}
  </div>
}

function Manual({ item, run, close }: { item: Item; run: Run; close: () => void }) {
  const [url, setUrl] = useState('')
  const [code, setCode] = useState('')
  const [label, setLabel] = useState('')
  const [files, setFiles] = useState('')
  async function submit(event: FormEvent) {
    event.preventDefault()
    const success = await run('requests/' + encodeURIComponent(item.id) + '/manual', {
      url: url.trim(), code: code.trim(), label: label.trim(),
      files: files.split(/\r?\n/).map(name => name.trim()).filter(Boolean),
    }, '已添加手动来源，请核对分享')
    if (success) close()
  }
  return <form className="fs-manual" onSubmit={submit}>
    <Input field={{ key: 'share-' + item.id, label: '分享链接', max: 4096, hint: '仅支持有权访问的 115、夸克、百度或阿里云盘 HTTPS 分享。' }}
      value={url} change={setUrl} />
    <Input field={{ key: 'name-' + item.id, label: '分享标题', max: 256, hint: '请按原分享填写片名、年份和季集。' }}
      value={label} change={setLabel} />
    <Input field={{ key: 'code-' + item.id, label: '提取码', max: 16, optional: true, secret: true }}
      value={code} change={setCode} />
    <label className="fs-files">文件清单（可选）
      <textarea rows={3} placeholder="每行一个文件名" value={files} onChange={e => setFiles(e.target.value)} />
    </label>
    <div className="fs-row">
      <Button type="button" radius="full" variant="soft" color="gray" onClick={close}>取消</Button>
      <Button type="submit" radius="full" className="commit" disabled={!url.trim() || !label.trim()}>添加来源</Button>
    </div>
  </form>
}

function WatchImport({ candidate, context }: { candidate: Candidate; context: Context }) {
  const [notice, setNotice] = useState('')
  async function copy() {
    try {
      await navigator.clipboard.writeText(candidate.url + (candidate.code ? '\n提取码 ' + candidate.code : ''))
      setNotice('已复制分享信息，请粘贴到网盘客户端。')
    } catch {
      setNotice('浏览器未允许复制。请长按或选中上方的分享信息手动复制。')
    }
  }
  return <div className="fs-transfer">
    <strong>通过飞牛已挂载网盘入库</strong>
    <p>核对分享后，在{candidate.provider}客户端将有权保存的影片存入飞牛监控的目录。保存完成后再开始跟踪。</p>
    <div className="fs-row">
      {candidate.url && <Button type="button" radius="full" variant="soft" onClick={copy}>
        <Copy size={15} />复制分享信息
      </Button>}
      <Button type="button" radius="full" className="commit"
        onClick={() => void context.run('candidates/' + encodeURIComponent(candidate.id) + '/watch',
          { revision: context.revision }, '已开始跟踪飞牛收录进度')}>
        <FolderSync size={15} />已保存，跟踪入库
      </Button>
    </div>
    {notice && <p role="status">{notice}</p>}
    <p>跟踪期间会暂停找片，定期核对飞牛片库。此操作不会写入网盘。</p>
  </div>
}

function CandidateReview({ candidate, canConfirm, context, minimum }: {
  candidate: Candidate; canConfirm: boolean; context: Context; minimum?: Quality
}) {
  const rank = { '4k': 3, '1080p': 2, '720p': 1 }
  const meets = !minimum || candidate.qualities?.some(quality => rank[quality] >= rank[minimum])
  const { run } = context
  const [checked, setChecked] = useState(false)
  const expired = candidate.expires_at * 1000 <= Date.now()
  const [open, setOpen] = useState(false)
  const { drives, live, revision, reload } = context
  const drive = drives?.find(item => item.drive === candidate.drive)
  return <details className="fs-candidate" onToggle={e => { setOpen(e.currentTarget.open); setChecked(false) }}>
    <summary><ChevronDown size={16} />核对分享 · {candidate.provider}
      {candidate.recommendation && <span className="fs-badge">AI 推荐</span>}
    </summary>
    <strong>{candidate.label}</strong>
    {candidate.source && <p>来自 <bdi>{candidate.source}</bdi></p>}
    {candidate.recommendation && <p className="fs-recommendation">{candidate.recommendation}</p>}
    <p>{candidate.reason}</p>
    {!!candidate.qualities?.length && <p>标注画质 {candidate.qualities.map(qualityName).join('、')}</p>}
    {/* Never make a provider-supplied address an active link or embed. */}
    {candidate.url && <code dir="ltr">{candidate.url}</code>}
    {candidate.code && <p>提取码　{candidate.code}</p>}
    {candidate.files.length ? <ul>{candidate.files.map((file, i) => <li key={i}>{file}</li>)}</ul>
      : <p>来源没有提供文件清单。</p>}
    {expired ? <p>候选已过期，请重新查找。</p> : !canConfirm
      ? <p>请先核对影片年份和指定集数，再确认来源。</p>
      : !meets ? <p>未确认达到最低画质 {qualityName(minimum)}，请等待家人调整画质或核对实际文件。</p>
      : context.wall_only ? <p>已开启自动转存的新增想看会核对分享中的实际文件。请先查看转存结果，避免重复保存。</p>
      : drives || live?.enabled ? <>
        <p>{time(candidate.expires_at)} 前可确认。</p>
        {!drive && <p>此网盘暂不支持单文件转存。</p>}
        {live?.enabled && drive && !drive.enabled && !drive.mounted &&
          <p>请先在「网盘转存」里配置{candidate.provider}。</p>}
        {open && live?.enabled && drive?.mounted && <WatchImport candidate={candidate} context={context} />}
        {open && drive && (!live?.enabled || drive.enabled) && <>
          {live?.enabled && drive.mounted && <strong>或使用独立转存</strong>}
          <Transfer key={revision} id={candidate.id} demo={!live?.enabled} revision={revision}
            staging={drive.staging} run={run} reload={reload} />
        </>}
      </> : <>
        <p>{time(candidate.expires_at)} 前可确认。仅生成模拟回执。</p>
        <label className="fs-check"><input type="checkbox" checked={checked}
          onChange={event => setChecked(event.target.checked)} />我已核对影片和分享内容</label>
        <Button radius="full" className="commit" disabled={!checked}
          onClick={() => { setChecked(false); void run('candidates/' + encodeURIComponent(candidate.id) + '/confirm',
            {}, '已确认分享，请查看模拟进度') }}>确认模拟提交</Button>
      </>}
  </details>
}

function Job({ item, context, busy }: { item: Item; context: Context; busy: boolean }) {
  const { run } = context
  const [adding, setAdding] = useState(false)
  const [drive, setDrive] = useState<Drive>('115')
  const { target, status } = item
  const active = !item.watching && ['queued', 'checking', 'searching', 'waiting', 'review'].includes(status)
  const processing = item.watching || (!context.wall_only && ['verifying', 'transferring', 'submitted'].includes(status))
  const canConfirm = !!target.year && (target.kind === 'movie' || target.episode != null)
  const grouped = item.candidates.some(candidate => candidate.preference)
  const groups = [
    { name: '所选网盘', preference: 'preferred' },
    { name: '其他网盘备选', preference: 'alternative' },
    { name: '手动分享', preference: undefined },
  ] as const
  return <article className="fs-job">
    <div className="fs-row">
      <h3>{target.title}{target.episode != null && ' · 第' + target.season + '季第' + target.episode + '集'}</h3>
      <span data-state={status}>{item.watching || (status === 'submitted' && (context.live?.enabled || context.wall_only)) ? '等待收录' : states[status]}</span>
    </div>
    <p>{target.year || '年份待核实'}　{target.kind === 'movie' ? '电影' : '剧集'}　已查找 {item.attempts} 次</p>
    {context.wall_only && <p>任务号 <bdi className="fw-task">{item.id}</bdi></p>}
    {target.quality && <p>最低画质 {qualityName(target.quality)}</p>}
    <p>{item.message}</p>
    {!!item.trace?.length && <details className="fs-trace">
      <summary>最近查找经过</summary>
      <ol>{item.trace.map((step, i) => <li key={i}>{step}</li>)}</ol>
    </details>}
    {item.next_run != null && <p>下次复查　{time(item.next_run)}</p>}
    {item.watching && <p>正在跟踪飞牛片库。如果影片迟迟未收录，请核对保存目录和自动扫描设置，或恢复找片。</p>}
    {(processing || active) && <fieldset disabled={busy}>
      {active && groups.map(({ name, preference }) => {
        const rows = item.candidates.filter(candidate => candidate.preference === preference)
        return rows.length > 0 && <Fragment key={name}>
          {grouped && <h4>{name}</h4>}
          {rows.map(candidate => <CandidateReview key={candidate.id}
            candidate={candidate} canConfirm={canConfirm} context={context} minimum={target.quality} />)}
        </Fragment>
      })}
      <div className="fs-row">
        <Button variant="soft" radius="full" color="gray" onClick={() => void run('requests/' + encodeURIComponent(item.id)
          + '/retry', {}, '已请求立即复查')}><RefreshCw size={15} />立即复查</Button>
        {item.watching && <Button radius="full" variant="soft" onClick={() => void run('requests/' + encodeURIComponent(item.id)
          + '/unwatch', { revision: context.revision }, '已停止跟踪并恢复找片')}>恢复找片</Button>}
        {active && !adding && <Button radius="full" variant="soft" onClick={() => setAdding(true)}><Plus size={16} />添加手动来源</Button>}
      </div>
      {active && !adding && canConfirm && !item.candidates.length && context.mode === 'manual'
        && !context.wall_only && context.live?.enabled === false && <div className="fs-sample">
          <div className="fs-row">
            <select aria-label="模拟合集网盘" value={drive} onChange={event => setDrive(event.target.value as Drive)}>
              {Object.entries(providers).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
            </select>
            <Button radius="full" variant="soft" color="gray" onClick={() => void run('requests/' + encodeURIComponent(item.id)
              + '/sample-bundle', { revision: context.revision, drive }, '已添加模拟合集，请核对分享')}>
              <FlaskConical size={16} />添加模拟合集
            </Button>
          </div>
          <p>无需账号。添加后展开「核对分享」，点「检查模拟合集」演练提取和清理。</p>
        </div>}
      {active && adding && <Manual item={item} run={run} close={() => setAdding(false)} />}
    </fieldset>}
  </article>
}

function Bundles({ rows, revision, run, busy }: { rows: Bundle[]; revision: number; run: Run; busy: boolean }) {
  return <section className="fs-box fs-bundles" aria-label="临时转存">
    <h2><FolderSync size={20} />临时转存</h2>
    <p className="safety">这里显示网盘任务。影片是否已收录，请看下方「家庭想看」。</p>
    {rows.map(row => <details key={row.id} className="fs-bundle" data-phase={row.phase}
      open={row.phase !== 'done'} aria-label={'合集提取 · ' + row.title}>
      <summary className="fs-row">
        <ChevronDown size={16} /><strong>{row.title}</strong>
        <span>{phases[row.phase]}</span>
      </summary>
      <p>{row.demo && '模拟 · '}{row.provider} · {row.count} 个文件 · {size(row.bytes)} · 已清理 {row.removed} 项</p>
      <dl>
        <dt>目标文件</dt><dd><bdi>{row.name}</bdi></dd>
        {row.folder && <><dt>临时目录</dt><dd><bdi>{row.folder}</bdi></dd></>}
      </dl>
      <p className="fs-result">{row.message}</p>
      {row.phase === 'paused' && <p>请先在原网盘核对临时目录和接收目录。核对前请勿手动删除文件。</p>}
      {!row.demo && row.phase !== 'done' && row.phase !== 'paused' && <p>转存和清理期间，请勿改动临时目录或同时写入文件。</p>}
      {row.phase !== 'done' && row.retryable !== false && <Button radius="full" variant="soft" color="gray" disabled={busy}
        onClick={() => void run('bundles/' + encodeURIComponent(row.id) + '/retry',
          { revision }, '已请求复查临时任务，不会重复提交已发出的操作')}>
        <RefreshCw size={15} />复查临时任务
      </Button>}
    </details>)}
  </section>
}

function Series({ data, run, busy }: { data: Search; run: Run; busy: boolean }) {
  const groups = new Map<string, NonNullable<Search['follows']>>()
  for (const follow of data.follows ?? []) {
    const id = follow.target.id
    if (!groups.has(id)) groups.set(id, [])
    groups.get(id)!.push(follow)
  }
  return <>{Array.from(groups, ([id, rules]) => {
    const { target, release } = rules[0]
    const demo = !data.wall_only && data.mode === 'demo' && !data.live?.enabled && release != null
    return <article key={id} className="fs-series" aria-label={target.title + '追剧进度'}>
      <div className="fs-row"><h3>{target.title}</h3><span className="fs-badge">追剧 · {rules.length} 项</span></div>
      {rules.map(rule => <p key={rule.id}>
        <strong>{rule.mode === 'all' ? '全集' : rule.mode === 'season' ? '第 ' + rule.season + ' 季' : '指定集数'}</strong>
        <span>已入库 {rule.episodes.filter(ep => ep.status === 'present').length} / 已播 {rule.episodes.filter(ep => ep.aired).length}</span>
        <span>{rule.message}</span>
      </p>)}
      {demo && (release < 2 ? <Button variant="soft" radius="full" disabled={busy}
        onClick={() => void run('follows/' + encodeURIComponent(rules[0].id) + '/release', {},
          '已更新模拟目录，正在核对订阅范围')}>
        <FlaskConical size={15} />{release === 0 ? '模拟更新一集' : '模拟新季上线'}
      </Button> : <small>示例新季已上线</small>)}
    </article>
  })}</>
}

// The section mounts after the settings request, too late for browser hash scrolling.
function openModelSettings(section: HTMLDetailsElement | null) {
  if (section && location.hash === '#fnos-model') {
    section.open = true
    section.scrollIntoView({ block: 'start' })
    section.querySelector('input')?.focus({ preventScroll: true })
  }
}

export function FnosSearch({ revision, saved, reload, back, onBusy, locked = false }: Props) {
  const [data, setData] = useState<Search>()
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [offline, setOffline] = useState('')
  const [modelFeedback, setModelFeedback] = useState(false)
  useEffect(() => {
    const changed = () => openModelSettings(document.querySelector<HTMLDetailsElement>('#fnos-model'))
    window.addEventListener('hashchange', changed)
    return () => window.removeEventListener('hashchange', changed)
  }, [])
  const feedback = useRef<HTMLDivElement>(null)
  useEffect(() => { if (error) feedback.current?.scrollIntoView({ block: 'nearest' }) }, [error])
  const sequence = useRef(0)
  const current = useRef(revision)
  const writing = useRef(false)
  const reading = useRef(false)

  function failure(cause: unknown, set: (message: string) => void) {
    if (cause instanceof RequestError && cause.status === 401) { reload(); return }
    set(cause instanceof Error ? cause.message : '请求失败，请重试。')
  }

  async function refresh() {
    if (writing.current || reading.current) return
    const seq = ++sequence.current
    reading.current = true
    try {
      const result = await admin<Search>('fnos/search')
      if (sequence.current !== seq) return
      if (current.current !== result.revision) { reload(); return }
      setOffline('')
      setData(result)
    } catch (cause) {
      if (sequence.current === seq) failure(cause, setOffline)
    } finally { if (sequence.current === seq) reading.current = false }
  }

  useEffect(() => {
    if (back) window.scrollTo(0, 0)
    current.current = revision
    void refresh()
    if (!back) return () => { sequence.current++; reading.current = false }
    const timer = window.setInterval(() => { if (!document.hidden) void refresh() }, 5000)
    return () => { clearInterval(timer); sequence.current++; reading.current = false }
  }, [revision])

  // Previews must not overlap a settings change, a second test, or a queue action.
  async function request<T>(path: string, body: object, receive: (result: T) => void,
    reject: (message: string) => void, refreshAfter = false) {
    if (writing.current || locked) return false
    const seq = ++sequence.current
    reading.current = false
    writing.current = true
    setBusy(true)
    onBusy?.(true)
    setModelFeedback(path === 'sources/ai')
    setError('')
    setNotice('')
    try {
      const result = await admin<T>('fnos/' + path, body)
      if (sequence.current !== seq) return false
      receive(result)
      return true
    } catch (cause) {
      if (sequence.current === seq) failure(cause, reject)
      return false
    } finally {
      writing.current = false
      if (sequence.current === seq) {
        setBusy(false)
        onBusy?.(false)
        if (refreshAfter) void refresh()
      }
    }
  }

  function run(path: string, body: object, message: string) {
    return request<Search | { ok: true }>(path, body, result => {
      if ('revision' in result) {
        current.current = result.revision
        setData(result)
        setOffline('')
        saved(result.revision, !!result.live?.enabled)
      }
      setNotice(message)
    }, setError, path !== 'search')
  }

  const service = data?.companion
  const controls = service && data && <CompanionControls key={'companion-' + data.revision + (service.enabled ? '' : JSON.stringify(service.impact))}
    service={service} busy={busy || locked || !!offline || data.revision !== revision}
    toggle={(action, confirm) => {
      void request<{ revision: number; stopped?: boolean }>('companion/' + action, { revision, confirm }, result => {
        if (result.revision !== revision) {
          current.current = result.revision
          setData(undefined)
          saved(result.revision, !!data.live?.enabled)
        }
        if (result.stopped === false) setError('已暂停查询，暂时无法确认找片程序是否已退出。')
      }, setError, true)
    }}
    probe={(film, show, reject) =>
      request<{ count: number }>('companion/probe', { revision, film }, result =>
        show(result.count ? '找到 ' + result.count + ' 条可核对的分享。' : '暂无匹配，可以换一部试试。'), reject)} />

  const feedbackArea = <>
    {offline && <Alert message={offline} />}
    {error && <div ref={feedback}><Alert message={error} /></div>}
    {notice && <div role="status" className="setup-alert positive"><CircleCheck size={16} />{notice}</div>}
    {!data && (!offline ? <p className="fs-empty"><Spinner />正在读取找片设置…</p>
      : <Button radius="full" onClick={refresh}>重新加载</Button>)}
  </>
  if (!back) {
    const disabled = busy || locked || data?.revision !== revision || !!offline
    return <>
      <section className="fw-setting">
        <h2><SearchIcon size={21} />自动找片</h2>
        <div className="fw-block">
          {controls}
          {data && <Sources key={data.revision} simple current={data} run={run} busy={disabled} />}
          {!modelFeedback && feedbackArea}
          {data?.discovery && <details className="fw-help">
            <summary><Plus size={17} />添加其他网站{data.discovery.sources.length > 0 && '（' + data.discovery.sources.length + '）'}
              <ChevronDown size={16} /></summary>
            <BackupSources simple key={data.revision} discovery={data.discovery}
              revision={data.revision} mode={data.mode} request={request} run={run} busy={disabled} />
          </details>}
        </div>
      </section>
      {data?.discovery?.ai && <details className="fw-setting" id="fnos-model" ref={openModelSettings}>
        <summary><Sparkles size={21} />AI 模型 API<small>{data.discovery.ai.model || '可选'}</small><ChevronDown size={17} /></summary>
        <fieldset disabled={disabled}>
          <Assistant key={data.revision} revision={data.revision} run={run} request={request} ai={data.discovery.ai} />
          {modelFeedback && feedbackArea}
        </fieldset>
      </details>}
    </>
  }

  const queue = data?.items.filter(item => !item.managed || item.status !== 'ready') ?? []
  return <main className="setup-width fs-page">
    <button className="return" onClick={back} disabled={busy}><ArrowLeft size={16} />返回影视墙设置</button>
    <h1>管理自动找片</h1>
    <p className="intro">{data?.wall_only ? '在「连接网盘」中开启自动转存后，新增想看的电影和指定剧集将按片目整理。未开启时可用网盘 App 手动保存。'
      : '家人订阅想看后，服务器会持续核对当前共享片库。网盘文件需要管理员逐个核对，片库收录后家人会在影视墙收到提醒。'}</p>
    {feedbackArea}
    {data && <div className="fs-layout">
      <div className="fs-settings">
        {controls && <section className="fs-box"><h2>内置自动找片</h2>{controls}</section>}
        <Sources key={data.revision} current={data} run={run} busy={busy || !!offline || data.revision !== revision} />
        {data.discovery && <BackupSources key={'discovery-' + data.revision} discovery={data.discovery}
          revision={data.revision} mode={data.mode} request={request} run={run} busy={busy || !!offline} />}
        {!data.wall_only && data.live && <LibraryPanel key={'library-' + data.revision} live={data.live} revision={data.revision}
          tmdb={!!data.tmdb_enabled} demo={data.mode === 'demo'} busy={busy} run={run} reload={reload} />}
        {!data.wall_only && data.drives && <DrivePanel drives={data.drives} revision={data.revision} live={!!data.live?.enabled}
          busy={busy} run={run} />}
      </div>
      <div className="fs-settings">
        {!data.wall_only && !!data.bundles?.length && <Bundles rows={data.bundles} revision={data.revision} run={run} busy={busy || !!offline} />}
        <section className="fs-box fs-queue">
          <div className="fs-row">
            <h2>家庭想看 · {queue.length + (data.follows?.length ?? 0)}</h2>
            <Button variant="soft" color="gray" radius="full" disabled={busy} onClick={refresh}><RefreshCw size={15} />刷新</Button>
          </div>
          <Series data={data} run={run} busy={busy || !!offline} />
          {queue.map(item => <Job key={item.id} item={item} context={{ ...data, run, reload }} busy={busy || !!offline} />)}
          {!queue.length && !data.follows?.length && <p className="fs-empty">暂无任务。在影视墙点「想看」或「智能追剧」即可发起订阅。</p>}
        </section>
      </div>
    </div>}
  </main>
}
