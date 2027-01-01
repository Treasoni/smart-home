import { roomBatchSize, type RoomInventory } from './devices'

type Devices = Record<string, RoomInventory>
type Frame = {
  type: 'snapshot' | 'update'
  version: number
  rooms: Devices
  removed: string[]
  accessChanged?: boolean
}

type Listener = {
  ids: string[]
  receive: (frame: Frame) => void
  fallback: () => void
}

// The editor may mount a reader per room. Pool them into one same-origin
// subscription so they cannot exhaust the browser's HTTP connection limit.
const listeners = new Set<Listener>()
let source: EventSource | undefined
let timer: number | undefined
let retry = 1000
let ready = false
let pollingPaused = false

export function deviceEventsLive() {
  return ready
}

function close() {
  window.clearTimeout(timer)
  source?.close()
  source = undefined
  ready = false
}

function resumePolling() {
  if (!pollingPaused) return
  pollingPaused = false
  for (const listener of listeners) listener.fallback()
}

function connect() {
  if (!listeners.size || document.hidden) return
  const ids = new Set([...listeners].flatMap(listener => listener.ids))
  if (!window.EventSource || !ids.size || ids.size > roomBatchSize) return resumePolling()
  const query = new URLSearchParams([...ids].sort().map(id => ['room_id', id]))
  const current = source = new EventSource('/api/device-events?' + query)
  let version = 0

  function recover() {
    if (source !== current) return
    close()
    resumePolling()
    timer = window.setTimeout(connect, retry)
    retry = Math.min(retry * 2, 30000)
  }

  function watchdog() {
    if (source !== current) return
    window.clearTimeout(timer)
    timer = window.setTimeout(recover, 20000)
  }

  watchdog()
  current.onerror = recover
  current.addEventListener('heartbeat', () => {
    if (version) watchdog()
  })
  current.addEventListener('expired', () => {
    if (source !== current) return
    close()
    pollingPaused = false
    for (const listener of listeners) listener.fallback()
    window.dispatchEvent(new Event('session-expired'))
  })
  current.onmessage = event => {
    if (source !== current || document.hidden) return
    let frame: Frame
    try {
      frame = JSON.parse(event.data)
    } catch {
      recover()
      return
    }
    if (!frame || !Number.isSafeInteger(frame.version)) return recover()
    if (frame.version <= version) return
    // Never merge a delta across a gap or across two connections.
    if (frame.version !== version + 1 || frame.type !== (version ? 'update' : 'snapshot') ||
        !frame.rooms || !Array.isArray(frame.removed) ||
        !Object.keys(frame.rooms).every(id => ids.has(id)) || !frame.removed.every(id => ids.has(id))) {
      recover()
      return
    }
    version = frame.version
    ready = true
    pollingPaused = true
    retry = 1000
    watchdog()
    for (const listener of listeners) {
      if (frame.type === 'snapshot' || listener.ids.some(id => frame.rooms[id] || frame.removed.includes(id))) {
        listener.receive(frame)
      }
    }
    if (frame.type === 'snapshot' || frame.accessChanged || frame.removed.length) {
      const missing = frame.type === 'snapshot' ? [...ids].filter(id => !frame.rooms[id]) : frame.removed
      window.dispatchEvent(new CustomEvent('room-access-change', { detail: missing }))
    }
  }
}

function regroup() {
  close()
  // Changing the room set is not a failure. Keep unaffected rooms visible
  // while the next snapshot loads, and resume polling only if it fails.
  if (listeners.size) timer = window.setTimeout(connect, 0)
  else {
    retry = 1000
    pollingPaused = false
  }
}

export function subscribeDevices(listener: Listener) {
  listeners.add(listener)
  regroup()
  return () => {
    listeners.delete(listener)
    regroup()
  }
}
