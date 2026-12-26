import { expect, test } from '@playwright/test'
import { buildingLayers, slabDepth } from '../src/building'
import { roomAt, type Level } from '../src/plan'

function level(id: string, elevation: number, ...heights: number[]): Level {
  const rooms = heights.map((height, i) => ({ ...roomAt(id + i, i * 400, 0), height }))
  return { id, name: id, elevation, rooms }
}

test('立体分层忽略空层，按标高排序，隐藏中间层后仍保留实际高差', () => {
  const empty = level('empty', 300)
  const levels = [level('upper', 620, 280), empty, level('below', -320, 280), level('ground', 0, 280)]
  const original = structuredClone(levels)
  expect(buildingLayers([empty], 200)).toEqual([])
  expect(buildingLayers(levels, 0).map(l => l.base)).toEqual([-320, 0, 620])
  const visible = levels.filter(l => l.id !== 'ground')
  expect(buildingLayers(visible, 0).map(l => l.base)).toEqual([-320, 620])
  expect(buildingLayers(visible, 200).map(l => l.base)).toEqual([-320, 820])
  expect(levels).toEqual(original)
})

test('过近楼层只在展开时按最高房间和楼板留出净距，后续楼层随之抬升', () => {
  const levels = [level('ground', 0, 280, 420, 300), level('upper', 250, 280), level('top', 800, 280)]
  const original = structuredClone(levels)
  const extra = 180
  const [lower, middle, top] = buildingLayers(levels, extra)
  expect(lower.height).toBe(420)
  expect(middle.base - slabDepth - (lower.base + lower.height)).toBeGreaterThanOrEqual(extra)
  expect(top.base - middle.base).toBe(550 + extra)
  expect(buildingLayers(levels, 0).map(l => l.base)).toEqual([0, 250, 800])
  expect(levels).toEqual(original)
})
