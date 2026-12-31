import { useEffect, useRef, useState } from 'react'
import { Button, Dialog, IconButton, Spinner } from '@radix-ui/themes'
import { Check, CloudDownload, Film, ListChecks, Sparkles, X } from 'lucide-react'
import type { Subscription } from './FnosRequests'
import { isQuality, qualityName, type Quality } from './FnosQuality'
import { admin, RequestError } from './setup-client'

type Candidate = {
  ticket: string; name: string; provider: string; label: string; reason: string
  subtitle?: string; score?: number; clues?: string[]; duplicate?: boolean; upgrade?: boolean
  blocked?: boolean; matched: boolean; can_save: boolean; destination: string; quality: Quality | null; size: number
}
type List = { items: Candidate[]; original: string; ai_enabled: boolean; expires_in: number }
type Advice = { status: 'likely' | 'unsure' | 'different' | 'unavailable'; reasons: string[] }
type Probe = {
  status: 'ok' | 'unavailable' | 'invalid'; width?: number; height?: number; duration?: number
  frames?: string[]; warning?: string
  video_codec?: string; hdr?: string; bitrate_kbps?: number
  audio_tracks?: number; audio_codecs?: string[]; chinese_audio?: number
  subtitle_tracks?: number; chinese_subtitles?: number
}
type Action = 'list' | 'probe' | 'sample' | 'identify' | 'dismiss' | 'save'
type Confirm = 'save' | 'identify' | 'dismiss'
type Props = {
  item: Subscription; count: number; busy: boolean; formatSize: (n: number) => string; onDone: () => void
}

const opinion = { likely: '可能匹配', unsure: '线索不足', different: '可能是其他影片', unavailable: '暂时无法识别' }
const expired = '核对信息已过期或有变化。请关闭窗口，重新核验资源。'
const read = (slice: Blob) => new Promise<string>((resolve, reject) => {
  const reader = new FileReader()
  reader.onload = () => resolve(String(reader.result).split(',')[1] ?? '')
  reader.onerror = () => reject(new Error())
  reader.readAsDataURL(slice)
})

// File names, absolute paths and the unsampled middle never leave the browser.
async function samples(file: File) {
  const head = Math.min(file.size, 6 * 1024 ** 2)
  const tail = Math.max(head, file.size - 2 * 1024 ** 2)
  return { size: file.size, header: await read(file.slice(0, head)), tail: await read(file.slice(tail)) }
}

function validList(data: List) {
  return Number.isFinite(data?.expires_in) && data.expires_in > 0 && typeof data.original === 'string'
    && typeof data.ai_enabled === 'boolean' && Array.isArray(data.items)
    && data.items.every(row => row && typeof row.ticket === 'string' && row.ticket.length > 0
      && Number.isSafeInteger(row.size) && row.size > 0 && (row.quality === null || isQuality(row.quality))
      && [row.name, row.label, row.provider, row.reason, row.destination].every(value => typeof value === 'string')
      && typeof row.can_save === 'boolean' && typeof row.matched === 'boolean')
}

function duration(seconds: number) {
  const total = Math.floor(seconds)
  return [Math.floor(total / 3600), Math.floor(total / 60) % 60, total % 60]
    .map(n => String(n).padStart(2, '0')).join(':')
}

