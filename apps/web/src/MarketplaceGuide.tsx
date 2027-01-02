import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowUpRight, BookOpen, Check, ChevronRight, Copy, ExternalLink, HouseWifi, RefreshCw,
  Search, ShieldAlert, X,
} from 'lucide-react'
import type { CatalogProps } from './BrandCatalog'
import { inventoryBaseline, marketplaceLink, marketplaceSupport, newInventory, searchProjects } from './marketplace'
import './marketplace.css'

const docs = 'https://www.home-assistant.io/integrations/marketplace/'

function ProjectExamples({ initialQuery, backToGuide, onAdd }: {
  initialQuery: string; backToGuide: () => void; onAdd: CatalogProps['onAdd']
}) {
  const [query, setQuery] = useState(initialQuery)
  const [copy, setCopy] = useState<{ keyword: string; ok: boolean }>()
  const projects = searchProjects(query)

  async function copyKeyword(keyword: string) {
    try {
      await navigator.clipboard.writeText(keyword)
      setCopy({ keyword, ok: true })
    } catch {
      setCopy({ keyword, ok: false })
    }
  }

  return <section className="community-examples" aria-label="社区项目示例">
    <div className="community-search">
      <div><h2>社区项目示例</h2>
        <p>选择接入引导可直达当前 HA 的项目。无法打开时可复制搜索词查找，支持范围以项目说明为准。</p>
      </div>
      <div className="search">
        <Search size={17} />
        <input placeholder="搜索品牌、项目或仓库" aria-label="搜索社区项目" maxLength={100}
          value={query} onChange={event => { setQuery(event.target.value); setCopy(undefined) }} />
        {query && <button className="icon-button" aria-label="清空搜索" onClick={() => setQuery('')}><X /></button>}
      </div>
    </div>
    <div className="community-projects">
      {projects.map(project => {
        const keyword = project.repository.split('/')[1]
        const result = copy?.keyword === keyword ? copy : undefined
        return <article className="community-project" key={project.repository}>
          <div className="project-heading">
            <h3>{project.name}</h3>
            <button aria-label={'复制搜索词 · ' + project.name} onClick={() => void copyKeyword(keyword)}>
              {result?.ok ? <><Check size={15} />已复制</> : <><Copy size={15} />复制搜索词</>}
            </button>
          </div>
          <a href={'https://github.com/' + project.repository} target="_blank" rel="noopener noreferrer">
            {project.repository} <ArrowUpRight size={15} /></a>
          <p>{project.note}</p>
          {onAdd && <button className="add-link" onClick={() => onAdd(project.domain)}>
            引导我接入{project.domain === 'xiaomi_home' ? '米家' : project.name} <ChevronRight /></button>}
          {result && <p role="status">{result.ok ? '已复制搜索词' : '请手动复制搜索词'}「{keyword}」</p>}
        </article>
      })}
    </div>
    {!projects.length && <div className="community-empty">
      <p role="status">本地示例中没有匹配项。可以在 HA 的 Marketplace 中按项目名或仓库名继续查找。</p>
      <button className="secondary" onClick={() => setQuery('')}>查看全部示例</button>
    </div>}
    <button className="catalog-all examples-return" onClick={backToGuide}>返回接入指南</button>
  </section>
}

function MarketplaceAccess({ state, busy, stale, error, onSync, onBack }: CatalogProps) {
  // The keyed catalog resets this baseline if an administrator changes the HA connection.
  const [before] = useState(() => inventoryBaseline(state))
  const [synced, setSynced] = useState(false)
  const added = useMemo(() => synced && !stale && !error ? newInventory(before, state) : undefined,
    [before, state, synced, stale, error])
  const hasNew = added && (added.devices.size > 0 || added.independent.size > 0)
  const connected = state.status !== 'unconfigured'
  const support = marketplaceSupport(state.version)
  const link = !stale && marketplaceLink(state)

  function sync() {
    setSynced(false)
    onSync(() => setSynced(true))
  }

  return <section className="community-access" aria-label="当前 Home Assistant">
    <div className="community-instance">
      <span className="hub-icon"><HouseWifi size={24} /></span>
      <div><h2>Home Assistant</h2><p>{connected
        ? (stale ? '上次同步 · ' : '') + (support === 'unknown' ? '版本待确认' : state.version)
        : '尚未连接'}</p></div>
    </div>
    {!connected ? <>
      <p>连接后可以从这里打开本机 HA，并在配置完成后同步设备。</p>
      <button className="primary" onClick={() => onBack()}>去连接 <ChevronRight /></button>
    </> : <>
      {stale || error ? <p className="stale-note" role="alert">
        {error || state.error || '当前连接不可用。'} 请检查连接后重试。
      </p> : null}
      {!stale && (link ? <>
        <p className="community-origin">{state.url}</p>
        <div className="community-links" inert={busy}>
          <a className="primary" href={link} target="_blank" rel="noopener noreferrer">
            打开 Marketplace <ExternalLink /></a>
          <a href={new URL('/config/integrations', link).href} target="_blank" rel="noopener noreferrer">
            打开设备与服务 <ArrowUpRight size={16} /></a>
        </div>
      </> : <p className="compatibility">
        {support === 'legacy' ? '当前版本早于 2026.11。请先备份，再按官方升级说明评估升级。已有 HACS 的用户可先查阅迁移说明。'
          : '无法确认版本或地址。请在 HA“设置 → 系统 → 关于”中核对版本，再从“设置”查找 Marketplace。'}
      </p>)}
      <div className="community-sync">
        <button className="secondary" disabled={busy} onClick={sync}>
          <RefreshCw className={busy ? 'rotating' : ''} />{busy ? '同步中…' : stale ? '重新同步' : '同步设备'}
        </button>
        <p role="status">{added ? (hasNew
          ? '与打开指南时相比，新增 ' + [added.devices.size && added.devices.size + ' 台设备',
            added.independent.size && added.independent.size + ' 个独立注册实体'].filter(Boolean).join('、') + '。'
          : '未发现新增设备或独立注册实体。请检查 HA 中的配置。')
          : '仅同步 HA 清单，无法据此确认社区项目是否安装成功。'}</p>
        {hasNew && <button className="primary" onClick={() => onBack({ added })}>查看新增项 <ChevronRight /></button>}
        <button className="catalog-all" disabled={busy} onClick={() => onBack()}>查看全部设备</button>
      </div>
    </>}
  </section>
}

