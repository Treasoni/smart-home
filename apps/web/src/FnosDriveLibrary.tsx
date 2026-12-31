import { type ReactNode, useEffect, useState } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { ChevronDown, ChevronRight, Folder, FolderSearch, Library } from 'lucide-react'
import { FnosMatch, type MatchValue } from './FnosMatch'
import { admin, Alert } from './setup-client'
import type { Controls, State, Entry } from './FnosSkills'

export type DriveLibrary = {
  source: string; target: string; shared: boolean; running: boolean; automatic: boolean; copy: boolean
  count?: number; review?: number; ignored?: number; scanned?: boolean; at?: number; message?: string
  copied?: number; pending?: number; conflicts?: number; resume?: boolean; cautious?: boolean
  sources?: { key: string; label: string; shared: boolean; scanned: boolean }[]
  progress?: { folders: number; remaining: number; files: number; resumed: number; reused: number; root: string }
}
type Props = Omit<Controls, 'ai'> & {
  revision: number
  picker: (slot: 'source' | 'target', choose: (entry: Entry) => void, cancel: () => void) => ReactNode
}
type Row = {
  id: string; path: string; film: MatchValue | null; quality: string; size: number
  edited?: boolean; ignored?: boolean; receipt?: 'pending' | 'skipped' | 'copied'
}
type List = { total: number; items: Row[] }
type Action = 'preview' | 'preview_saved' | 'share_watch' | 'watch' | 'scan' | 'copy' | 'pause' | 'hide' | 'show' | 'remove' | 'add' | 'add_saved' | 'forget' | 'restart'
const receipts = { copied: '已复制', pending: '副本待核对，不会重试', skipped: '未复制，已跳过' }

function directory(path: string) {
  return path.slice(0, path.lastIndexOf('/') + 1)
}

type Change = { item: string; match: MatchValue }

function Group({ rows, cancel, save }: { rows: Row[]; cancel: () => void; save: (edits: Change[]) => void }) {
  const numbered = rows.every(row => !!row.film?.episode)
  const [preserve, setPreserve] = useState(numbered)
  const [proposal, setProposal] = useState<Change[]>()
  const [initial, setInitial] = useState<MatchValue | undefined>(rows[0].film || undefined)
  const [error, setError] = useState('')

  function preview(value: MatchValue) {
    const changes = rows.map((row, index) => ({
      item: row.id, match: { ...value, episode: !value.episode ? 0 : preserve ? row.film!.episode : value.episode + index },
    }))
    if (changes.some(row => row.match.episode > 9999)) {
      setError('连续编号超过 9999 集，请调整起始集号。')
      return
    }
    setError('')
    setInitial(value)
    setProposal(changes)
  }

  return <div className="ns-group">
    {proposal ? <>
      <strong>核对 {rows.length} 个文件的新片名和集号</strong>
      <ol>{proposal.map(({ item, match }, index) => <li key={item}>
        <bdi>{rows[index].path}</bdi><br />
        <strong>{match.title} {match.year} {match.episode ? '第 ' + match.season + ' 季 第 ' + match.episode + ' 集' : '电影'}</strong>
      </li>)}</ol>
      {rows.some(row => row.receipt) && <p>已有的副本不改名，也不会重复复制。</p>}
      <div className="fs-row">
        <Button radius="full" onClick={() => save(proposal)}>确认纠正 {rows.length} 个</Button>
        <button className="fw-text" onClick={() => setProposal(undefined)}>上一步</button>
        <button className="fw-text" onClick={cancel}>取消</button>
      </div>
    </> : <>
      <p>先预览再保存。剧集按文件名顺序从填写的集号连续编号，电影保留多个版本。</p>
      {numbered && <label className="fs-check"><input type="checkbox" checked={preserve}
        onChange={e => setPreserve(e.target.checked)} />保留各文件原集号，忽略下方集号</label>}
      <FnosMatch initial={initial} label={rows[0].path} onApply={preview} onCancel={cancel} />
      {error && <Alert message={error} />}
    </>}
  </div>
}

