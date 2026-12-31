import { useEffect, useState, type ReactNode } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { ArrowLeft, ChevronDown, ChevronRight, Folder, FolderInput, HardDrive, Library, RefreshCw, Server } from 'lucide-react'
import { admin, Alert, Input, RequestError } from './setup-client'
import { FnosMatch, type MatchValue } from './FnosMatch'
import './fnos-library.css'

type Place = { kind?: string; root?: string; url?: string; user?: string; password?: string; path?: string; reuse?: string }
type Info = {
  revision: number; cautious?: boolean; roots: Record<string, string>; devices: { id: string; name: string; kind: string }[]
  entries: { id: string; name: string; paused: boolean; target: string; busy: boolean; status: string }[]
}
type Preview = {
  ticket: string; name: string; target: string; count: number; size: number; free?: number; review: number
  sample: { title: string; year: string; season: number; episode: number }[]; unknown: string[]
  rows?: ReviewRow[]; page: number; more: boolean; skipped: number; ignored: number; total: number
}
type ReviewRow = { path: string; match: MatchValue | null; size: number; quality?: string; ignored?: boolean }
type Search = { page: number; query: string; unresolved: boolean }
type Review = { id: string; target: boolean }
type Edits = Record<string, MatchValue>
type Exclusions = Record<string, boolean>
type Directory = { label: string; folders: string[] }
type Step = 'start' | 'choose' | 'connect' | 'folder' | 'preview'

function size(n: number) {
  return n < 1024 ** 3 ? Math.ceil(n / 1024 ** 2) + ' MB' : (n / 1024 ** 3).toFixed(1) + ' GB'
}

function describe(film: MatchValue) {
  return [film.title, film.year, film.episode ? '第 ' + film.season + ' 季第 ' + film.episode + ' 集' : '电影']
    .filter(Boolean).join(' · ')
}

function directoryOf(path: string) {
  return path.slice(0, path.lastIndexOf('/') + 1)
}

