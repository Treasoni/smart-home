import { useEffect, useRef, useState } from 'react'
import { destination, playMedia } from './Playback'

type Phase = 'idle' | 'loading' | 'playing' | 'paused' | 'blocked' | 'ended' | 'error'
type Title = { title: string; label: string; url: string }
type State = { title: string; label: string; phase: Phase; position: number; duration: number }
type Action = ({ action: 'load'; position: number } & Title)
  | { action: 'seek'; position: number } | { action: 'stop' | 'pause' | 'play' }
type Session = { token: string; code: string; expires_in: number }
type Update = { paired: boolean; expires_in: number; commands: (Action & { seq: number })[] }
const idle: State = { phase: 'idle', title: '', label: '', position: 0, duration: 0 }
const seconds = (s: number) => Number.isFinite(s) && s >= 0 && s <= 604800 ? s : 0

async function request<T>(path: string, body: object): Promise<T> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 6000)
  try {
    const result = await fetch('/api/cinema/cast/' + path, {
      method: 'POST', cache: 'no-store', redirect: 'error', signal: controller.signal,
      headers: { 'Content-Type': 'application/json', 'X-Cinema-Action': 'cast' },
      body: JSON.stringify(body),
    })
    if (!result.ok) throw result.status
    return await result.json()
  } finally { clearTimeout(timer) }
}

function detach(token: string) {
  void request('close', { token }).catch(() => { /* The server also expires abandoned rooms. */ })
}

// The receiver owns its video. Pairing and disconnecting never replace the current movie.
export function useReceiver() {
  const video = useRef<HTMLVideoElement>(null)
  const release = useRef<() => void>(() => {})
  const current = useRef(idle)
  const [screen, setScreen] = useState(idle)
  const [dialog, setDialog] = useState(false)
  const [session, setSession] = useState<Session>()
  const [paired, setPaired] = useState(false)
  const [notice, setNotice] = useState('')
  const [left, setLeft] = useState(0)
  const opening = useRef(0)
  const paused = useRef(false)
  const pending = useRef(0)

  function report(changes: Partial<State>) {
    current.current = { ...current.current, ...changes }
    setScreen(current.current)
  }

  function seek(position: number) {
    const el = video.current!
    pending.current = seconds(position)
    if (!el.readyState || !seconds(el.duration)) return
    el.currentTime = Math.min(pending.current, el.duration)
    pending.current = 0
  }

  function load({ title, label, url }: Title, position: number, localCloud = false) {
    release.current()
    report({ ...idle, title, label, phase: 'loading' })
    const el = video.current!
    if (!localCloud && !destination('library', url)?.playable && !destination('online', url)?.playable) {
      report({ phase: 'error' })
      return
    }
    paused.current = false
    pending.current = seconds(position)
    const progress = () => report({ position: seconds(el.currentTime), duration: seconds(el.duration) })
    const metadata = () => {
      if (pending.current) seek(pending.current)
      progress()
    }
    const playing = () => {
      if (paused.current) el.pause()
      else report({ phase: 'playing' })
    }
    const pause = () => {
      if (el.paused && !el.ended && current.current.phase === 'playing') report({ phase: 'paused' })
    }
    const ended = () => report({ phase: 'ended' })
    el.addEventListener('timeupdate', progress)
    el.addEventListener('loadedmetadata', metadata)
    el.addEventListener('playing', playing)
    el.addEventListener('pause', pause)
    el.addEventListener('ended', ended)
    const dispose = playMedia(el, url, () => report({ phase: 'error' }),
      () => report({ phase: paused.current ? 'paused' : 'blocked' }))
    release.current = () => {
      el.removeEventListener('timeupdate', progress)
      el.removeEventListener('loadedmetadata', metadata)
      el.removeEventListener('playing', playing)
      el.removeEventListener('pause', pause)
      el.removeEventListener('ended', ended)
      dispose()
      release.current = () => {}
    }
  }

  // A cloud file is selected on this screen. Never accept cloud URLs from a remote load command.
  function loadCloud(title: string, label: string, id: string) {
    if (!/^[A-Za-z0-9_-]+$/.test(id)) return
    load({ title: title.slice(0, 500), label, url: '/api/cinema/cloud/play/' + id }, 0, true)
  }

  function apply(action: Action) {
    const el = video.current!
    if (action.action === 'load') return load(action, action.position)
    if (current.current.phase === 'idle') return
    if (action.action === 'stop') {
      release.current()
      report(idle)
    } else if (current.current.phase !== 'error') {
      if (action.action === 'seek') seek(action.position)
      if (action.action === 'pause') {
        paused.current = true
        el.pause()
        report({ phase: 'paused' })
      }
      if (action.action === 'play') {
        paused.current = false
        const source = release.current
        void el.play().catch(error => {
          if (source === release.current && error.name !== 'AbortError') {
            report({ phase: error.name === 'NotAllowedError' ? 'blocked' : 'error' })
          }
        })
      }
    }
  }

  function disconnect() {
    opening.current++
    if (session) detach(session.token)
    setSession(undefined)
    setPaired(false)
    setNotice('')
    setDialog(false)
  }

  async function pair() {
    setDialog(true)
    if (paired) return
    const id = ++opening.current
    setNotice('')
    if (session) detach(session.token)
    setSession(undefined)
    try {
      const next = await request<Session>('open', {})
      if (opening.current !== id) return detach(next.token)
      setSession(next)
      setLeft(next.expires_in)
    } catch (cause) {
      if (opening.current === id) setNotice(cause === 429 ? '配对次数过多，请稍后再试' : '无法生成配对码')
    }
  }

  useEffect(() => () => { opening.current++; release.current() }, [])
  useEffect(() => {
    if (!session) return
    const { token } = session
    let active = true
    let timer: number
    let ack = 0
    let connected = false
    // One outstanding poll, with a monotonic acknowledgement for safe retries.
    async function sync() {
      let delay = 900
      try {
        const next = await request<Update>('sync', { token, ack, state: current.current })
        if (!active) return
        setNotice('')
        if (!connected && next.paired) {
          connected = true
          setPaired(true)
          setDialog(false)
        }
        if (!connected) setLeft(next.expires_in)
        for (const cmd of next.commands) {
          if (cmd.seq <= ack) continue
          apply(cmd)
          ack = cmd.seq
          delay = 200
        }
      } catch (cause) {
        if (!active) return
        if (cause === 410) {
          setSession(undefined)
          setPaired(false)
          setNotice(connected ? '手机已断开' : '配对码已失效')
          return
        }
        setNotice('连接中断，正在重试…')
        delay = 2000
      }
      timer = window.setTimeout(sync, delay)
    }
    void sync()
    return () => { active = false; clearTimeout(timer) }
  }, [session])

  return { video, screen, apply, loadCloud, dialog, pair, paired, notice, code: session?.code, left, disconnect,
    dismiss: () => paired ? setDialog(false) : disconnect() }
}
