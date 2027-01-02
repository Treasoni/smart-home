import { useCallback, useEffect, useRef, useState } from 'react'
import { Check, Copy, Download, Fingerprint, QrCode, RefreshCw, ShieldCheck, Smartphone, Wifi, WifiOff } from 'lucide-react'
import { Modal } from './Dialogs'
import { ApiError, request } from './http'
import './mobile-access.css'

type Ready = {
  state: 'ready'; mode: 'mac' | 'fixed' | 'box'; url: string; qr: string
  fingerprint: string | null; download: boolean
}
type State = Ready | {
  state: 'checking' | 'local' | 'offline' | 'error' | 'stopped' | 'confirm' | 'failed'
  mode?: string; candidate?: string; challenge?: string
}

const unavailable = {
  checking: ['正在检查连接', '确认地址和证书可用后，这里会自动显示二维码。'],
  local: ['仅限本机使用', '当前服务只允许这台电脑访问。使用预装盒子或 NAS 时，请在中枢的“我的账号 → 手机连接”获取 Home 连接卡。“重新检查”只会刷新状态。'],
  offline: ['未连接家庭网络', '请把中控主机连回家庭 Wi-Fi。恢复后会自动显示新二维码。'],
  error: ['暂时无法连接', '请检查主机上的家庭入口和证书。在验证通过前，旧二维码已停用。'],
  stopped: ['手机入口未运行', '请在 Mac 上打开“家庭中控连接”，并保持 Mac 唤醒。连接恢复后这里会自动更新。'],
  confirm: ['检测到新的网络', '只有在自己信任的家庭网络中，才可以允许手机和平板访问。'],
  failed: ['暂时无法获取地址', '请检查中控主机是否在线。连接恢复后会自动重试。'],
}

export function ConnectButton({ open, login }: { open: () => void; login?: boolean }) {
  useEffect(() => {
    function openLink() {
      if (location.hash !== '#mobile-access') return
      history.replaceState(history.state, '', location.pathname + location.search)
      open()
    }
    openLink()
    window.addEventListener('hashchange', openLink)
    return () => window.removeEventListener('hashchange', openLink)
  }, [open])
  return <button type="button" className={'connect-button' + (login ? ' on-login' : '')} onClick={open}
    aria-haspopup="dialog" aria-label="连接手机和平板" title="连接手机和平板">
    <QrCode size={18} aria-hidden="true" /><span>连接手机{login && '和平板'}</span>
  </button>
}

