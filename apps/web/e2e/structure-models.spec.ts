import { expect, test } from '@playwright/test'
import * as THREE from 'three'
import { buildingLayers, slabDepth } from '../src/building'
import { roomAt, type Level, type Structure } from '../src/plan'
import { roomShape, structureCuts, structureGeometry } from '../src/structureModels'

const link: Structure = {
  id: 'shaft', kind: 'opening', lower_room_id: 'a', upper_room_id: 'b', upper_level_id: 'upper',
  x: 0, y: 10, width: 100, depth: 85,
}

function heightAt(mesh: THREE.Mesh, x: number, z: number) {
  mesh.updateMatrixWorld()
  const ray = new THREE.Raycaster(new THREE.Vector3(x, 2000, z), new THREE.Vector3(0, -1, 0))
  return ray.intersectObject(mesh)[0]?.point.y
}

test('异形房间的天花板和相邻层楼板确实贯通，保留本层地面及上层天花板', () => {
  const a = roomAt('a', -90, -110, 500, 480)
  const b = roomAt('b', -40, -30, 500, 480)
  b.vertices = [{ x: 0, y: 0 }, { x: 500, y: 0 }, { x: 500, y: 280 },
    { x: 200, y: 280 }, { x: 200, y: 480 }, { x: 0, y: 480 }]
  const levels: Level[] = [
    { id: 'lower', name: 'B1', elevation: -310, rooms: [a], structures: [
      link, { ...link, id: 'atrium', x: 130, kind: 'void', depth: 145 },
    ] },
    { id: 'upper', name: '1F', elevation: 0, rooms: [b] },
  ]
  const cuts = structureCuts(levels, [a, b])
  expect(cuts.get('a')!.floor).toHaveLength(0)
  expect(cuts.get('b')!.ceiling).toHaveLength(0)
  const top = roomShape(a, cuts.get('a')!.ceiling)
  const floor = roomShape(b, cuts.get('b')!.floor)
  const material = new THREE.MeshBasicMaterial()
  for (const [room, shape] of [[a, top], [b, floor]] as const) {
    for (const geometry of [new THREE.ShapeGeometry(shape),
      new THREE.ExtrudeGeometry(shape, { depth: slabDepth, bevelEnabled: false })]) {
      const mesh = new THREE.Mesh(geometry, material)
      mesh.rotation.x = -Math.PI / 2
      mesh.position.set(room.x, 0, room.y)
      expect(heightAt(mesh, 40, 40)).toBeUndefined()
      expect(heightAt(mesh, 190, 100)).toBeUndefined()
      expect(heightAt(mesh, 115, 70)).toBeDefined()
      if (room === b) expect(heightAt(mesh, 340, 400)).toBeUndefined()
      geometry.dispose()
    }
  }
  material.dispose()
})

test('四向楼梯按实际高差上行，展开不拉长，单看上层才补画末段台阶', () => {
  const a = roomAt('a', 0, 0, 600, 600), b = roomAt('b', 0, 0, 600, 600)
  const cube = new THREE.BoxGeometry(), material = new THREE.MeshLambertMaterial({ vertexColors: true })
  for (const direction of ['east', 'west', 'north', 'south'] as const) {
    const dx = direction === 'east' ? 1 : direction === 'west' ? -1 : 0
    const dz = direction === 'south' ? 1 : direction === 'north' ? -1 : 0
    const width = dx ? 360 : 100, depth = dz ? 360 : 100
    const stairs: Structure = { ...link, kind: 'stairs', direction, width, depth, x: 300 - width / 2, y: 300 - depth / 2 }
    const levels: Level[] = [
      { id: 'lower', name: '1F', elevation: 0, rooms: [a], structures: [stairs] },
      { id: 'upper', name: '2F', elevation: 324, rooms: [b] },
    ]
    const layers = buildingLayers(levels, 450)
    expect(layers[1].base).toBe(774)
    const both = structureCuts(levels, layers.flatMap(l => l.level.rooms))
    const upper = structureCuts(levels, [b])
    const tread = (mesh: THREE.Mesh, t: number) => heightAt(mesh, 300 + t * dx, 300 + t * dz)
    const flight = new THREE.Mesh(structureGeometry(cube, both.get('a')!.ceiling[0], false, false), material)
    const landing = new THREE.Mesh(structureGeometry(cube, both.get('b')!.floor[0], true, false), material)
    const down = new THREE.Mesh(structureGeometry(cube, upper.get('b')!.floor[0], true, true), material)
    expect(tread(flight, -170)).toBeCloseTo(18)
    expect(tread(flight, 170)).toBeCloseTo(324)
    expect(tread(landing, 150)).toBeUndefined()
    expect(tread(down, 150)).toBeCloseTo(-18)
    expect(tread(down, 181)).toBeLessThan(2)
    expect(tread(down, -181)).toBeGreaterThan(85)
    for (const mesh of [flight, landing, down]) mesh.geometry.dispose()
  }
  cube.dispose()
  material.dispose()
})

test('成员上下层各用本层投影，缺失任意一端时不绘制结构', () => {
  const a = roomAt('a', 120, 150), b = roomAt('b', 15, 5)
  const levels: Level[] = [
    { id: 'view-1', name: '楼层 1', elevation: 0, rooms: [a], structures: [
      { ...link, upper_level_id: 'view-2', x: 180, y: 240, upper_x: 40, upper_y: 75 },
    ] },
    { id: 'view-2', name: '楼层 2', elevation: 300, rooms: [b] },
  ]
  const cuts = structureCuts(levels, [a, b])
  expect(cuts.get('a')!.ceiling[0]).toMatchObject({ x: 60, y: 90 })
  expect(cuts.get('b')!.floor[0]).toMatchObject({ x: 25, y: 70 })
  expect(structureCuts([levels[0]], [a]).size).toBe(0)
  levels[0].rooms = []
  expect(structureCuts(levels, [b]).size).toBe(0)
})
