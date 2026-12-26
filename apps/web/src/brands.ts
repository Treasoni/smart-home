import type { Device } from './ha'

export const categories = ['照明', '传感器', '开关插座', '家电', '影音'] as const
export type Category = typeof categories[number]

type Integration = {
  domain: string
  name: string
  via: string
  keywords?: string
  prepare: string
  configure: string
}

export type Brand = {
  name: string
  description: string
  categories: Category[]
  manufacturers: string[]
  integrations: Integration[]
}

function matterBridge(model: string): Integration {
  return {
    domain: 'matter', name: 'Matter', via: 'Matter 网桥', keywords: model,
    prepare: '确认 ' + model + ' 的固件支持 Matter 桥接。官方支持 HA OS 的 Matter Server 应用。HA Container 需自行维护外部 Matter Server。',
    configure: '先在 HA 配置 Matter。已有该集成时，用 HA 手机伴侣应用添加 Matter 设备，扫描网桥提供的配对码。部分子设备可能不会同步。',
  }
}

// Each domain identifies a built-in HA integration and its official documentation.
// Manufacturer aliases only suggest inventory candidates, never compatibility.
export const brands: Brand[] = [
  {
    name: 'Philips Hue', description: '飞利浦 · 智能灯与传感器',
    categories: ['照明', '传感器'], manufacturers: ['Philips Hue', 'Signify', 'Signify Netherlands B.V.', 'Philips', '飞利浦'],
    integrations: [{
      domain: 'hue', name: 'Philips Hue', via: 'Hue 网桥',
      prepare: '先在 Hue 应用中为网桥添加灯或传感器，确认 HA 能访问网桥。',
      configure: '选择发现的网桥，或输入网桥 IP。按提示按下网桥上的配对按钮。',
    }],
  },
  {
    name: '小米 Xiaomi', description: '米家 · 家电与蓝牙传感器',
    categories: ['家电', '传感器', '开关插座'], manufacturers: ['Xiaomi', '小米', '米家', 'Mijia', 'Xiaomi Mijia'],
    integrations: [{
      domain: 'xiaomi_miio', name: 'Xiaomi Home', via: '米家 Wi-Fi', keywords: '净化器 风扇 插座',
      prepare: '部分净化器、风扇和插座支持此方式。先在米家应用中添加设备，核对型号与账号地区。',
      configure: '在 HA 登录小米账号，选择与米家应用一致的地区，再选择兼容的设备。',
    }, {
      domain: 'xiaomi_ble', name: 'Xiaomi BLE', via: '蓝牙 BLE', keywords: 'MiBeacon 温湿度计 Bluetooth',
      prepare: '适用于部分 MiBeacon 温湿度计等传感器，不支持蓝牙 Mesh。请先在 HA 启用蓝牙。',
      configure: '让传感器在接收范围内广播，选择发现的设备。加密型号可能需要在 HA 提供绑定密钥。',
    }],
  },
  {
    name: 'Aqara', description: '绿米 · 门窗传感器与开关',
    categories: ['传感器', '开关插座'], manufacturers: ['Aqara', 'LUMI', 'Lumi United Technology Co., Ltd.', '绿米'],
    integrations: [{
      domain: 'homekit_controller', name: 'HomeKit Device', via: 'HomeKit 网关',
      prepare: '确认网关支持 HomeKit、处于待配对状态并与 HA 在同一局域网。准备网关的 HomeKit 配对码。',
      configure: '在 HA 的已发现设备中选择网关，输入配对码。仅能同步网关通过 HomeKit 提供的设备。',
    }, {
      domain: 'zha', name: 'Zigbee Home Automation', via: 'Zigbee 直连', keywords: '协调器',
      prepare: '适用于兼容的 Zigbee 子设备。HA 需接入受支持的协调器，设备无法同时加入两个 Zigbee 网络。',
      configure: '配置 ZHA 协调器。已有 ZHA 时直接进入该集成，点击添加设备，让子设备进入配对模式。',
    }, matterBridge('Aqara Hub M2 等网关')],
  },
  {
    name: 'Yeelight', description: '易来 · 智能灯泡与灯带',
    categories: ['照明'], manufacturers: ['Yeelight', '易来'],
    integrations: [{
      domain: 'yeelight', name: 'Yeelight', via: '局域网 Wi-Fi',
      prepare: '确认灯具支持局域网控制，并在 Yeelight 应用中开启 LAN Control。部分型号没有此选项。',
      configure: '在 HA 选择自动发现的灯具，或输入灯具的局域网 IP。',
    }],
  },
  {
    name: 'Tuya', description: '涂鸦智能 · 智能生活设备',
    categories: ['开关插座', '照明', '传感器', '家电'], manufacturers: ['Tuya', 'Tuya Smart', 'Smart Life', '涂鸦智能'],
    integrations: [{
      domain: 'tuya', name: 'Tuya', via: '涂鸦云', keywords: '蓝牙网关 Smart Life',
      prepare: '先通过涂鸦智能或智能生活（Smart Life）应用添加设备。蓝牙设备需适配的网关，接入依赖云服务。',
      configure: '将应用中“账号与安全”的用户码填入 HA，再用应用扫码授权。新增设备后可先在 HA 重新加载 Tuya。',
    }],
  },
  {
    name: 'TP-Link', description: '普联 · Tapo 与 Kasa 插座及灯具',
    categories: ['开关插座', '照明'], manufacturers: ['TP-Link', 'Tapo', 'Kasa', '普联'],
    integrations: [{
      domain: 'tplink', name: 'TP-Link Smart Home', via: '局域网 Wi-Fi',
      prepare: '先在 Tapo 或 Kasa 应用中完成配网，核对官方型号列表。部分设备需要启用第三方兼容性。',
      configure: '选择发现的设备或输入 IP。Tapo 及较新的 Kasa 设备还需在 HA 输入 TP-Link 账号信息。',
    }],
  },
  {
    name: 'IKEA', description: '宜家 · TRÅDFRI 灯具与遥控器',
    categories: ['照明', '开关插座'], manufacturers: ['IKEA', 'IKEA of Sweden', '宜家'],
    integrations: [{
      domain: 'tradfri', name: 'IKEA TRÅDFRI', via: 'TRÅDFRI 网关',
      prepare: '准备 TRÅDFRI 网关和底部的安全密钥。此集成不适用于 DIRIGERA 网关。',
      configure: '选择发现的网关或输入网关 IP，在 HA 输入安全密钥。可见功能取决于网关与设备型号。',
    }, matterBridge('DIRIGERA 网关')],
  },
  {
    name: 'Roborock', description: '石头科技 · 扫地机器人',
    categories: ['家电'], manufacturers: ['Roborock', '石头科技'],
    integrations: [{
      domain: 'roborock', name: 'Roborock', via: '石头云账号',
      prepare: '请确认设备已绑定 Roborock 应用且可以访问云服务。只绑定米家的设备不能通过此账号导入。',
      configure: '在 HA 输入 Roborock 账号邮箱，按提示完成验证码登录，核对返回的设备。',
    }],
  },
  {
    name: 'Shelly', description: '智能插座与继电器',
    categories: ['开关插座', '传感器'], manufacturers: ['Shelly', 'Allterco Robotics'],
    integrations: [{
      domain: 'shelly', name: 'Shelly', via: '局域网 IP', keywords: 'CoIoT',
      prepare: '先将设备接入 HA 可访问的网络。第一代设备需启用 CoIoT，蓝牙 BLU 系列需另查兼容方式。',
      configure: '选择发现的设备或输入设备 IP。若启用了设备身份验证，按 HA 提示登录。',
    }],
  },
  {
    name: 'SwitchBot', description: '窗帘电机与温湿度计',
    categories: ['家电', '传感器'], manufacturers: ['SwitchBot', 'Woan Technology'],
    integrations: [{
      domain: 'switchbot', name: 'SwitchBot Bluetooth', via: '蓝牙 BLE',
      prepare: '在 HA 启用蓝牙，确认设备在覆盖范围内。窗帘等设备需先在 SwitchBot 应用中完成校准。',
      configure: '选择发现的蓝牙设备并按提示配对。部分型号还需在 HA 登录 SwitchBot 账号。',
    }],
  },
  {
    name: 'Sonos', description: '搜诺思 · 无线音箱与回音壁',
    categories: ['影音'], manufacturers: ['Sonos', 'Sonos, Inc.', '搜诺思'],
    integrations: [{
      domain: 'sonos', name: 'Sonos', via: '局域网 UPnP',
      prepare: '用 Sonos 应用设置音箱，在应用中启用 UPnP，并确认 HA 与音箱能在局域网内互相访问。',
      configure: '在 HA 选择发现的 Sonos 系统，确认添加并检查音箱列表。',
    }],
  },
  {
    name: 'Nanoleaf', description: '奇光板 · 氛围灯与拼接灯板',
    categories: ['照明'], manufacturers: ['Nanoleaf', '奇光板'],
    integrations: [{
      domain: 'nanoleaf', name: 'Nanoleaf', via: '局域网 Wi-Fi', keywords: 'Shapes Lines Canvas',
      prepare: '先为 Shapes、Lines 或 Canvas 等支持的灯板配网。请核对系列，此方式不支持 Nanoleaf Remote。',
      configure: '选择 HA 发现的灯板，按提示操作控制器上的电源按钮，允许本地配对。',
    }],
  },
]

