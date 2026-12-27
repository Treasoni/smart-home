import { useEffect, useState, type FormEvent } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { Check, CircleCheck, Compass, Layers, Plus, Search, Sparkles } from 'lucide-react'
import { Alert, Input } from './setup-client'
import type { Run } from './FnosTransfer'

const kinds = { auto: '自动识别', html: '公开网页', json: 'JSON 接口', plugin: 'PanSou 插件' }
type Draft = { name: string; kind: keyof typeof kinds; url: string; parameter: string; plugin: string }
type Entry = Draft & { id: string; enabled: boolean; status: string }
type Preview = { ticket: string; source: Entry; count: number; examples: string[] }
type Suggestion = Draft & { reason: string; preview?: Preview; error?: string }
export type Discovery = {
  sources: Entry[]; ai: { url: string; model: string; has_key: boolean }; catalog?: string
}
type Controls = { revision: number; run: Run }
type Props = Controls & {
  simple?: boolean; discovery: Discovery; mode: 'manual' | 'demo' | 'pansou' | 'sites'; busy: boolean
  request: <T>(path: string, body: object, receive: (result: T) => void, reject: (message: string) => void) => Promise<boolean>
}

const empty: Draft = { name: '', kind: 'auto', url: '', parameter: '', plugin: '' }
function fields({ name, kind, url, parameter, plugin }: Draft): Draft {
  return {
    name: name.trim(), kind, url: kind === 'plugin' ? '' : url.trim(),
    parameter: kind === 'plugin' ? '' : parameter.trim(), plugin: kind === 'plugin' ? plugin.trim() : '',
  }
}

function Address({ row }: { row: Draft }) {
  return <div className="fs-address">
    {kinds[row.kind]} · <bdi dir="ltr">{row.kind === 'plugin' ? row.plugin : row.url}</bdi>
    {row.parameter && <> · 参数 <bdi>{row.parameter}</bdi></>}
  </div>
}

function Results({ result, run, revision, active }: Controls & { result: Preview; active: boolean }) {
  const [expired, setExpired] = useState(false)
  useEffect(() => {
    const timer = window.setTimeout(() => setExpired(true), 300000)
    return () => clearTimeout(timer)
  }, [])
  const { count, examples, ticket, source } = result
  return <div className="fs-preview" aria-live="polite">
    <strong><CircleCheck size={16} />试搜找到 {count} 条候选</strong>
    <Address row={source} />
    <ul>{examples.map((name, i) => <li key={i}><bdi>{name}</bdi></li>)}</ul>
    {expired ? <p>试搜结果已过期，请重新试搜。</p> : <>
      <p>请核对结果和实际查询地址，5 分钟内可启用。{active ? '后续查找会向来源发送片名。' : '启用后还需在上方选择联网找片方式。'}</p>
      <Button type="button" radius="full" className="commit" disabled={!ticket || !count}
        onClick={async () => {
          const ok = await run('sources/enable', { revision, ticket }, active
            ? '来源已启用' : '来源已启用，请在「找片来源」选择联网方式并保存')
          if (!ok) setExpired(true)
        }}>
        <Check size={16} />启用此来源
      </Button>
    </>}
  </div>
}

