import { useCallback, useEffect, useRef, useState } from 'react'
import { Check, CircleAlert, Copy, HouseWifi, LayoutGrid, Plus, RefreshCw, Settings2, Store, WifiOff } from 'lucide-react'
import { isNativeHome } from './nativeHome'
import { Modal } from './Dialogs'
import { Alert } from './Auth'
import { ApiError } from './http'
import { ha, type Credentials, type HAState } from './ha'
import { BindingChanges, BindingImpact, ConnectForm } from './HAConnection'
import { Inventory, type InventoryScope } from './Inventory'
import { BrandCatalog } from './BrandCatalog'
import { AddDevices } from './AddDevices'
import { pendingJourney, remember } from './onboarding'
import type { Room } from './rooms'
import { BindingEditor, type BindingTarget } from './BindingEditor'
import { devicesApi, type Binding } from './devices'

const labels = {
  unconfigured: '未连接', connected: '已连接', offline: '连接中断', auth_failed: '令牌失效', error: '同步异常',
}
const describe = (err: unknown) => err instanceof ApiError ? err.message : '操作失败，请稍后重试'
const timestamp = (value: string | null) => value
  ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '尚未同步'

type Action = 'test' | 'connect' | 'sync' | 'disconnect' | 'bind'

type DeviceProps = {
  userId: string; rooms: Room[]
  onOpenRoom: (roomId: string) => void; createRoom?: () => void
}

function BrowserLink({ url, close }: { url: string; close: () => void }) {
  const [feedback, setFeedback] = useState('')
  async function copy() {
    try {
      await navigator.clipboard.writeText(url)
      setFeedback('链接已复制')
    } catch {
      setFeedback('请长按上方链接复制。')
    }
  }
  return <Modal title="在浏览器中继续" close={close}>
    <p className="account-note">请核对地址，复制到手机浏览器打开。完成设置后，回到 Home 检查新设备。</p>
    <div className="connect-address">
      <code>{url}</code>
      <button type="button" className="secondary" onClick={() => void copy()}><Copy size={16} />复制链接</button>
      {feedback && <p role="status" className="account-note">{feedback}</p>}
    </div>
  </Modal>
}

export function DeviceCenter(props: DeviceProps) {
  const [link, setLink] = useState('')
  if (!isNativeHome) return <DevicePage {...props} />
  // The bound WebView only accepts the hub origin. Capture the link before
  // the onboarding click saves its step and replaces the original element.
  return <div style={{ display: 'contents' }} onClickCapture={event => {
    const anchor = event.target instanceof Element && event.target.closest('a[target="_blank"]')
    if (!(anchor instanceof HTMLAnchorElement)) return
    event.preventDefault()
    if (['http:', 'https:'].includes(anchor.protocol) && !anchor.username && !anchor.password) setLink(anchor.href)
  }}>
    <DevicePage {...props} />
    {link && <BrowserLink url={link} close={() => setLink('')} />}
  </div>
}

