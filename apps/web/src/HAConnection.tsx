import { useState, type FormEvent } from 'react'
import { ArrowRight, Check, CircleAlert, Eye, EyeOff, LoaderCircle, RefreshCw, ShieldCheck, Unlink } from 'lucide-react'
import { Alert } from './Auth'
import type { Binding } from './devices'
import { ha, type Credentials, type HAState } from './ha'

export function BindingChanges({ reviewed, current }: { reviewed: Binding[]; current: Binding[] }) {
  // A move changes the binding ID. Only compare targets within the same HA configuration.
  const key = (item: Binding) => item.kind + ':' + item.target_id
  const previous = new Map(reviewed.map(item => [key(item), item]))
  const changes = []
  for (const item of current) {
    const before = previous.get(key(item))
    previous.delete(key(item))
    if (before?.id === item.id) continue
    const change = !before ? '新增' : before.room_id === item.room_id ? '重新绑定' : '移自' + before.room_name
    changes.push(<li key={item.id}>{change} · {item.name} → {item.room_name}</li>)
  }
  for (const item of previous.values()) {
    changes.push(<li key={item.id}>已解除 · {item.name} · {item.room_name}</li>)
  }
  return changes.length ? <ul className="ha-changes" aria-label="绑定变化" tabIndex={0}>{changes}</ul> : null
}

export function BindingImpact({ bindings }: { bindings: Binding[] }) {
  if (!bindings.length) return <p className="ha-description">当前没有房间绑定。</p>
  return <section className="ha-impact" aria-label="受影响的绑定">
    <strong>将解除 {bindings.length} 个房间绑定</strong>
    <ul tabIndex={0}>{bindings.map(item => <li key={item.id}>
      <span>{item.name}</span><span>{item.room_name}</span>
    </li>)}</ul>
    <p>对应的 3D 灯具也会解除关联。房间、户型和成员权限都会保留。</p>
  </section>
}

