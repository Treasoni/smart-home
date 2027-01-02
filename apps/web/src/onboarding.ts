import { brands, configLink, searchBrands, suggestedRoute } from './brands'
import { instanceUrl, type Device, type HAState } from './ha'
import { request } from './http'
import { projects } from './marketplace'
import type { Binding } from './devices'

export type Origin = { domain: string | null; area: string | null; model_id: string | null; group: string | null }
export type Guidance = {
  marketplace: boolean | null
  installed: Record<string, boolean | null>
  configurations: Record<string, string[]> | null
  areas_available: boolean
  discoveries: { domain: string; name: string | null }[] | null
  reauth: string[]
  sources: Record<string, Origin>
}
export type Inspection = { state: HAState; guidance: Guidance | null }
export type Assignment = { target_id: string; room_id: string }

export const onboarding = {
  check: (version: number) => request<Inspection>('ha/onboarding?config_version=' + version, 'POST', undefined, 20000),
  assign: (version: number, assignments: Assignment[]) => request<Binding[]>('bindings/batch', 'POST',
    { config_version: version, assignments }, 20000),
}

const xiaomi = {
  domain: 'xiaomi_home', name: '米家', via: '小米账号 · 批量导入',
  prepare: '先在米家 App 确认设备、账号地区和家庭。授权需要联网。',
  configure: '在 HA 选择账号地区，按提示登录小米。授权页可能自动关闭。回到原 HA 页面选择家庭和设备，提交配置，再回到这里。',
}
const routes = brands.flatMap(brand => brand.integrations)
export function routeFor(domain: string) {
  if (domain === xiaomi.domain) return xiaomi
  const project = projects.find(item => item.domain === domain)
  if (project) return {
    domain, name: project.name, via: '社区集成', prepare: project.note,
    configure: '在 HA 中确认项目名称和适用型号，按提示完成配置。仅在可信的 HA 中填写设备信息。',
  }
  return routes.find(item => item.domain === domain)
}

export function sourceName(domain?: string | null) {
  if (!domain) return '来源待核对'
  if (domain === 'xiaomi_miio') return '小米 · 内置 Miio'
  return routeFor(domain)?.name ?? domain
}

export const xiaomiDocs = 'https://github.com/XiaoMi/ha_xiaomi_home/blob/v0.5.0/doc/README_zh.md'
const integrationDocs = (domain: string) => 'https://www.home-assistant.io/integrations/' + domain + '/'

// A published model range is evidence for a route, not a Home hardware test.
export const models = [
  {
    domain: 'xiaomi_home', name: '小米人体传感器 2S', codes: ['xiaomi.motion.pir1'],
    requirement: '小米集成 v0.5.0 · HA Core 2024.4.4 起。先确认米家能通过蓝牙网关读取状态。',
    capability: '核对人体感应和照度读数', source: 'https://github.com/XiaoMi/ha_xiaomi_home/blob/v0.5.0/test/test_spec.py',
  },
  {
    domain: 'yeelight', name: '易来智能灯泡',
    codes: ['YLDP01YL', 'YLDP05YL', 'YLDP02YL', 'YLDP03YL', 'YLDP06YL', 'YLDP13YL', 'YLDP04YL', 'YLDP13AYL', 'YLDP005', 'YLDP004-A'],
    requirement: '需要支持 LAN Control 的固件，在易来 App 开启局域网控制。',
    capability: '核对灯光开关和状态', source: integrationDocs('yeelight') + '#supported-models',
  },
  {
    domain: 'yeelight', name: '易来灯带', codes: ['YLDD01YL', 'YLDD02YL', 'YLDD04YL', 'YLDD05YL'],
    requirement: '请先在易来 App 完成配网并开启局域网控制。',
    capability: '核对灯带开关和状态', source: integrationDocs('yeelight') + '#supported-models',
  },
  {
    domain: 'yeelight', name: '米家智能台灯', codes: ['MJTD01YL'],
    requirement: '该型号不支持自动发现。先启用局域网控制，再在 HA 的 Yeelight 配置中填写灯具 IP。',
    capability: '核对台灯开关和状态', source: integrationDocs('yeelight') + '#supported-models',
  },
  {
    domain: 'sonoff', name: 'Sonoff 智能灯泡', codes: ['B05-B', 'B05-BL'],
    requirement: 'Sonoff LAN v3.13.3 · HA Core 2023.2.0 起。需要易微联原厂固件，请先核对设备型号。',
    capability: '核对灯光开关和状态', source: 'https://github.com/AlexxIT/SonoffLAN/blob/v3.13.3/custom_components/sonoff/core/devices.py',
  },
  {
    domain: 'tplink', name: 'Tapo 智能灯泡', codes: ['L430C', 'L430P', 'L510B', 'L510E', 'L530B', 'L530E', 'L530EA', 'L535E', 'L630'],
    requirement: '使用 HA 内置 TP-Link 集成，按设备固件要求准备 TP-Link 账号。',
    capability: '核对灯光开关和状态', source: integrationDocs('tplink'),
  },
  {
    domain: 'tplink', name: 'Kasa 智能灯泡', codes: ['KL110', 'KL110B', 'KL120', 'KL125', 'KL130', 'KL135'],
    requirement: '先在 Kasa App 配网，确认 HA 与灯具可以在局域网互访。',
    capability: '核对灯光开关和状态', source: integrationDocs('tplink'),
  },
  {
    domain: 'hue', name: 'Philips Hue 网桥', codes: ['Hue Bridge V2', 'Hue Bridge Pro'],
    requirement: '使用 HA 内置 Philips Hue 集成。先把灯具加入网桥，并准备好按下网桥配对键。',
    capability: '核对网桥下的灯具与传感器', source: integrationDocs('hue'),
  },
]