export function Assistant({ ai, revision, run, request }: Controls & {
  ai: Discovery['ai']; request: Props['request']
}) {
  const [url, setUrl] = useState(ai.url)
  const [model, setModel] = useState(ai.model)
  const [key, setKey] = useState('')
  const [disable, setDisable] = useState(false)
  const [testing, setTesting] = useState(false)
  const [result, setResult] = useState<{ error?: string }>()
  const retained = ai.has_key && ai.url === url.trim()
  const body = {
    revision, enabled: !disable, url: disable ? '' : url.trim(), model: disable ? '' : model.trim(),
    key: disable ? '' : key.trim(),
  }
  async function test() {
    setResult(undefined)
    setTesting(true)
    await request<{ ok: boolean }>('sources/ai/test', body,
      data => setResult(data.ok === true ? {} : { error: '无法确认连接，请稍后重试。' }),
      error => setResult({ error }))
    setTesting(false)
  }
  function submit(event: FormEvent) {
    event.preventDefault()
    setResult(undefined)
    void run('sources/ai', body, disable ? '已停用个人 AI 并清除设置' : '已保存个人 AI 设置，使用时会尝试连接')
  }
  return <form className="fs-fields" onSubmit={submit} onChange={() => setResult(undefined)}>
    <p>自动找片和新片归档无需 AI。接入 PanSou 或其他来源后，系统会按片名、年份、季集和画质筛选。开启网盘自动转存后，匹配的影片会按片目归档。</p>
    <p>配置模型后可辅助推荐来源和候选。找片时只发送表单结构和候选特征，片名、分享链接、提取码和网盘账号不会发给模型。模型不可用时仍按规则找片。</p>
    <p>「用 AI 整理已有影片」需要模型。单独同意后，模型会收到待整理视频的文件名。</p>
    {!disable && <>
      <Input field={{ key: 'ai-url', label: 'AI 接口地址', max: 1024, example: 'https://example.com/v1/chat/completions',
        hint: '请填写可信服务的完整公网 HTTPS 地址，需兼容 Chat Completions。' }}
        value={url} change={value => { setUrl(value); setKey('') }} />
      <Input field={{ key: 'ai-model', label: '模型名称', max: 80, hint: '填写服务商控制台提供的模型 ID。' }}
        value={model} change={setModel} />
      <Input field={{ key: 'ai-key', label: 'API 密钥', max: 4096, secret: true,
        hint: ai.has_key && !retained ? '服务地址已更改，请重新填写密钥。' : '直接填写密钥，无需 Bearer 前缀。' }}
        value={key} change={setKey} saved={retained} />
      <p>测试会向当前地址发送一次固定样例，不保存设置。测试和后续使用可能产生费用。</p>
    </>}
    {ai.url && <label className="fs-check"><input type="checkbox" checked={disable}
      onChange={event => { setKey(''); setDisable(event.target.checked) }} />停用并清除个人 AI 设置</label>}
    {result && (result.error ? <Alert message={result.error} />
      : <div role="status" className="setup-alert positive"><CircleCheck size={16} />连接成功，模型能按要求返回结果。测试不会保存更改。</div>)}
    <div className="fs-row">
      <Button radius="full" className="commit" type="submit">{disable ? '确认停用个人 AI' : '保存个人 AI'}</Button>
      {!disable && <Button type="button" radius="full" variant="soft" onClick={test}
        disabled={testing || !body.url || !body.model || (!body.key && !retained)}>
        {testing ? <Spinner /> : <Sparkles size={16} />}{testing ? '正在测试…' : '测试连接'}
      </Button>}
    </div>
  </form>
}

