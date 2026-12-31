import { useEffect, useState } from 'react'
import { Copy, Download, RotateCw } from 'lucide-react'
import { accounts, type ConnectInfo, type RemoteAccess } from './accounts'
import { Alert } from './Auth'
import { Modal } from './Dialogs'
import { ApiError } from './http'

const remoteUnavailable: RemoteAccess = {
  status: 'disabled', base_domain: null, prefix: null, url: null, qr: null,
}
const remoteStatus = {
  disabled: '尚未开通',
  unbound: '待绑定',
  online: '在线',
  offline: '连接中断',
}

function ConnectionQr({ image, name, file }: { image: string; name: string; file: string }) {
  return <div className="connect-code">
    <img className="connect-qr" src={image} alt={name} />
    <a className="secondary connect-download" href={image} download={file}><Download size={17} />下载{name}</a>
  </div>
}

export function PhoneConnect({ title, close, back, remoteSession }: {
  title: string; close: () => void; back: () => void; remoteSession: boolean
}) {
  const [local, setLocal] = useState<ConnectInfo>()
  const [remote, setRemote] = useState<RemoteAccess>()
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
          if (error instanceof ApiError && error.status === 404) setLocal(undefined)
          else setLocalError('家庭连接信息暂不可用，请刷新重试。')
        }),
      ])
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => { void refresh() }, [])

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
      <section className="connect-section" aria-labelledby="public-connect-title">
        <div className="connect-heading">
          <h3 id="public-connect-title">公网访问</h3>
          {remote && <span className="connect-status" data-online={remote.status === 'online'} role="status">{remoteStatus[remote.status]}</span>}
        </div>
        {busy && !remote && <p className="account-note" role="status">正在读取连接信息…</p>}
        {remote?.status === 'disabled' && <p className="account-note">公网服务尚未开通。</p>}
        {remote?.status === 'offline' && <p className="account-note">公网连接暂不可用，请连接家庭 Wi-Fi 后使用家庭网址。</p>}
        {url && <div className="connect-address">
          <span>公网网址</span>
          <a href={url} target="_blank" rel="noopener noreferrer">{url}</a>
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
            <p id="connect-domain-preview" className="account-note">https://{prefixValue || 'myhome'}.{domain}/</p>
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
      {local && <details className="connect-section connect-local" open={remote?.status !== 'online'}>
        <summary>家庭 Wi-Fi 入口</summary>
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
