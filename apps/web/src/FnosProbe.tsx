import { useEffect, useState } from 'react'
import { Button, Dialog, Spinner } from '@radix-ui/themes'
import { ArrowLeft, ChevronRight, CircleCheck, CircleHelp, CircleMinus, Film, RefreshCw, Tv } from 'lucide-react'
import { admin, Alert, RequestError } from './setup-client'
import './fnos-probe.css'

const scenarios = {
  normal: '正常连接',
  offline: '片库离线',
  forbidden: '无访问权限',
  incompatible: '版本不兼容',
  incomplete: '同步未完成',
  ambiguous: '同名目录待核对',
  no_deeplink: '详情链接失效',
}
const states = {
  present: { label: '已入库', Icon: CircleCheck },
  missing: { label: '未入库', Icon: CircleMinus },
  unverified: { label: '待核实', Icon: CircleHelp },
}
type Query = { scenario: keyof typeof scenarios; imported: boolean }
type Result = {
  status: keyof typeof states
  reason: string
  entry: 'detail' | 'home' | 'none'
  detail_path: string | null
  home_path: '/v/'
}
const series = { kind: 'tv', title: '回声航线', year: '2026', tmdb_id: 201 } as const
const pending = { ...series, season: 2, episode: 13 }
const targets = [
  { kind: 'movie', title: '潮汐邮局', year: '2026', tmdb_id: 101 },
  { kind: 'movie', title: '潮汐邮局', year: '2016', tmdb_id: 102 },
  { ...series, season: 1, episode: 13 },
  { ...series, season: 2, episode: 12 },
  pending,
] as const

function Preview({ name, result }: { name: string; result: Result }) {
  if (result.status !== 'present' || result.entry === 'none') return null
  const detail = result.entry === 'detail' && result.detail_path
  return <Dialog.Root>
    <Dialog.Trigger>
      <Button radius="full" variant="soft">
        {detail ? '查看模拟详情' : '打开模拟首页'}<ChevronRight size={15} />
      </Button>
    </Dialog.Trigger>
    <Dialog.Content maxWidth="400px">
      <Dialog.Title>{detail ? '飞牛影视 · 模拟详情' : '飞牛影视 · 模拟首页'}</Dialog.Title>
      <Dialog.Description size="2" color="gray">
        {detail ? '已定位到以下示例影片，仅预览详情。' : '详情链接失效，已回到模拟首页。可在飞牛影视中搜索以下影片。'}
      </Dialog.Description>
      <p className="fnos-selection">{name}</p>
      <Dialog.Close><Button radius="full"><ArrowLeft size={16} />返回验证结果</Button></Dialog.Close>
    </Dialog.Content>
  </Dialog.Root>
}

export function FnosProbe({ back }: { back: () => void }) {
  const [query, setQuery] = useState<Query>({ scenario: 'normal', imported: false })
  const [response, setResponse] = useState<{ query: Query; results?: Result[]; error?: string }>()
  // A scenario can change while the previous request is still in flight.
  const current = response?.query === query ? response : undefined
  useEffect(() => {
    let live = true
    async function check() {
      try {
        const data = await admin<{ mode: string; results: Result[] }>('fnos/probe', { ...query, targets })
        if (data.mode !== 'simulation' || data.results.length !== targets.length ||
            data.results.some(item => !Object.hasOwn(states, item.status) || typeof item.reason !== 'string')) {
          throw new Error()
        }
        if (live) setResponse({ query, results: data.results })
      } catch (cause) {
        if (live) setResponse({ query, error: cause instanceof RequestError && cause.status === 401
          ? '管理员登录已过期，请刷新页面后重新登录。' : '暂时无法验证模拟片库，请重新查询。' })
      }
    }
    void check()
    return () => { live = false }
  }, [query])

  return <main className="setup-width editor fnos-probe">
    <button className="return" onClick={back}><ArrowLeft size={16} />返回影院设置</button>
    <h1>飞牛影视 · 模拟片库验证</h1>
    <p className="intro">通过同名电影和不同季的剧集，看看系统如何识别已入库的影片。仅使用示例数据，无需连接 NAS，也不会修改片库。</p>
    <div className="fnos-controls">
      <div>
        <label htmlFor="fnos-scenario">模拟场景</label>
        <select id="fnos-scenario" value={query.scenario} onChange={event => setQuery({
          imported: false, scenario: event.target.value as Query['scenario'],
        })}>
          {Object.entries(scenarios).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </div>
      <Button radius="full" variant="soft" color="gray" disabled={!current} onClick={() => setQuery({ ...query })}>
        {current ? <RefreshCw size={15} /> : <Spinner />}重新查询
      </Button>
    </div>
    <div role="status" className="fnos-summary">
      {!current ? '正在查询模拟片库…' : current.results?.some(item => item.status === 'unverified')
        ? '部分信息无法确认，待核实的影片不会按缺片处理。'
        : current.results && '已核对 ' + current.results.length + ' 项示例'}
    </div>
    {current?.error && <Alert message={current.error} />}
    {current?.results && <ul className="fnos-results" aria-label="模拟片库查询结果">
      {current.results.map((result, index) => {
        const target = targets[index]
        const subtitle = target.kind === 'movie' ? target.year : '第' + target.season + '季第' + target.episode + '集'
        const name = target.title + ' ' + subtitle
        const { Icon, label } = states[result.status]
        return <li key={name} aria-label={name}>
          <div className="fnos-name">
            {target.kind === 'movie' ? <Film size={20} /> : <Tv size={20} />}
            <strong>{target.title}</strong><span>{subtitle}</span>
          </div>
          <div className="fnos-state" data-status={result.status}>
            <Icon size={16} />{label}
          </div>
          <p>{result.reason}
            {target === pending && !query.imported && result.status === 'missing' &&
              <small>假设文件已保存，正在等待飞牛影视收录。</small>}
          </p>
          <div className="fnos-action">
            <Preview name={name} result={result} />
            {target === pending && result.status === (query.imported ? 'present' : 'missing') &&
              <Button radius="full" className={query.imported ? '' : 'commit'}
                variant={query.imported ? 'soft' : 'solid'} color={query.imported ? 'gray' : 'amber'}
                onClick={() => setQuery({ ...query, imported: !query.imported })}>
                {query.imported ? '重置模拟片库' : '模拟完成入库'}
              </Button>}
          </div>
        </li>
      })}
    </ul>}
  </main>
}