export function MarketplaceGuide({ initialQuery, ...props }: CatalogProps & { initialQuery: string }) {
  const examples = useRef<HTMLDivElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  function showExamples() {
    examples.current?.focus({ preventScroll: true })
    examples.current?.scrollIntoView({ block: 'start' })
  }
  useEffect(() => {
    if (initialQuery.trim()) showExamples()
  }, [initialQuery])

  return <div className="marketplace">
    <section className="catalog-banner">
      <img src="/spaces/study.webp" alt="" />
      <div>
        <h1 ref={heading} tabIndex={-1}>Marketplace 社区集成</h1>
        <p>当官方集成不支持你的设备时，可以在 HA 中查找社区方案。</p>
        <div className="community-shortcuts">
          {props.onAdd && <button disabled={props.busy} onClick={() => props.onAdd?.('choose')}>
            按设备查找接入方式 <ChevronRight size={15} /></button>}
          <button onClick={showExamples}><Search size={15} />查找社区项目</button>
          <a href={docs} target="_blank" rel="noopener noreferrer">
            <BookOpen size={16} />HA 官方使用说明 <ArrowUpRight size={15} /></a>
        </div>
      </div>
    </section>
    <div className="community-warning">
      <ShieldAlert size={21} />
      <p><strong>安装前请备份 HA。</strong> 社区代码由第三方维护，未经 HA 官方审核，可能访问家庭数据、影响系统稳定性，或替换标识相同的内置集成。请核对作者、更新记录及反馈。</p>
    </div>
    <div className="community-layout">
      <section className="community-steps">
        <h2>如何接入设备</h2>
        <ol className="integration-steps">
          <li><strong>先查设备型号</strong>
            <p>点“按设备查找接入方式”，输入设备铭牌上的完整型号。已有推荐时，按引导打开对应项目。已装好的集成可以直接配置。</p></li>
          <li><strong>在 HA 核对并确认</strong>
            <p>使用 HA 管理员账号，核对项目作者、型号、版本和依赖。首次打开请阅读风险提示，信任后再确认安装。找不到项目时可复制下方搜索词，到 HA 2026.11 或更新版本的 Marketplace 查找。</p></li>
          <li><strong>按项目说明完成配置</strong>
            <p>如果 HA 要求重启，先完成重启。按提示配置，或在“设备与服务 → 添加集成”中查找项目。部分项目需要按文档配置 YAML。</p></li>
          <li><strong>回到中控同步并绑定房间</strong>
            <p>返回添加设备页面，核对新增项并分配房间。手动安装的项目也可点“同步设备”。已有设备增加的实体可在完整清单中查看。</p></li>
        </ol>
        <details>
          <summary>找不到 Marketplace 或无法打开？</summary>
          <p>容器内部地址可能无法在浏览器中访问。请手动打开同一个 HA，检查管理员权限、网络和 Marketplace 是否被停用。恢复模式下无法使用。旧版 HACS 用户请先阅读迁移说明。</p>
          <a href={docs + '#coming-from-hacs'} target="_blank" rel="noopener noreferrer">HACS 迁移说明 <ArrowUpRight size={14} /></a>
        </details>
      </section>
      <MarketplaceAccess {...props} />
    </div>
    <div ref={examples} tabIndex={-1}>
      <ProjectExamples initialQuery={initialQuery} onAdd={props.onAdd} backToGuide={() => {
        heading.current?.focus({ preventScroll: true })
        window.scrollTo(0, 0)
      }} />
    </div>
  </div>
}