function isPrivateLink(value: string) {
  try {
    const url = new URL(value)
    return value === url.origin + '/' && url.protocol === 'https:' &&
      /^(?:10\.\d+|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+$/.test(url.hostname)
  } catch {
    return false
  }
}

function Certificate({ card }: { card: Ready }) {
  const [apple, setApple] = useState(true)
  if (!card.fingerprint) return <p className="mobile-tip">
    首次连接请向家庭管理员核对证书。如果浏览器提示证书异常，请暂停登录。
  </p>

  return <section className="mobile-cert">
    <h3><ShieldCheck size={19} />新设备首次连接</h3>
    <p>已信任家庭证书的设备可以直接扫码。新设备请先核对指纹，再安装公开证书。</p>
    <div className="mobile-platforms" role="group" aria-label="设备系统">
      <button type="button" aria-pressed={apple} onClick={() => setApple(true)}>iPhone / iPad</button>
      <button type="button" aria-pressed={!apple} onClick={() => setApple(false)}>Android</button>
    </div>
    <div className="mobile-instructions">
      <p>{card.download
        ? apple ? '用隔空投送或 USB 把证书传给设备。' : '用 USB 或本地文件传输把证书发到设备上。'
        : '请在中控主机上打开“连接手机”，将公开证书传到新设备。'}
        {apple
          ? '在“设置”中安装已下载的描述文件，再到“通用 → 关于本机 → 证书信任设置”开启完整信任。'
          : '在“设置”中搜索“安装证书”，选择“CA 证书”，然后打开收到的文件。各品牌菜单可能不同。'}</p>
      {card.download && <a className="secondary" href={apple ? '/api/mobile-access/ca.cer' : '/api/mobile-access/ca.crt'}
        download={'Smart-Home-CA.' + (apple ? 'cer' : 'crt')}><Download size={17} />下载证书 {apple ? '.cer' : '.crt'}</a>}
    </div>
    <details className="mobile-fingerprint">
      <summary><Fingerprint size={17} />核对家庭证书指纹<span>SHA-256</span></summary>
      <div><p>Smart Home Local CA</p>
        <code>{card.fingerprint.match(/(?:[\dA-F]{2}:){7}[\dA-F]{2}/g)?.map((line, i) =>
          <span key={i}>{line}</span>)}</code>
        <p>信任根证书会影响整台设备。指纹不一致时请停止安装，看到证书警告时不要输入密码。</p>
      </div>
    </details>
  </section>
}

function ConnectionCard({ card, setup }: { card: Ready; setup: boolean }) {
  const [copied, setCopied] = useState<'yes' | 'manual' | ''>('')
  const link = useRef<HTMLElement>(null)
  useEffect(() => {
    if (!copied) return
    const timer = window.setTimeout(() => setCopied(''), 3500)
    return () => window.clearTimeout(timer)
  }, [copied])
  async function copy() {
    try {
      await navigator.clipboard.writeText(card.url)
      setCopied('yes')
    } catch {
      if (link.current) window.getSelection()?.selectAllChildren(link.current)
      setCopied('manual')
    }
  }
  return <>
    <div className="mobile-address">
      <img className="mobile-qr" src={card.qr} alt="家庭中控连接二维码" width="176" height="176" />
      <div>
        <span className="mobile-connected"><Wifi size={16} />{card.mode === 'mac' ? '家庭入口已验证' : '家庭 HTTPS 地址'}</span>
        <h3>用手机或平板扫码</h3>
        <p>{setup ? '请先在这台电脑上创建管理员，再用手机登录。' :
          '连上同一家庭 Wi-Fi，扫码后用中控账号登录。'}</p>
        <code ref={link}>{card.url}</code>
        <button type="button" className="mobile-copy" onClick={() => void copy()}>
          {copied === 'yes' ? <Check size={16} /> : <Copy size={16} />}
          <span aria-live="polite">{copied === 'yes' ? '已复制' : copied === 'manual' ? '请手动复制选中的网址' : '复制网址'}</span>
        </button>
      </div>
    </div>
    <Certificate card={card} />
    <details className="mobile-travel">
      <summary><Smartphone size={17} />换房间或换 Wi-Fi 后怎么办？</summary>
      <p>只要还能访问同一台中控，手机换房间、换接入点或换 IP 都不用重新配对。扫码只打开中控，不改变房间和设备绑定。</p>
      <p>{card.mode === 'mac'
        ? 'Mac 在同一家庭网络中换 IP 时，验证通过后这里会自动换码。旧网址不会跳转，请重新扫码登录。换路由器时，需要在 Mac 上用管理员账号确认新网络。'
        : '如果中控主机换了 IP，请先确认新的家庭入口可用，再扫描当前的二维码。'} 访客 Wi-Fi 可能会阻止设备互连。</p>
    </details>
  </>
}

export function MobileAccess({ close, setup = false }: { close: () => void; setup?: boolean }) {
  const [state, setState] = useState<State>({ state: 'checking' })
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const serial = useRef(0)
  const timer = useRef<number>(undefined)
  const previous = useRef('')
  const [changed, setChanged] = useState(false)
  const refresh = useCallback(async function load(clear = false) {
    const id = ++serial.current
    window.clearTimeout(timer.current)
    if (clear || document.hidden) setState({ state: 'checking' })
    if (document.hidden) return
    try {
      const next = await request<State>('mobile-access', 'GET', undefined, 4500)
      if (id !== serial.current) return
      if (next.state === 'ready') {
        if (!isPrivateLink(next.url) || !next.qr.startsWith('data:image/png;base64,')) throw new Error()
        if (previous.current && previous.current !== next.url) setChanged(true)
        previous.current = next.url
      } else if (!Object.hasOwn(unavailable, next.state)) throw new Error()
      setState(next)
    } catch {
      if (id === serial.current) setState({ state: 'failed' })
    } finally {
      if (id === serial.current && !document.hidden) timer.current = window.setTimeout(() => void load(), 3500)
    }
  }, [])
  useEffect(() => {
    const reset = () => void refresh(true)
    const offline = () => {
      ++serial.current
      window.clearTimeout(timer.current)
      setState({ state: 'failed' })
    }
    void refresh()
    document.addEventListener('visibilitychange', reset)
    window.addEventListener('online', reset)
    window.addEventListener('offline', offline)
    window.addEventListener('pageshow', reset)
    window.addEventListener('pagehide', offline)
    return () => {
      ++serial.current
      window.clearTimeout(timer.current)
      document.removeEventListener('visibilitychange', reset)
      window.removeEventListener('online', reset)
      window.removeEventListener('offline', offline)
      window.removeEventListener('pageshow', reset)
      window.removeEventListener('pagehide', offline)
    }
  }, [refresh])

  async function approve(challenge: string) {
    if (busy) return
    setBusy(true)
    setMessage('')
    const id = ++serial.current
    window.clearTimeout(timer.current)
    try {
      await request('mobile-access/approve', 'POST', { challenge })
      if (id === serial.current) setState({ state: 'checking' })
    } catch (error) {
      if (id === serial.current) setMessage(error instanceof ApiError ? error.message : '请重新检查网络')
    } finally {
      setBusy(false)
      if (id === serial.current) timer.current = window.setTimeout(() => void refresh(), 1500)
    }
  }

  return <Modal title="连接手机和平板" close={close}>
    <div className="mobile-access">
      {state.state === 'ready' ? <>
        {changed && <p className="mobile-change" role="status">家庭地址已更新，请重新扫码。原有账号和房间不变。</p>}
        <ConnectionCard key={state.url} card={state} setup={setup} />
      </> : <section className="mobile-wait" role="status">
        {state.state === 'checking' ? <RefreshCw /> : <WifiOff />}
        <h3>{unavailable[state.state][0]}</h3><p>{unavailable[state.state][1]}</p>
        {state.state === 'stopped' && state.mode === 'mac' && location.protocol === 'http:' &&
          <a href="smart-home-mobile://start" className="secondary">在 Mac 上启动手机入口</a>}
        {state.state === 'confirm' && <>
          {state.candidate && <code>当前 Mac 地址　{state.candidate}</code>}
          {state.challenge ? <button type="button" className="primary" disabled={busy}
            onClick={() => void approve(state.challenge!)}>确认这是家庭网络并开启</button>
            : <p>请先在 Mac 上登录管理员账号，再打开“连接手机”确认。</p>}
          {message && <p role="alert">{message}</p>}
        </>}
      </section>}
      <div className="mobile-footer">
        <span>{state.mode === 'mac' ? 'Mac 换 IP 后自动更新' : '二维码不包含账号和密码'}</span>
        <button type="button" disabled={busy} onClick={() => void refresh(true)}>
          <RefreshCw size={15} />重新检查
        </button>
      </div>
    </div>
  </Modal>
}
