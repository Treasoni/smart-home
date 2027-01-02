import { expect, test, type Page } from '@playwright/test'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import type { CustomModel } from '../src/customModels'
import type { LoadedPlan, Plan } from '../src/plan'
import { disconnectHA } from './homeSession'
import { restoreWebGL } from './restoreWebGL'

const headers = { 'X-Smart-Home': '1' }
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const click = (page: Page, name: string) => button(page, name).click()
const file = (name: string, buffer: Buffer) => ({ name, buffer, mimeType: 'application/octet-stream' })
const json = (name: string, value: object) => file(name + '.gltf', Buffer.from(JSON.stringify(value)))
const select = (page: Page, ...files: ReturnType<typeof file>[]) => page.getByLabel('选择模型文件').setInputFiles(files)
const modal = (page: Page) => page.getByRole('dialog')

// Synthetic geometry in metres. Repeat the same mesh at different scales
// under a translated parent to exercise instancing and world-space bounds.
function fixture(style: 'chair' | 'sideboard' | 'stool' = 'chair') {
  const cube = new RoundedBoxGeometry(1, 1, 1, 2, .09)
  const arrays = ['position', 'normal', 'uv'].map(key => cube.getAttribute(key).array)
  const bin = Buffer.concat(arrays.map(a => Buffer.from(a.buffer)))
  const count = arrays[0].length / 3
  let offset = 0
  const nodes: { mesh: number; translation: number[]; scale: number[] }[] = []
  function piece(mesh: number, x: number, y: number, z: number, w: number, h: number, d: number) {
    nodes.push({ mesh, translation: [x, y, z], scale: [w, h, d] })
  }
  if (style === 'sideboard') {
    piece(0, 0, .44, 0, 1.4, .52, .38)
    for (let i = -1; i <= 1; i++) {
      piece(1, i * .45, .44, .19, .435, .46, .036)
      piece(0, i * .45, .56, .22, .12, .02, .025)
    }
  } else if (style === 'chair') {
    piece(1, 0, .26, 0, .8, .19, .7)
    piece(2, 0, .4, .06, .61, .13, .56)
    piece(1, 0, .58, -.26, .8, .46, .18)
    piece(2, 0, .605, -.15, .61, .34, .14)
    for (const side of [-1, 1]) piece(1, side * .35, .46, .06, .1, .29, .56)
  } else piece(1, 0, .37, 0, .45, .17, .45)
  for (const x of [-1, 1]) for (const z of [-1, 1]) {
    piece(0, x * (style === 'sideboard' ? .62 : style === 'chair' ? .32 : .17),
      .15, z * (style === 'chair' ? .26 : .14), .06, .30, .06)
  }
  const paint = style === 'chair' ? [.53, .19, .09] : style === 'sideboard' ? [.32, .42, .32] : [.7, .43, .19]
  const doc = {
    asset: { version: '2.0', generator: 'private exporter' },
    scene: 0, scenes: [{ nodes: [0] }],
    nodes: [{ translation: [10, -2, 3], children: nodes.map((_, i) => i + 1) }, ...nodes],
    meshes: [0, 1, 2].map(material => ({ primitives: [{ attributes: { POSITION: 0, NORMAL: 1, TEXCOORD_0: 2 }, material }] })),
    materials: [[.26, .12, .055], paint, [.78, .36, .19]].map(rgb => ({
      pbrMetallicRoughness: { baseColorFactor: [...rgb, 1], metallicFactor: 0, roughnessFactor: .88 },
    })),
    accessors: arrays.map((_, i) => ({ bufferView: i, componentType: 5126, count, type: i === 2 ? 'VEC2' : 'VEC3',
      ...(!i && { min: [-.5, -.5, -.5], max: [.5, .5, .5] }) })),
    buffers: [{ byteLength: bin.length }],
    bufferViews: arrays.map(({ byteLength }) => {
      const byteOffset = offset
      offset += byteLength
      return { buffer: 0, byteOffset, byteLength }
    }),
  }
  const chunk = Buffer.from(JSON.stringify(doc))
  const body = Buffer.alloc(Math.ceil(chunk.length / 4) * 4, 32)
  chunk.copy(body)
  const header = Buffer.alloc(20), tail = Buffer.alloc(8)
  const length = 28 + bin.length + body.length
  ;[0x46546c67, 2, length, body.length, 0x4e4f534a].forEach((v, i) => header.writeUInt32LE(v, i * 4))
  tail.writeUInt32LE(bin.length)
  tail.writeUInt32LE(0x004e4942, 4)
  const glb = file('焦糖休闲椅.glb', Buffer.concat([header, body, tail, bin]))
  const gltf = (uri: string) => ({ ...doc, buffers: [{ byteLength: bin.length, uri }] })
  const embedded = gltf('data:application/octet-stream;base64,' + bin.toString('base64'))
  return { bin, glb, gltf, embedded }
}