function Index({ profile, request, update, revision }: Omit<Props, 'picker'>) {
  const [list, setList] = useState<List>()
  const [offset, setOffset] = useState(0)
  const [query, search] = useState('')
  const [review, filter] = useState(false)
  const [editing, setEditing] = useState('')
  const [checked, setChecked] = useState<string[]>([])
  const [group, setGroup] = useState(false)
  const chosen = (list?.items ?? []).filter(row => checked.includes(row.id))
    .sort((a, b) => a.path.localeCompare(b.path, 'zh', { numeric: true }))
  const first = chosen[0]
  const sameSeason = first?.film?.episode && list?.items.filter(row => row.film?.episode &&
    directory(row.path) === directory(first.path) && row.film.title === first.film?.title &&
    row.film.year === first.film.year && row.film.season === first.film.season && row.film.tmdb === first.film.tmdb)
  const locked = group || !!editing
  const [error, setError] = useState('')
  const drive = profile.drive

  useEffect(() => {
    let live = true
    setList(undefined)
    setChecked([])
    setGroup(false)
    setEditing('')
    setError('')
    const timer = setTimeout(async () => {
      try {
        const page = await admin<List>('fnos/skills/collection/items', { revision, drive, offset, query, review })
        if (live && offset > 0 && offset >= page.total) setOffset(Math.max(0, offset - 20))
        else if (live) setList(page)
      } catch (e) {
        if (live) setError(e instanceof Error ? e.message : '读取失败，请刷新状态。')
      }
    }, query ? 250 : 0)
    return () => { clearTimeout(timer); live = false }
  }, [drive, revision, offset, query, review, profile.collection?.at])

  async function correct(item: string, match?: MatchValue, ignore = false) {
    const next = await request<State>('collection/correct', { item, match, ignore })
    if (next) { setEditing(''); update(next) }
  }

  async function save(edits: Change[]) {
    const next = await request<State>('collection/group', { edits })
    if (next) { setGroup(false); update(next) }
  }

  return <div className="ns-index">
    <div className="ns-line">
      <input type="search" disabled={locked} aria-label="查找网盘影片" placeholder="搜索片名或文件名" value={query} maxLength={160}
        onChange={e => { search(e.target.value); setOffset(0) }} />
      <label className="fs-check"><input type="checkbox" disabled={locked} checked={review}
        onChange={e => { filter(e.target.checked); setOffset(0) }} />只看待确认</label>
    </div>
    {error ? <Alert message={error} /> : !list ? <Spinner /> : !list.total ? <p>没有符合条件的视频。</p> : <>
      {list.items.length > 1 && <small>勾选同一目录中的文件，可一次纠正整季。</small>}
      <div className="ns-items">
        {list.items.map(({ id, path, film, quality, size, edited, ignored, receipt }) =>
          <div key={id} className="ns-entry">
            <label><input type="checkbox" checked={checked.includes(id)}
              disabled={locked || !!first && directory(first.path) !== directory(path)}
              onChange={e => setChecked(e.target.checked ? [...checked, id] : checked.filter(key => key !== id))} />
              <bdi>{path}</bdi></label>
            <strong>{film ? [film.title, film.year, film.episode ? '第 ' + film.season + ' 季 第 ' + film.episode + ' 集' : '']
              .filter(Boolean).join(' · ') : '待确认'}</strong>
            <div className="ns-line">
              <small>{[ignored && '已忽略', edited && '已纠正', quality?.toUpperCase(),
                Math.max(1, Math.round(size / 1048576)) + ' MB', receipt && receipts[receipt]].filter(Boolean).join(' · ')}</small>
              {!locked && !first && <div className="fs-row">
                <button className="fw-text" onClick={() => setEditing(id)}>{film ? '纠正' : '补充片名'}</button>
                <button className="fw-text" onClick={() => void correct(id, undefined, !ignored)}>{ignored ? '恢复' : '忽略'}</button>
              </div>}
            </div>
            {editing === id && <>
              {receipt && <p>纠正仅更新片目信息，保留原有副本。</p>}
              <FnosMatch key={id} initial={film ?? undefined} onApply={value => void correct(id, value)}
                onCancel={() => setEditing('')} />
            </>}
          </div>)}
      </div>
      {first && !locked && <div className="fs-row">
        <Button radius="full" onClick={() => chosen.length === 1 ? setEditing(first.id) : setGroup(true)}>
          纠正所选 {chosen.length} 个
        </Button>
        {!!sameSeason && sameSeason.length > chosen.length &&
          <button className="fw-text" onClick={() => setChecked(sameSeason.map(row => row.id))}>
            勾选本页同季 {sameSeason.length} 个
          </button>}
        <button className="fw-text" onClick={() => setChecked([])}>清空选择</button>
      </div>}
      {group && first && <Group rows={chosen} cancel={() => setGroup(false)} save={save} />}
      {list.total > 20 && <div className="ns-line">
        <Button radius="full" disabled={locked || !offset} onClick={() => setOffset(offset - 20)}>上一页</Button>
        <small>{offset + 1}–{offset + list.items.length} / {list.total}</small>
        <Button radius="full" disabled={locked || offset + 20 >= list.total} onClick={() => setOffset(offset + 20)}>下一页</Button>
      </div>}
    </>}
  </div>
}

