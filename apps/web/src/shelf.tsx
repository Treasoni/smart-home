import { useEffect, useState } from 'react'
import { Film as FilmIcon } from 'lucide-react'
import { type Film, searchTitles } from './catalog'

type Section = 'all' | 'movie' | 'tv' | 'saved'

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
    if (!term || section === 'saved') return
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
