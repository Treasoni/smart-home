import { coversPoint, cutsBox, surroundsBox } from './geometry'
import type { Item, PlanRoom, Point } from './plan'

export const materials = {
  fabric: '织物', leather: '皮革', wood: '木纹', metal: '金属', stone: '石材', matte: '哑光',
}
export type Material = keyof typeof materials
export const categories = ['座椅', '桌几', '床具', '收纳', '灯具'] as const
type Category = typeof categories[number]

function model(label: string, category: Category, width: number, depth: number, height: number,
  material: Material, color: string, keywords: string) {
  return { label, category, width, depth, height, material, color, keywords }
}

// Local dimensions in centimetres. Keep in sync with the API's DEFAULT_DIMENSIONS.
export const furniture = {
  sofa: model('沙发', '座椅', 200, 85, 85, 'fabric', '#899e91', '双人沙发 客厅'),
  armchair: model('单人沙发', '座椅', 85, 82, 82, 'leather', '#be794e', '扶手椅 休闲椅 客厅'),
  coffee_table: model('茶几', '桌几', 100, 55, 40, 'stone', '#d8c8b2', '矮桌 咖啡桌 客厅'),
  tv_console: model('电视柜', '收纳', 180, 42, 50, 'wood', '#ac7751', '地柜 客厅'),
  chair: model('餐椅', '座椅', 48, 52, 84, 'fabric', '#748b96', '椅子 书椅 餐厅'),
  table: model('木桌', '桌几', 120, 75, 77, 'wood', '#b37a4e', '餐桌 桌子 餐厅'),
  bench: model('长凳', '座椅', 120, 40, 45, 'wood', '#b9956d', '长椅 换鞋凳 玄关'),
  ottoman: model('圆墩', '座椅', 54, 54, 42, 'fabric', '#c08068', '圆凳 脚凳 坐墩 客厅'),
  bed: model('双人床', '床具', 160, 200, 106, 'fabric', '#adbbc2', '大床 卧室'),
  single_bed: model('单人床', '床具', 100, 200, 96, 'fabric', '#98a78c', '小床 儿童床 卧室'),
  nightstand: model('床头柜', '收纳', 50, 40, 52, 'wood', '#c09872', '边柜 卧室'),
  wardrobe: model('衣柜', '收纳', 160, 60, 210, 'matte', '#dfd4bf', '衣橱 大衣柜 卧室'),
  desk: model('书桌', '桌几', 140, 65, 75, 'wood', '#b89068', '办公桌 电脑桌 书房'),
  bookcase: model('书柜', '收纳', 90, 35, 180, 'wood', '#946548', '书架 置物架 书房'),
  dresser: model('斗柜', '收纳', 100, 45, 85, 'matte', '#778c81', '抽屉柜 五斗柜 边柜 卧室'),
  lamp: model('落地灯', '灯具', 40, 40, 165, 'fabric', '#f7e7ca', '灯光 照明 客厅 卧室'),
}

const imported = { label: '自定义家具', category: '其他' as const, width: 100, depth: 100, height: 100,
  material: 'matte' as const, color: '#b9a996' }

export function preset(item: Item) {
  return item.kind === 'custom' ? imported : furniture[item.kind]
}

export function appearance(item: Item) {
  const base = preset(item)
  return { material: item.material ?? base.material, color: item.color ?? base.color }
}

export const validColor = (value: string) => /^#[0-9a-fA-F]{6}$/.test(value)

export function itemSize(item: Item) {
  const defaults = preset(item)
  return { width: item.width ?? defaults.width, depth: item.depth ?? defaults.depth, height: item.height ?? defaults.height }
}

export const degrees = (angle: number) => ((Math.round(angle) % 360) + 360) % 360
export const dot = (p: Point, q: Point) => p.x * q.x + p.y * q.y
export const difference = (p: Point, q: Point) => ({ x: p.x - q.x, y: p.y - q.y })

const epsilon = 1e-7 // centimetres; permit contact, including along a sloped wall
const directions = Array.from({ length: 360 }, (_, angle) => {
  const radians = angle * Math.PI / 180
  const x = angle % 180 === 90 ? 0 : Math.cos(radians)
  const y = angle % 180 === 0 ? 0 : Math.sin(radians)
  return { u: { x, y }, v: { x: -y, y: x } }
})

export function axes(item: Item) {
  return directions[degrees(item.rotation)]
}