async function open(page: Page) {
  await click(page, '家具模型库')
  await click(page, '导入模型')
}

async function login(page: Page) {
  const session = await (await page.request.get('/api/auth/session')).json()
  const data = { username: '本地管理员', password: process.env.SMART_HOME_E2E_PASSWORD }
  const auth = session.setup_required ? 'setup' : 'login'
  expect((await page.request.post('/api/auth/' + auth, { headers, data })).ok()).toBe(true)
}

test('本地预检拦截损坏文件、循环引用、远程和缺失资源，取消预览不上传', async ({ page }) => {
  await login(page)
  const sent: string[] = []
  page.on('request', r => {
    if (r.method() !== 'GET' || r.url().includes('outside.invalid')) sent.push(r.url())
  })
  await page.route('https://outside.invalid/**', route => route.abort())
  await page.goto('/')
  await click(page, '户型设计')
  await open(page)
  const { gltf, embedded } = fixture()
  const alert = modal(page).getByRole('alert')
  await select(page, file('broken.glb', Buffer.alloc(50)))
  await expect(alert).toContainText('GLB')
  await select(page, json('外链', gltf('https://outside.invalid/mesh.bin')))
  await expect(alert).toContainText('网络地址')
  await select(page, json('缺失', gltf('mesh.bin')))
  await expect(alert).toContainText('mesh.bin')
  await select(page, json('循环', { ...embedded, nodes: [{ children: [0], mesh: 0 }] }))
  await expect(alert).toContainText('循环引用')
  await select(page, json('压缩', { ...embedded, extensionsUsed: ['KHR_draco_mesh_compression'] }))
  await expect(alert).toContainText('压缩')
  await select(page, json('自包含', embedded))
  await expect(page.getByAltText('模型预览')).toBeVisible()
  await select(page, file('broken.glb', Buffer.alloc(20)))
  await expect(alert).toContainText('GLB')
  await expect(button(page, '保存到模型库')).toHaveCount(0)
  await click(page, '返回模型库')
  expect(sent).toEqual([])
})

