import { useEffect, useEffectEvent, useRef, useState, type ReactNode } from 'react'
import { ArrowRight, CircleAlert, Eye, EyeOff, RotateCw, ShieldCheck } from 'lucide-react'
import { accounts, type Session, type User } from './accounts'
import { ClaimCard } from './ClaimCard'
import { applyTheme, Brand } from './Design'
import { ApiError } from './http'
import { ConnectButton, MobileAccess } from './MobileAccess'

export function Username() {
  return <label className="field">用户名
    <input name="username" required maxLength={32} autoComplete="username" placeholder="请输入用户名"
      autoCapitalize="none" spellCheck={false} />
  </label>
}

export function Password({ label, name, current = false }: { label: string; name: string; current?: boolean }) {
  const [visible, setVisible] = useState(false)
  return <div className="field">
    <label htmlFor={name}>{label}</label>
    <div className="password-input">
      <input type={visible ? 'text' : 'password'} required name={name} id={name}
        minLength={current ? 1 : 10} maxLength={128} placeholder={current ? '请输入密码' : '至少 10 个字符'}
        autoComplete={current ? 'current-password' : 'new-password'} />
      <button className="icon-button" type="button" onClick={() => setVisible(!visible)}
        aria-label={(visible ? '隐藏' : '显示') + label} aria-pressed={visible}>
        {visible ? <EyeOff /> : <Eye />}
      </button>
    </div>
  </div>
}

export function Alert({ message }: { message: string }) {
  return message && <p className="error-text" role="alert"><CircleAlert size={16} />{message}</p>
}

function Login({ setup, box, claim, message, onLogin, refresh }: {
  setup: boolean; box?: boolean; claim?: Session['claim']; message: string; onLogin: (user: User) => void; refresh: () => void
}) {
  const [card, setCard] = useState('')
  const [busy, setBusy] = useState(false)
  const [mobile, setMobile] = useState(false)
  const [error, setError] = useState('')

  async function submit(data: FormData) {
    if (busy) return
    const username = String(data.get('username')).trim()
    const password = String(data.get('password'))
    if (!username) return setError('请输入用户名')
    if (setup && password !== data.get('confirm')) return setError('两次输入的密码不一致')
    setBusy(true)
    setError('')
    try {
      onLogin(await accounts.signIn(setup, username, password, card || undefined))
    } catch (err) {
      setBusy(false)
      if (card && err instanceof ApiError && err.status === 403) setCard('')
      if (setup && err instanceof ApiError && err.status === 409) return refresh()
      setError(err instanceof ApiError ? err.message : '无法登录，请稍后重试')
    }
  }

  if (setup && claim && !card) return <ClaimCard claim={claim} refresh={refresh} message={error}
    accept={code => { setError(''); setCard(code) }} />

  const setupMessage = card ? '创建本地账号后，认领卡自动失效。'
    : box ? '第一个注册成功的账号将成为管理员。请在可信的家庭网络中完成设置。' : '首次使用，先为这个家设置一个本地账号。'
  return <div><form className="login-form" onSubmit={event => {
    event.preventDefault()
    void submit(new FormData(event.currentTarget))
  }}>
    <h1>{setup ? '创建管理员' : '欢迎回家'}</h1>
    <p className="subtitle">{setup ? setupMessage : message || '使用本地账号登录家庭中控。'}</p>
    {card && <button type="button" className="claim-back" disabled={busy} onClick={() => {
      setError(''); setCard('')
    }}><RotateCw size={16} />重新选卡</button>}
    <fieldset className="credentials" disabled={busy}>
      <Username />
      <Password label="密码" name="password" current={!setup} />
      {setup && <Password name="confirm" label="确认密码" />}
    </fieldset>
    <Alert message={error} />
    <button type="submit" className="primary" disabled={busy}>
      {busy ? '正在验证…' : setup ? '创建并进入' : '登录'}<ArrowRight />
    </button>
    <p className="local-note"><ShieldCheck size={16} />账号和房间数据保存在本机</p>
  </form>
    {!claim && ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname) &&
      <ConnectButton open={() => setMobile(true)} login />}
    {mobile && <MobileAccess close={() => setMobile(false)} setup={setup} />}
  </div>
}

