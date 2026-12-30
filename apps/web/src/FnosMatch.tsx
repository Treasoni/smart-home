import { useEffect, useRef, useState } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { Check, Search } from 'lucide-react'
import { searchTitles, type Film } from './catalog'
import './fnos-match.css'

export type MatchValue = { title: string; year: string; season: number; episode: number; tmdb?: number }

type Props = {
  initial?: Partial<MatchValue>; label?: string; disabled?: boolean
  onApply: (value: MatchValue) => void; onCancel?: () => void
}

// Kept independent of the storage backend. A lookup is always an explicit action.
export function FnosMatch({ initial, label, disabled, onApply, onCancel }: Props) {
  const [title, setTitle] = useState(initial?.title ?? '')
  const [year, setYear] = useState(initial?.year || '')
  const [tv, setTv] = useState(!!initial?.episode)
  const [season, setSeason] = useState(String(initial?.episode ? initial.season ?? 1 : 1))
  const [episode, setEpisode] = useState(String(initial?.episode || ''))
  const [tmdb, setTmdb] = useState(initial?.tmdb)
  const [choices, setChoices] = useState<Film[]>([])
  const [note, setNote] = useState('')
  const [pending, setPending] = useState(false)
  const active = useRef<AbortController | null>(null)
  useEffect(() => () => active.current?.abort(), [])

  function clear() {
    active.current?.abort()
    setPending(false)
    setNote('')
    setChoices([])
    setTmdb(undefined)
  }

  async function search() {
    clear()
    const controller = active.current = new AbortController()
    setPending(true)
    try {
      const results = await searchTitles(title.trim(), 'all', controller.signal)
      if (controller.signal.aborted) return
      const matches = results.filter(film => /^(movie|tv)-[1-9]\d*$/.test(film.id)).slice(0, 8)
      setChoices(matches)
      if (!matches.length) setNote('没有找到匹配项。可换个片名，或直接手动填写。')
    } catch {
      if (!controller.signal.aborted) setNote('暂时无法查找，请检查 TMDB 设置。仍可手动填写。')
    } finally {
      if (!controller.signal.aborted) setPending(false)
    }
  }

  function pick(film: Film) {
    clear()
    setTitle(film.title)
    setYear(film.year)
    setTv(film.kind === 'tv')
    setTmdb(Number(film.id.split('-')[1]))
  }

  const validDate = !year || /^(18|19|20)\d\d$/.test(year)
  const validPart = !tv || (/^\d{1,2}$/.test(season) && /^\d{1,4}$/.test(episode) && +episode > 0)
  return <fieldset className="fm-match" disabled={disabled}
    onKeyDown={e => { if (e.key === 'Enter' && e.target instanceof HTMLInputElement) e.preventDefault() }}>
    <legend>纠正影片信息</legend>
    {label && <bdi>{label}</bdi>}
    <div className="fm-fields">
      <label>正确片名<input value={title} maxLength={120} placeholder="输入电影或剧集名"
        onChange={e => { clear(); setTitle(e.target.value) }} /></label>
      <Button type="button" radius="full" variant="soft" disabled={!title.trim() || pending} onClick={search}>
        {pending ? <Spinner /> : <Search size={15} />}查找 TMDB</Button>
    </div>
    <small role="status">{note || (tmdb ? '已匹配 TMDB · ' + tmdb : '仅在点查找时向 TMDB 发送上方片名。也可直接填写。')}</small>
    {!!choices.length && <div className="fm-choices">{choices.map(film =>
      <button type="button" key={film.id} onClick={() => pick(film)}>
        {film.poster && <img loading="lazy" alt="" src={film.poster} />}
        <span><strong>{film.title}</strong><small>{[film.kind === 'tv' ? '剧集' : '电影', film.year,
          film.original !== film.title && film.original].filter(Boolean).join(' · ')}</small></span>
      </button>)}</div>}
    <div className="fm-fields">
      <label>类型<select aria-label="类型" value={tv ? 'tv' : 'movie'} onChange={e => { clear(); setTv(e.target.value === 'tv') }}>
        <option value="movie">电影</option><option value="tv">剧集</option>
      </select></label>
      <label>年份<input value={year} inputMode="numeric" maxLength={4} placeholder="选填"
        onChange={e => { clear(); setYear(e.target.value) }} /></label>
      {tv && <>
        <label>季号<input value={season} inputMode="numeric" maxLength={2} onChange={e => setSeason(e.target.value)} /></label>
        <label>集号<input value={episode} inputMode="numeric" maxLength={4} onChange={e => setEpisode(e.target.value)} /></label>
      </>}
    </div>
    {!validDate && <small>请填写四位年份或留空。</small>}
    {!validPart && <small>请填写季号和集号，集号从 1 开始。</small>}
    <div className="fl-row">
      <Button type="button" radius="full" disabled={!title.trim() || !validDate || !validPart || pending}
        onClick={() => onApply({ title: title.trim(), year, season: tv ? +season : 0, episode: tv ? +episode : 0,
          ...(tmdb ? { tmdb } : {}) })}><Check size={16} />应用纠正</Button>
      {onCancel && <Button type="button" variant="soft" radius="full" onClick={onCancel}>取消</Button>}
    </div>
  </fieldset>
}