export function FnosDriveLibrary({ profile, revision, request, update, picker }: Props) {
  const [select, setSelect] = useState<'source' | 'target'>()
  const [copy, setCopy] = useState(false)
  const [remove, setRemove] = useState(false)
  const [forget, setForget] = useState('')
  const [target, setTarget] = useState<Entry>()
  const library = profile.collection
  const choosing = !profile.running && !library?.automatic
  const destination = target?.label || library?.target
  const sources = library?.sources ?? []
  const allScanned = sources.every(row => row.scanned)
  const saved = profile.destination
  const covered = sources.some(row => saved === row.label || saved?.startsWith(row.label + '/') || row.label.startsWith(saved + '/'))
  const progress = library?.progress
  const partial = library?.shared && sources.some(row => !row.shared)
  async function act(action: Action, fields: object = {}) {
    const next = await request<State>('collection', { action, ...fields })
    if (next) {
      setSelect(undefined)
      setRemove(false)
      setForget('')
      setCopy(false)
      setTarget(undefined)
      update(next)
    }
  }

  if (select) return picker(select, entry => {
    if (select === 'source') void act(library ? 'add' : 'preview', { source: entry.ticket })
    else { setTarget(entry); setSelect(undefined) }
  }, () => setSelect(undefined))

  return <div className="ns-collection fw-block">
    <div className="ns-line">
      <strong><Library size={17} />智能整理</strong>
      <small>{partial ? '部分家庭可见' : library?.shared ? '家庭可见' : '仅管理员可见'}</small>
    </div>
    {!library ? <>
      {profile.destination ? <>
        <p>转存目录还没有加入网盘片库。先扫描已有影片和子目录，预览后再决定是否共享。</p>
        <Button radius="full" className="commit" disabled={profile.running} onClick={() => void act('preview_saved')}>
          <FolderSearch size={16} />只读扫描保存目录
        </Button>
      </> : <p>选一个影视文件夹，只读扫描已有影片和子目录。预览后可共享到网盘片库，无需配置 AI。</p>}
      <Button radius="full" disabled={profile.running} onClick={() => setSelect('source')}>
        <FolderSearch size={16} />选择影视文件夹
      </Button>
    </> : <>
      {sources.length <= 1 ? <div className="ns-path"><Folder size={16} /><bdi>{library.source}</bdi></div> :
        sources.map(row => <div key={row.key} className="ns-origin">
          <div className="ns-path"><Folder size={16} /><bdi>{row.label}</bdi></div>
          <div className="ns-line">
            <small>{!row.scanned ? '待完成扫描' : row.shared ? '家庭可见' : '仅管理员可见'}</small>
            {choosing && forget !== row.key && <button className="fw-text" onClick={() => setForget(row.key)}>移除此目录</button>}
          </div>
          {forget === row.key && choosing && <>
            <p>将清除这个目录的本机索引与纠正记录，网盘文件和其他目录保留。</p>
            <div className="fs-row">
              <Button radius="full" color="red" onClick={() => void act('forget', { source: row.key })}>确认移除此目录</Button>
              <button className="fw-text" onClick={() => setForget('')}>取消</button>
            </div>
          </>}
        </div>)}
      {profile.destination && profile.destination !== library.source && !covered &&
        <p>更改保存目录不会替换原片库。你可以将新目录一起加入，之前的纠正会保留。</p>}
      {choosing && sources.length < 12 && sources.length > 0 && <div className="fs-row">
        {saved && !covered && <Button radius="full" onClick={() => void act('add_saved')}>加入保存目录并预览</Button>}
        <Button radius="full" variant="soft" onClick={() => setSelect('source')}>添加片库目录</Button>
      </div>}
      {progress && progress.folders > 0 && <div className="ns-progress" aria-live="polite">
        <small><bdi>{progress.root}</bdi> · 已检查 {progress.folders} 个目录，{progress.files} 个视频</small>
        <small>{progress.remaining > 0 && '还有 ' + progress.remaining + ' 个已发现目录 · '}
          {progress.resumed > 0 && '从断点恢复 ' + progress.resumed + ' 个目录 · '}复用 {progress.reused} 条记录</small>
      </div>}
      {library.running ? <p role="status" className="fw-ok"><Spinner />正在整理，离开页面后仍会继续。</p>
        : library.message && <div className="ns-report" role="status">
          <small>{library.at && new Date(library.at * 1000).toLocaleString('zh-CN')}</small>
          <p>{library.message}</p>
          {library.copy && <p>已复制 {library.copied} 项，跳过 {library.conflicts} 项，等待下次核对 {library.pending} 项。</p>}
        </div>}
      {library.scanned && <div className="ns-share">
        {library.count === 0 && <p>{library.review
          ? '有视频尚未识别，请在下方补充片名。待确认和已忽略的视频不会展示给家人。'
          : '尚未识别出影片。可以先开启定时扫描，等文件转存完成后再查看。'}</p>}
        <p>{library.shared ? '家庭共享已开启。' : '目前仅自己可见。'}共享范围包括已识别和后续新增的片名、季集、画质和大小，家人无法通过片库访问网盘文件。</p>
        <div className="fs-row">
          {partial && sources.some(row => row.scanned && !row.shared) &&
            <Button radius="full" disabled={profile.running} onClick={() => void act('show')}>
              {allScanned ? '共享全部目录' : '仅共享已扫描目录'}
            </Button>}
          {!library.shared && choosing && !copy && allScanned && <Button radius="full" className="commit" onClick={() => void act('share_watch')}>
            共享并每 30 分钟只读更新
          </Button>}
          <Button radius="full" variant="soft" disabled={!library.shared && profile.running}
            onClick={() => void act(library.shared ? 'hide' : 'show')}>
            {library.shared ? '关闭家庭共享' : allScanned ? '共享到网盘片库' : '仅共享已扫描目录'}
          </Button>
          {library.shared && <a className="fw-text" href="/cinema?section=local#drive-library">查看网盘片库</a>}
        </div>
      </div>}
      {library.scanned && !profile.running && <details className="ns-advanced fw-help" open>
        <summary>预览与纠正<small>{library.count} 已识别 · {library.review} 待确认 · {library.ignored} 已忽略</small>
          <ChevronDown size={16} /></summary>
        <Index profile={profile} request={request} revision={revision} update={update} />
      </details>}
      {(library.automatic || library.running) && <div className="ns-line">
        {library.automatic && <p>{library.copy && library.cautious ? '谨慎模式仅进行只读更新，暂停自动复制。'
          : library.copy ? <>每 30 分钟整理并复制到 <bdi>{library.target}</bdi></> : '每 30 分钟只读扫描'}</p>}
        <Button radius="full" onClick={() => void act('pause')}>{library.running ? '停止后续整理' : '暂停定时整理'}</Button>
      </div>}
      {choosing && <>
        {library.scanned && allScanned && profile.ai_supported !== false && <>
          <label className="fs-check"><input type="checkbox" checked={copy}
            onChange={e => setCopy(e.target.checked)} />同时在本盘按电影和剧集整理副本，保留原件</label>
          {copy && <>
            <div className="ns-paths">
              <button className="ns-path" aria-label="选择副本目录" onClick={() => setSelect('target')}>
                <Folder size={18} /><strong>副本目录</strong><bdi>{destination || '选择独立文件夹'}</bdi><ChevronRight size={17} />
              </button>
            </div>
            <p>每批最多复制 20 项，占用网盘空间。新文件需连续两次扫描一致。{profile.drive === 'baidu'
              ? '按片名和季集命名。' : '按片名和版本建目录，沿用原文件名。'}整理期间请勿同时写入该目录。</p>
          </>}
        </>}
        <div className="fs-row">
          <Button radius="full" disabled={copy && !destination}
            onClick={() => void act(copy ? 'copy' : 'scan', copy ? { copy, target: target?.ticket } : {})}>
            {copy ? '确认复制一批' : library.resume ? '继续上次扫描' : '重新扫描'}
          </Button>
          {library.resume && !copy && <Button radius="full" variant="soft" onClick={() => void act('restart')}>从头重新扫描</Button>}
          {library.scanned && allScanned && <Button radius="full" className="commit" disabled={copy && (!destination || library.cautious)}
            onClick={() => void act('watch', copy ? { copy, target: target?.ticket } : {})}>
            {copy ? '每 30 分钟整理并复制' : '每 30 分钟只读扫描'}
          </Button>}
        </div>
      </>}
      {!profile.running && (remove ? <>
        <p>将停止定时整理和家庭共享，清除本机索引和纠正记录。网盘原件和副本都保留。</p>
        <div className="fs-row">
          <Button color="red" radius="full" onClick={() => void act('remove')}>确认移除索引</Button>
          <button className="fw-text" onClick={() => setRemove(false)}>取消</button>
        </div>
      </> : <button className="fw-text" onClick={() => setRemove(true)}>移除索引或更换目录</button>)}
    </>}
  </div>
}