export function Auth({ children }: {
  children: (user: User, signOut: (message?: string) => void, remote: boolean) => ReactNode
}) {
  const [session, setSession] = useState<Session>()
  const [message, setMessage] = useState('')
  const [offline, setOffline] = useState(false)
  const [locked, setLocked] = useState(document.hidden)
  const generation = useRef(0)
  const channel = useRef<BroadcastChannel | null>(null)

  async function refresh(checkExpired = false) {
    if (document.hidden) return
    const id = ++generation.current
    try {
      const state = await accounts.session()
      if (id !== generation.current) return
      if (state.user) setMessage('')
      else if (checkExpired) setMessage(previous => previous || '登录已失效，请重新登录。')
      setOffline(false)
      setSession(state)
      setLocked(false)
    } catch {
      if (id !== generation.current) return
      setOffline(true)
      if (checkExpired) setSession(undefined)
    }
  }

  function signOut(reason = '') {
    ++generation.current
    setSession(previous => ({ ...previous, setup_required: false, user: null }))
    setMessage(reason)
    channel.current?.postMessage('changed')
  }

  // A late inventory event must not replace an explicit sign-out reason or
  // race the foreground session check while account data is locked.
  const expired = useEffectEvent(() => {
    if (session?.user && !locked) void refresh(true)
  })

  useEffect(() => {
    try {
      applyTheme(localStorage.getItem('theme') === 'dark')
    } catch { /* Theme storage is optional. */ }
    void refresh()
    // A 401 may belong to an older request from before a change of account.
    const resume = () => void refresh()
    // Keep unsaved forms while hidden, but never reveal them until the session is rechecked.
    const suspend = () => {
      ++generation.current
      setLocked(true)
    }
    const visibility = () => {
      if (document.hidden) suspend()
      else resume()
    }
    const sync = () => {
      setSession(undefined)
      void refresh()
    }
    if ('BroadcastChannel' in window) {
      channel.current = new BroadcastChannel('smart-home-session')
      channel.current.onmessage = sync
    }
    document.addEventListener('visibilitychange', visibility)
    window.addEventListener('pagehide', suspend)
    window.addEventListener('session-expired', expired)
    window.addEventListener('pageshow', resume)
    window.addEventListener('focus', resume)
    return () => {
      channel.current?.close()
      document.removeEventListener('visibilitychange', visibility)
      window.removeEventListener('pagehide', suspend)
      window.removeEventListener('session-expired', expired)
      window.removeEventListener('pageshow', resume)
      window.removeEventListener('focus', resume)
    }
  }, [])

  // Discovery can recover before the old check times out. Supersede it by
  // generation and retry only the session read, never a login or a command.
  useEffect(() => {
    if (session && !offline && !locked) return
    const retry = () => void refresh()
    window.addEventListener('online', retry)
    return () => window.removeEventListener('online', retry)
  }, [session, offline, locked])

  // A member may have no rooms and thus no room event stream. Keep the
  // shortcut in sync with grant changes without replacing an open dialog.
  useEffect(() => {
    if (session?.user?.role !== 'member' || session.user.cinema === undefined) return
    const timer = window.setInterval(() => void refresh(), 5000)
    return () => window.clearInterval(timer)
  }, [session?.user?.role, session?.user?.cinema])

  // Returning from the background during maintenance may unmount the update
  // panel. Keep it unmounted until the server has revalidated the account.
  const reconnect = locked && offline && session?.user?.role === 'admin' && session.user.cinema
  useEffect(() => {
    if (!reconnect) return
    let stopped = false
    async function retry() {
      await refresh()
      if (!stopped) timer = window.setTimeout(retry, 5000)
    }
    let timer = window.setTimeout(retry, 5000)
    return () => {
      stopped = true
      window.clearTimeout(timer)
    }
  }, [reconnect])

  const needsHost = session?.setup_required && !session.box && location.protocol === 'https:' &&
    !['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)
  const title = session?.user ? '' : needsHost ? '等待家庭初始化' : session?.setup_required ? '创建管理员' : '本地登录'
  useEffect(() => { if (title) document.title = title + ' · Smart Home' }, [title])

  if (session?.user && !(locked && offline)) return <div className="app-shell" hidden={locked} inert={locked}>
    {children(session.user, signOut, !!session.remote)}
  </div>
  return <main className="welcome">
    <section className="welcome-panel">
      <div className="welcome-art">
        <Brand />
        <img className="welcome-room" src="/interior.webp" fetchPriority="high" alt="" />
      </div>
      <div className="welcome-body">
        {needsHost ? <div>
          <h1>请先在服务主机上创建管理员</h1>
          <p className="subtitle">在运行中控的电脑上打开本机入口，完成初始设置后再回到这里登录。</p>
          <button className="secondary" onClick={() => void refresh()}><RotateCw />已设置，重新检查</button>
        </div> : session && !session.user ? <Login key={title + (session.claim?.device_id ?? '') + !!session.claim?.issued}
          claim={session.setup_required ? session.claim : undefined} setup={session.setup_required} box={session.box} message={message} refresh={refresh} onLogin={user => {
          ++generation.current
          setMessage('')
          setSession({ ...session, user, setup_required: false })
          setLocked(document.hidden)
          channel.current?.postMessage('changed')
        }} /> : offline ? <div>
          <h2 role="alert">无法连接本地服务</h2>
          <p className="subtitle">{reconnect ? '正在自动重新连接。如遇系统升级，请保持设备通电。' : '请检查中控是否正在运行。'}</p>
          <button className="secondary" onClick={() => void refresh()}><RotateCw />重新连接</button>
        </div> : <p role="status">正在连接本地服务…</p>}
      </div>
    </section>
  </main>
}