export function ConnectForm({ current, replacing, bindings, busy, run, connect, change, error, clearError, installation }: {
  installation?: HAState['installation']
  current: string | null
  replacing: boolean
  bindings?: Binding[]
  busy: string | null
  run: (action: 'test' | 'connect', task: () => Promise<void>) => Promise<void>
  connect: (data: Credentials, replacement?: string[]) => Promise<void>
  change: (panel: 'settings' | 'replace' | 'disconnect') => void
  error: string
  clearError: () => void
}) {
  const renewing = !!current && !replacing
  const [url, setUrl] = useState(renewing ? current : '')
  const [token, setToken] = useState('')
  const [visible, setVisible] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [result, setResult] = useState('')
  const [invalid, setInvalid] = useState('')

  function invalidate() {
    setConfirmed(false)
    setResult('')
    setInvalid('')
    clearError()
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = { url: url.trim(), token: token.trim() }
    if (!data.url || !data.token) return setInvalid('请填写实例地址和长期访问令牌')
    setVisible(false)
    const save = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'save'
    if (save) {
      const reviewed = replacing ? bindings?.map(item => item.id) : undefined
      if (!result || (replacing && (!confirmed || !reviewed))) return
      // A failed save requires a new test and, for replacement, fresh consent.
      invalidate()
      void run('connect', () => connect(data, reviewed))
    } else {
      invalidate()
      void run('test', async () => {
        const check = await ha.test(data)
        setResult('连接正常，发现 ' + check.device_count + ' 台设备、' + check.entity_count + ' 个实体。尚未保存。')
      })
    }
  }

  return <form className="ha-form" onSubmit={submit} autoComplete="off">
    {!current && <>
      <ol className="ha-steps" aria-label="接入进度">
        {['测试连接', '同步设备', '确认房间'].map((step, index) =>
          <li key={step} aria-current={index === Number(!!result || busy === 'connect') ? 'step' : undefined}>
            <span>{index === 0 && result ? <Check size={14} /> : index + 1}</span>{step}
          </li>)}
      </ol>
      <h2>连接 Home Assistant</h2>
      {installation && <p className="ha-description">{installation === 'bundled'
        ? '本机随装了 HA。请先完成 HA 的首次设置，由安装方开放家庭网络访问，再填写手机可以访问的地址。'
        : installation === 'existing' ? '请填写你家原有 HA 的地址和令牌。原实例的升级和备份仍由你管理。'
        : '安装时已跳过 HA。你可以先使用房间管理，准备好 HA 后再回来连接。'}</p>}
    </>}
    <p className="ha-description">{renewing ?
      '更新原实例的令牌会保留房间绑定和 3D 灯具关联。如果已重装或换了主机，即使地址相同，也请选择“更换实例”。' :
      replacing ? '当前连接为 ' + current + '。请填写新实例的地址和令牌，测试期间原连接继续使用。' :
      '先测试连接，再把设备分到房间。全程无需填写实体 ID。'}</p>
    <fieldset disabled={!!busy}>
      <div className="field">
        <label htmlFor="ha-origin">实例地址</label>
        <input id="ha-origin" type="url" readOnly={renewing} value={url} placeholder="http://homeassistant.local:8123"
          aria-describedby={renewing ? undefined : 'ha-origin-help'} autoCapitalize="none" required maxLength={512}
          spellCheck={false} onChange={e => {
            setUrl(e.target.value)
            setToken('')
            setVisible(false)
            invalidate()
          }} />
        {!renewing && <span className="ha-hint" id="ha-origin-help">
          复制家里打开 Home Assistant 的地址，保留到端口号，例如 http://192.168.1.20:8123。不要带后面的页面路径。
        </span>}
      </div>
      <div className="field">
        <label htmlFor="ha-token">长期访问令牌</label>
        <div className="password-input">
          <input id="ha-token" type={visible ? 'text' : 'password'} value={token} spellCheck={false} required
            aria-describedby="ha-token-help" maxLength={4096} placeholder={current ? '粘贴新令牌' : '粘贴你的令牌'}
            autoComplete="off" autoCapitalize="none" onChange={e => { setToken(e.target.value); invalidate() }} />
          <button type="button" className="icon-button" aria-label={visible ? '隐藏令牌' : '显示令牌'}
            onClick={() => setVisible(!visible)}>{visible ? <EyeOff /> : <Eye />}</button>
        </div>
        <span className="ha-hint" id="ha-token-help">在 Home Assistant 打开「个人资料 → 安全 → 长期访问令牌」，创建并复制令牌。</span>
      </div>
    </fieldset>
    {url.trim().toLowerCase().startsWith('http:') && <p className="ha-warning">
      <CircleAlert size={16} />HTTP 会明文传输令牌。仅在可信网络使用，建议使用 HTTPS。</p>}
    <Alert message={invalid || error} />
    {result && <p className="ha-result" role="status"><Check size={16} />{result}</p>}
    {replacing && bindings && <>
      <BindingImpact bindings={bindings} />
      {result && <label className="enable-account replace-bindings">
        <input type="checkbox" checked={confirmed} disabled={!!busy} onChange={e => setConfirmed(e.target.checked)} />
        我确认更换实例{bindings.length > 0 && '并解除以上绑定'}
      </label>}
    </>}
    <div className="actions">
      {replacing && <button className="secondary" type="button" disabled={!!busy} onClick={() => change('settings')}>取消</button>}
      {result || busy === 'connect' ?
        <button key="save" className={replacing ? 'danger' : 'primary'} type="submit" value="save"
          disabled={!!busy || (replacing && (!confirmed || !bindings))}>
          {busy === 'connect' ? <><LoaderCircle className="rotating" size={17} />正在同步…</> :
            replacing ? '确认更换' : renewing ? '保存并同步' : '连接并同步'}
        </button> :
        <button key="test" className="primary" type="submit" value="test" disabled={!!busy}>
          {busy === 'test' ? <><LoaderCircle className="rotating" />测试中…</> : <>测试连接<ArrowRight /></>}
        </button>}
    </div>
    {renewing && <>
      <div className="ha-manage">
        <button type="button" disabled={!!busy || !bindings} onClick={() => change('replace')}><RefreshCw size={16} />更换实例</button>
        <button className="disconnect" type="button" disabled={!!busy || !bindings} onClick={() => change('disconnect')}>
          <Unlink size={16} />断开连接</button>
      </div>
      {!bindings && <p className="ha-hint">请先关闭设置并重新加载房间绑定，再更换实例或断开连接。</p>}
    </>}
    {!current && <p className="local-note"><ShieldCheck size={16} />仅在确认连接后，令牌才会加密保存在本机</p>}
  </form>
}
