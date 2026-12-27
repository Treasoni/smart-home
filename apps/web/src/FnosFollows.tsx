import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { AlertDialog, Button, Dialog, IconButton, Spinner } from '@radix-ui/themes'
import { BellPlus, Check, ChevronDown, ChevronUp, CircleCheck, Clock3, RefreshCw, Tv, X } from 'lucide-react'
import type { Film } from './catalog'
import type { Requests, Target } from './FnosRequests'
import { Art } from './shelf'
import { QualityPicker, QualityResult, qualityName, type Quality } from './FnosQuality'

const modes = { season: '按季', all: '全集', episodes: '指定集数' }
const states = { checking: '待核实', tracking: '追更中', caught_up: '已追平', complete: '已完成' }
const labels = { present: '已入库', missing: '缺集', upcoming: '待播', unverified: '待核实' }
type Mode = keyof typeof modes
type Episode = {
  season: number; episode: number; air_date: string | null; aired: boolean
  status: keyof typeof labels; job?: string; cloud_saved?: boolean
}
export type Follow = {
  id: string; target: Target; mode: Mode; season?: number; episodes: Episode[]
  next_run: number | null; status: keyof typeof states; message: string
}
type Show = { requests: Requests; film: Film; preferred?: number }
const clock = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })

function validEpisodes(items: Episode[]): boolean {
  return Array.isArray(items) && items.every(ep => ep && Number.isInteger(ep.season) && Number.isInteger(ep.episode)
    && ep.season > 0 && ep.episode > 0 && Object.hasOwn(labels, ep.status) && typeof ep.aired === 'boolean'
    && (ep.air_date == null || typeof ep.air_date === 'string'))
}

export function validFollow(item: Follow) {
  return item && typeof item.id === 'string' && typeof item.target?.title === 'string' && item.target.kind === 'tv'
    && Object.hasOwn(modes, item.mode) && Object.hasOwn(states, item.status) && typeof item.message === 'string'
    && (item.mode !== 'season' || Number.isInteger(item.season))
    && (item.next_run == null || Number.isFinite(new Date(item.next_run * 1000).getTime()))
    && validEpisodes(item.episodes)
}

const key = (ep: Episode) => ep.season + '-' + ep.episode
const episodeName = (ep: Episode) => '第' + ep.season + '季第' + ep.episode + '集'
const ready = (items: Episode[]) => items.filter(ep => ep.status === 'present').length
const latest = (items: Episode[]) => items.filter(ep => ep.aired).at(-1)?.season ?? items[0]?.season
const name = (rule: Follow) => rule.mode === 'season' ? '第 ' + rule.season + ' 季'
  : rule.mode === 'all' ? '全集' : '指定 ' + rule.episodes.length + ' 集'

function Episodes({ rows, season, change, selected, toggle }: {
  rows: Episode[]; season: number; change: (season: number) => void
  selected?: (ep: Episode) => boolean; toggle?: (ep: Episode) => void
}) {
  const seasons = Array.from(new Set(rows.map(ep => ep.season)))
  const current = rows.filter(ep => ep.season === season)
  return <>
    <div className="fn-season">
      <select aria-label="追剧季号" value={season} onChange={e => change(Number(e.target.value))}>
        {seasons.map(n => <option key={n} value={n}>第 {n} 季</option>)}
      </select>
      <span>已播 {current.filter(ep => ep.aired).length} 集 · {current.some(ep => ep.cloud_saved) ? '已存网盘' : '已入库'} {ready(current)} 集</span>
    </div>
    <div key={season} className="fn-grid" aria-label={'第 ' + season + ' 季集数'} role="group">
      {current.map(ep => {
        const description = episodeName(ep) + ' · ' + (ep.cloud_saved ? '已存网盘' : labels[ep.status])
        const contents = <>{String(ep.episode).padStart(2, '0')}
          {ep.status === 'present' ? <Check size={12} /> : ep.status === 'upcoming' ? <Clock3 size={11} /> : <i />}</>
        return toggle ? <button className="rt-reset fn-ep" key={ep.episode} type="button" data-state={ep.status}
          aria-pressed={selected?.(ep)} aria-label={description} title={description} onClick={() => toggle(ep)}>{contents}</button>
          : <span key={ep.episode} className="fn-ep" data-state={ep.status} aria-label={description}
            title={description}>{contents}</span>
      })}
    </div>
    <div className="fn-key">{(Object.keys(labels) as Array<keyof typeof labels>).map(status =>
      current.some(ep => ep.status === status) && <span key={status} data-state={status}>
        {status === 'present' && current.some(ep => ep.cloud_saved) ? '已存网盘' : labels[status]}</span>)}</div>
  </>
}