export function BackupSources({ discovery, mode, revision, busy, run, request, simple = false }: Props) {
  const [panel, setPanel] = useState<'add' | 'discover' | 'ai' | undefined>(simple ? 'add' : undefined)
  const [draft, setDraft] = useState(empty)
  const [custom, setCustom] = useState(!simple)
  const [title, setTitle] = useState('')
  const [catalog, setCatalog] = useState('')
  const [ai, setAi] = useState(false)
  const [auto, setAuto] = useState(false)
  const [preview, setPreview] = useState<Preview>()
  const [suggestions, setSuggestions] = useState<Suggestion[]>()
  const [error, setError] = useState('')
  const [pending, setPending] = useState('')
  const [removing, setRemoving] = useState('')
  const active = mode === 'sites' || mode === 'pansou'
  const plugin = draft.kind === 'plugin'
  const needsTitle = panel === 'add' || auto
  const available = discovery.sources.filter(row => row.enabled).length

  function clear() {
    setError('')
    setPreview(undefined)
    setSuggestions(undefined)
    setRemoving('')
  }
  function open(section: typeof panel, row?: Entry) {
    clear()
    setPanel(section === panel && !row ? undefined : section)
    setDraft(row ? fields(row) : empty)
    setCustom(!simple || !!row)
    setAuto(false)
  }
  function edit(change: Partial<Draft>) {
    clear()
    setDraft({ ...draft, ...change })
  }
  async function test(row: Draft, index?: number) {
    setPreview(undefined)
    setError('')
    setPending('正在试搜…')
    const update = (change: Partial<Suggestion>) => setSuggestions(rows =>
      rows?.map((item, i) => i === index ? { ...item, ...change } : item))
    if (index !== undefined) update({ preview: undefined, error: '' })
    await request<Preview>('sources/test', { revision, ...fields(row), title: title.trim() },
      result => index === undefined ? setPreview(result) : update({ preview: result }),
      message => index === undefined ? setError(message) : update({ error: message }))
    setPending('')
  }
  async function submit(event: FormEvent) {
    event.preventDefault()
    if (panel === 'add') return test(draft)
    clear()
    setPending(auto ? '正在获取推荐并试搜…' : '正在获取推荐…')
    await request<{ suggestions: Suggestion[] }>('sources/discover',
      { revision, title: title.trim(), catalog: catalog.trim(), ai, auto_test: auto },
      result => setSuggestions(result.suggestions), setError)
    setPending('')
  }

  return <section className="fs-box fs-discovery" aria-label="补充来源">
    {!simple && <div className="fs-row">
      <h2><Layers size={19} />补充来源</h2>
      <span className="fs-badge">{available ? '已启用 ' + available + ' 个' : '尚未启用'}</span>
    </div>}
    <p className="safety">{mode === 'pansou' ? 'PanSou 未命中时，会用已启用的来源补搜。' : mode === 'sites'
      ? (available ? '家庭找片会查询下方已启用的网站。' : '当前没有可查询的网站，请先试搜并启用。')
      : simple ? '保存 PanSou 后，会用已启用的网站补搜。也可只查这些网站。'
      : '当前不会自动联网找片。启用网站后，请在上方选择「仅用已启用网站」或保存 PanSou。'}</p>
    <fieldset disabled={busy} aria-label="来源管理">
      {discovery.sources.map(row => <div className="fs-source" key={row.id}>
        <div className="fs-row"><strong><bdi>{row.name}</bdi></strong>
          <span data-enabled={row.enabled}>{row.enabled ? '已启用' : '已停用'}</span></div>
        <Address row={row} />
        {row.status && <p>{row.status}</p>}
        <div className="fs-row">
          {removing === row.id ? <>
            <Button type="button" radius="full" variant="soft" color="gray" onClick={() => setRemoving('')}>取消</Button>
            <Button type="button" radius="full" variant="soft" color="red"
              onClick={() => void run('sources/change', { revision, id: row.id, action: 'remove' }, '已移除来源')}>确认移除</Button>
          </> : <>
            {row.enabled ? <Button type="button" radius="full" variant="soft" color="gray"
              onClick={() => void run('sources/change', { revision, id: row.id, action: 'disable' }, '已停用来源')}>停用</Button>
              : <Button type="button" radius="full" variant="soft" onClick={() => open('add', row)}>重新试搜</Button>}
            <Button type="button" radius="full" color="gray" variant="soft" onClick={() => setRemoving(row.id)}>移除</Button>
          </>}
        </div>
      </div>)}
      {simple && !active && discovery.sources.some(row => row.enabled && row.kind !== 'plugin') &&
        <Button type="button" radius="full" className="commit"
          onClick={() => void run('search', { revision, mode: 'sites' }, '已设置仅用网站找片')}>仅用已启用网站找片</Button>}
      {!simple && <div className="fs-drive-tabs">
        <button type="button" aria-expanded={panel === 'add'} onClick={() => open('add')}><Plus size={17} />添加网站</button>
        <button type="button" aria-expanded={panel === 'discover'} onClick={() => open('discover')}><Compass size={17} />找推荐</button>
        <button type="button" aria-expanded={panel === 'ai'} onClick={() => open('ai')}><Sparkles size={17} />个人 AI</button>
      </div>}
      {panel === 'ai' && <Assistant revision={revision} run={run} request={request} ai={discovery.ai} />}
      {(panel === 'add' || panel === 'discover') && <form className="fs-fields" onSubmit={submit}>
        <p>仅使用获授权的公开来源。试搜会向所选来源发送测试片名，启用后可用于家庭找片。</p>
        {panel === 'add' ? <>
          {simple && !custom && <button type="button" className="fw-text" onClick={() => setCustom(true)}>指定来源类型或搜索参数</button>}
          {custom && <label>来源类型<select aria-label="来源类型" value={draft.kind}
            onChange={e => edit({ ...empty, kind: e.target.value as Draft['kind'], name: draft.name })}>
            {Object.entries(kinds).map(([id, label]) => <option key={id} value={id} disabled={id === 'plugin' && mode !== 'pansou'}>{label}</option>)}
          </select></label>}
          {!simple && mode !== 'pansou' && <p>要添加插件，请先保存 PanSou 服务。</p>}
          {plugin ? <Input field={{ key: 'source-plugin', label: '插件名', max: 48, hint: '填写自管 PanSou 已有的插件标识。' }}
            value={draft.plugin} change={value => edit({ plugin: value })} /> : <>
            <Input field={{ key: 'source-url', label: '网站或接口地址', max: 1024, example: 'https://example.com/search',
              hint: '填写公网 HTTPS 地址，去掉查询参数和凭据。支持公开搜索表单和 JSON 接口。' }}
              value={draft.url} change={value => edit({ url: value })} />
            {custom && <Input field={{ key: 'source-param', label: '搜索参数名', max: 32, optional: true,
              hint: '留空自动识别。若搜索地址带有 ?q=片名，请填写 q。' }}
              value={draft.parameter} change={value => edit({ parameter: value })} />}
          </>}
          {custom && <Input field={{ key: 'source-name', label: '来源名称', max: 40, optional: true }}
            value={draft.name} change={value => edit({ name: value })} />}
        </> : <>
          <Input field={{ key: 'source-catalog', label: '共享目录地址', max: 1024, optional: true,
            hint: '填写可信的 HTTPS JSON 目录，仅供本次使用。留空可查看内置插件推荐。' }}
            value={catalog} change={value => { clear(); setCatalog(value) }} />
          {discovery.ai.url && <label className="fs-check"><input type="checkbox" checked={ai}
            onChange={event => { clear(); setAi(event.target.checked) }} />同时请个人 AI 推荐来源</label>}
          <label className="fs-check"><input type="checkbox" checked={auto}
            onChange={event => { clear(); setAuto(event.target.checked) }} />自动试搜前三个建议，会把测试片名发给这些站点</label>
        </>}
        <Input field={{ key: 'test-title', label: '测试片名', max: 80, optional: !needsTitle,
          hint: needsTitle ? '选择一部有权查找的影片，仅填写片名。' : '可先查看推荐，填写片名后才能试搜。' }}
          value={title} change={value => {
            setTitle(value)
            setError('')
            setPreview(undefined)
            setSuggestions(rows => rows?.map(row => ({ ...row, preview: undefined, error: '' })))
          }} />
        <Button radius="full" type="submit" className="commit"
          disabled={(needsTitle && !title.trim()) || (panel === 'add' && plugin && mode !== 'pansou')}>
          <Search size={16} />{panel === 'add' ? '试搜' : auto ? '获取推荐并试搜' : '获取推荐'}
        </Button>
      </form>}
      {pending && <div className="fs-row" role="status"><Spinner />{pending}</div>}
      {error && <Alert message={error} />}
      {preview && <Results key={preview.ticket} result={preview} revision={revision} run={run} active={active} />}
      {suggestions?.length === 0 && <p>暂时没有可用建议，可更换目录或自行添加网站。</p>}
      {suggestions?.map((row, i) => <div className="fs-source" key={i}>
        <strong><bdi>{row.name}</bdi></strong>
        <Address row={row} />
        <p>{row.reason}</p>
        {row.error && <Alert message={row.error} />}
        {row.kind === 'plugin' && mode !== 'pansou' ? <p>请先保存 PanSou 服务，再试搜此插件。</p> : <>
          {row.preview && <Results key={row.preview.ticket} result={row.preview} revision={revision} run={run} active={active} />}
          <Button type="button" radius="full" variant="soft" color="gray" disabled={!title.trim()} onClick={() => void test(row, i)}>
            {row.preview || row.error ? '再次试搜' : '试搜此来源'}
          </Button>
        </>}
      </div>)}
    </fieldset>
  </section>
}
