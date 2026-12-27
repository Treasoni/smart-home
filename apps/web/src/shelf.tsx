import { useEffect, useState } from 'react'
import { Film as FilmIcon } from 'lucide-react'
import { type Film, searchTitles } from './catalog'

type Section = 'all' | 'movie' | 'tv' | 'library' | 'saved'

export function Art({ film, wide = false, lazy = !wide }: { film: Film; wide?: boolean; lazy?: boolean }) {
  const [failed, setFailed] = useState<string>()
  const src = wide ? film.backdrop : film.poster
  if (src && src !== failed) {
    return <img alt="" src={src} className="art" referrerPolicy="no-referrer"
      onError={() => setFailed(src)} loading={lazy ? 'lazy' : 'eager'} />
  }
  if (film.artwork !== undefined) {
    const index = film.artwork
    return <span className="art print" style={{ backgroundPosition:
      (index % 3 * 50) + '% ' + (index < 3 ? '0%' : '100%') }} />
  }
  return <span className="art missing"><FilmIcon size={32} /></span>
}

export function useTitleSearch(term: string, section: Section) {
  const [result, setResult] = useState<{ term: string; section: Section; films: Film[] | null }>()
  useEffect(() => {
    if (!term || section === 'saved' || section === 'library') return
    const controller = new AbortController()
    let active = true
    const timeout = window.setTimeout(() => controller.abort(), 8000)
    const debounce = window.setTimeout(() => {
      searchTitles(term, section, controller.signal)
        .then(films => { if (active) setResult({ term, section, films }) })
        .catch(() => { if (active) setResult({ term, section, films: null }) })
        .finally(() => clearTimeout(timeout))
    }, 450)
    return () => {
      active = false
      controller.abort()
      clearTimeout(timeout)
      clearTimeout(debounce)
    }
  }, [term, section])
  return term && result?.term === term && result.section === section ? result.films : undefined
}

interface LibraryPage {
  status: 'loading' | 'error' | 'found' | 'empty' | 'unconfigured'
  items: Film[]
  total: number
  next: number | null
}

const initialPage: LibraryPage = { status: 'loading', items: [], total: 0, next: null }

export function useLibrary(enabled: boolean, query: string) {
  const term = enabled ? query.trim() : null
  const [page, setPage] = useState({ ...initialPage, term, start: 0 })
  useEffect(() => {
    if (page.term !== term) {
      setPage({ ...initialPage, term, start: 0 })
      return
    }
    if (term === null || page.status !== 'loading') return
    const controller = new AbortController()
    let active = true
    const timeout = window.setTimeout(() => controller.abort(), 8000)
    const debounce = window.setTimeout(async () => {
      try {
        const response = await fetch('/api/cinema/library', {
          method: 'POST', cache: 'no-store', redirect: 'error', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query: term, start: page.start }), signal: controller.signal,
        })
        if (!response.ok) throw new Error()
        const data: LibraryPage = await response.json()
        if (!active) return
        if (data.status === 'unconfigured') {
          setPage({ ...initialPage, term, start: 0, status: 'unconfigured' })
          return
        }
        if (!['found', 'empty'].includes(data.status) || !Array.isArray(data.items) ||
          !data.items.every(film => film.id.startsWith('library-')) ||
          (data.next !== null && (!Number.isInteger(data.next) || data.next <= page.start))) throw new Error()
        const items = [...page.items, ...data.items]
        setPage({ ...page, status: items.length ? 'found' : 'empty', items, total: data.total, next: data.next })
      } catch {
        if (active) setPage({ ...page, status: 'error' })
      } finally {
        clearTimeout(timeout)
      }
    }, term && !page.start ? 350 : 0)
    return () => {
      active = false
      controller.abort()
      clearTimeout(timeout)
      clearTimeout(debounce)
    }
  }, [page, term])

  function more() {
    if (page.term === term && page.next !== null && page.status !== 'loading') {
      setPage({ ...page, start: page.next, status: 'loading' })
    }
  }

  function retry() {
    if (page.term !== term || page.status === 'loading') return
    // Failed pagination retries the same offset. A manual refresh renews tickets from the first page.
    setPage(page.status === 'error' ? { ...page, status: 'loading' } : { ...initialPage, term, start: 0 })
  }

  const { status, items, total, next } = page.term === term ? page : initialPage
  return { status, items, total, next, more, retry }
}