function ReviewRows({ preview, edits, change, ignored, exclude, search, load, editing, edit, busy }: {
  preview: Preview; edits: Edits; change: (values: Edits) => void; search: Search; load: (page: Search) => void
  ignored: Exclusions; exclude: (values: Exclusions) => void
  editing: boolean; edit: (on: boolean) => void; busy: boolean
}) {
  const [query, setQuery] = useState(search.query)
  const [checked, setChecked] = useState<string[]>([])
  const [preserve, setPreserve] = useState(false)
  const [error, setError] = useState('')
  const rows = preview.rows!
  const skipped = (row: ReviewRow) => ignored[row.path] ?? !!row.ignored
  const chosen = rows.filter(row => checked.includes(row.path))
    .sort((a, b) => a.path.localeCompare(b.path, 'zh', { numeric: true }))
  const valueOf = (row: ReviewRow) => edits[row.path] || row.match
  const first = chosen[0]
  const initial = first && valueOf(first)
  const sameSeason = initial?.episode && rows.filter(row => {
    const value = valueOf(row)
    return !skipped(row) && directoryOf(row.path) === directoryOf(first.path) && value?.episode && value.title === initial.title &&
      value.year === initial.year && value.season === initial.season && value.tmdb === initial.tmdb
  })
  const count = Object.keys({ ...edits, ...ignored }).length
  function toggle(row: ReviewRow) {
    const next = { ...ignored }
    if (row.path in next) delete next[row.path]
    else next[row.path] = !row.ignored
    exclude(next)
    setChecked(checked.filter(path => path !== row.path))
  }
  function begin(items: ReviewRow[]) {
    setChecked(items.map(row => row.path))
    setPreserve(items.length > 1 && items.every(row => !!valueOf(row)?.episode))
    setError('')
    edit(true)
  }
  function finish() {
    edit(false)
    setError('')
    setChecked([])
  }
  function apply(value: MatchValue) {
    const next = { ...edits }
    for (const [i, row] of chosen.entries()) {
      const episode = !value.episode ? 0 : preserve ? valueOf(row)!.episode : value.episode + i
      if (episode > 9999) return setError('连续编排后的集号超出范围，请调整起始集号。')
      next[row.path] = { ...value, episode }
    }
    change(next)
    finish()
  }
  const blockPage = !!count || editing
  return <div className="fl-review">
    <div className="fl-row"><strong>核对影片 · 共 {preview.total} 个</strong>
      <button className="fw-text" disabled={blockPage}
        onClick={() => load({ page: 0, query, unresolved: !search.unresolved })}>
        {search.unresolved ? '显示全部' : '只看待核对'}</button>
    </div>
    <div className="fl-row">
      <input aria-label="查找片名或文件" maxLength={160} placeholder="查找片名或文件" value={query}
        disabled={blockPage} onChange={e => setQuery(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); load({ ...search, page: 0, query }) } }} />
      <Button size="1" variant="soft" disabled={blockPage}
        onClick={() => load({ ...search, page: 0, query })}>筛选</Button>
    </div>
    {preview.skipped > 0 && <small>已排除 {preview.skipped} 个可能为私人视频、片花或多集合并的文件。</small>}
    {rows.length > 0 && <small>勾选同一目录里的文件，能一次纠正整季。待核对的文件会跳过，核对后再收录。</small>}
    <div className="fl-files">{rows.map(row => {
      const film = valueOf(row)
      const changed = !!edits[row.path] || row.path in ignored
      const selected = checked.includes(row.path)
      return <div key={row.path} className="fl-file">
        <label><input type="checkbox" checked={selected}
          disabled={editing || skipped(row) || (first && directoryOf(first.path) !== directoryOf(row.path))}
          onChange={() => setChecked(selected ? checked.filter(path => path !== row.path) : [...checked, row.path])} />
          <span><bdi>{row.path}</bdi>
            <small>{[row.quality?.toUpperCase(), size(row.size)].filter(Boolean).join(' · ')}</small>
            <strong>{changed && '待保存 · '}{skipped(row) ? '已跳过' : film ? describe(film) : '待核对 · 未识别或信息冲突'}</strong>
          </span>
        </label>
        {!editing && <div className="fl-row">
          {!skipped(row) && <button className="fw-text" onClick={() => begin([row])}>{film ? '纠正' : '核对'}</button>}
          <button className="fw-text" onClick={() => toggle(row)}>{skipped(row) ? '恢复收录' : '跳过此文件'}</button>
          {changed && <button className="fw-text" onClick={() => {
            const next = { ...edits }
            delete next[row.path]
            change(next)
            if (row.path in ignored) toggle(row)
          }}>撤销</button>}
        </div>}
      </div>
    })}</div>
    {!rows.length && <p>当前没有符合条件的影片。</p>}
    {first && !editing && <div className="fl-row">
      <Button size="1" variant="soft" onClick={() => begin(chosen)}>纠正所选 {chosen.length} 个</Button>
      {!!sameSeason && sameSeason.length > chosen.length && <button className="fw-text"
        onClick={() => setChecked(sameSeason.map(row => row.path))}>勾选本页同季 {sameSeason.length} 个</button>}
      <button className="fw-text" onClick={() => setChecked([])}>清空选择</button>
    </div>}
    {first && editing && <>
      {chosen.length > 1 && <>
        <small>选中 {chosen.length} 个。剧集按文件名顺序从填写的集号连续编号，电影将合并为同一影片的多个版本。</small>
        {chosen.every(row => !!valueOf(row)?.episode) && <label>
          <input type="checkbox" checked={preserve} onChange={e => setPreserve(e.target.checked)} />
          保留原集号，忽略下方集号</label>}
      </>}
      <FnosMatch key={first.path} initial={initial || undefined} disabled={busy} label={first.path}
        onApply={apply} onCancel={finish} />
      {error && <Alert message={error} />}
    </>}
    {(preview.more || preview.page > 0) && <div className="fl-row">
      <Button size="1" variant="soft" disabled={blockPage || !preview.page}
        onClick={() => load({ ...search, page: preview.page - 1 })}>上一页</Button>
      <span>第 {preview.page + 1} 页</span>
      <Button size="1" variant="soft" disabled={blockPage || !preview.more}
        onClick={() => load({ ...search, page: preview.page + 1 })}>下一页</Button>
    </div>}
    {count > 0 && <p role="status">有 {count} 个更正待保存，请确认文件与片名后再提交。</p>}
  </div>
}

