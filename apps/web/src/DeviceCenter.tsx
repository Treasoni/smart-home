import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { Check, CircleAlert, Eye, EyeOff, HouseWifi, LayoutGrid, Link2, LoaderCircle, RefreshCw, Settings2,
  ShieldCheck, Store, Unlink, WifiOff } from 'lucide-react'
import { Modal } from './Dialogs'
import { Alert } from './Auth'
import { ApiError } from './http'
import { ha, type HAState } from './ha'
import { Inventory, type InventoryScope } from './Inventory'
import { BrandCatalog } from './BrandCatalog'
import { BindingEditor, type BindingTarget } from './BindingEditor'
import { devicesApi, type Binding } from './devices'

const labels = {
  unconfigured: '未连接', connected: '已连接', offline: '连接中断', auth_failed: '令牌失效', error: '同步异常',
}
const describe = (err: unknown) => err instanceof ApiError ? err.message : '操作失败，请稍后重试'
const timestamp = (value: string | null) => value
  ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '尚未同步'

type Action = 'test' | 'connect' | 'sync' | 'disconnect' | 'bind'

function ConnectForm({ initial, hasBindings, busy, run, connect, disconnect, error }: {
  initial?: string; hasBindings: boolean; busy: Action | null; run: (action: Action, task: () => Promise<void>) => Promise<void>
  connect: (data: { url: string; token: string }) => Promise<void>
  disconnect: () => void; error: string
}) {
  const [url, setUrl] = useState(initial ?? '')
  const [token, setToken] = useState('')
  const [visible, setVisible] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [result, setResult] = useState('')
  const [invalid, setInvalid] = useState('')

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const test = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'test'
    const data = { url: url.trim(), token: token.trim() }
    setResult('')
    setInvalid('')
    if (!data.url || !data.token) return setInvalid('请填写实例地址和长期访问令牌')
    setVisible(false)
    if (!test && initial && hasBindings && !confirmed) return setInvalid('请先确认清除原有绑定')
    void run(test ? 'test' : 'connect', async () => {
      if (test) {
        const check = await ha.test(data)
        setResult('连接正常，发现 ' + check.device_count + ' 台设备、' + check.entity_count + ' 个实体。尚未保存。')
      } else {
        // The parent commits the validated response before closing this form.
        await connect(data)
      }
    })
  }

  return <form className="ha-form" onSubmit={submit} autoComplete="off">
    {!initial && <h2>连接 Home Assistant</h2>}
    <p className="ha-description">{initial ? '保存新地址或令牌会替换设备清单，并清除所有设备与房间的绑定。保存后需重新绑定。'
      : '连接后自动同步设备、实体与状态。绑定后，成员可在获授权的房间中查看设备。'}</p>
    <fieldset disabled={!!busy}>
      <label className="field">实例地址
        <input type="url" value={url} placeholder="http://homeassistant.local:8123" autoCapitalize="none"
          required maxLength={512} spellCheck={false} onChange={e => {
            setConfirmed(false)
            setUrl(e.target.value)
            setVisible(false)
            setToken('')
            setResult('')
            setInvalid('')
          }} />
      </label>
      <div className="field">
        <label htmlFor="ha-token">长期访问令牌</label>
        <div className="password-input">
          <input id="ha-token" type={visible ? 'text' : 'password'} value={token} spellCheck={false} required
            placeholder={initial ? '请粘贴新令牌' : '粘贴你的令牌'} autoComplete="off" autoCapitalize="none"
            onChange={e => { setToken(e.target.value); setResult(''); setInvalid('') }} />
          <button type="button" className="icon-button" aria-label={visible ? '隐藏令牌' : '显示令牌'}
            onClick={() => setVisible(!visible)}>{visible ? <EyeOff /> : <Eye />}</button>
        </div>
        <span className="ha-hint">在 Home Assistant 的「个人资料 → 安全」中创建。</span>
      </div>
    </fieldset>
    {url.trim().toLowerCase().startsWith('http:') && <p className="ha-warning">
      <CircleAlert size={16} />HTTP 会明文传输令牌。仅在可信网络使用，建议使用 HTTPS。</p>}
    {initial && hasBindings && <label className="enable-account replace-bindings">
      <input type="checkbox" checked={confirmed} disabled={!!busy}
        onChange={event => { setConfirmed(event.target.checked); setInvalid('') }} />
      我确认保存新连接后清除原有绑定
    </label>}
    <Alert message={invalid || error} />
    {result && !error && <p className="ha-result" role="status"><Check size={16} />{result}</p>}
    <div className="actions">
      <button className="secondary" type="submit" value="test" disabled={!!busy}>
        {busy === 'test' ? '测试中…' : '测试连接'}
      </button>
      <button className="primary" type="submit" value="connect" disabled={!!busy}>
        {busy === 'connect' ? <LoaderCircle className="rotating" /> : <Link2 />}
        {busy === 'connect' ? '正在连接…' : initial ? '保存并同步' : '连接并同步'}
      </button>
    </div>
    {initial ? <button className="disconnect" type="button" disabled={!!busy} onClick={disconnect}>
      <Unlink size={16} />断开连接</button> :
      <p className="local-note"><ShieldCheck size={16} />令牌加密保存在本机后端</p>}
  </form>
}

