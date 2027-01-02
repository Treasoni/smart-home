import { instanceUrl, type HAState } from './ha'

// Curated links only. The live catalog, installation and updates belong to HA.
export const projects = [
  {
    domain: 'xiaomi_home', name: 'Xiaomi Home', repository: 'XiaoMi/ha_xiaomi_home', keywords: '小米 米家 xiaomi_home',
    note: '核对米家账号地区并在 HA 按提示授权。此项目使用 xiaomi_home，内置同名集成使用 xiaomi_miio。',
  },
  {
    domain: 'sonoff', name: 'Sonoff LAN', repository: 'AlexxIT/SonoffLAN', keywords: '易微联 eWeLink 继电器 开关',
    note: '适用于部分使用易微联原厂固件的设备。核对账号要求，局域网发现需要 mDNS。',
  },
  {
    domain: 'localtuya', name: 'LocalTuya', repository: 'rospogrigio/localtuya', keywords: '涂鸦 智能生活 Smart Life',
    note: '先核对型号和协议版本。需要设备 ID 和本地密钥，仅在可信的 HA 实例中填写。',
  },
  {
    domain: 'xiaomi_miot', name: 'Xiaomi Miot', repository: 'al-one/hass-xiaomi-miot', keywords: '米家 小米 MIoT',
    note: '先核对设备型号和接入模式。只有支持 MIoT 本地协议的型号才能使用相应的本地功能。',
  },
]

const normalize = (value: string) => value.normalize('NFKC').toLowerCase().replace(/[\s_.-]/g, '')

export function searchProjects(query: string) {
  const words = query.trim().split(/\s+/).map(normalize)
  return projects.filter(project => {
    const fields = [project.name, project.repository, project.keywords].map(normalize)
    return words.every(word => fields.some(field => field.includes(word)))
  })
}

// A version indicates whether to offer a shortcut, never whether HA has enabled the panel.
export function marketplaceSupport(version: string | null) {
  const match = version?.trim().match(/^(\d{4})\.(0?[1-9]|1[0-2])(?:\.\d+)?$/)
  if (!match) return 'unknown'
  const [, year, month] = match
  return Number(year) * 100 + Number(month) >= 202611 ? 'supported' : 'legacy'
}

export function marketplaceLink(state: Pick<HAState, 'url' | 'status' | 'version'>) {
  if (state.status !== 'connected' || marketplaceSupport(state.version) !== 'supported') return
  const url = instanceUrl(state.url)
  if (url) return new URL('/marketplace', url).href
}

export type InventoryIds = { devices: Set<string>; independent: Set<string> }

type Snapshot = Pick<HAState, 'devices' | 'entities'>

export function inventoryBaseline(snapshot: Snapshot) {
  return {
    devices: new Set(snapshot.devices.map(item => item.id)),
    // An existing entity that loses its parent device is not new.
    registry: new Set(snapshot.entities.map(item => item.registry_id)),
  }
}

export function newInventory(before: ReturnType<typeof inventoryBaseline>, snapshot: Snapshot): InventoryIds {
  const devices = new Set<string>()
  const independent = new Set<string>()
  for (const item of snapshot.devices) {
    if (!before.devices.has(item.id)) devices.add(item.id)
  }
  for (const item of snapshot.entities) {
    if (!item.device_id && item.registry_id && !before.registry.has(item.registry_id)) independent.add(item.registry_id)
  }
  return { devices, independent }
}
