import { useMemo, useState } from 'react'
import {
  ArrowLeft, ArrowUpRight, BookOpen, ChevronRight, CircleHelp, ExternalLink, Fan, HouseWifi, Lightbulb,
  LayoutGrid, Plug, RefreshCw, Search, Speaker, Store, Thermometer, X,
} from 'lucide-react'
import { Modal } from './Dialogs'
import { brands, categories, configLink, deviceBrand, searchBrands, suggestedRoute, type Brand, type Category } from './brands'
import type { HAState } from './ha'
import type { InventoryScope } from './Inventory'
import { MarketplaceGuide } from './MarketplaceGuide'
import './brand-catalog.css'

const icons = { 照明: Lightbulb, 传感器: Thermometer, 开关插座: Plug, 家电: Fan, 影音: Speaker }

export type CatalogProps = {
  state: HAState
  stale: boolean
  busy: boolean
  error: string
  onAdd?: (start: string) => void
  onSync: (done: () => void) => void
  onBack: (scope?: InventoryScope) => void
  clearError: () => void
}

function BrandIcon({ brand }: { brand: Brand }) {
  const category = brand.categories[0]
  const Icon = icons[category]
  return <span className="catalog-icon" data-category={category}><Icon size={23} /></span>
}

function IntegrationGuide({ brand, query, count, close, state, stale, error, busy, onBack, onSync }: CatalogProps & {
  brand: Brand; query: string; count: number; close: () => void
}) {
  const [route, setRoute] = useState(() => suggestedRoute(brand, query))
  // Keep the baseline across background polls while the HA tab is open.
  const [before] = useState(() => new Set(state.devices.map(device => device.id)))
  const [synced, setSynced] = useState(false)
  const added = synced && state.devices.filter(device => !before.has(device.id) && deviceBrand(device) === brand).length
  const connected = state.status !== 'unconfigured'
  const link = !stale && configLink(state.url, route.domain)

  function sync() {
    setSynced(false)
    onSync(() => setSynced(true))
  }

  return <Modal title={brand.name} close={close} busy={busy}>
    <div className="integration-guide">
      {count > 0 && <div className="matched-devices">
        <span>{stale ? '缓存中' : '清单中'}有 {count} 台同厂商设备</span>
        <button disabled={busy} onClick={() => onBack({ brand })}>查看匹配设备 <ChevronRight size={15} /></button>
      </div>}
      {brand.integrations.length > 1 && <div className="catalog-options" role="group" aria-label="接入方式">
        {brand.integrations.map(item => <button key={item.domain} aria-pressed={route === item} disabled={busy}
          onClick={() => { setRoute(item); setSynced(false) }}>{item.via}</button>)}
      </div>}
      <div className="integration-meta">
        <BrandIcon brand={brand} />
        <div><small>HA 官方集成</small><strong>{route.name}</strong></div>
        <a href={'https://www.home-assistant.io/integrations/' + route.domain + '/'} target="_blank"
          rel="noopener noreferrer">官方文档 <ArrowUpRight size={15} /></a>
      </div>
      <ol className="integration-steps">
        <li><strong>核对设备与环境</strong><p>{route.prepare}</p></li>
        <li><strong>使用 HA 管理员账号配置</strong><p>{route.configure}</p>
          <details>
            <summary>无法直接打开配置？</summary>
            <p>用浏览器打开同一台 Home Assistant，在“设置 → 设备与服务”中查看已发现的设备，或点“添加集成”搜索 {route.name}。容器内部地址可能只在 Docker 网络内可用。</p>
            {link && <a href={new URL('/config/integrations', link).href} target="_blank" rel="noopener noreferrer">
              打开设备与服务 <ArrowUpRight size={14} /></a>}
          </details>
        </li>
        <li><strong>回到这里同步设备</strong><p>核对型号后绑定房间。厂商名称不一致时，请查看全部设备。</p></li>
      </ol>
      {!connected ? <div className="catalog-connect">
        <span>先连接 Home Assistant 即可开始配置。</span>
        <button className="primary" onClick={() => onBack()}>去连接 <ChevronRight /></button>
      </div> : <>
        {error || stale ? <p className="stale-note" role="alert">{error || state.error || '暂时无法连接 Home Assistant。'} 请检查连接后重试。</p>
          : synced && <p className="catalog-result" role="status">
            {added ? '与打开指南时相比，同厂商设备新增 ' + added + ' 台。' : '未发现新增的同厂商设备。请核对 HA 配置或查看全部设备。'}
          </p>}
        {link && <p className="catalog-origin"><HouseWifi size={16} />{state.url}</p>}
        <div className="catalog-actions">
          {link && !busy && <a className="primary" href={link} target="_blank" rel="noopener noreferrer">
            在 HA 中配置 <ExternalLink /></a>}
          <button className={link ? 'secondary' : 'primary'} disabled={busy} onClick={sync}>
            <RefreshCw className={busy ? 'rotating' : ''} />{busy ? '同步中…' : stale ? '重新同步' : '同步设备'}
          </button>
          {(!count || stale || synced) && <button className="catalog-all" disabled={busy} onClick={() => onBack()}>查看全部设备</button>}
        </div>
      </>}
    </div>
  </Modal>
}

