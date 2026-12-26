import type { Level } from './plan'

// All distances are centimetres. The room's clear height, slab and floor-to-floor
// elevation are independent. Only the display origin changes when layers separate.
export const slabDepth = 15
export type Layer = { level: Level; base: number; height: number }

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
