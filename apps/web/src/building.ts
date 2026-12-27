import type { Level } from './plan'

// All distances are centimetres. The room's clear height, slab and floor-to-floor
// elevation are independent. Only the display origin changes when layers separate.
export const slabDepth = 15
export type Layer = { level: Level; base: number; height: number }

// Each member floor has its own origin. A visible opening supplies a shared
// point on two adjacent floors, without needing the private building origin.
export function alignVisibleLevels(levels: Level[]): Level[] {
  let dx = 0, dy = 0
  return levels.map((level, index) => {
    const link = level.structures?.find(s => s.upper_level_id === levels[index + 1]?.id)
    const rooms = level.rooms.map(r => ({ ...r, x: r.x + dx, y: r.y + dy }))
    const structures = level.structures?.map(s => ({
      ...s, x: s.x + dx, y: s.y + dy, upper_x: s.x + dx, upper_y: s.y + dy,
    }))
    dx = link?.upper_x !== undefined ? dx + link.x - link.upper_x : 0
    dy = link?.upper_y !== undefined ? dy + link.y - link.upper_y : 0
    return { ...level, rooms, structures }
  })
}

export function buildingLayers(levels: Level[], extra: number): Layer[] {
  const layers: Layer[] = []
  for (const level of levels.filter(l => l.rooms.length).sort((a, b) => a.elevation - b.elevation)) {
    const lower = layers.at(-1)
    let base = level.elevation
    if (extra > 0 && lower) {
      const rise = level.elevation - lower.level.elevation
      base = lower.base + Math.max(rise, lower.height + slabDepth + 1) + extra
    }
    layers.push({ level, base, height: Math.max(...level.rooms.map(r => r.height)) })
  }
  return layers
}