export function localPoint(item: Item, p: Point) {
  const { u, v } = axes(item)
  const d = difference(p, item)
  return { x: dot(d, u), y: dot(d, v) }
}

export function corners(item: Item) {
  const { u, v } = axes(item)
  const { width, depth } = itemSize(item)
  const corner = (x: number, y: number) => ({
    x: item.x + (x * width * u.x + y * depth * v.x) / 2,
    y: item.y + (x * width * u.y + y * depth * v.y) / 2,
  })
  return [corner(-1, -1), corner(1, -1), corner(1, 1), corner(-1, 1)]
}

// The support distance from the centre to the farthest corner along a unit axis.
export function reach(item: Item, axis: Point) {
  const { u, v } = axes(item)
  const { width, depth } = itemSize(item)
  return (Math.abs(dot(u, axis)) * width + Math.abs(dot(v, axis)) * depth) / 2
}

// The axis-aligned envelope is only for clamping, label layout and quick rejection.
export function footprint(item: Item) {
  const { u } = axes(item)
  const { width, depth } = itemSize(item)
  return { width: Math.abs(u.x) * width + Math.abs(u.y) * depth, depth: Math.abs(u.y) * width + Math.abs(u.x) * depth }
}

type WallPiece = { a: Point; b: Point }

// Solid wall segments are supplied in the room's coordinates for open plans.
// The centre determines ownership. Only the physical perimeter limits the footprint.
export function fits(room: PlanRoom, item: Item, walls?: WallPiece[]) {
  if (walls) {
    if (item.x < 0 || item.y < 0 || item.x > room.width || item.y > room.depth ||
        (room.vertices && !coversPoint(room.vertices, item))) return false
    const { width, depth } = itemSize(item)
    return !walls.some(({ a, b }) => cutsBox(localPoint(item, a), localPoint(item, b), { x: 0, y: 0 },
      width - 2 * epsilon, depth - 2 * epsilon))
  }
  const box = footprint(item)
  if (Math.min(item.x, room.width - item.x) < box.width / 2 - epsilon ||
      Math.min(item.y, room.depth - item.y) < box.depth / 2 - epsilon) return false
  if (!room.vertices) return true
  // Transform the room, including any concave notches, into item coordinates.
  const { width, depth } = itemSize(item)
  return surroundsBox(room.vertices.map(p => localPoint(item, p)), { x: 0, y: 0 },
    width - 2 * epsilon, depth - 2 * epsilon)
}

export function collide(a: Item, b: Item) {
  const d = difference(a, b)
  const p = axes(a), q = axes(b)
  for (const axis of [p.u, p.v, q.u, q.v]) {
    if (Math.abs(dot(d, axis)) >= reach(a, axis) + reach(b, axis) - epsilon) return false
  }
  return true
}

export function itemError(room: PlanRoom, it: Item, walls?: WallPiece[]) {
  if (it.kind === 'custom') {
    if (!it.model_id || it.width == null || it.depth == null || it.height == null) return '请选择完整的自定义家具'
  } else if (!Object.hasOwn(furniture, it.kind) || it.model_id != null) return '请选择模型库内的家具'
  if (it.material !== undefined && !Object.hasOwn(materials, it.material)) return '请选择有效的家具材质'
  if (it.color !== undefined && !validColor(it.color)) return '请填写六位十六进制颜色，例如 #A46C52'
  if (it.binding_id && it.kind !== 'lamp') return '只有落地灯可以关联灯具'
  if (!Number.isInteger(it.rotation) || it.rotation < 0 || it.rotation > 359) return '旋转角度须为 0 至 359 的整数'
  if (!Number.isInteger(it.x) || !Number.isInteger(it.y)) return '家具中心须使用整数厘米'
  for (const n of [it.width, it.depth]) {
    if (n !== undefined && (!Number.isInteger(n) || n < 10 || n > 2000)) return '家具宽度和进深须在 0.1 至 20 米之间'
  }
  if (it.height !== undefined && (!Number.isInteger(it.height) || it.height < 10 || it.height > room.height)) {
    return '家具高度至少 0.1 米，且不能超过墙高'
  }
  if (fits(room, it, walls)) return ''
  const label = preset(it).label
  return walls ? '家具或灯具的中心须留在所属分区内，占地不能穿过实体墙或楼层外框，请调整' + label :
    '家具超出房间，请调整' + label + '的位置或尺寸'
}
