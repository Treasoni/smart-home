import { cinemaAsset } from './cinemaRoutes'

export interface Film {
  id: string
  kind: 'movie' | 'tv'
  title: string
  original: string
  year: string
  released?: string
  genres: string[]
  overview: string
  rating: number | null
  poster: string | null
  backdrop: string | null
  trailer?: boolean
  // Only local examples use the contact sheet and simulated availability.
  artwork?: number
  example?: { library?: string; online?: string; drive?: string }
}

export type Feed = { source: 'tmdb' | 'unconfigured' | 'unavailable' | 'collection'; offline?: boolean; items: Film[]; retryAfter?: number }

const examples: Film[] = [
  {
    id: 'sample-tide', kind: 'movie', title: '潮汐邮局', original: 'Tidal Letters',
    year: '2026', genres: ['剧情', '奇幻'], rating: 8.7,
    overview: '离岛的最后一班船开走前，邮递员林遥收到一封来自十年前的信。收件人的地址，指向一座早已熄灯的灯塔。',
    poster: cinemaAsset('tide.webp'), backdrop: cinemaAsset('tide.webp'),
    example: { library: '本地收藏', online: '高清线路', drive: '115 网盘' },
  },
  {
    id: 'sample-orbit', kind: 'tv', title: '回声航线', original: 'Echo Orbit',
    year: '2026', genres: ['科幻', '悬疑'], rating: 8.9,
    overview: '返航前夕，宇航员从冰原深处收到一段求救信号。发出信号的人，正是七天后的自己。',
    poster: null, artwork: 0, backdrop: cinemaAsset('orbit.webp'), example: { online: '高清线路', drive: '夸克网盘' },
  },
  {
    id: 'sample-autumn', kind: 'movie', title: '第七个秋天', original: 'The Seventh Autumn',
    year: '2025', genres: ['爱情', '剧情'], rating: 8.4,
    overview: '老电影院放映最后一场电影的那天，一对久别的恋人在银杏树下重逢。两张过期的票根，藏着一场错过了七年的约会。',
    poster: null, artwork: 1, backdrop: cinemaAsset('autumn.webp'), example: { drive: '115 网盘' },
  },
  {
    id: 'sample-rain', kind: 'tv', title: '夜雨过站', original: 'Last Stop',
    year: '2026', genres: ['悬疑', '犯罪'], rating: 9.1,
    overview: '暴雨让末班车停在一座废弃车站。调查失踪案的警探发现，站台上每个人的车票都印着同一个座位号。',
    poster: null, artwork: 2, backdrop: null, example: { library: '网盘挂载', drive: '阿里云盘' },
  },
  {
    id: 'sample-road', kind: 'movie', title: '落日公路', original: 'Sunset Drive',
    year: '2025', genres: ['冒险', '剧情'], rating: 8.2,
    overview: '姐弟俩开着父亲留下的旧车驶向沙漠，循着一本手写路书，去找一条地图上从未出现的公路。',
    poster: null, artwork: 3, backdrop: null, example: { drive: '百度网盘' },
  },
  {
    id: 'sample-bamboo', kind: 'tv', title: '竹间客', original: 'In the Grove',
    year: '2026', genres: ['武侠', '古装'], rating: 8.6,
    overview: '山间竹林突然多了一家客栈，门前挂着十年前失踪的那把剑。一个过路人决定留下来等剑的主人。',
    poster: null, artwork: 4, backdrop: null, example: { online: '高清线路' },
  },
  {
    id: 'sample-summer', kind: 'movie', title: '夏日慢车', original: 'Slow Summer',
    year: '2025', genres: ['动画', '青春'], rating: 8.8,
    overview: '毕业的夏天，一支即将解散的乐队登上海滨慢车。列车驶过每一座小站，他们就为乘客唱一首歌。',
    poster: null, artwork: 5, backdrop: null, example: {},
  },
]

export async function loadTrending(signal: AbortSignal, period?: 'week'): Promise<Feed> {
  const response = await fetch('/api/cinema/trending' + (period ? '?period=week' : ''), { signal })
  if (response.status === 503) {
    const seconds = Number(response.headers.get('Retry-After'))
    return { ...offlinePreview, retryAfter: Number.isInteger(seconds) && seconds > 0 ? seconds : 0 }
  }
  if (!response.ok) throw new Error('Trending unavailable')
  const data: Feed = await response.json()
  if ((data.source === 'tmdb' || data.source === 'collection') && data.items?.length) return data
  if (data.source === 'unconfigured') return { source: data.source, items: examples }
  throw new Error('Invalid trending response')
}

export const offlinePreview: Feed = { source: 'unavailable', items: examples }

export async function searchTitles(query: string, kind: 'all' | 'movie' | 'tv', signal: AbortSignal) {
  const response = await fetch('/api/cinema/search', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query, kind }), signal,
  })
  if (!response.ok) throw new Error('Search unavailable')
  const data: Feed = await response.json()
  if (data.source !== 'tmdb' || !Array.isArray(data.items)) throw new Error('Invalid search response')
  return data.items
}

// Keep a snapshot so saved titles remain visible when they drop out of the weekly list.
export function readWatchlist(key: string): Film[] {
  try {
    const rows: unknown = JSON.parse(localStorage.getItem(key) ?? '[]')
    if (!Array.isArray(rows)) return []
    if (key === 'cinema.demo.saved.v1') {
      return rows.flatMap(row => examples.filter(film => film.id === row?.id))
    }
    return rows.filter(row => row && typeof row.id === 'string' && typeof row.title === 'string'
      && typeof row.year === 'string' && typeof row.overview === 'string' && !row.example
      && (row.poster === null || typeof row.poster === 'string')
      && (row.backdrop === null || typeof row.backdrop === 'string')
      && typeof row.original === 'string' && Array.isArray(row.genres)
      && row.genres.every((g: unknown) => typeof g === 'string')
      && (row.kind === 'movie' || row.kind === 'tv')
      && (row.rating === null || typeof row.rating === 'number'))
  } catch {
    return []
  }
}
