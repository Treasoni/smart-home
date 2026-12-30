import type Hls from 'hls.js'

type Probe = { status: 'ready' | 'failed' | 'unknown'; height?: number; heights?: number[] }
const timeout = 2200

// Accept only opaque same-origin routes issued for this search, never a URL parameter.
export function isRelay(raw: unknown): raw is string {
  return typeof raw === 'string' && /^\/api\/cinema\/relay\/[a-f0-9]{32}\.(mp4|webm|m3u8|m4v|mov|mkv|ts)$/.test(raw)
}

// Match the server's direct media contract. Check the browser's canonical host
// too, since it expands abbreviated, integer and hexadecimal IP addresses.
export function isPublicMedia(raw: string): boolean {
  if (typeof raw !== 'string' || raw.length > 4096 || !/^https:\/\/[^\s\\#\x00-\x1f\x7f]+$/i.test(raw)) return false
  try {
    const url = new URL(raw)
    const host = url.hostname.replace(/\.$/, '')
    if (url.username || url.password || url.port === '0' || host === location.hostname.replace(/\.$/, '')
        || !/\.(mp4|webm|m3u8|m4v|mov|mkv|ts)$/i.test(url.pathname)) return false
    if (host.startsWith('[')) return /^\[[23][0-9a-f]{3}:/.test(host) && !/^\[(2001:db8|2002):/.test(host)
    if (/^\d+\.\d+\.\d+\.\d+$/.test(host)) {
      const [a, b, c] = host.split('.').map(Number)
      return a > 0 && a < 224 && a !== 10 && a !== 127 && !(a === 100 && b >= 64 && b < 128)
        && !(a === 169 && b === 254) && !(a === 172 && b >= 16 && b < 32)
        && !(a === 192 && (b === 168 || b === 0 && (c === 0 || c === 2)))
        && !(a === 198 && (b === 18 || b === 19 || b === 51 && c === 100))
        && !(a === 203 && b === 0 && c === 113)
    }
    return /^[a-z0-9.-]+\.[a-z][a-z0-9-]*$/.test(host) && !/\.(localhost|local|internal|lan|home|home\.arpa)$/.test(host)
  } catch { return false }
}

// The gateway supplies Referrer-Policy: no-referrer. Never call play(), attach
// a MediaSource or keep signed URLs after the caller cancels a selection.
export function probeMedia(url: string, signal: AbortSignal): Promise<Probe> {
  if (signal.aborted) return Promise.resolve({ status: 'unknown' })
  if (!isRelay(url) && !isPublicMedia(url)) return Promise.resolve({ status: 'failed' })
  return new Promise(resolve => {
    const video = document.createElement('video')
    let hls: Hls | undefined
    let finished = false
    const cancel = () => finish({ status: 'unknown' })
    const timer = window.setTimeout(cancel, timeout)
    signal.addEventListener('abort', cancel, { once: true })
    function finish(result: Probe) {
      if (finished) return
      finished = true
      clearTimeout(timer)
      signal.removeEventListener('abort', cancel)
      video.onloadedmetadata = video.onerror = null
      if (video.hasAttribute('src')) {
        video.removeAttribute('src')
        video.load()
      }
      // Manifest callbacks can run inside an event that still needs the loader.
      if (hls) queueMicrotask(() => hls?.destroy())
      resolve(result)
    }

    function native() {
      video.muted = true
      video.playsInline = true
      video.crossOrigin = 'anonymous'
      video.preload = 'metadata'
      video.onloadedmetadata = () => finish(video.videoHeight > 0
        ? { status: 'ready', height: video.videoHeight } : { status: 'unknown' })
      video.onerror = () => finish({ status: video.error?.code === 1 ? 'unknown' : 'failed' })
      video.src = url
    }
    async function inspect() {
      if (!/\.m3u8$/i.test(new URL(url, location.origin).pathname)) return native()
      // A native player may pick the first rendition without exposing the rest.
      const { default: Hls } = await import('hls.js')
      if (finished) return
      if (!Hls.isSupported()) return video.canPlayType('application/vnd.apple.mpegurl')
        ? native() : finish({ status: 'failed' })
      hls = new Hls({
        autoStartLoad: false, contentSteeringController: undefined, interstitialsController: undefined,
        manifestLoadPolicy: { default: {
          maxTimeToFirstByteMs: timeout, maxLoadTimeMs: timeout, timeoutRetry: null, errorRetry: null,
        } },
      })
      hls.on(Hls.Events.ERROR, (_, data) => {
        if (data.fatal) finish({ status: data.details === Hls.ErrorDetails.MANIFEST_LOAD_TIMEOUT ? 'unknown' : 'failed' })
      })
      hls.once(Hls.Events.MANIFEST_PARSED, (_, { levels }) => {
        // A media playlist has details immediately, a master only lists variants.
        const usable = levels.filter(level => !level.details || level.details.fragments.length > 0)
        if (!usable.length) return finish({ status: 'failed' })
        const heights = [...new Set(usable.map(level => level.height).filter(h => h > 0))].sort((a, b) => a - b)
        finish({ status: 'ready', height: heights.at(-1), heights: heights.length > 1 ? heights : undefined })
      })
      hls.loadSource(url)
    }
    void inspect().catch(cancel)
  })
}
