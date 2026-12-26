import type { Edge, PlanRoom, Wall } from './plan'

export const finishes = {
  paint: { label: '乳胶漆', color: '#f9f1e3', scale: 100 },
  oak: { label: '橡木', color: '#f1cba0', scale: 240 },
  tile: { label: '瓷砖', color: '#b5ccc5', scale: 120 },
  marble: { label: '大理石', color: '#f0eee9', scale: 160 },
  concrete: { label: '微水泥', color: '#c6c1b9', scale: 150 },
  brick: { label: '红砖', color: '#d99472', scale: 100 },
  texture: { label: '本地贴图', color: '#ffffff', scale: 100 },
}
export type Finish = {
  material: keyof typeof finishes
  color?: string
  texture_id?: string
  scale?: number
  rotation?: 0 | 90 | 180 | 270
}
type Base = 'walls' | 'floor' | 'ceiling'
export type Target = Base | 'wall'
export type Surfaces = Partial<Record<Base, Finish>> & { overrides?: { wall: Wall; finish: Finish }[] }

export const finishColor = (finish: Finish) => finish.color ?? finishes[finish.material].color
export const repeatSize = (finish: Finish) => finish.scale ?? finishes[finish.material].scale
export const wallFinish = (room: PlanRoom, wall: Wall) =>
  room.surfaces?.overrides?.find(entry => entry.wall === wall)?.finish ?? room.surfaces?.walls

export function defaultFinish(target: Target): Finish {
  if (target === 'floor') return { material: 'oak' }
  if (target === 'ceiling') return { material: 'paint', color: '#fffaf1' }
  return { material: 'paint' }
}

export function allFinishes(surfaces: Surfaces) {
  return [surfaces.walls, surfaces.floor, surfaces.ceiling, ...(surfaces.overrides ?? []).map(row => row.finish)]
    .filter((f): f is Finish => f !== undefined)
}

export function textureIds(rooms: PlanRoom[]) {
  const ids = new Set<string>()
  for (const { surfaces } of rooms) {
    if (surfaces) for (const finish of allFinishes(surfaces)) if (finish.texture_id) ids.add(finish.texture_id)
  }
  return ids
}

export function surfaceError(surfaces: Surfaces, edges: Edge[]) {
  if (!surfaces || !allFinishes(surfaces).length) return '请指定装修材质'
  const seen = new Set<Wall>()
  for (const { wall } of surfaces.overrides ?? []) {
    if (seen.has(wall) || !edges.some(e => e.wall === wall)) return '请检查单面墙的材质设置'
    seen.add(wall)
  }
  for (const f of allFinishes(surfaces)) {
    if (!f || !Object.hasOwn(finishes, f.material)) return '请选择有效的装修材质'
    if (f.color !== undefined && !/^#[0-9a-f]{6}$/i.test(f.color)) return '请填写六位十六进制颜色'
    if (f.scale !== undefined && (!Number.isInteger(f.scale) || f.scale < 10 || f.scale > 600)) {
      return '平铺宽度须为 10 至 600 厘米的整数'
    }
    if (f.rotation !== undefined && ![0, 90, 180, 270].includes(f.rotation)) return '请选择有效的贴图方向'
    if (f.material === 'texture' ? !f.texture_id : f.texture_id !== undefined) return '请从本地贴图库选择贴图'
  }
  return ''
}

// Keep only explicit finishes in a plan. Restoring the last one reproduces
// the original room shape, so old layouts keep their previous appearance.
function withSurfaces(room: PlanRoom, surfaces: Surfaces): PlanRoom {
  if (!surfaces.overrides?.length) delete surfaces.overrides
  const result = { ...room }
  if (Object.keys(surfaces).length) result.surfaces = surfaces
  else delete result.surfaces
  return result
}

export function applyFinish(room: PlanRoom, target: Target, wall: Wall, finish?: Finish, unify = false) {
  const surfaces = { ...room.surfaces }
  if (target === 'wall') {
    surfaces.overrides = (surfaces.overrides ?? []).filter(row => row.wall !== wall)
    if (finish) surfaces.overrides.push({ wall, finish })
  } else {
    if (finish) surfaces[target] = finish
    else delete surfaces[target]
    if (target === 'walls' && unify) delete surfaces.overrides
  }
  return withSurfaces(room, surfaces)
}

// Wall identifiers follow the starting vertex. A split inherits the old
// finish on both segments. A merge retains the preceding segment's finish.
export function remapSurfaces(room: PlanRoom, map: (wall: Wall) => Wall[]) {
  if (!room.surfaces?.overrides) return room
  const overrides = room.surfaces.overrides.flatMap(row =>
    map(row.wall).map(wall => ({ wall, finish: row.finish })))
  return withSurfaces(room, { ...room.surfaces, overrides })
}