function Picker({ requests, film, preferred }: Show) {
  const { id, kind, title, year } = film
  const target = useMemo(() => ({ id, kind, title, year }), [id, kind, title, year])
  const [rows, setRows] = useState<Episode[]>()
  const [season, setSeason] = useState(0)
  const [mode, setMode] = useState<Mode>('season')
  const [quality, setQuality] = useState<Quality>()
  const [picks, setPicks] = useState(new Set<string>())
  const [retry, setRetry] = useState(0)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)
  const { episodes } = requests
  useEffect(() => {
    let active = true
    setError('')
    episodes(target).then(data => {
      if (!active) return
      if (!validEpisodes(data) || !data.length) throw new Error('暂时无法读取剧集目录，请确认影片资料后重试。')
      setRows(data)
      setSeason(preferred && data.some((ep: Episode) => ep.season === preferred) ? preferred : latest(data))
    }).catch((cause: Error) => {
      if (active) setError(cause.message)
    })
    return () => { active = false }
  }, [target, retry, preferred, episodes])

  if (!rows) return <div className="fn-follow-state">{error
    ? <><span role="alert">{error}</span><Button radius="full" variant="soft" onClick={() => setRetry(n => n + 1)}>重新读取</Button></>
    : <span role="status"><Spinner /> 正在核对剧集和片库…</span>}</div>
  if (saved) return <div className="fn-follow-state">
    <strong role="status"><CircleCheck />已加入家庭追剧</strong>
    <p>可在「想看」查看每集的进度。{!requests.wallOnly && '收录后，影视墙会提醒家人。'}</p>
    <Dialog.Close><Button radius="full" className="fn-follow-submit">完成</Button></Dialog.Close>
  </div>
  const chosen = rows.filter(ep => mode === 'all' || (mode === 'season' ? ep.season === season : picks.has(key(ep))))
  const followed = requests.follows?.some(rule => rule.target.id === id && rule.mode === mode
    && (mode === 'all' || (mode === 'season' ? rule.season === season
      : rule.episodes.length === picks.size && rule.episodes.every(ep => picks.has(key(ep))))))
  function toggle(ep: Episode) {
    const next = new Set(picks)
    if (next.has(key(ep))) next.delete(key(ep))
    else if (next.size >= 250) { setError('每次最多选择 250 集。'); return }
    else next.add(key(ep))
    setError('')
    setPicks(next)
  }
  async function submit() {
    setError('')
    const selection = mode === 'season' ? { season } : mode === 'episodes'
      ? { episodes: chosen.map(ep => ({ season: ep.season, episode: ep.episode })) } : {}
    try {
      await requests.follow('', { target: { ...target, quality }, mode, ...selection })
      setSaved(true)
    } catch (cause) { setError((cause as Error).message) }
  }
  const missing = chosen.filter(ep => ep.status === 'missing').length
  const upcoming = chosen.filter(ep => ep.status === 'upcoming').length
  const uncertain = chosen.filter(ep => ep.status === 'unverified').length
  return <fieldset className="fn-picker" disabled={requests.busy}>
    <div className="fn-modes" role="group" aria-label="订阅范围">
      {(Object.keys(modes) as Mode[]).map(m => <button key={m} type="button" aria-pressed={mode === m}
        className="rt-reset" onClick={() => { setMode(m); setError('') }}>{modes[m]}</button>)}
    </div>
    <p className="fn-scope">{mode === 'season' ? '补齐本季缺集，新集播出后自动查找。'
      : mode === 'all' ? '追全剧正片，后续新季也会自动加入。'
        : '点击集号，可跨季多选。待播集会在播出后自动查找。'}</p>
    <Episodes rows={rows} season={season} change={setSeason} toggle={mode === 'episodes' ? toggle : undefined}
      selected={ep => picks.has(key(ep))} />
    <div className="fn-follow-total" aria-live="polite">
      <strong>{mode === 'episodes' ? '已选 ' + chosen.length + ' 集'
        : mode === 'season' ? '第 ' + season + ' 季' : '全集 · 共 ' + chosen.length + ' 集'}</strong>
      {chosen.length > 0 && <span>{[missing && '缺 ' + missing + ' 集', uncertain && uncertain + ' 集待核实',
        upcoming && upcoming + ' 集待播'].filter(Boolean).join(' · ') || '已全部入库'}</span>}
      {mode === 'episodes' && !!picks.size && <Button variant="ghost" onClick={() => { setPicks(new Set()); setError('') }}>清空</Button>}
    </div>
    <QualityPicker value={quality} set={setQuality} disabled={requests.busy || !!followed} />
    {requests.error ? <div className="fn-follow-state">
      <p role="alert">{requests.error}</p>
      <Button radius="full" variant="soft" onClick={requests.refresh}>刷新订阅</Button>
    </div> : error && <p role="alert">{error}</p>}
    <Button radius="full" className="fn-follow-submit" onClick={submit}
      disabled={followed || !chosen.length || requests.busy || !requests.items}>
      {requests.busy ? <Spinner /> : followed ? <Check size={17} /> : <BellPlus size={17} />}
      {followed ? '已订阅此范围' : mode === 'all' ? '追全集' : mode === 'season' ? '追这季' : '订阅已选集数'}
    </Button>
    <p className="fn-scope">{requests.wallOnly ? '全家共享，找不到所选画质时可逐集选择其他版本。'
      : requests.live ? '全家共享。已有的集数会跳过，转存需管理员确认。' : '全家共享。模拟片库不会转存真实文件。'}</p>
  </fieldset>
}