function TechnicalInfo({ video }: { video: Probe }) {
  const count = (n?: number) => typeof n === 'number' && Number.isInteger(n) && n >= 0 && n <= 32 ? n : undefined
  const subtitles = count(video.subtitle_tracks)
  const audio = count(video.audio_tracks)
  const codecs = Array.isArray(video.audio_codecs) ? video.audio_codecs.slice(0, 4)
    .filter(name => ['AC-3', 'E-AC-3', 'AAC', 'DTS', 'TrueHD', 'Opus', 'FLAC', 'MP3', 'ALAC', 'Vorbis'].includes(name))
    : []
  const rate = video.bitrate_kbps
  const format = [
    video.video_codec && ['H.264', 'H.265', 'H.266', 'AV1', 'VP9', 'VP8', 'MPEG-2', 'MPEG-4', 'VC-1'].includes(video.video_codec)
      && video.video_codec,
    (video.hdr === 'PQ' || video.hdr === 'HLG') && 'HDR 标记 ' + video.hdr,
    typeof rate === 'number' && Number.isInteger(rate) && rate > 0 && rate <= 10000000 &&
      '总码率约 ' + (rate < 1000 ? rate + ' kb/s' : (rate / 1000).toFixed(1) + ' Mb/s'),
  ].filter(Boolean).join(' · ')
  return <>
    {format && <small>{format}</small>}
    {audio !== undefined && audio > 0 && <small>音轨 {audio} 条
      {!!count(video.chinese_audio) && ' · 中文标记 ' + video.chinese_audio + ' 条'}
      {codecs.length > 0 && ' · ' + codecs.join(' / ')}</small>}
    {subtitles !== undefined && <small>{subtitles > 0
      ? '内封字幕 ' + subtitles + ' 条 · ' + (count(video.chinese_subtitles)
        ? '中文标记 ' + video.chinese_subtitles + ' 条' : '中文未确认')
      : '样本未识别到内封字幕，可能有画面字幕或外挂字幕。'}</small>}
  </>
}

function Preview({ video, local }: { video: Probe; local: boolean }) {
  const [selected, select] = useState(0)
  const frames = (video.frames ?? []).slice(0, 3).filter(frame => typeof frame === 'string'
    && frame.length < 2_000_000 && /^data:image\/jpeg;base64,[a-zA-Z0-9+/]+=*$/.test(frame))
  const index = selected < frames.length ? selected : 0
  const size = video.width && video.height ? video.width + ' × ' + video.height : '分辨率未知'
  const length = video.duration && video.duration > 0 ? '时长 ' + duration(video.duration) : '时长未知'
  return <div className="fr-preview">
    <span>{local ? '本机样本' : '网盘抽样'} · {video.status === 'ok' ? size + ' · ' + length :
      video.status === 'invalid' ? '未识别到有效视频' : '暂时无法读取视频'}</span>
    {video.status === 'ok' && <TechnicalInfo video={video} />}
    {local && <small>本机样本仅供对照，无法证明网盘中是同一文件。</small>}
    {video.status === 'ok' && (frames.length ? <>
      <img src={frames[index]} alt={'视频画面 ' + (index + 1)} draggable={false} />
      {frames.length > 1 && <div className="fr-frames">
        {frames.map((_, i) => <Button key={i} size="1" radius="full" aria-pressed={i === index}
          variant={i === index ? 'solid' : 'soft'} onClick={() => select(i)}>画面 {i + 1}</Button>)}
      </div>}
    </> : <small>本次未能提取画面，请结合其他信息判断。</small>)}
    {video.warning && <span className="fr-alert" role="alert">{video.warning}</span>}
  </div>
}