export function FnosFolders({ revision, locked, reload, saved, children }: {
  revision: number; locked: boolean; reload: () => void; saved: (n: number) => void; children?: ReactNode
}) {
  const [info, setInfo] = useState<Info>()
  const [step, setStep] = useState<Step>('start')
  const [organize, setOrganize] = useState(false)
  const [source, setSource] = useState<Place>()
  const [from, setFrom] = useState('')
  const [place, setPlace] = useState<Place>({})
  const [directory, setDirectory] = useState<Directory>()
  const [preview, setPreview] = useState<Preview>()
  const [titles, setTitles] = useState<Record<string, string>>({})
  const [edits, setEdits] = useState<Edits>({})
  const [ignored, setIgnored] = useState<Exclusions>({})
  const [review, setReview] = useState<Review>()
  const [search, setSearch] = useState<Search>({ page: 0, query: '', unresolved: false })
  const [editing, setEditing] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [remove, setRemove] = useState('')
  const [once, setOnce] = useState('')
  useEffect(() => {
    if (location.hash === '#folder-library') document.getElementById('folder-library')?.scrollIntoView({ block: 'start' })
  }, [])
  const [notice, setNotice] = useState('')

  async function run<T>(route: string, body: object | undefined, use: (value: T) => void) {
    if (busy || locked) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      use(await admin<T>('fnos/folders' + route, body))
    } catch (cause) {
      if (cause instanceof RequestError && cause.status === 401) return reload()
      setError(cause instanceof Error ? cause.message : '无法打开目录，请重试')
    } finally { setBusy(false) }
  }

  function reset() {
    setStep('start')
    setSource(undefined)
    setPlace({})
    setDirectory(undefined)
    setPreview(undefined)
    setRemove('')
    setOnce('')
    setTitles({})
    setEdits({})
    setIgnored({})
    setReview(undefined)
    setEditing(false)
    setError('')
    setNotice('')
  }

  function load(next?: boolean) {
    reset()
    void run<Info>('', undefined, value => {
      setInfo(value)
      if (next !== undefined) {
        setOrganize(next)
        setStep('choose')
      }
    })
  }

  function browse(where: Place) {
    void run<Directory>('/browse', where, value => {
      setPlace(where)
      setDirectory(value)
      setStep('folder')
    })
  }

  function select() {
    if (organize && !source) {
      setSource(place)
      setFrom(directory!.label)
      setPlace({})
      setStep('choose')
      return
    }
    inspect()
  }

  function inspect(existing?: Review, filter?: Search) {
    const where = existing ?? { folder: source ?? place, target: source ? place : null }
    void run<Preview>(existing ? '/review' : '/preview', { revision, ...where, ...filter }, value => {
      setReview(existing)
      setSearch(filter ?? { page: 0, query: '', unresolved: false })
      setEditing(false)
      setEdits({})
      setIgnored({})
      setTitles({})
      setPreview(value)
      setStep('preview')
    })
  }

  function update(action: string, id = '') {
    const adding = action === 'add'
    void run<Info>(adding ? '/confirm' : '/action',
      adding ? { revision, ticket: preview!.ticket, titles, ...(Object.keys(edits).length ? { edits } : {}),
        ...(Object.keys(ignored).length ? { ignored } : {}) }
        : { revision, id, action, ...(action === 'copy_once' ? { confirmed: true } : {}) }, value => {
        reset()
        saved(value.revision)
        setInfo(value)
        setNotice(action === 'copy_once' ? '已安排一次整理，稍后刷新查看结果。' : adding ? review ? '已保存更正，扫描后会更新片库。' : '已连接，可在影视墙的「本地片库」查看收录结果。' : '已更新文件夹设置')
      })
  }

  const needsReload = info && info.revision !== revision
  const title = source ? '选择整理后的片库' : organize ? '选择下载完成的文件夹' : '选择已有影片目录'
  const smb = place.kind === 'smb'
  return <fieldset disabled={locked || busy} className="fl-folders">
    {step === 'start' ? <>
      <div className="fl-actions">
        <button aria-label="扫描已有影片" onClick={() => load(false)}><Library size={20} /><b>扫描已有影片</b><small>只读，不移动原件</small></button>
        <button aria-label="整理新下载" onClick={() => load(true)}><FolderInput size={20} /><b>整理新下载</b><small>已有和新增影片都复制到片库</small></button>
      </div>
      <Button radius="full" variant="soft" onClick={() => load()}><RefreshCw size={15} />{info ? '刷新状态' : '管理已连接目录'}</Button>
      {info && !info.entries.length && <p>还没有连接文件夹。</p>}
      {info?.entries.map(item => <div className="fl-place" key={item.id}>
        <strong>{item.name}{item.target && ' → ' + item.target}</strong>
        <p>{item.paused ? item.busy ? '已暂停，等待当前文件完成' : '已暂停' : item.status}</p>
        <div className="fl-row">
          <Button size="1" variant="soft" onClick={() => inspect({ id: item.id, target: false })}>
            {item.target ? '核对来源' : '核对影片'}</Button>
          {item.target && <Button size="1" variant="soft" onClick={() => inspect({ id: item.id, target: true })}>核对片库</Button>}
          {info.cautious && item.target && !item.paused && !item.busy && (once === item.id ? <>
            <p>仅本次复制该来源中已稳定且能识别的影片和配套字幕，保留原件。可先核对来源，排除不希望复制的文件。</p>
            <Button size="1" onClick={() => update('copy_once', item.id)}>确认本次整理</Button>
            <Button size="1" variant="soft" onClick={() => setOnce('')}>取消整理</Button>
          </> : <Button size="1" variant="soft" onClick={() => setOnce(item.id)}>仅整理一次</Button>)}
          {!item.paused && <Button size="1" variant="soft" onClick={() => update('scan', item.id)}>重新扫描</Button>}
          <Button size="1" variant="soft" onClick={() => update(item.paused ? 'resume' : 'pause', item.id)}>
            {item.paused ? '恢复' : '暂停'}</Button>
          {remove === item.id ? <>
            <p>这会移除片库记录，保留所有文件。</p>
            <Button size="1" color="red" onClick={() => update('remove', item.id)}>确认移除</Button>
            <Button size="1" onClick={() => setRemove('')}>取消</Button>
          </> : <button className="fw-text" onClick={() => setRemove(item.id)}>移除</button>}
        </div>
      </div>)}
      {children}
    </> : <>
      <div className="fl-row"><strong>{step === 'preview' ? review ? '重新核对影片' : '确认收录范围' : title}</strong>
        <button className="fw-text" onClick={reset}>取消</button></div>
      {source && step !== 'preview' && <p>下载来源 · {from}</p>}
      {step === 'choose' && info && <>
        <p>影视墙和影片在同一台 NAS 上，也可以直接使用 SMB 或 WebDAV 共享文件夹。</p>
        {source?.url && source.path && <button className="fl-folder" onClick={() => browse({ ...source, path: '' })}>
          <Server size={18} />在同一共享中选择其他文件夹<ChevronRight size={16} /></button>}
        {info.devices.map(d => <button key={d.id} className="fl-folder" onClick={() => browse({ reuse: d.id })}>
          <Server size={18} />{d.name} · {d.kind.toUpperCase()}<ChevronRight size={16} /></button>)}
        <button className="fl-folder" onClick={() => { setPlace({ kind: 'smb' }); setStep('connect') }}>
          <Server size={18} />连接局域网 NAS<ChevronRight size={16} /></button>
        {Object.entries(info.roots).filter(([key]) => !source || key !== 'downloads').map(([root, name]) =>
          <button className="fl-folder" key={root} onClick={() => browse({ kind: 'local', root })}>
            <HardDrive size={18} />{name}<ChevronRight size={16} /></button>)}
        <details className="fw-help">
          <summary>高级选项 · 挂载本机目录<ChevronDown size={16} /></summary>
          <p>如需直接使用本机目录，可在 NAS 的容器管理中编辑影视服务，按需添加挂载。</p>
          <ol>
            <li>片库目录可以只读。用作整理目标时需允许写入。<code>/media/library</code></li>
            <li>下载完成目录设为只读。<code>/media/downloads</code></li>
          </ol>
          <p>保存后返回这里，重新选择文件夹。</p>
        </details>
      </>}
      {step === 'connect' && <>
        <p>{source ? '整理后的片库需要读写权限。' : '共享账号有读取权限即可。'}</p>
        <div className="fl-row">{['smb', 'webdav'].map(kind => <Button key={kind} variant="soft" radius="full"
          aria-pressed={kind === place.kind} className={kind === place.kind ? 'commit' : ''}
          onClick={() => setPlace({ kind })}>{kind === 'smb' ? '共享文件夹 (SMB)' : 'WebDAV'}</Button>)}</div>
        <Input field={{ key: 'fl-url', label: smb ? 'NAS 地址和共享名' : 'WebDAV 地址',
          example: smb ? '192.168.1.20/影片' : 'https://nas.home:5006/影片' }} value={place.url || ''}
          change={url => setPlace({ ...place, url })} />
        <Input field={{ key: 'fl-user', label: '共享账号' }} value={place.user || ''}
          change={user => setPlace({ ...place, user })} />
        <Input field={{ key: 'fl-password', label: '共享密码', secret: true }} value={place.password || ''}
          change={password => setPlace({ ...place, password })} />
        {!smb && place.url?.startsWith('http:') && <p>HTTP 会明文传输账号密码，建议使用 HTTPS。</p>}
        <div className="fl-row"><Button className="commit" radius="full" onClick={() => {
          const url = (place.url || '').trim().replace(/\\/g, '/').replace(/^\/\//, '')
          browse({ ...place, url: smb && !url.includes('://') ? 'smb://' + url : url })
        }}>连接并浏览</Button>
          <button className="fw-text" onClick={() => setStep('choose')}>更换设备</button></div>
      </>}
      {step === 'folder' && directory && <>
        <div className="fl-row">
          <button className="fw-text" onClick={() => place.path
            ? browse({ ...place, path: place.path.split('/').slice(0, -1).join('/') }) : setStep('choose')}>
            <ArrowLeft size={14} />{place.path ? '上一级' : '换设备'}</button>
          <bdi>{directory.label}</bdi>
        </div>
        <div className="fl-tree">{directory.folders.map(name => <button key={name} className="fl-folder"
          onClick={() => browse({ ...place, path: [place.path, name].filter(Boolean).join('/') })}>
          <Folder size={18} /><bdi>{name}</bdi><ChevronRight size={16} /></button>)}</div>
        {organize && !source && <p>可选择已有影片目录，或下载器在完成后才移入文件的目录。</p>}
        <Button className="commit" radius="full" onClick={select}>
          {organize && !source ? '选好下载目录，下一步' : '预览此文件夹'}</Button>
      </>}
      {step === 'preview' && preview && <>
        <div className="fl-place"><strong>{preview.name}{preview.target && ' → ' + preview.target}</strong>
          <p>已识别 {preview.count} 个视频 · {size(preview.size)}，待核对 {preview.review} 个</p>
          {preview.ignored > 0 && <p>已手动跳过 {preview.ignored} 个文件</p>}
          {!preview.rows && preview.sample.map((film, i) => <div key={i}>{film.title} {film.year}
            {film.episode > 0 && ' · 第 ' + film.season + ' 季第 ' + film.episode + ' 集'}</div>)}
          {preview.free != null && <p>片库可用空间 {size(preview.free)}</p>}
        </div>
        {preview.rows && <ReviewRows key={preview.ticket} preview={preview} edits={edits} change={setEdits}
          ignored={ignored} exclude={setIgnored} editing={editing} edit={setEditing}
          search={search} load={filter => inspect(review, filter)} busy={busy || locked} />}
        {!preview.rows && !!preview.unknown.length && <details><summary>待核对 · 不填则跳过</summary>
          {preview.unknown.map((path, i) => <Input key={path} field={{ key: 'fl-film-' + i,
            label: path, example: '确认是电影后填写片名', max: 160 }} value={titles[path] || ''}
            change={title => setTitles({ ...titles, [path]: title })} />)}</details>}
        <p>{review ? '更正仅对本次核对的文件版本生效，已入库的文件不会被重命名。'
          : organize ? '将持续复制已识别的影片和同名字幕，共享目标片库。保留原件，遇到同名文件跳过或另存其他版本。'
          : '只读扫描这个目录和子目录，已识别的影片会对有观影权限的家人可见。'}</p>
        {review && preview.target && <small>跳过来源将停止复制该文件。要隐藏已复制的影片，请到「核对片库」中跳过副本。</small>}
        <div className="fl-row"><Button radius="full" className="commit"
          disabled={!!needsReload || editing || (!!review && !Object.keys(edits).length && !Object.keys(ignored).length)}
          onClick={() => update('add')}>{review ? '确认保存更正' : organize ? '确认开启整理' : '确认加入片库'}</Button>
          {review ? <button className="fw-text" onClick={() => inspect(review, search)}>重新预览</button>
            : <button className="fw-text" onClick={() => { setStep('folder'); setTitles({}); setEdits({}) }}>重新选择</button>}
        </div>
      </>}
    </>}
    {busy && <Spinner />}
    {notice && <p role="status">{notice}</p>}
    {error && <Alert message={error} />}
    {needsReload && <Button onClick={reload}>重新加载最新设置</Button>}
  </fieldset>
}