export function DeviceCenter({ onOpenRoom }: { onOpenRoom: (roomId: string) => void }) {
  const [bindings, setBindings] = useState<Binding[]>()
  const [bindingError, setBindingError] = useState('')
  const [target, setTarget] = useState<BindingTarget>()
  const [state, setState] = useState<HAState>()
  const [catalog, setCatalog] = useState<'brands' | 'community'>()
  const [selection, setSelection] = useState<{ version: number; scope: InventoryScope }>()
  const [panel, setPanel] = useState<'settings' | 'disconnect' | null>(null)
  const [busy, setBusy] = useState<Action | null>(null)
  const [error, setError] = useState('')
  const [syncError, setSyncError] = useState('')
  const [readError, setReadError] = useState('')
  const [notice, setNotice] = useState('')
  const sequence = useRef(0)

  const lostAccess = useCallback((err: unknown) => {
    if (!(err instanceof ApiError) || ![401, 403].includes(err.status)) return false
    setState(undefined)
    setBindings(undefined)
    setTarget(undefined)
    setCatalog(undefined)
    setSelection(undefined)
    setPanel(null)
    setReadError(describe(err))
    if (err.status === 403) window.dispatchEvent(new Event('session-expired'))
    return true
  }, [])

  const load = useCallback(async () => {
    if (document.hidden) return
    const id = ++sequence.current
    try {
      const data = await ha.read()
      if (id !== sequence.current) return
      setReadError('')
      try {
        const next = data.config_version ? await devicesApi.bindings(data.config_version) : []
        if (id !== sequence.current) return
        setBindings(next)
        setBindingError('')
      } catch (err) {
        if (id !== sequence.current || lostAccess(err)) return
        setBindings(undefined)
        setBindingError(describe(err))
      }
      setState(data)
    } catch (err) {
      if (id === sequence.current && !lostAccess(err)) setReadError(describe(err))
    }
  }, [lostAccess])

  useEffect(() => setSyncError(''), [state?.last_attempt])

  useEffect(() => {
    if (panel || target || busy) return
    void load()
    const timer = window.setInterval(load, 15000)
    window.addEventListener('focus', load)
    return () => {
      ++sequence.current
      window.clearInterval(timer)
      window.removeEventListener('focus', load)
    }
  }, [load, panel, target, busy])

  useEffect(() => {
    if (!notice) return
    const timeout = window.setTimeout(() => setNotice(''), 2600)
    return () => window.clearTimeout(timeout)
  }, [notice])

  function open(next: typeof panel) {
    setError('')
    setPanel(next)
  }

  async function run(action: Action, task: () => Promise<void>) {
    if (busy) return
    ++sequence.current
    setBusy(action)
    setError('')
    setNotice('')
    setSyncError('')
    try {
      await task()
    } catch (err) {
      if (lostAccess(err)) return
      if (action === 'sync') setSyncError(describe(err))
      else setError(describe(err))
    } finally {
      setBusy(null)
    }
  }

  async function connect(data: { url: string; token: string }) {
    setState(await ha.connect(data, state?.config_version ?? 0))
    setBindings([])
    setBindingError('')
    setReadError('')
    open(null)
    setNotice('已连接并同步设备')
  }

  function sync(onSynced?: () => void) {
    void run('sync', async () => {
      const data = await ha.sync()
      if (data.config_version !== state?.config_version) setBindings(undefined)
      setState(data)
      setReadError('')
      if (data.status !== 'connected') return
      if (onSynced) {
        if (data.config_version === state?.config_version) onSynced()
      } else setNotice('同步完成')
    })
  }

  function showInventory(scope?: InventoryScope) {
    setCatalog(undefined)
    setSelection(scope && state ? { version: state.config_version, scope } : undefined)
    window.scrollTo(0, 0)
  }

  function browse(view: 'brands' | 'community') {
    setCatalog(view)
    setSyncError('')
    setNotice('')
    window.scrollTo(0, 0)
  }

  function disconnect() {
    if (!state) return
    void run('disconnect', async () => {
      await ha.disconnect(state.config_version)
      setState(undefined)
      setBindings(undefined)
      setBindingError('')
      open(null)
      setNotice('已断开连接并移除本地清单')
    })
  }

  function editBinding(next?: BindingTarget) {
    setError('')
    setTarget(next)
  }

  function saveBinding(roomId: string | null) {
    if (!target || !state) return
    void run('bind', async () => {
      const updated = await devicesApi.bind({
        kind: target.kind, target_id: target.target_id, previous_id: target.binding?.id ?? null,
        room_id: roomId, config_version: state.config_version,
      })
      setBindings(updated)
      setBindingError('')
      editBinding()
      setNotice(roomId ? '已保存房间绑定' : '已解除绑定')
    })
  }

  const configured = state && state.status !== 'unconfigured'
  const form = <ConnectForm key={state?.config_version} hasBindings={bindings?.length !== 0} initial={state?.url ?? undefined} busy={busy}
    run={run} connect={connect} disconnect={() => open('disconnect')} error={error} />
  const stale = state?.status !== 'connected' || !!readError
  if (catalog && state) return <BrandCatalog key={state.config_version} initialView={catalog}
    state={state} stale={stale} busy={!!busy} error={readError || syncError}
    onSync={sync} onBack={showInventory} clearError={() => setSyncError('')} />
  return <main className="container device-center">
    <div className="device-heading">
      <h1>设备中心</h1>
      {state && <div className="ha-tools">
        {configured && <>
          <button className="secondary" disabled={!!busy} onClick={() => open('settings')}><Settings2 />连接设置</button>
          <button className="secondary" disabled={!!busy} onClick={() => sync()}>
            <RefreshCw className={busy === 'sync' ? 'rotating' : ''} />{busy === 'sync' ? '同步中…' : '立即同步'}
          </button>
        </>}
        <button className="secondary" disabled={!!busy} onClick={() => browse('community')} aria-label="Marketplace 社区集成">
          <Store />社区集成
        </button>
        <button className="primary" disabled={!!busy} onClick={() => browse('brands')}>
          <LayoutGrid />品牌目录
        </button>
      </div>}
    </div>
    {readError && <div className="offline" role="alert"><WifiOff />{readError}
      <button className="secondary" onClick={() => void load()}>重试</button></div>}
    {!state && !readError && <p className="no-results" role="status">正在读取连接状态…</p>}
    {state && !configured && <section className="ha-setup">
      <div className="ha-visual">
        <img src="/spaces/hub.webp" alt="" />
      </div>
      {form}
    </section>}
    {state && configured && <>
      <section className="ha-info" aria-label="当前连接">
        <span className="hub-icon"><HouseWifi size={27} /></span>
        <div className="ha-address">
          <div><strong>Home Assistant</strong>
            <span className={'ha-badge ' + (stale ? 'stale' : '')}>{readError ? '状态未知' : labels[state.status]}</span>
          </div>
          <p>{state.url} {state.version && ' · ' + state.version}</p>
        </div>
        <div className="sync-time"><span>上次同步成功</span><time>{timestamp(state.last_sync)}</time></div>
      </section>
      {syncError && !readError && <div className="stale-note" role="alert">
        <CircleAlert size={18} />手动同步未完成。{syncError}</div>}
      {!panel && stale && <div className="stale-note" role="alert"><CircleAlert size={18} />
        <span>{state.error || '暂时无法获取最新状态。'} 下方保留上次同步的清单，状态可能已过期。</span>
      </div>}
      {bindingError && <div className="stale-note" role="alert"><CircleAlert size={18} />
        <span>房间绑定加载失败。{bindingError}</span>
        <button className="secondary" disabled={!!busy} onClick={() => void load()}>重新加载</button>
      </div>}
      <Inventory key={state.config_version} devices={state.devices} entities={state.entities} stale={stale}
        initialScope={selection?.version === state.config_version ? selection.scope : undefined}
        bindings={bindings} syncing={busy === 'sync'} onEdit={editBinding} onOpenRoom={onOpenRoom} />
      {target && <BindingEditor target={target} stale={stale} close={() => editBinding()}
        busy={!!busy} error={error} save={saveBinding} />}
    </>}
    {panel === 'settings' && <Modal title="连接设置" close={() => open(null)} busy={!!busy}>{form}</Modal>}
    {panel === 'disconnect' && <Modal title="断开 Home Assistant 连接" close={() => open(null)} busy={!!busy}>
      <p className="delete-prompt">将清除本机保存的令牌、设备与实体清单及所有房间绑定。房间和成员权限会保留，再次连接需重新绑定设备。Home Assistant 中的设备和令牌不会被删除。</p>
      <Alert message={error} />
      <div className="actions">
        <button className="secondary" disabled={!!busy} onClick={() => open('settings')}>取消</button>
        <button className="danger" disabled={!!busy} onClick={disconnect}>{busy ? '正在断开…' : '确认断开'}</button>
      </div>
    </Modal>}
    {notice && <div className="notice" role="status"><Check size={16} />{notice}</div>}
  </main>
}