export function BrandCatalog({ initialView, ...props }: CatalogProps & { initialView: 'brands' | 'community' }) {
  const { state, onBack, stale, clearError } = props
  const [community, setCommunity] = useState(initialView === 'community')
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState<Category>()
  const [selected, setSelected] = useState<Brand>()
  const results = searchBrands(query, category)
  const counts = useMemo(() => {
    const map = new Map<Brand, number>()
    for (const device of state.devices) {
      const brand = deviceBrand(device)
      if (brand) map.set(brand, (map.get(brand) ?? 0) + 1)
    }
    return map
  }, [state.devices])

  function switchView() {
    clearError()
    setCommunity(!community)
    window.scrollTo(0, 0)
  }

  const navigation = <div className="catalog-navigation">
    <button className="catalog-back" onClick={() => onBack()} disabled={props.busy}>
      <ArrowLeft size={17} />返回设备中心
    </button>
    <button className="catalog-switch" onClick={switchView} disabled={props.busy}>
      {community ? <><LayoutGrid size={16} />官方集成目录</> : <><Store size={16} />Marketplace 社区集成</>}
    </button>
  </div>

  if (community) return <main className="container brand-catalog">
    {navigation}
    <MarketplaceGuide {...props} initialQuery={query} />
  </main>

  return <main className="container brand-catalog">
    {navigation}
    <section className="catalog-banner">
      <img src="/spaces/hub.webp" alt="" />
      <div>
        <h1>品牌目录</h1>
        <p>查找设备的接入方式<span> · Home Assistant 官方集成</span></p>
        <div className="search">
          <Search size={18} />
          <input aria-label="搜索品牌或集成" placeholder="搜索品牌、集成或协议" value={query} maxLength={100}
            onChange={event => setQuery(event.target.value)} />
          {query && <button className="icon-button" aria-label="清空搜索" onClick={() => setQuery('')}><X /></button>}
        </div>
      </div>
    </section>
    <div className="catalog-toolbar">
      <div className="catalog-options" role="group" aria-label="设备类型">
        <button aria-pressed={!category} onClick={() => setCategory(undefined)}>全部</button>
        {categories.map(item => <button key={item} aria-pressed={category === item}
          onClick={() => setCategory(item)}>{item}</button>)}
      </div>
      <span role="status">{results.length} 个品牌</span>
    </div>
    <div className="catalog-grid">
      {results.map(brand => {
        const count = counts.get(brand)
        return <button key={brand.name} className="brand-card" aria-label={brand.name} onClick={() => setSelected(brand)}>
          <BrandIcon brand={brand} />
          <span className="catalog-description"><strong>{brand.name}</strong><span>{brand.description}</span></span>
          <ChevronRight size={18} />
          <span className="catalog-foot">
            <span>{brand.integrations.length > 1 ? brand.integrations.length + ' 种接入方式' : brand.integrations[0].via}</span>
            {count && <span className="catalog-count">{stale ? '已缓存' : '已匹配'} {count} 台</span>}
          </span>
        </button>
      })}
    </div>
    {!results.length && <div className="catalog-empty">
      <CircleHelp /><strong>没有匹配的品牌</strong><p>可以试试英文名称或连接协议，例如 Hue 或 Zigbee。</p>
      <div className="catalog-options">
        <button onClick={() => { setCategory(undefined); setQuery('') }}>清除筛选</button>
        <button onClick={switchView}>去社区查找</button>
      </div>
    </div>}
    <div className="catalog-note">
      <span>本地收录 {brands.length} 个品牌。匹配结果仅供参考，请以具体型号的支持情况为准。</span>
      <a href="https://www.home-assistant.io/integrations/" target="_blank" rel="noopener noreferrer">
        <BookOpen size={16} />浏览全部官方集成 <ArrowUpRight size={15} /></a>
    </div>
    {selected && <IntegrationGuide {...props} brand={selected} count={counts.get(selected) ?? 0}
      query={query} close={() => { setSelected(undefined); clearError() }} />}
  </main>
}