export function ResourceReview({ item, count, busy, formatSize, onDone }: Props) {
  const { title, year, season, episode, quality } = item.target
  const target = [title, year, episode && '第' + season + '季第' + episode + '集'].filter(Boolean).join(' · ')
  const path = 'fnos/requests/' + encodeURIComponent(item.id)
  const serial = useRef(0)
  const deadline = useRef(0)
  const timer = useRef<number | undefined>(undefined)
  const prompt = useRef<HTMLDivElement>(null)
  const result = useRef<HTMLDivElement>(null)
  const [open, show] = useState(false)
  const [list, setList] = useState<List>()
  const [index, select] = useState(0)
  const [action, pending] = useState<Action>()
  const [confirm, ask] = useState<Confirm>()
  const [advice, setAdvice] = useState<Advice>()
  const [video, setVideo] = useState<Probe>()
  const [local, setLocal] = useState(false)
  const [error, fail] = useState('')
  const [message, done] = useState('')
  const [alias, setAlias] = useState('')
  const [duplicate, allowDuplicate] = useState(false)
  const current = list?.items[index]
  const loading = !!action || busy
  const saving = action === 'save' || action === 'dismiss'
  const blocked = current?.blocked || !!video?.warning || video?.status === 'invalid'
  const allowed = current?.can_save && !blocked && !!current.destination
  const flight = useRef(false)

  useEffect(() => () => { ++serial.current; clearTimeout(timer.current) }, [])
  useEffect(() => {
    if (confirm) {
      prompt.current?.focus({ preventScroll: true })
      prompt.current?.scrollIntoView({ block: 'nearest' })
    }
  }, [confirm])
  useEffect(() => {
    if (advice || video) result.current?.scrollIntoView({ block: 'nearest' })
  }, [advice, video])

  function choose(next: number) {
    select(next)
    allowDuplicate(false)
    setAlias('')
    ask(undefined)
    setAdvice(undefined)
    setVideo(undefined)
    setLocal(false)
    fail('')
  }

  function clear() {
    ++serial.current
    clearTimeout(timer.current)
    flight.current = false
    pending(undefined)
    choose(0)
    setList(undefined)
  }

  function change(next: boolean) {
    if (saving) return
    clear()
    show(next)
    if (next) { done(''); void perform('list') }
    else if (message) onDone()
  }

  async function perform(op: Action, file?: File) {
    if (flight.current || busy || (op !== 'list' && !current)) return
    if ((op === 'save' && (!allowed || current?.duplicate && !duplicate)) || (op !== 'list' && op !== 'dismiss' && blocked)) return
    if (op !== 'list' && Date.now() >= deadline.current) { clear(); fail(expired); return }
    if (file && file.size !== current!.size) { fail('文件大小与分享不符，请选择同一视频。'); return }
    const writing = op === 'save' || op === 'dismiss'
    if (writing) clearTimeout(timer.current)
    flight.current = true
    const request = ++serial.current
    pending(op)
    fail('')
    ask(undefined)
    try {
      if (op === 'list') {
        const data = await admin<List>(path + '/review', { action: op })
        if (request !== serial.current) return
        if (data?.expires_in === 0) { fail(expired); return }
        if (!validList(data)) throw new Error()
        const delay = Math.min(data.expires_in, 300) * 1000
        deadline.current = Date.now() + delay
        timer.current = window.setTimeout(() => { clear(); fail(expired) }, delay)
        setList({ ...data, items: [...data.items].sort((a, b) => Number(a.matched) - Number(b.matched)) })
        return
      }
      const ticket = current!.ticket
      if (op === 'probe' || op === 'sample') {
        const sample = file && await samples(file)
        if (request !== serial.current) return
        const result = sample ? await admin<Probe>(path + '/sample', { ticket, ...sample })
          : await admin<Probe>(path + '/review', { action: 'probe', ticket })
        if (request !== serial.current) return
        if (!['ok', 'unavailable', 'invalid'].includes(result?.status)
          || (result.frames !== undefined && !Array.isArray(result.frames))
          || (result.warning !== undefined && typeof result.warning !== 'string')
          || [result.width, result.height, result.duration].some(n => n !== undefined && !Number.isFinite(n))) throw new Error()
        setVideo(result)
        setLocal(!!file)
        if (result.warning || result.status === 'invalid') {
          setList(previous => previous && ({ ...previous, items: previous.items.map(row =>
            row.ticket === ticket ? { ...row, blocked: true, can_save: false, reason: result.warning || '视频核验未通过' } : row) }))
        }
      } else if (op === 'identify') {
        const result = await admin<Advice>(path + '/review', { action: op, ticket, confirmed: true })
        if (request !== serial.current) return
        if (!Object.hasOwn(opinion, result?.status) || !Array.isArray(result.reasons)
          || !result.reasons.every(reason => typeof reason === 'string')) throw new Error()
        setAdvice(result)
      } else {
        const result = await admin<{ ok: boolean }>(path + '/review', { action: op, ticket, confirmed: true,
          ...(op === 'save' && alias.trim() ? { alias: alias.trim() } : {}),
          ...(op === 'save' && current?.duplicate && duplicate ? { duplicate: true } : {}) })
        if (request !== serial.current) return
        if (result?.ok !== true) throw new Error()
        clear()
        done(op === 'save' ? '已提交一次转存，请在家庭订阅查看进度。' : '已忽略这条分享 24 小时，后台会继续寻找。')
      }
    } catch (e) {
      if (request !== serial.current) return
      const status = e instanceof RequestError ? e.status : 0
      if (status === 422 && op === 'save' && e instanceof RequestError) {
        fail(e.message)
        timer.current = window.setTimeout(() => { clear(); fail(expired) }, Math.max(0, deadline.current - Date.now()))
        return
      }
      if (writing || [401, 403, 404, 409, 410].includes(status)) clear()
      if (status === 401 || status === 403) fail('请重新登录管理页面。')
      else if (status === 429) fail('正在处理其他文件，请稍后再试。')
      else if (status === 409 && op === 'save') fail('未提交转存，请重新核对订阅、目录和文件。')
      else if ([404, 409, 410].includes(status)) fail(expired)
      else if (writing) fail('暂时无法确认结果，请刷新订阅或检查网盘，勿重复提交。')
      else {
        if (op === 'probe' && !video) setVideo({ status: 'unavailable' })
        fail('操作未完成，请稍后重试。')
      }
    } finally {
      if (request === serial.current) { pending(undefined); flight.current = false }
    }
  }

  if (!document.documentElement.hasAttribute('data-fnos') || document.documentElement.hasAttribute('data-cinema-lan')) return null
  return <Dialog.Root open={open} onOpenChange={change}>
    <Dialog.Trigger>
      <Button variant="soft" radius="full" disabled={busy}><ListChecks size={16} />核对文件（{count}）</Button>
    </Dialog.Trigger>
    <Dialog.Content className="fr-review" maxWidth="540px">
      <div className="fr-title">
        <Dialog.Title mb="0" size="4">人工核对</Dialog.Title>
        <IconButton variant="ghost" color="gray" radius="full" aria-label="关闭核对" disabled={saving}
          onClick={() => change(false)}><X size={19} /></IconButton>
      </div>
      <Dialog.Description size="2" className="fr-target">
        {target} · 最低画质 {qualityName(quality)}
        {list?.original && list.original !== title && <small>原片名 {list.original}</small>}
      </Dialog.Description>
      {action === 'list' && <div role="status"><Spinner /> 正在读取可核对的文件…</div>}
      {list && !current && <span>没有可核对的文件，请重新核验资源。</span>}
      {list && current && <>
        <label className="fr-select">选择文件
          <select value={index} disabled={loading} onChange={event => choose(Number(event.target.value))}>
            {list.items.map((file, i) => <option value={i} key={file.ticket}>
              {i + 1} · {file.matched ? '已匹配' : '待核对'} · {file.provider} · {file.name}
            </option>)}
          </select>
        </label>
        <div className="fr-file">
          <bdi>{current.name}</bdi>
          <span>{current.provider} · {formatSize(current.size)} · {current.quality ? '标注 ' + qualityName(current.quality) : '画质未标明'}</span>
          {current.label && <small>分享描述 <bdi>{current.label}</bdi></small>}
          {typeof current.score === 'number' && <small>排序分 {current.score} / 100 · 仅供比较
            {!!current.clues?.length && <br />}{current.clues?.join(' · ')}</small>}
          {current.subtitle && <small>{current.subtitle}。转存仅包含视频本身。</small>}
          {current.upgrade && <strong>升级版将单独保存，原版保留。</strong>}
          {current.duplicate && <strong>片库中已找到相同影片或集数，请避免重复转存。</strong>}
          {!video?.warning && <span className={current.matched && allowed ? 'fr-ok' : 'fr-alert'}>{current.reason}</span>}
          {!allowed && !blocked && <small>当前只能核对文件，暂时无法转存。</small>}
        </div>
        <div className="fr-actions">
          <Button radius="full" disabled={loading || !!confirm || blocked} variant="soft" onClick={() => void perform('probe')}>
            {action === 'probe' ? <Spinner /> : <Film size={16} />}核验视频</Button>
          {list.ai_enabled && <Button radius="full" disabled={loading || !!confirm || blocked} variant="soft" onClick={() => ask('identify')}>
            {action === 'identify' ? <Spinner /> : <Sparkles size={16} />}AI 辅助识别</Button>}
        </div>
        <small>启动视频核验或 AI 识别后，这个文件将留给你手动确认。视频核验只读抽样，画面仅供你核对。</small>
        {!list.ai_enabled && <small>如需 AI 辅助识别，请先在<a href="/setup#fnos-model">影视墙设置</a>配置「AI 模型 API」。</small>}
        {video && <div ref={advice ? undefined : result}>
          <Preview key={local ? 'local' : 'remote'} video={video} local={local} />
        </div>}
        {video?.status === 'unavailable' && !video.warning && <div className="fr-local">
          <small>也可选择本机有权访问的同一视频。仅向影视墙发送首尾共最多 8 MB 的样本，小文件可能完整发送。</small>
          <label>{action === 'sample' ? '正在核对样本…' : '选择本机视频'}
            <input disabled={loading || !!confirm} type="file" accept="video/*,.mkv,.ts,.m2ts,.avi,.webm"
              onChange={event => {
                const file = event.target.files?.[0]
                event.target.value = ''
                if (file) void perform('sample', file)
              }} />
          </label>
        </div>}
        {advice && <div role="status" ref={result} className="fr-file">
          <span>AI 建议 · {opinion[advice.status]}</span>
          {advice.reasons.length > 0 && <small>{advice.reasons.join('，')}</small>}
          <small>建议仅供参考，请自行确认。</small>
        </div>}
        {confirm ? <div className="fr-confirm" ref={prompt} tabIndex={-1}>
          {confirm === 'identify' ? <span>仅本次将脱敏后的片名、原片名、年份季集、分享描述、文件名及匹配和技术信息发给你配置的 AI。文件名和描述仍可能含有私人信息，请先检查。不会发送视频或画面，可能产生模型费用。</span>
            : confirm === 'save' ? <span>我确认 <bdi>{current.name}</bdi> 是《{target}》且有权保存。仅将这个文件转存至{current.provider} <bdi>{current.destination}</bdi>，不会开启持续转存。</span>
            : <span>全家在这条订阅中将忽略此分享下的所有文件 24 小时。已有的网盘文件不会被删除。</span>}
          {confirm === 'save' && <>
            {current.duplicate && <label><input type="checkbox" checked={duplicate}
              onChange={event => allowDuplicate(event.target.checked)} /> 已检查库存，仍要额外保存一份</label>}
            <label className="fd-alias">记住该片的别名（选填）
              <input value={alias} maxLength={64} placeholder="仅填写别名，不填链接或提取码" onChange={e => setAlias(e.target.value)} />
              <small>填写后将用于 PanSou 补搜，结果仍需核对。</small>
            </label>
          </>}
          <div className="fr-actions">
            <Button variant="soft" radius="full" color="gray" disabled={loading} onClick={() => ask(undefined)}>返回核对</Button>
            <Button radius="full" disabled={loading || confirm === 'save' && (!allowed || !!current.duplicate && !duplicate)} onClick={() => void perform(confirm)}>
              {confirm === 'identify' ? '仅本次同意并识别' : confirm === 'save' ? '确认转存这一个文件' : '确认忽略 24 小时'}
            </Button>
          </div>
        </div> : <div className="fr-actions fr-decide">
          <Button radius="full" variant="soft" color="gray" disabled={loading} onClick={() => ask('dismiss')}>
            {action === 'dismiss' && <Spinner />}忽略这条分享 24 小时</Button>
          {allowed && <Button radius="full" disabled={loading} onClick={() => ask('save')}>
            {action === 'save' ? <Spinner /> : <CloudDownload size={16} />}转存这一个</Button>}
        </div>}
      </>}
      {error && <span role="alert" className="fr-alert">{error}</span>}
      {message && <span role="status" className="fr-ok"><Check size={16} /> {message}</span>}
      {(message || !current && !loading) && <Button radius="full" onClick={() => change(false)}>返回订阅</Button>}
    </Dialog.Content>
  </Dialog.Root>
}
