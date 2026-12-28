import type Hls from 'hls.js'

export function playMedia(video: HTMLVideoElement, url: string, failed: () => void, blocked?: () => void,
  preferredHeight = 0, autoplay = true) {
  let active = true
  let hls: Hls | undefined
  const fail = () => { if (active) failed() }
  const start = () => {
    if (!autoplay) return
    // Some mobile browsers require another tap on the native controls.
    void video.play().catch(error => {
      if (!active || error.name === 'AbortError') return
      if (error.name === 'NotAllowedError') blocked?.()
      else fail()
    })
  }
  async function load() {
    const native = video.canPlayType('application/vnd.apple.mpegurl')
    // AirPlay needs the original HLS URL, not the MediaSource blob from Hls.js.
    const airplay = 'webkitShowPlaybackTargetPicker' in video
    if (/\.m3u8$/i.test(new URL(url, location.origin).pathname) && (!native || preferredHeight && !airplay)) {
      const { default: Hls } = await import('hls.js')
      if (!active) return
      if (!Hls.isSupported()) {
        if (!native) return fail()
        video.src = url
        return start()
      }
      hls = new Hls(preferredHeight ? { autoStartLoad: false } : {})
      hls.on(Hls.Events.ERROR, (_, data) => {
        if (data.fatal) { hls?.destroy(); hls = undefined; fail() }
      })
      hls.once(Hls.Events.MANIFEST_PARSED, (_, { levels }) => {
        if (preferredHeight && hls) {
          // Start on the chosen rendition, then let adaptive streaming respond
          // to changing bandwidth. Native HLS manages its own quality.
          const index = levels.findIndex(level => level.height === preferredHeight)
          if (index >= 0) hls.startLevel = index
          hls.startLoad()
        }
        start()
      })
      hls.attachMedia(video)
      hls.loadSource(url)
    } else {
      video.src = url
      start()
    }
  }
  video.addEventListener('error', fail)
  void load().catch(fail)
  return () => {
    active = false
    video.removeEventListener('error', fail)
    hls?.destroy()
    video.pause()
    video.removeAttribute('src')
    video.load()
  }
}