function DevicePage({ onOpenRoom, createRoom, userId, rooms }: DeviceProps) {
  const [add, setAdd] = useState(() => pendingJourney(userId) ? 'resume' : '')
  const [bindings, setBindings] = useState<Binding[]>()
  const [bindingError, setBindingError] = useState('')
  const [target, setTarget] = useState<BindingTarget>()
  const [state, setState] = useState<HAState>()
  const [catalog, setCatalog] = useState<'brands' | 'community'>()
  const [selection, setSelection] = useState<{ version: number; scope: InventoryScope }>()
  const [panel, setPanel] = useState<'settings' | 'replace' | 'disconnect' | null>(null)
  const [busy, setBusy] = useState<Action | null>(null)
  const [error, setError] = useState('')
  const [syncError, setSyncError] = useState('')
  const [conflict, setConflict] = useState<{ version: number; reviewed?: Binding[] }>()
  const [readError, setReadError] = useState('')
  const [notice, setNotice] = useState('')
  const sequence = useRef(0)

  const lostAccess = useCallback((err: unknown) => {
    if (!(err instanceof ApiError) || ![401, 403].includes(err.status)) return false
    setState(undefined)
    setBindings(undefined)
    setAdd('')
    remember(userId)
    setTarget(undefined)
    setCatalog(undefined)
    setSelection(undefined)
    setPanel(null)
    setReadError(describe(err))
    if (err.status === 403) window.dispatchEvent(new Event('session-expired'))
    return true
  }, [userId])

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

  const adding = !!add && !!state
  const leaveAdd = useCallback((changed = false) => {
    remember(userId)
    setAdd('')
    setState(undefined)
    setBindings(undefined)
    setSelection(undefined)
    setNotice(changed ? '连接已变更，请重新选择接入设备' : '')
    window.scrollTo(0, 0)
  }, [userId])

  useEffect(() => {
    if (panel || target || busy || adding) return
    void load()
    const timer = window.setInterval(load, 15000)
    window.addEventListener('focus', load)
    return () => {
      ++sequence.current
      window.clearInterval(timer)
      window.removeEventListener('focus', load)
    }
  }, [load, panel, target, busy, adding])

  useEffect(() => {
    if (!notice) return
    const timeout = window.setTimeout(() => setNotice(''), 2600)
    return () => window.clearTimeout(timeout)
  }, [notice])

  function open(next: typeof panel) {
    setError('')
    setConflict(undefined)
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
      if ((action === 'connect' || action === 'disconnect') && err instanceof ApiError && err.status === 409) {
        // Drop the draft and let the normal foreground read reload both lists.
        setState(undefined)
        setBindings(undefined)
        setPanel(null)
        setConflict({ version: state?.config_version ?? 0, reviewed: bindings })
      } else if (action === 'sync') setSyncError(describe(err))
      else setError(describe(err))
    } finally {
      setBusy(null)
    }
  }

  async function connect(data: Credentials, replacement?: string[]) {
    const renewing = !!state?.url && !replacement
    setState(await ha.connect(data, state?.config_version ?? 0, replacement))
    if (!renewing) {
      setBindings([])
      setBindingError('')
      setSelection(undefined)
    }
    setReadError('')
    open(null)
    setNotice(renewing ? '令牌已更新，房间绑定已保留' : '已连接并同步设备')
    window.scrollTo(0, 0)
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
      } else setNotice(state?.status === 'connected' ? '同步完成' : '已恢复连接，原有绑定已保留')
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
    if (!state || !bindings) return
    void run('disconnect', async () => {
      await ha.disconnect(state.config_version, bindings.map(item => item.id))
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
        expected_entity_id: target.entity,
      })
      setBindings(updated)
      setBindingError('')
      editBinding()
      setNotice(roomId ? '已保存房间绑定' : '已解除绑定')
    })
  }

  const configured = state && state.status !== 'unconfigured'
  const form = <ConnectForm key={panel ?? 'setup'} installation={state?.installation} current={state?.url ?? null} replacing={panel === 'replace'}
    bindings={bindings} busy={busy} run={run} connect={connect} change={open} error={error} clearError={() => setError('')} />
  const stale = state?.status !== 'connected' || !!readError
  if (adding && state) return <AddDevices userId={userId} initial={state} start={add}
    rooms={rooms} createRoom={createRoom} leave={leaveAdd} lostAccess={lostAccess} onOpenRoom={onOpenRoom} />
  if (catalog && state) return <BrandCatalog key={state.config_version} initialView={catalog}
    state={state} stale={stale} busy={!!busy} error={readError || syncError}
    onAdd={start => { setCatalog(undefined); setAdd(start) }}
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
        <button className="secondary" disabled={!!busy} onClick={() => browse('brands')}>
          <LayoutGrid />品牌目录
        </button>
        <button className="primary add-entry" disabled={!!busy} onClick={() => setAdd('choose')}>
          <Plus />添加设备
        </button>
      </div>}
    </div>
    {readError && <div className="offline" role="alert"><WifiOff />{readError}
      <button className="secondary" onClick={() => void load()}>重试</button></div>}
    {conflict && <div className="stale-note" role="alert"><CircleAlert size={18} />
      <div>连接或房间绑定已变更，未保存本次修改。请核对最新清单后重试。
        {conflict.version === state?.config_version && conflict.reviewed && bindings &&
          <BindingChanges reviewed={conflict.reviewed} current={bindings} />}
      </div>
      <button className="secondary" onClick={() => setConflict(undefined)}>知道了</button>
    </div>}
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
      {!panel && !readError && stale && <div className="stale-note ha-retry" role="alert"><CircleAlert size={18} />
        <span>{state.error || '暂时无法获取最新状态。'} 下方保留上次同步的清单，状态可能已过期。
          <strong>{state.status === 'auth_failed' ? '请更新原实例的令牌，房间绑定会保留。' :
            '原有绑定已保留。网络恢复后可以直接重连，无需断开或重新配对。'}</strong>
        </span>
        {state.status === 'auth_failed' ?
          <button className="secondary" disabled={!!busy} onClick={() => open('settings')}>更新令牌</button> :
          <button className="secondary" disabled={!!busy} onClick={() => sync()}>重新连接</button>}
      </div>}
      {bindingError && <div className="stale-note" role="alert"><CircleAlert size={18} />
        <span>房间绑定加载失败。{bindingError}</span>
        <button className="secondary" disabled={!!busy} onClick={() => void load()}>重新加载</button>
      </div>}
      <Inventory key={state.config_version} devices={state.devices} entities={state.entities} stale={stale}
        initialScope={selection?.version === state.config_version ? selection.scope : undefined}
        bindings={bindings} syncing={busy === 'sync'} onEdit={editBinding} onOpenRoom={onOpenRoom}
        createRoom={createRoom} browseBrands={() => browse('brands')} />
      {target && <BindingEditor target={target} stale={stale} close={() => editBinding()}
        busy={!!busy} error={error} save={saveBinding} />}
    </>}
    {(panel === 'settings' || panel === 'replace') &&
      <Modal key={panel} title={panel === 'replace' ? '更换 Home Assistant 实例' : '连接设置'}
        close={() => open(null)} busy={!!busy}>{form}</Modal>}
    {panel === 'disconnect' && <Modal title="断开 Home Assistant 连接" close={() => open(null)} busy={!!busy}>
      <p className="delete-prompt">将清除本机保存的令牌、设备与实体清单及所有房间绑定。房间和成员权限会保留，再次连接需重新绑定设备。Home Assistant 中的设备和令牌不会被删除。</p>
      {bindings && <BindingImpact bindings={bindings} />}
      <Alert message={error} />
      <div className="actions">
        <button className="secondary" disabled={!!busy} onClick={() => open('settings')}>取消</button>
        <button className="danger" disabled={!!busy || !bindings} onClick={disconnect}>{busy ? '正在断开…' : '确认断开'}</button>
      </div>
    </Modal>}
    {notice && <div className="notice" role="status"><Check size={16} />{notice}</div>}
  </main>
}
