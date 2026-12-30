import { useEffect, useState } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { ChevronDown, Cloud, RefreshCw, Search } from 'lucide-react'
import { OnlineResults } from './FnosOnline'
import type { MatchValue } from './FnosMatch'
import './fnos-match.css'

const labels = { baidu: '百度网盘', quark: '夸克网盘', '115': '115 网盘' }
type Title = MatchValue & { id: string; drive: keyof typeof labels; size: number; quality?: string }

function describe(row: Title) {
  const bytes = row.size
  return [labels[row.drive], row.episode && '第 ' + row.season + ' 季 · 第 ' + row.episode + ' 集',
    row.quality?.toUpperCase(), bytes > 0 && (bytes >= 1073741824
      ? (bytes / 1073741824).toFixed(1) + ' GB' : Math.ceil(bytes / 1048576) + ' MB')].filter(Boolean).join(' · ')
}

function Shared({ query }: { query: string }) {
  const [rows, setRows] = useState<Title[]>()
  const [failed, setFailed] = useState(false)
  const [revision, setRevision] = useState(0)
  const [selected, setSelected] = useState('')
  const [search, setSearch] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    void fetch('/api/cinema/local/cloud', {
      cache: 'no-store', credentials: 'same-origin', redirect: 'error', signal: controller.signal,
    }).then(async response => {
      if (!response.ok) throw new Error()
      const data = await response.json()
      if (!Array.isArray(data.items)) throw new Error()
      if (!controller.signal.aborted) setRows(data.items)
    }).catch(() => { if (!controller.signal.aborted) setFailed(true) })
    return () => controller.abort()
  }, [revision])

  const groups = new Map<string, Title[]>()
  for (const row of rows || []) {
    if (!row.title.toLowerCase().includes(query.toLowerCase())) continue
    const key = JSON.stringify([row.tmdb || row.title, row.tmdb ? '' : row.year, !!row.episode])
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push(row)
  }
  const copies = groups.get(selected)
  const first = copies?.[0]
  return <div className="fm-shared">
    <div className="fl-row">
      <span>这里显示已共享的影片信息。查找在线片源时会用片名搜索其他线路。</span>
      <Button variant="soft" radius="full" disabled={!rows && !failed} onClick={() => {
        setFailed(false); setRows(undefined); setSelected(''); setSearch(false); setRevision(v => v + 1)
      }}><RefreshCw size={15} />刷新网盘片库</Button>
    </div>
    {failed ? <p role="alert">暂时无法读取网盘片库，请刷新重试。</p> : !rows ? <Spinner /> :
      !groups.size ? <p>{query ? '网盘片库中没有匹配的影片。' : '管理员还没有共享网盘影片。'}</p> :
        <div className="fl-titles">{[...groups].map(([key, films]) => {
          const item = films[0]
          const episodes = new Set(films.map(f => f.season + '-' + f.episode))
          return <button key={key} aria-expanded={key === selected} onClick={() => {
            setSearch(false); setSelected(key === selected ? '' : key)
          }}>
            <Cloud size={22} /><span><b>{item.title}</b>
              <small>{[item.year, item.episode ? episodes.size + ' 集' : '电影', item.tmdb && 'TMDB ' + item.tmdb,
                ...new Set(films.map(f => labels[f.drive]))].filter(Boolean).join(' · ')}</small>
            </span><ChevronDown size={17} />
          </button>
        })}</div>}
    {first && copies && <div className="fm-versions" key={selected}>
      <div className="fl-row"><strong>{first.title} {first.year}</strong>
        <Button radius="full" variant="soft" onClick={() => setSearch(v => !v)}>
          <Search size={16} />{search ? '收起在线片源' : '查找在线片源'}</Button></div>
      {search && <OnlineResults film={{ title: first.title, year: first.year, kind: first.episode ? 'tv' : 'movie' }} />}
      <ul>{[...copies].sort((a, b) => a.season - b.season || a.episode - b.episode || b.size - a.size)
        .map(row => <li key={row.drive + row.id}>{describe(row)}</li>)}</ul>
    </div>}
  </div>
}

export function DriveShelf({ query }: { query: string }) {
  const [open, setOpen] = useState(false)
  return <details className="fm-shelf" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary><Cloud size={21} />网盘片库<ChevronDown size={17} /></summary>
    {open && <Shared query={query} />}
  </details>
}
