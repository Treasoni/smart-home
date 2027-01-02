import { isNativeHome } from './nativeHome'

interface InstallPrompt extends Event {
  prompt(): Promise<void>
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>
}

type InstallState = {
  worker: 'checking' | 'ready' | 'unavailable'
  prompt?: InstallPrompt
  installed?: boolean
}

// The browser can offer installation before React or the account dialog loads.
let state: InstallState = { worker: 'checking' }
const listeners = new Set<() => void>()
export const currentInstall = () => state
export function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}
function update(change: Partial<InstallState>) {
  state = { ...state, ...change }
  listeners.forEach(listener => listener())
}

export function claimPrompt(prompt: InstallPrompt) {
  if (state.prompt !== prompt) return false
  update({ prompt: undefined }) // Single-use, including on cancellation.
  return true
}

export function inHomeWindow() {
  return isNativeHome || matchMedia('(display-mode: standalone)').matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true
}

export async function prepareHomeInstall() {
  if (isNativeHome || window.top !== window || !window.isSecureContext || !('serviceWorker' in navigator) ||
      (import.meta.env.DEV && import.meta.env.MODE !== 'e2e')) {
    update({ worker: 'unavailable' })
    return
  }
  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault()
    if (state.worker !== 'unavailable') update({ prompt: event as InstallPrompt })
  })
  window.addEventListener('appinstalled', () => update({ installed: true, prompt: undefined }))

  // The installer's second visit can inspect the page as soon as it loads.
  // Advertise the manifest synchronously, before importing the main bundle.
  const metadata = [
    Object.assign(document.createElement('link'), { rel: 'manifest', href: '/home.webmanifest' }),
    Object.assign(document.createElement('link'), { rel: 'apple-touch-icon', href: '/home-180.png' }),
    ...[['theme-color', '#f8f7f3'], ['mobile-web-app-capable', 'yes'],
      ['apple-mobile-web-app-capable', 'yes'], ['apple-mobile-web-app-title', 'Home']].map(([name, content]) =>
      Object.assign(document.createElement('meta'), { name, content })),
  ]
  document.head.append(...metadata)
  function unavailable() {
    metadata.forEach(item => item.remove())
    update({ worker: 'unavailable', prompt: undefined })
  }
  try {
    const registration = await navigator.serviceWorker.register('/home-sw.js', { scope: '/', updateViaCache: 'none' })
    const installing = registration.installing
    if (!registration.active && installing) {
      installing.addEventListener('statechange', () => {
        if (installing.state === 'redundant' && !registration.active) unavailable()
      })
    }
    await navigator.serviceWorker.ready
    update({ worker: 'ready' })
  } catch {
    // An untrusted certificate or a browser policy may block registration.
    unavailable()
  }
}
