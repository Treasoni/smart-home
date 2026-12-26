import { expect, test } from '@playwright/test'
import * as THREE from 'three'
import { createSurfaceMaterials } from '../src/surfaceMaterials'
import type { Finish } from '../src/surfaces'

// Three only needs dimensions for projecting UVs without a GPU.
const images = new Map([['sample', { width: 240, height: 120 } as HTMLCanvasElement]])
const tile: Finish = { material: 'texture', texture_id: 'sample', scale: 80 }

test('地板和天花板沿表面坐标平移、顺时针旋转，旧角度保留原图比例', () => {
  const pool = createSurfaceMaterials(true)
  for (const layer of ['floor', 'ceiling'] as const) {
    // Top left vertex is at (60, 10) in room coordinates.
    const plane = new THREE.PlaneGeometry(20, 20).translate(70, -20, 0)
    const { uv } = plane.attributes
    for (const [rotation, u, v] of [[0, .75, .75], [90, .125, 2.5], [180, -.75, 1.25], [270, -.125, -.5]]) {
      pool.surface({ ...tile, rotation }, layer, images).project!(plane)
      expect(uv.getX(0)).toBeCloseTo(u, 6)
      expect(uv.getY(0)).toBeCloseTo(v, 6)
    }
    const tilted = { ...tile, tile_height: 30, rotation: 45, offset_x: 40, offset_y: -10 }
    pool.surface(tilted, layer, images).project!(plane)
    // Relative to the shifted origin, (20, 20) lies on the first tile's horizontal axis.
    expect(uv.getX(0)).toBeCloseTo(Math.SQRT2 / 4, 6)
    expect(uv.getY(0)).toBeCloseTo(1, 6)
    expect(uv.getY(2)).toBeCloseTo(1 - Math.SQRT2 / 3, 6)
    plane.dispose()
  }
  pool.dispose()
})

test('窗洞上下墙段与相邻整墙在接缝处保持相同的 UV 坐标', () => {
  const pool = createSurfaceMaterials(true)
  const wall = pool.surface({ ...tile, tile_height: 55, rotation: 37, offset_x: -17, offset_y: 29 }, 'wall', images)
  const box = new THREE.BoxGeometry()
  function corner(x: number, width: number, top: number, height: number, side: number, vertical: number) {
    wall.project!(box, { x, width, top, height, thickness: 8 })
    const { normal, position, uv } = box.attributes
    for (let i = 0; i < position.count; i++) {
      if (normal.getZ(i) === 1 && position.getX(i) === side && position.getY(i) === vertical) {
        return [uv.getX(i), uv.getY(i)]
      }
    }
    throw new Error('缺少墙面顶点')
  }
  // Left panel spans 0..100 cm. The two pieces around the window span 100..240 cm.
  expect(corner(50, 100, 0, 260, .5, .5)).toEqual(corner(170, 140, 0, 30, -.5, .5))
  expect(corner(50, 100, 0, 260, .5, -.5)).toEqual(corner(170, 140, 180, 80, -.5, -.5))
  box.dispose()
  pool.dispose()
})

test('同图不同镜像独立采样，调整尺寸和角度复用材质，仅回收闲置资源', () => {
  const pool = createSurfaceMaterials(true)
  const get = (options: Partial<Finish>) => pool.surface({ ...tile, ...options }, 'floor', images).material
  const plain = get({})
  const x = get({ tiling: 'mirror-x' }), y = get({ tiling: 'mirror-y' }), both = get({ tiling: 'mirror' })
  expect(get({ tiling: 'repeat', scale: 125, rotation: 359, offset_y: 1000 }).uuid).toBe(plain.uuid)
  expect(get({ tiling: 'mirror', tile_height: 10, offset_x: -1000 }).uuid).toBe(both.uuid)
  expect(pool.surface(tile, 'wall', images).material.map!.uuid).toBe(plain.map!.uuid)
  const sample = (m: THREE.MeshStandardMaterial) => m.map!.transformUv(new THREE.Vector2(1.25, -.25)).toArray()
  expect(sample(plain)).toEqual([.25, .25])
  expect(sample(x)).toEqual([.75, .25])
  expect(sample(y)).toEqual([.25, .75])
  expect(sample(both)).toEqual([.75, .75])
  const released: string[] = []
  for (const m of [plain, x, y, both]) {
    expect(m.map!.image).toBe(plain.map!.image)
    m.map!.addEventListener('dispose', () => released.push(m.uuid))
  }
  pool.prune()
  expect(get({}).uuid).toBe(plain.uuid)
  pool.prune()
  expect(released.sort()).toEqual([x.uuid, y.uuid, both.uuid].sort())
  pool.dispose()
  expect(released.at(-1)).toBe(plain.uuid)
})
