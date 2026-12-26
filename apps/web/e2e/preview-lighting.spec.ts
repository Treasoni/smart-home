import { expect, test } from '@playwright/test'
import * as THREE from 'three'
import { example } from '../src/plan'
import { createPreviewLighting, lampOn, lightLimit, sunlight } from '../src/previewLighting'
import type { Lighting } from '../src/LightingControls'

test('太阳方位以平面图北向为零，正午和低角度下光线方向保持归一化', () => {
  for (const [degrees, x, z] of [[0, 0, -1], [90, 1, 0], [180, 0, 1], [270, -1, 0]]) {
    const ray = sunlight(degrees, 30)
    expect(ray.x).toBeCloseTo(x * Math.sqrt(.75))
    expect(ray.z).toBeCloseTo(z * Math.sqrt(.75))
    expect(ray.y).toBeCloseTo(.5)
    for (const elevation of [5, 45, 90]) expect(sunlight(degrees, elevation).length()).toBeCloseTo(1)
  }
})

test('未绑定灯具可模拟，已绑定灯具离线或关闭时不会被预设点亮', () => {
  const [sofa, , lamp] = example('room').items
  const linked = { ...lamp, binding_id: 'reading' }
  expect(lampOn(sofa, [], true)).toBe(false)
  expect(lampOn(lamp, [], true)).toBe(true)
  expect(lampOn(lamp, [], false)).toBe(false)
  expect(lampOn(linked, ['other'], true)).toBe(false)
  expect(lampOn(linked, ['reading'], false)).toBe(true)
})

test('光照跟随户型中心和实际灯高，优先分配绑定光源，环境光变化复用投影', () => {
  // Exercise real light and shadow objects without creating an OpenGL context.
  const renderer = Object.create(THREE.WebGLRenderer.prototype, {
    extensions: { value: { has: () => false } },
    domElement: { value: { style: {}, parentElement: { style: {} } } },
  })
  const scene = new THREE.Scene()
  const lights = createPreviewLighting(scene, renderer)
  const settings: Lighting = {
    time: 'night', direct: 15, ambient: 30, altitude: 30, azimuth: 60, softness: 40, simulate: true, shadows: true,
  }
  const size = new THREE.Vector3(800, 300, 450), offset = new THREE.Vector3(-470, -140, -250)
  const bulbs = Array.from({ length: lightLimit + 1 }, (_, i) =>
    ({ x: i * 50, y: 30, height: 150, priority: i === lightLimit ? 2 : 0 }))
  const update = (changes: Partial<Lighting>, rebuild = false) =>
    lights.update({ ...settings, ...changes }, size, offset, bulbs, rebuild)
  update({}, true)
  const sun = scene.children.find(o => o instanceof THREE.DirectionalLight)!
  const spots = scene.children.filter(o => o instanceof THREE.SpotLight)
  expect(spots).toHaveLength(lightLimit)
  expect(spots[0].target.position.toArray()).toEqual([50 * lightLimit - 470, -140, -220])
  expect(spots[0].position.y).toBeCloseTo(150 * .77 - 140)
  expect(sun.shadow.camera.right).toBeGreaterThan(size.length() / 2)
  sun.shadow.needsUpdate = spots[0].shadow.needsUpdate = false
  update({ ambient: 88 })
  expect(sun.shadow.needsUpdate).toBe(false)
  update({ azimuth: 90 })
  expect(sun.shadow.needsUpdate).toBe(true)
  expect(spots[0].shadow.needsUpdate).toBe(false)
  update({ shadows: false })
  expect(spots.some(spot => spot.castShadow)).toBe(false)
  expect(sun.castShadow).toBe(false)
  bulbs.length = 0
  update({}, true)
  expect(spots.some(spot => spot.visible)).toBe(false)
  lights.dispose()
})
