import { expect, test, type Page } from '@playwright/test'
import { example, findSpace, ground, type Plan } from '../src/plan'
import { restoreWebGL } from './restoreWebGL'

const headers = { 'X-Smart-Home': '1' }
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const slider = (page: Page, name: string) => page.getByRole('slider', { name, exact: true })
const view = (page: Page) => page.getByRole('img', { name: '3D 户型预览' })
const saved = async (page: Page): Promise<Plan> => (await page.request.get('/api/floor-plan')).json()

async function withExample(page: Page, inspect: () => Promise<void>) {
  const session = await (await page.request.get('/api/auth/session')).json()
  const data = { username: '本地管理员', password: process.env.SMART_HOME_E2E_PASSWORD }
  const auth = session.setup_required ? 'setup' : 'login'
  expect((await page.request.post('/api/auth/' + auth, { headers, data })).ok()).toBe(true)
  const room = await (await page.request.post('/api/rooms', { headers, data: { name: '采光客厅', kind: 'living' } })).json()
  try {
    const { rooms, revision } = await saved(page)
    const layout = findSpace(rooms, example(room.id))
    expect(layout).toBeDefined()
    const response = await page.request.put('/api/floor-plan?version=3', {
      headers, data: { levels: [{ ...ground, rooms: [...rooms, layout] }], revision },
    })
    expect(response.ok()).toBe(true)
    const before = await saved(page)
    const errors: string[] = [], writes: string[] = []
    page.on('pageerror', error => errors.push(error.message))
    page.on('console', message => {
      if (/Shader Error|GL_INVALID|WebGL: INVALID/.test(message.text())) errors.push(message.text())
    })
    page.on('request', req => {
      const path = new URL(req.url()).pathname
      if (path.startsWith('/api/') && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(req.method())) writes.push(path)
    })
    await page.goto('/')
    await button(page, '户型设计').click()
    await expect(button(page, '日间')).toHaveAttribute('aria-pressed', 'true')
    await inspect()
    await expect(button(page, '保存户型')).toBeDisabled()
    await expect(button(page, '撤销')).toBeDisabled()
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    expect(await saved(page)).toEqual(before)
    expect(writes).toEqual([])
    expect(errors).toEqual([])
  } finally {
    await page.request.delete('/api/rooms/' + room.id, { headers })
  }
}

// Read the central scene from a composited screenshot. WebGL does not preserve
// its drawing buffer, and including the toolbar would count a button as light.
async function luminance(page: Page, region = [.14, .2, .72, .6]) {
  const png = await view(page).screenshot()
  return page.evaluate(async ({ data, region: [x, y, w, h] }) => {
    const image = new Image()
    image.src = 'data:image/png;base64,' + data
    await image.decode()
    const ctx = document.createElement('canvas').getContext('2d')!
    ctx.drawImage(image, image.width * x, image.height * y, image.width * w, image.height * h, 0, 0, 96, 80)
    const pixels = ctx.getImageData(0, 0, 96, 80).data
    let total = 0
    for (let i = 0; i < pixels.length; i += 4) total += .21 * pixels[i] + .72 * pixels[i + 1] + .07 * pixels[i + 2]
    return total / (pixels.length / 4)
  }, { data: png.toString('base64'), region })
}

