import { useEffect, useState } from 'react'
import { Copy, Download, RotateCw } from 'lucide-react'
import { accounts, type ConnectInfo, type RemoteAccess } from './accounts'
import { Alert } from './Auth'
import { Modal } from './Dialogs'
import { isNativeHome } from './nativeHome'
import { ApiError } from './http'

const remoteUnavailable: RemoteAccess = {
  status: 'disabled', base_domain: null, prefix: null, url: null, qr: null,
}
const remoteStatus = {
  disabled: '尚未开通',
  activation_required: '待激活',
  activating: '开通中',
  activation_waiting: '等待联网',
  activation_failed: '激活未成功',
  activation_config_error: '配置异常',
  factory_ready: '未登记',
  factory_failed: '预装开通失败',
  revoked: '已撤销',
  unbound: '待绑定',
  online: '在线',
  offline: '连接中断',
}

function ConnectionQr({ image, name, file }: { image: string; name: string; file: string }) {
  return <div className="connect-code">
    <img className="connect-qr" src={image} alt={name} />
    {!isNativeHome && <a className="secondary connect-download" href={image} download={file}><Download size={17} />下载{name}</a>}
  </div>
}

function HomeCard({ card }: { card: NonNullable<ConnectInfo['phone']> }) {
  const [feedback, setFeedback] = useState('')
  async function copy() {
    try {
      await navigator.clipboard.writeText(card.link)
      setFeedback('已复制，在 Home 手机端选择“输入连接码”。')
    } catch {
      setFeedback('请长按连接码复制。')
    }
  }
  return <section className="connect-section" aria-labelledby="home-connect-title">
    <div className="connect-heading">
      <h3 id="home-connect-title">用 Home 手机端连接</h3>
      <span className="connect-status" data-online="true">家庭 Wi-Fi</span>
    </div>
    <p className="account-note">手机连上家里的 Wi-Fi，打开 Home 扫码，再用自己的账号登录。无需安装证书或开通公网。</p>
    <ConnectionQr image={card.qr} name="手机连接卡" file="home-phone.png" />
    <p className="account-note">连接卡只标识这台中枢。启用局域网发现后，换 IP 仍可自动连接。</p>
    <details className="connect-local">
      <summary>无法扫码？使用连接码</summary>
      <div className="connect-address">
        <span>{card.host}</span><code>{card.link}</code>
        <button type="button" className="secondary" onClick={() => void copy()}><Copy size={16} />复制连接码</button>
        {feedback && <p role="status" className="account-note">{feedback}</p>}
      </div>
    </details>
  </section>
}

