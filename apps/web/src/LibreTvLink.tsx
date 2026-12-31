import { useEffect, useState, type ComponentPropsWithRef } from 'react'

export type LibreTvAddress = string | null | undefined

function destination(raw: string | undefined, filmTitle?: string) {
  if (!raw || !/^https?:\/\//i.test(raw)) return undefined
  try {
    const url = new URL(raw)
    if (url.username || url.password || url.search || url.hash) return undefined
    if (filmTitle) url.searchParams.set('s', filmTitle)
    return url.href
  } catch {
    return undefined
  }
}

export function automaticLibreTvAddress(port?: number | null) {
  if (typeof port !== 'number' || !Number.isInteger(port) || port < 1 || port > 65535) return undefined
  return destination(`https://${window.location.hostname}:${port}/`)
}

export function useLibreTvAddress(): LibreTvAddress {
  const [address, setAddress] = useState<LibreTvAddress>()
  useEffect(() => {
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 8000)
    let active = true
    void fetch('/api/cinema/libretv', {
      cache: 'no-store', credentials: 'same-origin', redirect: 'error', signal: controller.signal,
    }).then(async response => {
      if (!response.ok) throw new Error()
      const { url, port } = await response.json()
      if (typeof url !== 'string' || (url && !destination(url))) throw new Error()
      if (active) setAddress(url || automaticLibreTvAddress(port) || '')
    }).catch(() => { if (active) setAddress(null) }).finally(() => clearTimeout(timeout))
    return () => { active = false; controller.abort(); clearTimeout(timeout) }
  }, [])
  return address
}

export function LibreTvLink({ url, filmTitle, className, children, ...props }: ComponentPropsWithRef<'a'> & {
  url: LibreTvAddress; filmTitle?: string
}) {
  const href = destination(url ?? undefined, filmTitle)
  if (href) return <a {...props} className={className} href={href}
    target="_blank" rel="noopener noreferrer">{children}</a>
  if (url === undefined) return <span className={className} aria-busy="true">在线观影</span>
  return document.documentElement.hasAttribute('data-cinema-lan')
    ? <span className={className}>{url === null ? '在线观影暂不可用' : '在线观影未配置'}</span>
    : <a className={className} href="/setup#online">设置在线观影</a>
}