test('3D 昼夜、投影、环境光和模拟灯具改变实际亮度，不写户型或发送控制命令', async ({ page }) => {
  test.setTimeout(60000)
  await page.setViewportSize({ width: 1420, height: 1300 })
  await withExample(page, async () => {
    await expect(view(page).locator('canvas')).toBeVisible()
    await button(page, '光照设置').click()
    await expect(button(page, '光照设置')).toHaveAttribute('aria-expanded', 'true')
    const shadow = button(page, '实时阴影'), lamp = button(page, '模拟未绑定灯具')
    await expect(shadow).toHaveAttribute('aria-pressed', 'true')
    await expect(lamp).toHaveAttribute('aria-pressed', 'false')
    const builds = await view(page).getAttribute('data-model-builds')
    expect(Number(builds)).toBeGreaterThan(0)
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/lighting-day.png', fullPage: true })
    await view(page).screenshot({ path: 'test-results/lighting-day-view.png' })
    const day = await luminance(page)
    await shadow.click()
    await expect(slider(page, '阴影柔和度')).toBeDisabled()
    await expect.poll(() => luminance(page)).toBeGreaterThan(day + .1)
    await shadow.click()
    await expect(slider(page, '阴影柔和度')).toBeEnabled()
    for (const name of ['清晨', '黄昏', '夜间']) {
      await button(page, name).click()
      await expect(button(page, name)).toHaveAttribute('aria-pressed', 'true')
      await page.mouse.move(0, 0)
      const time = name === '清晨' ? 'morning' : name === '黄昏' ? 'evening' : 'night'
      await view(page).screenshot({ path: 'test-results/lighting-' + time + '-view.png' })
    }
    await expect(lamp).toHaveAttribute('aria-pressed', 'true')
    await expect.poll(() => luminance(page)).toBeLessThan(day - 10)
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/lighting-night.png', fullPage: true })
    // Sample the boards near the base, outside the luminous shade.
    const pool = () => luminance(page, [.675, .65, .05, .04])
    const night = await pool()
    await lamp.click()
    await expect(lamp).toHaveAttribute('aria-pressed', 'false')
    await expect.poll(pool).toBeLessThan(night - 30)
    await button(page, '恢复日间光照').click()
    await expect(button(page, '日间')).toHaveAttribute('aria-pressed', 'true')
    await expect.poll(async () => Math.abs(await luminance(page) - day)).toBeLessThan(1)
    expect(await view(page).getAttribute('data-model-builds')).toBe(builds)
    // A cutaway facing the camera still casts a shadow. Adding a window
    // there must light the floor without revealing the full wall.
    await page.getByLabel('选择墙面', { exact: true }).selectOption('south')
    const direction = slider(page, '太阳方位')
    await direction.press('Home')
    for (let i = 0; i < 5; i++) await direction.press('PageUp')
    // Check the patch of floor below the table, excluding the window frame
    // whose selection colour also changes when editing an opening.
    const boards = () => luminance(page, [.36, .67, .17, .065])
    const solid = await boards()
    await view(page).screenshot({ path: 'test-results/solid.png' })
    await button(page, '窗').click()
    await view(page).screenshot({ path: 'test-results/window.png' })
    await expect.poll(boards).toBeGreaterThan(solid + 10)
    await button(page, '撤销').click()
    await expect.poll(async () => Math.abs(await boards() - solid)).toBeLessThan(.2)
    await button(page, '恢复日间光照').click()
    await slider(page, '环境光强度').press('Home')
    await expect.poll(() => luminance(page)).toBeLessThan(day - 1)
    for (const name of ['阴影柔和度', '太阳方位', '太阳高度', '直射光强度']) {
      const field = slider(page, name)
      const initial = await field.inputValue()
      await field.press(initial === await field.getAttribute('min') ? 'End' : 'Home')
      await expect(field).not.toHaveValue(initial)
    }
  })
})

test('WebGL 上下文恢复后保留夜间灯光，仍能切换日间和释放投影资源', async ({ page }) => {
  await withExample(page, async () => {
    await button(page, '夜间').click()
    const night = await luminance(page)
    await restoreWebGL(page)
    await expect.poll(async () => Math.abs(await luminance(page) - night)).toBeLessThan(1)
    await button(page, '日间').click()
    await expect.poll(() => luminance(page)).toBeGreaterThan(night + 10)
  })
})

test('触屏光照设置适配窄屏，SVG 预览保留昼夜变化并禁用实时阴影', async ({ browser, baseURL }) => {
  const context = await browser.newContext({ baseURL, hasTouch: true, viewport: { width: 390, height: 844 } })
  try {
    const page = await context.newPage()
    await page.addInitScript(() => {
      const get = HTMLCanvasElement.prototype.getContext
      Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', {
        value: function(kind: string) { return kind === '2d' ? Reflect.apply(get, this, [kind]) : null },
      })
    })
    await withExample(page, async () => {
      await expect(view(page).locator('svg path').first()).toBeAttached()
      await button(page, '光照设置').tap()
      await expect(button(page, '实时阴影')).toBeDisabled()
      const day = await luminance(page)
      await button(page, '夜间').tap()
      await expect.poll(() => luminance(page)).toBeLessThan(day - 5)
      for (const width of [320, 390]) {
        await page.setViewportSize({ width, height: 844 })
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
        for (const name of ['清晨', '夜间', '光照设置', '模拟未绑定灯具', '显示天花板']) {
          const box = (await button(page, name).boundingBox())!
          expect(box.x).toBeGreaterThanOrEqual(0)
          expect(box.x + box.width).toBeLessThanOrEqual(width)
        }
      }
      await page.screenshot({ path: 'test-results/lighting-mobile.png', fullPage: true })
    })
  } finally { await context.close() }
})