export function PhoneConnect({ title, close, back, remoteSession }: {
  title: string; close: () => void; back: () => void; remoteSession: boolean
}) {
  const [local, setLocal] = useState<ConnectInfo>()
  const [remote, setRemote] = useState<RemoteAccess>()
  const [code, setCode] = useState('')
  const [prefix, setPrefix] = useState('')
  const [busy, setBusy] = useState(false)
  const [localError, setLocalError] = useState('')
  const [remoteError, setRemoteError] = useState('')
  const [notice, setNotice] = useState('')

  function publish(value: RemoteAccess) {
    setRemote(value)
    setPrefix(value.prefix ?? '')
  }

  async function refresh() {
    setBusy(true)
    setNotice('')
    setRemoteError('')
    setLocalError('')
    try {
      await Promise.all([
        accounts.remoteAccess().then(publish).catch((error: unknown) => {
          if (error instanceof ApiError && error.status === 404) publish(remoteUnavailable)
          else {
            setRemote(previous => previous?.status === 'online' ? { ...previous, status: 'offline' } : previous)
            setRemoteError('暂时无法读取公网状态，请刷新重试。')
          }
        }),
        accounts.connect().then(setLocal).catch((error: unknown) => {
          setLocal(undefined)
          if (error instanceof ApiError && error.status === 404) return
          setLocalError('家庭连接信息暂不可用，请刷新重试。')
        }),
      ])
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => { void refresh() }, [])

  useEffect(() => {
    if (busy || (remote?.status !== 'activating' && remote?.status !== 'activation_waiting')) return
    let cancelled = false
    const timer = window.setTimeout(() => {
      accounts.remoteAccess().then(value => {
        if (!cancelled) publish(value)
      }).catch(() => {
        if (!cancelled) setRemoteError('暂时无法读取开通进度，请刷新状态。')
      })
    }, remote.status === 'activating' ? 2000 : 10000)
    return () => { cancelled = true; window.clearTimeout(timer) }
  }, [remote, busy])

  async function activate() {
    const factory = remote?.status === 'factory_ready'
    if (busy || remoteSession || (!factory && !code.trim())) return
    setBusy(true)
    setRemoteError('')
    setCode('')
    try {
      publish(factory ? await accounts.activateFactory() : await accounts.activate(code.trim()))
    } catch (error) {
      setRemoteError(error instanceof ApiError ? error.message : '提交失败，请刷新状态。')
    } finally {
      setBusy(false)
    }
  }

  async function changeBinding(remove: boolean) {
    if (busy) return
    const value = prefix.trim()
    setRemoteError('')
    setNotice('')
    if (!remove && !/^[a-z0-9][a-z0-9-]{1,30}[a-z0-9]$/.test(value)) {
      setRemoteError('请输入 3–32 位小写字母、数字或连字符，首尾请用字母或数字。')
      return
    }
    if (remote?.prefix) {
      const warning = remoteSession ? '当前页面也会断开，请先记下家庭 Wi-Fi 入口。' : ''
      if (!window.confirm((remove ? '确定停用公网访问？' : '确定更换公网网址？') + '原网址和二维码将失效。' + warning)) return
    }
    setBusy(true)
    try {
      const next = await (remove ? accounts.unbindRemoteAccess() : accounts.bindRemoteAccess(value))
      publish(next)
      setNotice(remove ? '已停用公网访问。' : next.status === 'online' ? '公网网址已绑定。' : '域名已绑定，正在等待公网连接。')
    } catch (error) {
      setRemoteError(error instanceof ApiError && error.status
        ? error.message : '暂时无法确认结果，请刷新状态后重试。')
    } finally {
      setBusy(false)
    }
  }

  async function copyUrl(url: string) {
    try {
      await navigator.clipboard.writeText(url)
      setNotice('已复制公网网址。')
    } catch {
      setNotice('请长按上方网址或选中后复制。')
    }
  }

  const domain = remote?.base_domain
  const url = remote?.url
  const prefixValue = prefix.trim()
  return <Modal title={title} close={close} busy={busy}>
    <div className="connect-panel">
      {local?.phone && !remoteSession && <HomeCard key={local.phone.link} card={local.phone} />}
      <section className="connect-section" aria-labelledby="public-connect-title">
        <div className="connect-heading">
          <h3 id="public-connect-title">公网访问</h3>
          {remote && <span className="connect-status" data-online={remote.status === 'online'} role="status">{remoteStatus[remote.status]}</span>}
        </div>
        {busy && !remote && <p className="account-note" role="status">正在读取连接信息…</p>}
        {remote?.status === 'disabled' && <p className="account-note">公网服务尚未开通。</p>}
        {remote?.status === 'factory_ready' && <>
          <p className="account-note">仅在家中使用无需登记。需要外出访问时，可将本机的预装凭据提交给平台。登记后再选择并绑定域名。</p>
          {!remoteSession && <div className="actions">
            <button type="button" disabled={busy} className="primary" onClick={() => void activate()}>同意并登记本机</button>
          </div>}
        </>}
        {remote?.status === 'activating' && <p className="account-note">正在向平台登记本机，完成后可选择域名。</p>}
        {remote?.status === 'activation_waiting' && <p className="account-note">暂时连不上开通服务，设备会自动重试。家庭 Wi-Fi 入口仍可使用。</p>}
        {remote?.status === 'revoked' && <p className="account-note">公网服务已撤销，请联系安装人员。</p>}
        {(remote?.status === 'factory_failed' || remote?.status === 'activation_config_error') &&
          <p className="account-note">无法自动开通，请联系安装人员检查设备配置。</p>}
        {!remoteSession && (remote?.status === 'activation_required' || remote?.status === 'activation_failed') &&
          <form onSubmit={event => { event.preventDefault(); void activate() }}>
            <fieldset className="connect-edit" disabled={busy}>
              {remote.status === 'activation_failed' && <p role="alert">激活码无效、已使用或已撤销，请核对后再试。</p>}
              <label className="field">自装激活码
                <input type="password" value={code} maxLength={64} autoComplete="off" spellCheck={false}
                  placeholder="粘贴一次性激活码" onChange={event => { setCode(event.target.value); setRemoteError('') }} />
              </label>
              <p className="account-note">仅在家中使用无需激活。点击激活将向平台登记本机，绑定域名后才能从外网访问。</p>
              <div className="actions"><button type="submit" className="primary" disabled={!code.trim()}>激活设备</button></div>
            </fieldset>
          </form>}
        {remote?.status === 'offline' && <p className="account-note">公网连接暂不可用，请连接家庭 Wi-Fi 后使用家庭网址。</p>}
        {url && <div className="connect-address">
          <span>公网网址</span>
          {isNativeHome ? <code>{url}</code> : <a href={url} target="_blank" rel="noopener noreferrer">{url}</a>}
          <button type="button" className="secondary" onClick={() => void copyUrl(url)}><Copy size={16} />复制网址</button>
        </div>}
        {remote?.qr && <ConnectionQr image={remote.qr} name="公网二维码" file="smart-home-public.png" />}
        {domain && remote?.status !== 'disabled' && <form onSubmit={event => {
          event.preventDefault()
          void changeBinding(false)
        }}>
          <fieldset className="connect-edit" disabled={busy}>
            <label className="field">域名前缀
              <input name="prefix" value={prefix} placeholder="例如 myhome" maxLength={32} autoComplete="off"
                autoCapitalize="none" spellCheck={false} aria-describedby="connect-domain-preview"
                onChange={event => { setPrefix(event.target.value); setRemoteError(''); setNotice('') }} />
            </label>
            <p id="connect-domain-preview" className="account-note">{prefixValue
              ? `https://${prefixValue}.${domain}/` : '填写前缀后预览网址，绑定成功后才能使用。'}</p>
            <div className="actions">
              {remote?.prefix && <button type="button" className="secondary" onClick={() => void changeBinding(true)}>停用公网访问</button>}
              <button type="submit" className="primary" disabled={!prefixValue || prefixValue === remote?.prefix}>
                {remote?.prefix ? '更换网址' : '绑定域名'}
              </button>
            </div>
          </fieldset>
        </form>}
        <Alert message={remoteError} />
        {notice && <p className="account-note" role="status">{notice}</p>}
      </section>
      {local && <details className="connect-section connect-local" open={!local.phone && remote?.status !== 'online'}>
        <summary>{local.phone ? '用浏览器打开家庭网址' : '家庭 Wi-Fi 入口'}</summary>
        <div className="connect-local-body">
          <ConnectionQr image={local.qr} name="家庭 Wi-Fi 二维码" file="smart-home-local.png" />
          <p className="account-note">手机连上家庭 Wi-Fi 后扫码打开登录页，再用自己的账号登录。</p>
          <div className="connect-address"><span>家庭网址</span><code>{local.url}</code></div>
          <div className="connect-address"><span>证书 SHA-256 指纹</span><code>{local.fingerprint}</code></div>
          <p className="account-note">首次访问请在浏览器证书详情中核对指纹。若网址打不开，请使用部署机的内网 IP。</p>
        </div>
      </details>}
      <Alert message={localError} />
      <div className="actions">
        <button className="secondary" type="button" disabled={busy} onClick={back}>返回</button>
        <button className="secondary" type="button" disabled={busy} onClick={() => void refresh()}>
          <RotateCw size={16} />刷新状态
        </button>
      </div>
    </div>
  </Modal>
}