const normalize = (value: string) => value.normalize('NFKD').toLowerCase().replace(/[\p{M}\s._·-]/gu, '')
const manufacturers = new Map(brands.flatMap(brand =>
  brand.manufacturers.map(alias => [normalize(alias), brand] as const)))

export function deviceBrand(device: Device) {
  return manufacturers.get(normalize(device.manufacturer ?? ''))
}

function routeKeywords(item: Integration) {
  return [item.name, item.domain, item.via, item.keywords ?? ''].map(normalize).join('|')
}

export function suggestedRoute(brand: Brand, query: string) {
  const terms = query.trim().split(/\s+/).map(normalize).filter(Boolean)
  const scores = brand.integrations.map(item => {
    const text = routeKeywords(item)
    return terms.filter(word => text.includes(word)).length
  })
  return brand.integrations[scores.indexOf(Math.max(...scores))]
}

export function searchBrands(query: string, category?: Category) {
  const terms = query.trim().split(/\s+/).map(normalize)
  return brands.filter(brand => {
    if (category && !brand.categories.includes(category)) return false
    const fields = [brand.name, brand.description, ...brand.categories, ...brand.manufacturers]
    const text = [...fields.map(normalize), ...brand.integrations.map(routeKeywords)].join('|')
    return terms.every(word => text.includes(word))
  })
}

// Use only the normalized origin saved by the API and a built-in domain from this directory.
export function configLink(origin: string | null, domain: string) {
  if (!origin || !brands.some(brand => brand.integrations.some(item => item.domain === domain))) return
  try {
    const url = new URL(origin)
    if (!['http:', 'https:'].includes(url.protocol) || url.origin !== origin) return
    url.pathname = '/config/integrations/dashboard/add'
    url.searchParams.set('domain', domain)
    return url.href
  } catch {
    return
  }
}