export function FollowPicker(props: Show) {
  const count = props.requests.follows?.filter(row => row.target.id === props.film.id).length
  return <Dialog.Root>
    <Dialog.Trigger>
      <Button radius="full" className="fn-follow-open" aria-label="智能追剧" variant="soft">
        <BellPlus size={17} />智能追剧<span>{count ? '已订阅 ' + count + ' 项' : '按季、全集或指定集数'}</span><ChevronDown size={16} />
      </Button>
    </Dialog.Trigger>
    <Dialog.Content className="film-detail fn-picker-wrap" maxWidth="550px">
      <Dialog.Close><IconButton aria-label="关闭追剧设置" radius="full" variant="soft" className="dismiss"><X size={16} /></IconButton></Dialog.Close>
      <Dialog.Title>智能追剧</Dialog.Title>
      <Dialog.Description>{props.film.title} · {props.film.year}</Dialog.Description>
      <Picker {...props} />
    </Dialog.Content>
  </Dialog.Root>
}

function FollowDetails({ rule, requests, preview }: {
  rule: Follow; requests: Requests; preview: (target: Target) => ReactNode
}) {
  const rows = rule.episodes
  const [choice, setChoice] = useState<Episode>()
  const selected = rows.find(ep => choice && key(ep) === key(choice))
    ?? rows.find(ep => ep.status === 'missing' || ep.status === 'unverified')
    ?? rows.filter(ep => ep.status === 'present').at(-1) ?? rows[0]
  if (!selected) return null
  const item = requests.items?.find(row => row.id === selected.job)
  return <div className="fn-expanded">
    <Episodes rows={rows} season={selected.season} change={n => setChoice(rows.find(ep => ep.season === n))}
      selected={ep => key(ep) === key(selected)} toggle={setChoice} />
    <div className="fn-follow-item">
      <div><strong>{episodeName(selected)} · {selected.cloud_saved ? '已存网盘' : labels[selected.status]}</strong>
        <p>{selected.status === 'upcoming' ? (selected.air_date ? selected.air_date + ' 预计播出' : '播出日期待定')
          : (selected.status !== 'present' || selected.cloud_saved) && item ? item.message : ''}</p>
        {item && <QualityResult item={item} requests={requests} />}
      </div>
      {selected.status === 'present' && !selected.cloud_saved && <div key={key(selected)}>
        {preview({ ...rule.target, season: selected.season, episode: selected.episode })}
      </div>}
    </div>
  </div>
}