test('真实 GLB、GLTF 和同选贴图入库，管理、布置、保存重开、删除保护及异常回退', async ({ page }) => {
  test.setTimeout(90000)
  await page.setViewportSize({ width: 1420, height: 1130 })
  const errors: string[] = []
  page.on('pageerror', e => errors.push(e.message))
  page.on('console', message => {
    if (/Shader Error|GL_INVALID|WebGL: INVALID/.test(message.text())) errors.push(message.text())
  })
  await login(page)
  const room = await (await page.request.post('/api/rooms', { headers, data: { name: '暖阳客厅', kind: 'living' } })).json()
  const rows = async (): Promise<CustomModel[]> => (await page.request.get('/api/models')).json()
  const plan = async (): Promise<Plan> => (await page.request.get('/api/floor-plan')).json()
  const { glb } = fixture()
  try {
    await page.goto('/')
    await click(page, '户型设计')
    await page.getByLabel('待绘制房间').selectOption(room.id)
    await click(page, '放入 4 × 3 m')
    await open(page)
    await select(page, glb)
    await expect(page.getByLabel('宽度 (cm)')).toHaveValue('80')
    await expect(page.getByLabel('进深 (cm)')).toHaveValue('70')
    await expect(page.getByLabel('高度 (cm)')).toHaveValue('81')
    await page.getByLabel('模型分类').selectOption('座椅')
    await expect(page.getByAltText('模型预览')).toBeVisible()
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/import-preview.png' })
    await click(page, '保存到模型库')
    await expect(button(page, '添加焦糖休闲椅')).toBeVisible()
    const [chair] = await rows()
    expect(chair).toMatchObject({ category: '座椅', name: '焦糖休闲椅', format: 'glb', width: 80, uses: 0 })
    await click(page, '导入模型')
    await select(page, glb)
    await page.getByLabel('模型名称').fill('重复内容')
    await click(page, '保存到模型库')
    await expect(modal(page).getByRole('alert')).toContainText('已导入')
    await click(page, '取消')
    await click(page, '导入模型')
    const cabinet = fixture('sideboard')
    const split = cabinet.gltf('mesh.bin')
    const image = await page.evaluate(() => {
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = 4
      const ctx = canvas.getContext('2d')!
      ctx.fillStyle = '#fff6eb'
      ctx.fillRect(0, 0, 4, 4)
      return canvas.toDataURL().split(',')[1]
    })
    const doc = { ...split, images: [{ uri: 'textures/finish.png' }], textures: [{ source: 0 }] }
    Object.assign(doc.materials[1].pbrMetallicRoughness, { baseColorTexture: { index: 0 } })
    await select(page, json('边柜', doc), file('mesh.bin', cabinet.bin), file('finish.png', Buffer.from(image, 'base64')),
      file('unused.bin', Buffer.from('unselected content')))
    await page.getByLabel('模型分类').selectOption('收纳')
    await click(page, '保存到模型库')
    await expect(button(page, '添加边柜')).toBeVisible()
    const [sideboard] = await rows()
    expect(sideboard).toMatchObject({ format: 'gltf', name: '边柜', width: 140 })
    const data = await (await page.request.get('/api/models/' + sideboard.id + '/file')).body()
    for (const text of ['private exporter', 'mesh.bin', 'finish.png', 'unselected content']) expect(data.includes(text)).toBe(false)
    await click(page, '编辑边柜')
    await page.getByLabel('模型名称').fill('鼠尾草餐边柜')
    await page.getByLabel('宽度 (cm)').fill('135')
    await click(page, '保存修改')
    await click(page, '导入模型')
    await select(page, json('南瓜矮凳', fixture('stool').embedded))
    await page.getByLabel('模型分类').selectOption('座椅')
    await click(page, '保存到模型库')
    await expect(modal(page).locator('.fp-my-card img')).toHaveCount(3)
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/my-models.png' })
    await click(page, '收纳')
    await expect(modal(page).locator('.fp-my-card')).toHaveCount(1)
    await page.getByLabel('搜索家具').fill('餐边')
    await click(page, '添加鼠尾草餐边柜')
    await expect(page.getByLabel('家具宽（米）')).toHaveValue('1.35')
    await click(page, '家具模型库')
    await click(page, '我的模型')
    await expect(button(page, '删除鼠尾草餐边柜')).toBeDisabled()
    await click(page, '添加焦糖休闲椅')
    await click(page, '木纹')
    await click(page, '湖蓝')
    await click(page, '恢复模型原貌')
    await expect(page.getByLabel('家具色号')).toHaveValue('')
    await click(page, '更换模型')
    await click(page, '更换为南瓜矮凳')
    await click(page, '撤销')
    await page.getByLabel('选择家具').selectOption('1')
    await click(page, '家具模型库')
    await click(page, '我的模型')
    await click(page, '编辑焦糖休闲椅')
    await page.getByLabel('宽度 (cm)').fill('90')
    await click(page, '保存修改')
    await expect(button(page, '删除焦糖休闲椅')).toBeDisabled()
    await modal(page).getByLabel('关闭', { exact: true }).click()
    await expect(page.getByLabel('家具宽（米）')).toHaveValue('0.8')
    await click(page, '恢复默认尺寸')
    await expect(page.getByLabel('家具宽（米）')).toHaveValue('0.9')
    await click(page, '保存并继续编辑')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    const saved = (await plan()).rooms.find(r => r.room_id === room.id)!
    expect(saved.items[1]).toMatchObject({ kind: 'custom', model_id: chair.id, width: 90, binding_id: null })
    expect(saved.items[1]).not.toHaveProperty('material')
    expect(saved.items[1]).not.toHaveProperty('color')
    const url = '**/api/models/' + chair.id + '/file'
    await page.route(url, r => r.fulfill({ status: 503 }))
    await page.reload()
    await click(page, '户型设计')
    await expect(button(page, '重试加载模型')).toBeVisible()
    await expect(page.locator('[data-item=custom]')).toHaveCount(2)
    await page.unroute(url)
    const response = page.waitForResponse(r => r.url().endsWith(chair.id + '/file') && r.ok())
    await click(page, '重试加载模型')
    await response
    await expect(page.locator('[aria-label="3D 户型预览"] canvas')).toBeVisible()
    await page.getByLabel('选择家具').selectOption('1')
    await expect(page.getByLabel('家具宽（米）')).toHaveValue('0.9')
    await expect(page.getByRole('group', { name: '家具属性' })).toContainText('焦糖休闲椅')
    await page.mouse.move(0, 0)
    await page.screenshot({ path: 'test-results/import-layout.png', fullPage: true })
    // Removing a restored model must not free buffers from the lost context.
    await restoreWebGL(page)
    await click(page, '移除家具')
    await click(page, '家具模型库')
    await click(page, '我的模型')
    await expect(button(page, '删除焦糖休闲椅')).toBeDisabled()
    await modal(page).getByLabel('关闭', { exact: true }).click()
    await click(page, '保存户型')
    await expect(page.getByText('已保存', { exact: true })).toBeVisible()
    await click(page, '家具模型库')
    await click(page, '我的模型')
    await click(page, '删除焦糖休闲椅')
    await click(page, '确认删除')
    await expect(button(page, '添加焦糖休闲椅')).toHaveCount(0)
    expect((await rows()).map(m => m.id)).not.toContain(chair.id)
    expect(errors).toEqual([])
  } finally {
    await page.request.delete('/api/rooms/' + room.id, { headers })
    for (const row of await rows()) await page.request.delete('/api/models/' + row.id, { headers })
  }
})

