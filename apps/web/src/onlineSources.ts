import { isPublicMedia, isRelay, probeMedia } from './onlineProbe'

export type Stream = { label: string; provider: string; url: string; relay?: string; quality?: number }
export type Track = Stream & {
  id: string
  part?: { series: string; number: number }
  match?: string
}
export type Candidate = { stream: Track; viaRelay?: boolean; height: number; status: 'ready' | 'unknown' | 'failed' }
export type Preference = 0 | 720 | 1080 | 2160

const setting = 'cinema.fnos.online.quality'
export function preference(value?: string): Preference {
  if (!value) {
    try { value = localStorage.getItem(setting) || 'auto' } catch { return 0 }
  }
  return value === '720' || value === '1080' || value === '2160' ? Number(value) as Preference : 0
}

export function storePreference(value: Preference) {
  try { localStorage.setItem(setting, String(value || 'auto')) } catch { /* Use just for this search. */ }
}

export function qualityLabel(height: number) {
  return height === 2160 ? '4K' : height === 4320 ? '8K' : height ? height + 'p' : '画质未知'
}

export function playable(item: Stream) {
  return item && typeof item.label === 'string' && item.label.trim().length > 0 &&
    typeof item.provider === 'string' && item.provider.trim().length > 0 &&
    typeof item.url === 'string' && (isRelay(item.url) || isPublicMedia(item.url))
}

// A search can contain sequels, remakes, extras and multiple seasons. Preserve
// the complete title (including year) and accept only unambiguous part labels.
export function identity(label: string, kind?: 'movie' | 'tv'): Pick<Track, 'part' | 'match'> {
  const i = label.lastIndexOf(' · ')
  if (i <= 0) return {}
  const name = label.slice(0, i).normalize('NFKC').trim().toLowerCase()
  if (!name) return {}
  const text = label.slice(i + 3).normalize('NFKC').trim()
  const part = text.replace(/[\s._-]*(?:[(\[]\s*)?(?:[248]K|(?:4320|2160|1440|1080|720|480|360)p|UHD|FHD|高清|蓝光)(?:\s*[)\]])?$/i, '').trim()
  if (kind !== 'tv' && text && (!part || part === '正片')) return { match: JSON.stringify(['movie', name]) }
  if (kind === 'movie') return {}
  const numbered = part.replace(/第([一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])(?=[季集话])/g,
    (_, value: string) => {
      const digit = (c: string) => '零一二三四五六七八九'.indexOf(c)
      const [tens, units] = value.split('十')
      return '第' + (units === undefined ? digit(tens) : (digit(tens) || 1) * 10 + digit(units))
    })
  const numbers = /^(?:S(\d{1,2})\s*E|第(\d{1,2})季\s*第|第|EP?)?(\d{1,3})(?:集|话)?$/i.exec(numbered)
  if (!numbers || !+numbers[3]) return {}
  const season = numbers[1] ?? numbers[2]
  const series = JSON.stringify([name, season ? +season : null])
  const number = +numbers[3]
  return { part: { series, number }, match: JSON.stringify(['episode', series, number]) }
}

function unique<T>(rows: T[], test: (row: T) => boolean) {
  const found = rows.filter(test)
  if (found.length === 1) return found[0]
}

export function relative(rows: Track[], track: Track, offset: number) {
  const part = track.part
  if (part) return unique(rows, row => row.part?.series === part.series && row.part.number === part.number + offset)
}

export function equivalents(items: Track[], selected: Track) {
  if (!selected.match) return [selected]
  const same = items.filter(row => row.match === selected.match)
  const counts = new Map<string, number>()
  for (const row of same) counts.set(row.provider, (counts.get(row.provider) ?? 0) + 1)
  if (counts.get(selected.provider) !== 1) return [selected]
  const urls = new Set([new URL(selected.url, location.origin).href])
  const choices = [selected]
  for (const row of same) {
    const address = new URL(row.url, location.origin).href
    if (counts.get(row.provider) !== 1 || urls.has(address)) continue
    urls.add(address)
    choices.push(row)
  }
  return choices
}

function tier(height?: number) {
  if (typeof height !== 'number' || !Number.isFinite(height) || height < 144) return 0
  return [4320, 2160, 1440, 1080, 720, 480, 360].find(value => height >= value) || Math.floor(height)
}

export function candidate(stream: Track): Candidate {
  // A manifest can reference many independent hosts. Let the wall check them
  // before the browser loads a variant, audio track or media segment.
  const viaRelay = isRelay(stream.relay) && stream.relay.endsWith('.m3u8')
  return { stream, viaRelay, height: tier(stream.quality), status: 'unknown' }
}

function compare(preferred: Preference) {
  const rank = (row: Candidate) => {
    if (row.status === 'failed') return 4
    if (!preferred || row.height === preferred) return 0
    return row.height > preferred ? 1 : row.height ? 2 : 3
  }
  return (a: Candidate, b: Candidate) =>
    rank(a) - rank(b) || Number(b.status === 'ready') - Number(a.status === 'ready') ||
    (preferred && rank(a) === 1 ? a.height - b.height : b.height - a.height)
}

// Bound work per play, never per series. Late probes stay unknown and can
// still be tried by the player. A manual line never starts a background race.
export async function detect(tracks: Track[], preferred: Preference, signal: AbortSignal) {
  const pool = tracks.map(candidate).sort(compare(preferred)).slice(0, 8)
  const controller = new AbortController()
  const stop = () => controller.abort()
  signal.addEventListener('abort', stop, { once: true })
  const timeout = window.setTimeout(stop, 2600)
  let grace = 0
  let index = 0
  async function worker() {
    while (index < pool.length && !controller.signal.aborted && !signal.aborted) {
      const row = pool[index++]
      let result = await probeMedia(row.viaRelay ? row.stream.relay! : row.stream.url, controller.signal)
      if (result.status === 'failed' && !row.viaRelay && isRelay(row.stream.relay) && !controller.signal.aborted && !signal.aborted) {
        row.viaRelay = true
        result = await probeMedia(row.stream.relay, controller.signal)
      }
      if (controller.signal.aborted || signal.aborted) return
      row.status = result.status
      const levels = result.heights?.map(tier)
      row.height = preferred && levels?.includes(preferred) ? preferred : tier(result.height) || row.height
      // Don't wait for an unresponsive backup when the desired tier is ready.
      if (!grace && row.status === 'ready' && (preferred ? row.height === preferred : row.height >= 2160)) {
        grace = window.setTimeout(stop, 350)
      }
    }
  }
  try {
    await Promise.all(Array.from({ length: Math.min(3, pool.length) }, worker))
    return pool.sort(compare(preferred))
  } finally {
    clearTimeout(timeout)
    clearTimeout(grace)
    signal.removeEventListener('abort', stop)
    stop()
  }
}