export function FollowProgress({ rule, requests, preview, film }: {
  rule: Follow; requests: Requests; film?: Film; preview: (target: Target) => ReactNode
}) {
  const [expanded, setExpanded] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const count = ready(rule.episodes)
  const aired = rule.episodes.filter(ep => ep.aired).length
  const upcoming = rule.episodes.filter(ep => ep.status === 'upcoming').length
  const caughtUp = rule.status === 'caught_up' || rule.status === 'complete'
  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => setNotice(''), 3500)
    return () => clearTimeout(timer)
  }, [notice])
  async function update(action: 'refresh' | 'cancel') {
    setError('')
    setNotice('')
    try {
      await requests.follow('/' + encodeURIComponent(rule.id) + '/' + action, {})
      if (action === 'refresh') setNotice('已请求复查')
    } catch (cause) { setError((cause as Error).message) }
  }
  return <article className="fn-follow-card" aria-label={rule.target.title + ' · ' + name(rule)}>
    <div className="fn-follow-top">
      <div className="poster">{film ? <Art film={film} /> : <Tv />}</div>
      <div className="fn-request-info">
        <h3>{rule.target.title}</h3>
        <span>智能追剧 · {name(rule)}{rule.target.quality && ' · ' + qualityName(rule.target.quality)}</span>
      </div>
      <span className="fn-state" data-status={caughtUp && aired ? 'present' : 'unverified'}>
        {!aired && rule.status === 'caught_up' ? '待播' : states[rule.status]}
      </span>
    </div>
    <div className="fn-follow-summary">
      <div><strong>{aired ? (requests.wallOnly ? '已存网盘 ' : '已入库 ') + count + ' / ' + aired + ' 集' : upcoming ? '等待播出' : '待核实'}</strong>
        {upcoming > 0 && <span>{aired ? '另有 ' : '共 '}{upcoming} 集待播</span>}</div>
      {aired > 0 && <progress max={aired} value={count} aria-label="已播集数收录进度" />}
      <p>{rule.message}</p>
      {!!rule.next_run && <small>下次复查 {clock.format(rule.next_run * 1000)}</small>}
      {error && <p role="alert">{error}</p>}
    </div>
    <div className="fn-follow-actions">
      <Button radius="full" variant="soft" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        {expanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}{expanded ? '收起进度' : '查看进度'}
      </Button>
      <Button radius="full" color="gray" variant="ghost" disabled={requests.busy || !!notice} onClick={() => update('refresh')}>
        <RefreshCw size={14} />{notice || '立即复查'}
      </Button>
      <AlertDialog.Root>
        <AlertDialog.Trigger><Button radius="full" color="gray" variant="ghost" disabled={requests.busy}>停止追剧</Button></AlertDialog.Trigger>
        <AlertDialog.Content maxWidth="400px">
          <AlertDialog.Title>停止家庭追剧？</AlertDialog.Title>
          <AlertDialog.Description size="2">
            《{rule.target.title}》的「{name(rule)}」会从全家的追剧列表移除。其他订阅和已入库的影片会保留。
            {requests.live && '已提交的网盘转存无法撤回。'}
          </AlertDialog.Description>
          <div className="fn-request-actions">
            <AlertDialog.Cancel><Button radius="full" color="gray" variant="soft">继续追剧</Button></AlertDialog.Cancel>
            <AlertDialog.Action><Button radius="full" color="red" onClick={() => update('cancel')}>确认停止</Button></AlertDialog.Action>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Root>
    </div>
    {expanded && <FollowDetails rule={rule} requests={requests} preview={preview} />}
  </article>
}
