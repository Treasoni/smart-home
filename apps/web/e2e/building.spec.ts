import { expect, test } from '@playwright/test'
import * as THREE from 'three'
import { alignVisibleLevels, buildingLayers, slabDepth } from '../src/building'
import { createFurnitureModels } from '../src/FurnitureModels'
import { createImmersiveMaterials, roomLights } from '../src/immersiveMaterials'
import { edges, furniture, roomAt, type ItemKind, type Level } from '../src/plan'

function level(id: string, elevation: number, ...heights: number[]): Level {
  const rooms = heights.map((height, i) => ({ ...roomAt(id + i, i * 400, 0), height }))
  return { id, name: id, elevation, rooms }
}

test('成员视图用已授权的洞口逐层对齐，断开后恢复独立原点', () => {
  const input = ['a', 'b', 'c', 'd'].map((id, i) => level(id, i * 300, 280))
  const opening = { id: 'a-b', kind: 'opening' as const, width: 75, depth: 50,
    lower_room_id: 'a0', upper_room_id: 'b0', upper_level_id: 'b',
    x: 200, y: 40, upper_x: 70, upper_y: 100 }
  input[0].structures = [opening]
  input[1].structures = [{ ...opening, id: 'b-c', lower_room_id: 'b0', upper_room_id: 'c0',
    upper_level_id: 'c', x: 100, y: 200, upper_x: 120, upper_y: 60 }]
  const original = structuredClone(input)
  const aligned = alignVisibleLevels(input)
  expect(aligned.map(l => [l.rooms[0].x, l.rooms[0].y])).toEqual([[0, 0], [130, -60], [110, 80], [0, 0]])
  const second = aligned[1].structures![0]
  expect(second).toMatchObject({ x: 230, y: 140, upper_x: 230, upper_y: 140 })
  expect(second.upper_y! - aligned[2].rooms[0].y).toBe(60)
  expect(input).toEqual(original)
})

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

test('近墙随相机朝向变淡，只有房间中已绑定且亮起的灯参与墙面反光', () => {
  const room = roomAt('home', 100, 300)
  room.items = [{ kind: 'lamp', x: 160, y: 35, height: 165, rotation: 0, binding_id: 'lamp' }]
  const lights = roomLights(room, ['lamp'])
  expect(lights).toEqual([{ id: 'lamp', on: true, x: 160, y: 35, height: 147 }])
  const off = roomLights(room, ['other'])
  expect(off).toEqual([{ ...lights[0], on: false }])
  room.items[0].binding_id = null
  expect(roomLights(room, ['lamp'])).toEqual([])

  const style = createImmersiveMaterials(true)
  const north = edges(room)[0]
  const lit = style.wall(north, 0, 400, 0, 280, 280, lights, false)
  const dark = style.wall(north, 0, 400, 0, 280, 280, [], false)
  const hasWarmBounce = (mesh: THREE.Mesh) => {
    const color = mesh.geometry.attributes.color
    return Array.from({ length: color.count }, (_, i) => color.getX(i) > color.getZ(i)).some(Boolean)
  }
  try {
    expect(hasWarmBounce(lit)).toBe(true)
    expect(hasWarmBounce(dark)).toBe(false)
    const { position, color } = lit.geometry.attributes
    style.updateLights(room, off)
    expect(hasWarmBounce(lit)).toBe(false)
    style.updateLights(room, lights)
    expect(hasWarmBounce(lit)).toBe(true)
    expect(lit.geometry.attributes.position).toBe(position)
    expect(lit.geometry.attributes.color).toBe(color)
    style.orient(new THREE.Vector3(0, 1, 2))
    const far = lit.material.opacity
    style.orient(new THREE.Vector3(0, 1, -2))
    expect(lit.material.opacity).toBeLessThan(far)
    expect(lit.material.depthWrite).toBe(false)
  } finally {
    lit.geometry.dispose()
    dark.geometry.dispose()
    style.dispose()
  }
})

test('T-30 同色灯罩切换 100 次复用材质，其他灯和几何保持原样', () => {
  const models = createFurnitureModels(false)
  const style = createImmersiveMaterials(false)
  const item = { kind: 'lamp' as const, x: 0, y: 0, rotation: 0, binding_id: 'lamp' }
  const lamp = models.build(item), other = models.build({ ...item, binding_id: 'other' })
  style.furnish(lamp)
  style.furnish(other)
  const toggle = models.lampSwitch(lamp)
  const shade = lamp.children.at(-1) as THREE.Mesh
  const neighbour = other.children.at(-1) as THREE.Mesh
  const { geometry, material } = shade
  models.prune()
  style.prune()
  try {
    toggle(true)
    const bright = shade.material
    expect(bright).not.toBe(material)
    for (let i = 0; i < 100; i++) {
      toggle(i % 2 === 1)
      expect(shade.geometry).toBe(geometry)
      expect(shade.material).toBe(i % 2 ? bright : material)
      expect(neighbour.material).toBe(material)
    }
  } finally {
    style.dispose()
    models.dispose()
  }
})

test('沉浸模式增强内置家具细节后仍保持缩放后的碰撞范围', () => {
  const models = createFurnitureModels(true, true)
  try {
    for (const kind of Object.keys(furniture) as ItemKind[]) {
      const { width, depth, height } = furniture[kind]
      const item = { kind, width: width * 2, depth, height, x: 0, y: 0, rotation: 0, binding_id: null }
      const box = new THREE.Box3().setFromObject(models.build(item), true)
      expect(Math.max(-box.min.x, box.max.x), kind).toBeLessThanOrEqual(width + .01)
      expect(Math.max(-box.min.z, box.max.z), kind).toBeLessThanOrEqual(depth / 2 + .01)
      expect(box.min.y, kind).toBeGreaterThanOrEqual(-.01)
      expect(box.max.y, kind).toBeLessThanOrEqual(height + .01)
    }
  } finally {
    models.dispose()
  }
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
