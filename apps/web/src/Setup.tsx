import { useEffect, useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { Button, Spinner, Theme } from '@radix-ui/themes'
import { Aperture, ArrowRight, House, KeyRound, LockKeyhole, LogOut, RefreshCw, ShieldCheck } from 'lucide-react'
import '@radix-ui/themes/styles.css'
import { admin, Alert, Input, RequestError } from './setup-client'
import './setup.css'
import { FnosWizard, type FnosConfig } from './FnosWizard'
import { cinemaPath, hubUrl, isRemoteCinema } from './cinemaRoutes'

type Session = {
  enabled: boolean; claimed: boolean; authenticated: boolean
  box?: boolean; combined?: boolean; home_admin?: boolean
}
const secureEntry = location.protocol === 'https:' || ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)

function SignIn({ session, done }: { session: Session; done: () => void }) {
  const claim = !session.claimed
  const needsCode = claim && !session.box
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(e: FormEvent) {
    e.preventDefault()
    if (busy) return
    if (claim && password !== confirmation) { setError('两次输入的密码不一致，请再检查一下。'); return }
    setBusy(true)
    setError('')
    try {
      if (claim) await admin('claim', needsCode ? { code: code.trim(), password } : { password })
      else await admin('login', { password })
      done()
    } catch (cause) {
      if (claim && cause instanceof RequestError && cause.status === 409) done()
      else setError((cause as Error).message)
    } finally { setBusy(false) }
  }
  return <main className="setup-width welcome">
    <form onSubmit={submit}>
      <div className="kicker">{claim ? <KeyRound size={16} /> : <LockKeyhole size={16} />}
        {claim ? '首次设置' : '影视墙设置'}
      </div>
      <h1>{claim ? '设置家庭影视墙' : '管理员登录'}</h1>
      <p className="intro">{!claim ? '输入管理员密码，继续管理影视墙和观看设置。'
        : needsCode ? '先验证安装者身份，再为家庭影视墙创建管理员密码。'
        : session.combined ? '请设置独立的影视墙管理员密码。家人从中枢进入影视墙时无需输入这个密码。'
        : '第一个成功设置密码的人将成为管理员。请在可信的家庭网络中立即完成设置。'}</p>
      {needsCode && location.protocol === 'https:' &&
        <p className="safety">使用默认证书时，请先核对浏览器中的 SHA-256 证书指纹与安装目录中的 fnos-setup/tls.sha256 一致，再输入配对码。</p>}
      <fieldset disabled={busy}>
        {needsCode && <Input field={{ key: 'pairing', label: '一次性配对码', max: 256, secret: true,
          hint: '打开安装目录里的 fnos-setup/pairing.txt，复制配对码。过期后请刷新页面并重新打开文件。' }}
          value={code} change={setCode} />}
        <Input field={{ key: claim ? 'new-password' : 'admin-password', label: '管理员密码',
          secret: true, min: claim ? 10 : 1, max: 128, example: claim ? '设置 10–128 个字符的密码' : '输入管理员密码' }}
          value={password} change={setPassword} />
        {claim && <Input field={{ key: 'confirm-password', label: '确认管理员密码', secret: true, max: 128,
          example: '再次输入密码' }} value={confirmation} change={setConfirmation} />}
      </fieldset>
      {error && <Alert message={error} />}
      <Button type="submit" className="commit" disabled={busy} radius="full" size="3">
        {busy && <Spinner />}{claim ? '创建管理员' : '登录'}<ArrowRight size={18} />
      </Button>
    </form>
  </main>
}

function Setup() {
  const [session, setSession] = useState<Session>()
  const [fnosConfig, setFnosConfig] = useState<FnosConfig>()
  const [revision, setRevision] = useState(0)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [leaving, setLeaving] = useState(false)

  function reload() {
    window.scrollTo(0, 0)
    setNotice('')
    setFnosConfig(undefined)
    setSession(undefined)
    setError('')
    setRevision(n => n + 1)
  }

  useEffect(() => {
    let live = true
    async function start() {
      try {
        const next = await admin<Session>('session')
        if (secureEntry && next.authenticated) {
          const config = await admin<FnosConfig>('fnos/config')
          if (live) setFnosConfig(config)
        }
        if (live) setSession(next)
      } catch (cause) {
        if (live) setError((cause as Error).message)
      }
    }
    function restored(event: PageTransitionEvent) {
      if (event.persisted) reload()
    }
    window.addEventListener('pageshow', restored)
    void start()
    return () => { live = false; window.removeEventListener('pageshow', restored) }
  }, [revision])

  async function logout() {
    setLeaving(true)
    try {
      await admin('logout', {})
      reload()
    } catch (cause) {
      if (cause instanceof RequestError && cause.status === 401) reload()
      else setNotice((cause as Error).message)
    } finally { setLeaving(false) }
  }
  const welcome = session?.enabled && !fnosConfig
  return <Theme appearance="dark" accentColor="amber" grayColor="sand" radius="large"
    className={'setup' + (welcome ? ' sign-in' : '')}>
    <header className="setup-width">
      <a className="cinema-brand" href={fnosConfig ? cinemaPath('watch') : undefined}><Aperture size={28} />家庭影视墙</a>
      {(session?.combined || isRemoteCinema()) && <a className="back-home" href={hubUrl()} rel="noreferrer"
        aria-label="返回家庭中枢" title="返回家庭中枢"><House size={18} /><span>回到家庭</span></a>}
      {fnosConfig && <button disabled={leaving} onClick={logout}>
        <LogOut size={16} />退出登录
      </button>}
    </header>
    {error ? <main className="setup-status">
      <Alert message={error} /><Button onClick={() => reload()}><RefreshCw size={15} />重新加载</Button>
    </main> : !session ? <main className="setup-status" role="status"><Spinner />正在读取影视墙设置…</main> :
      !session.enabled ? <main className="setup-status">
        <ShieldCheck size={32} /><h1>网页设置尚未启用</h1><p>请联系影视墙管理员。</p>
      </main> : !secureEntry ? <main className="setup-status">
        <ShieldCheck size={32} /><h1>请使用安全管理入口</h1><p>从其他设备管理影视墙时，请打开安装时提供的 HTTPS 地址。</p>
      </main> : session.combined && !session.home_admin ? <main className="setup-status">
        <ShieldCheck size={32} /><h1>请先登录智能家居中枢</h1>
        <p>请用中枢管理员账号登录，点头像，选择「影视墙设置」。家人观看时请在中枢点「影视」。</p>
        <Button asChild radius="full"><a href={hubUrl()}>前往中枢<ArrowRight size={16} /></a></Button>
      </main> : fnosConfig ? <>
        {notice && <div className="setup-width"><Alert message={notice} /></div>}
        <FnosWizard config={fnosConfig} saved={setFnosConfig} reload={() => reload()} />
      </> : <SignIn session={session} done={reload} />}
  </Theme>
}

createRoot(document.getElementById('root')!).render(<Setup />)