export function modelMatches(item: Device, source: Origin | undefined, query: string) {
  return [item.model, source?.model_id].some(value => !!value && normalize(value) === normalize(query))
}

function normalize(value: string) {
  return value.normalize('NFKC').toLowerCase().replace(/\s+/g, '')
}

export function matchModel(query: string) {
  const term = normalize(query)
  if (!term) return
  for (const model of models) {
    const code = model.codes.find(value => [value, model.name + value, model.name.split(' ')[0] + value,
      ...(model.domain === 'yeelight' ? ['Yeelight' + value, (model.name.startsWith('米家') ? '米家' : '易来') + value] : []),
      ...(model.domain === 'tplink' ? ['TP-Link' + value] : []),
    ].some(label => normalize(label) === term))
    if (code) return { ...model, code }
  }
}

export function brandChoices(query: string) {
  const term = normalize(query)
  const project = projects.find(item => [item.domain, item.name, item.repository].some(value => normalize(value) === term))
  const preferred = project?.domain ?? (['sonoff', 'ewelink', '易微联'].includes(term) ? 'sonoff' : '')
  if (preferred) {
    const choice = routeFor(preferred)!
    return [{ ...choice, brand: preferred === xiaomi.domain ? '米家 · 小米' : choice.name }]
  }
  const choices = searchBrands(query).map(brand => {
    const selected = suggestedRoute(brand, query)
    return selected.domain === 'xiaomi_miio' && !/miio/i.test(query)
      ? { ...xiaomi, brand: '米家 · 小米' }
      : { ...selected, brand: brand.name }
  }).sort((a, b) => Number(b.domain === 'xiaomi_home') - Number(a.domain === 'xiaomi_home'))
  if (!term) choices.push({ ...routeFor('sonoff')!, brand: 'Sonoff · 易微联' })
  return choices
}

// Only the configured origin and curated paths may be opened. No HA-provided URLs.
export function links(state: HAState, info: Guidance, domain: string) {
  const origin = state.status === 'connected' && instanceUrl(state.url)
  if (!origin) return {}
  const dashboard = new URL('/config/integrations', origin).href
  const selected = projects.find(item => item.domain === domain)
  if (!selected) return { dashboard, setup: configLink(state.url, domain) }
  const setup = new URL('/config/integrations/dashboard/add?domain=' + selected.domain, origin).href
  const [owner, repository] = selected.repository.split('/')
  const project = new URL('/marketplace/repository', origin)
  project.search = new URLSearchParams({ owner, repository, category: 'integration' }).toString()
  return { dashboard, setup, project: info.marketplace === true ? project.href : undefined }
}

export type Step = 'install' | 'configure' | 'discover' | 'manage'
export type Selection = { domain: string; model?: string; discovery?: boolean }
export type Journey = {
  version: number; selection: Selection; step: Step; before: string[]; previous: string[]; started: number
}
const key = (userId: string) => 'home.onboarding.' + userId

export function remember(userId: string, value?: Journey) {
  try {
    if (value) sessionStorage.setItem(key(userId), JSON.stringify(value))
    else sessionStorage.removeItem(key(userId))
  } catch { /* A private browser can still resume in memory on focus. */ }
}

export function pendingJourney(userId: string): Journey | undefined {
  try {
    const data = JSON.parse(sessionStorage.getItem(key(userId)) ?? 'null')
    const ids = (list: unknown) => Array.isArray(list) && list.length <= 20000 &&
      list.every(id => typeof id === 'string' && id.length <= 255)
    if (data && Number.isSafeInteger(data.version) && data.version > 0 && Number.isFinite(data.started) &&
        Date.now() - data.started < 24 * 60 * 60 * 1000 && data.started <= Date.now() &&
        ['install', 'configure', 'discover', 'manage'].includes(data.step) &&
        typeof data.selection?.domain === 'string' && /^[a-z0-9_]{1,64}$/.test(data.selection.domain) &&
        (!data.selection.model || typeof data.selection.model === 'string') && ids(data.before) && ids(data.previous)) {
      return data
    }
  } catch { /* Ignore unavailable or corrupted storage. */ }
}

export function baseline(state: HAState, guidance: Guidance, selection: Selection) {
  const before = state.devices.map(item => item.id)
  const previous = before.filter(id => guidance.sources[id]?.domain === selection.domain)
  return { before, previous }
}
