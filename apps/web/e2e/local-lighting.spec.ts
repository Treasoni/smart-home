import { expect, test, type Locator, type Page } from '@playwright/test'
import { example } from '../src/plan'
import type { RoomInventory } from '../src/devices'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const builds = (view: Locator) => view.evaluate(node => Number(node.getAttribute('data-model-builds')))
const updates = (view: Locator) => view.evaluate(node => Number(node.getAttribute('data-light-updates')))

// Identical furniture and lamp positions on two floors expose accidental sharing
// of materials and lookups by item index instead of the actual room and binding.
async function openHome(page: Page) {
  const rooms = [{ id: 'living', name: '客厅' }, { id: 'study', name: '书房' }]
    .map(room => ({ ...room, kind: 'other', area: null, access: 'control' }))
  const data: Record<string, RoomInventory> = {}
  const levels = rooms.map(({ id, name }, index) => {
    const room = example(id)
    const binding = id + '-lamp'
    room.items.find(item => item.kind === 'lamp')!.binding_id = binding
    data[id] = { access: 'control', stale: false, last_sync: null, devices: [
      { binding_id: binding, name, entities: [
        { entity_id: 'light.' + id, name: name + '灯', state: 'off', unit: null, can_control: true },
      ] },
    ] }
    return { id, name: (index + 1) + 'F', elevation: index * 400, rooms: [room] }
  })
  const user = { id: 'reader', username: '家人', role: 'member', enabled: true }
  const writes: unknown[] = []
  await page.route('**/api/**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (request.method() !== 'GET') {
      const body = request.postDataJSON()
      writes.push([request.method(), path, body])
      const room = rooms.find(({ id }) => path === '/api/rooms/' + id + '/devices/' + id + '-lamp/control')
      const lamp = room && data[room.id].devices[0].entities[0]
      if (!lamp || lamp.entity_id !== body.entity_id) return route.fulfill({ status: 403 })
      lamp.state = body.state
      return route.fulfill({ json: { confirmed: true } })
    }
    if (path === '/api/auth/session') return route.fulfill({ json: { setup_required: false, user } })
    if (path === '/api/rooms') return route.fulfill({ json: rooms })
    if (path === '/api/floor-plan/visible') return route.fulfill({ json: { levels } })
    if (path === '/api/room-devices') return route.fulfill({ json: data })
    return route.fulfill({ status: 404 })
  })
  await page.goto('/')
  const view = page.getByRole('img', { name: '3D 户型预览' })
  await expect(view).toHaveAttribute('data-model-builds', /^[1-9]/)
  const single = await builds(view)
  await button(page, '全屋').click()
  await expect.poll(() => builds(view)).toBeGreaterThan(single)
  await expect(page.getByRole('switch')).toHaveCount(2)
  await expect(view).not.toHaveAttribute('data-camera-motion')
  return { view, writes, lower: button(page, '切换客厅的落地灯1'), upper: button(page, '切换书房的落地灯1') }
}

const upperOn = ['POST', '/api/rooms/study/devices/study-lamp/control', { entity_id: 'light.study', state: 'on' }]
const lowerOn = ['POST', '/api/rooms/living/devices/living-lamp/control', { entity_id: 'light.living', state: 'on' }]

// Compare the two halves of the exploded view with the same camera. Exclude
// overlaid DOM controls, so changing a label alone cannot pass the test.
async function brightness(view: Locator) {
  const png = await view.locator('canvas').screenshot({
    style: '.fp-preview > :not([role="img"]) { visibility: hidden !important }',
  })
  return view.evaluate(async (_, data) => {
    const image = new Image()
    image.src = 'data:image/png;base64,' + data
    await image.decode()
    const ctx = document.createElement('canvas').getContext('2d')!
    ctx.drawImage(image, 0, 0, 128, 128)
    return [0, 64].map(y => {
      const pixels = ctx.getImageData(0, y, 128, 64).data
      let sum = 0
      for (let i = 0; i < pixels.length; i += 4) sum += pixels[i] + pixels[i + 1] + pixels[i + 2]
      return sum
    })
  }, png.toString('base64'))
}

test.use({ viewport: { width: 1180, height: 820 }, hasTouch: true, reducedMotion: 'reduce' })

test('T-30 上下层同坐标灯具只照亮所在层，开关时保留平板取景', async ({ page }) => {
  const { view, upper, lower, writes } = await openHome(page)
  await expect(upper).toBeVisible()
  const y = () => upper.evaluate(node => node.getBoundingClientRect().y)
  const initial = await y()
  await button(page, '缩小 3D 视图').tap()
  await expect.poll(async () => Math.abs(await y() - initial)).toBeGreaterThan(4)
  const zoomed = await y()
  const before = await builds(view), count = await updates(view)
  const [up, down] = await brightness(view)
  await upper.tap()
  await expect(upper).toHaveAttribute('data-state', 'on')
  await expect(lower).toHaveAttribute('data-state', 'linked')
  await expect.poll(() => updates(view)).toBe(count + 1)
  const [lit, unlit] = await brightness(view)
  expect(lit - up).toBeGreaterThan(10 * Math.abs(unlit - down))
  expect(Math.abs(await y() - zoomed)).toBeLessThan(2)
  expect(await builds(view)).toBe(before)
  expect(writes).toEqual([upperOn])
})