test('触屏上选择模型，SVG 回退、分类、放置、旋转及还原', async ({ browser, baseURL }) => {
  const context = await browser.newContext({ baseURL, hasTouch: true, viewport: { width: 390, height: 844 } })
  const page = await context.newPage()
  const errors: string[] = []
  page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(() => { HTMLCanvasElement.prototype.getContext = () => null })
  await login(page)
  const room = await (await page.request.post('/api/rooms', { headers, data: { name: '客用卧室', kind: 'bedroom' } })).json()
  try {
    await page.goto('/')
    await click(page, '户型设计')
    await page.getByLabel('待绘制房间').selectOption(room.id)
    await click(page, '放入 4 × 3 m')
    await button(page, '家具模型库').tap()
    await button(page, '导入模型').tap()
    await select(page, fixture().glb)
    await expect(page.getByAltText('模型预览')).toHaveAttribute('src', /^data:image\/svg/)
    for (const width of [320, 390, 650, 780]) {
      await page.setViewportSize({ width, height: 844 })
      expect(await modal(page).evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
    }
    await page.setViewportSize({ width: 390, height: 844 })
    await page.screenshot({ path: 'test-results/import-mobile.png' })
    await button(page, '保存到模型库').tap()
    await expect(button(page, '添加焦糖休闲椅')).toBeVisible()
    await button(page, '其他').tap()
    for (const width of [320, 360, 390, 562, 761, 820]) {
      await page.setViewportSize({ width, height: 844 })
      expect(await modal(page).evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
    }
    await page.setViewportSize({ width: 390, height: 844 })
    const response = page.waitForResponse(r => r.url().endsWith('/file') && r.ok())
    await button(page, '添加焦糖休闲椅').tap()
    await response
    await expect(page.locator('[aria-label="3D 户型预览"] svg')).toBeVisible()
    await button(page, '旋转 0°').tap()
    await expect(page.getByLabel('旋转角度（度）')).toHaveValue('90')
    await button(page, '哑光').tap()
    await button(page, '胡桃棕').tap()
    await expect(page.getByLabel('家具色号')).toHaveValue('#835638')
    await button(page, '恢复模型原貌').tap()
    await expect(button(page, '哑光')).toHaveAttribute('aria-pressed', 'false')
    expect(errors).toEqual([])
  } finally {
    await page.request.delete('/api/rooms/' + room.id, { headers })
    const rows: CustomModel[] = await (await page.request.get('/api/models')).json()
    for (const row of rows) await page.request.delete('/api/models/' + row.id, { headers })
    await context.close()
  }
})

test('T-38 导入 GLB 后按名称绑定灯带，调整家具高度后标记跟随，全程不误控', async ({ page }) => {
  const { request } = page
  const ha = 'http://127.0.0.1:' + (process.env.SMART_HOME_E2E_HA_PORT ?? '18733')
  const write = { headers, failOnStatusCode: true }
  await login(page)
  await page.setViewportSize({ width: 1420, height: 1050 })
  const room = await (await request.post('/api/rooms', { ...write, data: { name: '阅读角' } })).json()
  const read = async () => {
    const plan: LoadedPlan = await (await request.get('/api/floor-plan?version=3')).json()
    return plan.levels.flatMap(l => l.rooms).find(r => r.room_id === room.id)
  }
  let version: number | undefined, chair: CustomModel | undefined
  try {
    await request.get(ha + '/mode/dual', { failOnStatusCode: true })
    const connection = await request.put('/api/ha', {
      ...write, data: { url: ha, token: process.env.SMART_HOME_E2E_HA_TOKEN },
    })
    version = (await connection.json()).config_version
    await page.goto('/')
    await click(page, '户型设计')
    await page.getByLabel('待绘制房间').selectOption(room.id)
    await click(page, '放入 4 × 3 m')
    await open(page)
    await select(page, fixture().glb)
    await page.getByLabel('模型分类').selectOption('座椅')
    await click(page, '保存到模型库')
    await click(page, '添加焦糖休闲椅')
    const records: CustomModel[] = await (await request.get('/api/models')).json()
    chair = records.find(m => m.name === '焦糖休闲椅')
    await click(page, '保存户型')
    await expect.poll(async () => (await read())?.items[0]?.model_id).toBe(chair!.id)
    await page.reload()
    await click(page, '布置设备')
    const panel = page.locator('.placement-panel')
    await click(page, '家具模型')
    await panel.getByLabel('选择布置房间').selectOption(room.id)
    await expect(panel.getByLabel('附着到')).toContainText('焦糖休闲椅')
    await panel.locator('.placement-results button').filter({ hasText: 'light.strip' }).click()
    await page.screenshot({ path: 'test-results/t38-model-attach.png' })
    await click(page, '确认绑定')
    await expect(panel.getByRole('status')).toContainText('已布置')
    const point = (await read())!.points![0]
    expect(point).toMatchObject({ item: 0, anchor: 'model', z: 81 })
    await click(page, '完成布置')
    await click(page, '户型设计')
    await page.getByLabel('选择家具').selectOption('0')
    await page.getByLabel('家具高（米）').fill('0.95')
    await page.getByLabel('家具高（米）').blur()
    await click(page, '保存户型')
    await expect.poll(async () => (await read())?.points?.[0]).toEqual({ ...point, z: 95 })
    await page.reload()
    await expect(button(page, '切换灯带')).toBeVisible()
    expect(await (await request.get(ha + '/calls')).json()).toEqual([])
  } finally {
    if (version !== undefined) await disconnectHA(page, version)
    await request.get(ha + '/mode/normal', { failOnStatusCode: true })
    await request.delete('/api/rooms/' + room.id, write)
    if (chair) await request.delete('/api/models/' + chair.id, write)
  }
})