test('T-30 WebGL 中断期间用面板开灯，恢复后按最新状态绘制一次且不重发', async ({ page }) => {
  const { view, lower, writes } = await openHome(page)
  await expect(lower).toBeVisible()
  const y = () => lower.evaluate(node => node.getBoundingClientRect().y)
  const initial = await y()
  await button(page, '缩小 3D 视图').tap()
  await expect.poll(async () => Math.abs(await y() - initial)).toBeGreaterThan(4)
  const zoomed = await y()
  const before = await builds(view)
  const [up, down] = await brightness(view)
  const extension = await view.locator('canvas').evaluateHandle(node => {
    const gl = (node as HTMLCanvasElement).getContext('webgl2')
    const ext = gl?.getExtension('WEBGL_lose_context')
    if (!ext) throw new Error('浏览器不支持模拟 WebGL 上下文丢失')
    return new Promise<WEBGL_lose_context>(resolve => {
      node.addEventListener('webglcontextlost', event => {
        event.preventDefault()
        resolve(ext)
      }, { once: true })
      ext.loseContext()
    })
  })
  try {
    const toggle = page.getByRole('switch', { name: '客厅灯' })
    await toggle.tap()
    await expect(toggle).toBeChecked()
    await expect(toggle).toBeEnabled()
    expect(await builds(view)).toBe(before)
  } finally {
    await extension.evaluate(ext => ext.restoreContext())
    await extension.dispose()
  }
  await expect.poll(() => builds(view)).toBe(before + 1)
  await expect(lower).toHaveAttribute('data-state', 'on')
  await expect.poll(async () => Math.abs(await y() - zoomed)).toBeLessThan(2)
  const [unlit, lit] = await brightness(view)
  expect(lit - down).toBeGreaterThan(10 * Math.abs(unlit - up))
  expect(writes).toEqual([lowerOn])
  expect(await page.pageErrors()).toEqual([])
})

test('T-30 手机限速旋转途中操作开关，灯态变化不打断手势或重置视角', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const cdp = await page.context().newCDPSession(page)
  try {
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 })
    const { view, upper, writes } = await openHome(page)
    await expect(upper).toBeVisible()
    const canvas = (await view.boundingBox())!
    const x = canvas.x + canvas.width * .4, y = canvas.y + canvas.height * .5
    const projected = () => upper.evaluate(el => {
      const { x, y } = el.getBoundingClientRect()
      return { x, y }
    })
    async function distance(from: { x: number; y: number }) {
      const to = await projected()
      return Math.hypot(to.x - from.x, to.y - from.y)
    }
    const atStart = await projected()
    const before = await builds(view), count = await updates(view)
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x + 80, y - 30, { steps: 5 })
    await expect.poll(() => distance(atStart)).toBeGreaterThan(3)
    const rotated = await projected()
    // Operate the panel without releasing the orbit pointer.
    await page.getByRole('switch', { name: '书房灯' }).press('Space')
    await expect.poll(() => updates(view)).toBe(count + 1)
    await expect(upper).toHaveAttribute('data-state', 'on')
    expect(await distance(rotated)).toBeLessThan(2)
    await page.mouse.move(x + 136, y + 10, { steps: 5 })
    await page.mouse.up()
    await expect.poll(() => distance(rotated)).toBeGreaterThan(3)
    expect(await builds(view)).toBe(before)
    expect(writes).toEqual([upperOn])
  } finally {
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 1 })
    await cdp.detach()
  }
})

test('T-30 手机 SVG 连续切层后标签仍控制本层灯，灯光变化复用模型', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.addInitScript(() => { HTMLCanvasElement.prototype.getContext = () => null })
  const { view, upper, lower, writes } = await openHome(page)
  const svg = view.locator('svg')
  await expect(svg.locator('path').first()).toBeAttached()
  for (const [level, pin] of [['2F', upper], ['1F', lower]] as const) {
    const previous = await builds(view)
    await button(page, '聚焦楼层 ' + level).tap()
    await expect.poll(() => builds(view)).toBeGreaterThan(previous)
    await expect(view).not.toHaveAttribute('data-camera-motion')
    await expect(pin).toHaveAttribute('data-state', 'linked')
    const before = await builds(view), dark = await svg.innerHTML()
    await pin.tap()
    await expect(page.getByRole('switch')).toBeChecked()
    await expect(pin).toHaveAttribute('data-state', 'on')
    await expect.poll(() => svg.innerHTML()).not.toBe(dark)
    expect(await builds(view)).toBe(before)
  }
  await button(page, '全屋').tap()
  await expect(page.getByRole('switch', { checked: true })).toHaveCount(2)
  expect(writes).toEqual([upperOn, lowerOn])
  expect(await page.pageErrors()).toEqual([])
})
