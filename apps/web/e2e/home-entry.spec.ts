import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'
import { ground, roomAt, type HousePlan } from '../src/plan'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const room = { id: 'study', name: '南书房', kind: 'study', area: null, access: 'view' }

// Keep an empty home independent of other specs' rooms, accounts and fixtures.
async function household(page: Page, role: 'admin' | 'member', hasRoom = true, setup = false) {
  const user = { id: role, username: role === 'admin' ? '管理员' : '家人', role, enabled: true }
  const plan: HousePlan = { revision: 0, levels: [{ ...ground, rooms: [] }] }
  const writes: string[] = []
  const loads: string[] = []
  const home = { plan, writes, loads, failRead: false, failSave: false }
  let signedIn = false
  await page.route('**/api/**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/auth/session') return route.fulfill({ json: {
      setup_required: setup && !signedIn, user: signedIn ? user : null,
    } })
    if (path === (setup ? '/api/auth/setup' : '/api/auth/login')) {
      signedIn = true
      return route.fulfill({ json: user })
    }
    if (request.method() !== 'GET') writes.push(request.method() + ' ' + path)
    if (path === '/api/rooms') return route.fulfill({ json: hasRoom ? [room] : [] })
    if (path === '/api/floor-plan' && request.method() === 'PUT') {
      if (home.failSave) return route.fulfill({ status: 503, json: { detail: '临时写入失败' } })
      plan.levels = request.postDataJSON().levels
      plan.revision++
      return route.fulfill({ json: plan })
    }
    if (path.startsWith('/api/floor-plan')) {
      loads.push(path)
      if (home.failRead) return route.fulfill({ status: 503, json: { detail: '临时读取失败' } })
      return route.fulfill({ json: path === '/api/floor-plan' ? plan :
        { levels: plan.levels.filter(l => l.rooms.length) } })
    }
    if (path === '/api/room-devices') {
      const sensor = { name: '室温', entity_id: 'sensor.study', state: '23', unit: '°C', can_control: false }
      const devices = [{ binding_id: 'temp', name: sensor.name, entities: [sensor] }]
      return route.fulfill({ json: { [room.id]: { access: 'view', stale: false, last_sync: null, devices } } })
    }
    return route.fulfill({ json: [] })
  })
  return home
}

async function expectHome(page: Page) {
  await expect(button(page, '3D 家庭')).toHaveAttribute('aria-current', 'page')
  await expect(page).toHaveTitle('3D 家庭 · Smart Home')
  await expect(button(page, '房间')).toBeVisible()
}

async function login(page: Page, username: string) {
  await page.goto('/')
  await page.getByLabel('用户名', { exact: true }).fill(username)
  await page.getByLabel('密码', { exact: true }).fill(randomUUID())
  await button(page, '登录').click()
  await expectHome(page)
}

async function expectSavedHome(page: Page) {
  await expectHome(page)
  await expect(page.getByRole('img', { name: '3D 户型预览' }).locator('canvas, svg')).toBeVisible()
  await expect(page.locator('[data-room-marker="study"]')).toHaveAccessibleName('查看南书房的设备')
  await expect(button(page, '详细视图')).toBeVisible()
  await expect(page.getByLabel('2D 户型画布')).toHaveCount(0)
  await expect(button(page, '去户型设计')).toHaveCount(0)
}

test('T-25 首次创建管理员后引导设计空户型，不自动添加房间', async ({ page }) => {
  const home = await household(page, 'admin', false, true)
  const password = randomUUID()
  await page.goto('/')
  await page.getByLabel('用户名', { exact: true }).fill('管理员')
  await page.getByLabel('密码', { exact: true }).fill(password)
  await page.getByLabel('确认密码', { exact: true }).fill(password)
  await button(page, '创建并进入').click()
  await expectHome(page)
  await expect(page.getByRole('heading', { name: '还没有设计户型' })).toBeVisible()
  await button(page, '去户型设计').click()
  await expect(button(page, '新建房间')).toBeVisible()
  await expect(button(page, '保存户型')).toBeDisabled()
  expect(home.writes).toEqual([])
})

test('T-25 管理员沿用已有房间，首次保存失败保留编辑，成功后直接显示真实户型', async ({ page }) => {
  const home = await household(page, 'admin')
  await login(page, '管理员')
  await expect(page.getByRole('heading', { name: '还没有设计户型' })).toBeVisible()
  await expect(button(page, '设备中心')).toBeVisible()
  await button(page, '去户型设计').click()
  await expect(page.getByLabel('待绘制房间')).toHaveValue(room.id)
  await button(page, '放入 4 × 3 m').click()
  const height = page.getByLabel('墙高（米）')
  await height.fill('3.1')
  await height.blur()
  expect(home.writes).toEqual([])
  home.failSave = true
  await button(page, '保存户型').click()
  await expect(page.getByRole('alert')).toContainText('临时写入失败')
  await expect(button(page, '户型设计')).toHaveAttribute('aria-current', 'page')
  await expect(height).toHaveValue('3.1')
  expect(home.plan.revision).toBe(0)
  home.failSave = false
  await button(page, '保存户型').click()
  await expectSavedHome(page)
  expect(home.plan.levels[0].rooms).toMatchObject([{ room_id: room.id, height: 310, items: [] }])
  await page.reload()
  await expectSavedHome(page)
  expect(home.writes).toEqual(['PUT /api/floor-plan', 'PUT /api/floor-plan'])
})

for (const role of ['admin', 'member'] as const) {
  test('T-25 ' + role + ' 户型读取失败时显示重试，恢复后直达原户型', async ({ page }) => {
    const home = await household(page, role)
    home.plan.levels[0].rooms.push(roomAt(room.id, 0, 0))
    home.failRead = true
    await login(page, role === 'admin' ? '管理员' : '家人')
    await expect(button(page, '重新加载')).toBeVisible()
    await expect(button(page, '去户型设计')).toHaveCount(0)
    await expect(page.getByText('还没有设计户型')).toHaveCount(0)
    home.failRead = false
    await button(page, '重新加载').click()
    await expectSavedHome(page)
    await page.reload()
    await expectSavedHome(page)
    expect(new Set(home.loads)).toEqual(new Set([role === 'admin' ? '/api/floor-plan' : '/api/floor-plan/visible']))
    expect(home.writes).toEqual([])
  })
}

for (const hasRoom of [false, true]) {
  const title = hasRoom ? '暂无可查看的户型' : '暂无可访问的房间'
  test('T-25 成员登录后显示“' + title + '”，不展示管理员创建入口', async ({ page }) => {
    const home = await household(page, 'member', hasRoom)
    await login(page, '家人')
    await expect(page.getByRole('heading', { name: title })).toBeVisible()
    await expect(page.getByRole('button', { name: /户型设计|设备中心|添加房间|一键布置/ })).toHaveCount(0)
    await expect(page.getByRole('link', { name: '家庭影院' })).toHaveCount(0)
    await expect(page.getByRole('link', { name: '影院设置' })).toHaveCount(0)
    expect(home.loads).not.toContain('/api/floor-plan')
    expect(home.writes).toEqual([])
  })
}

test('家居 HTTPS 入口不访问影院接口，也不出现影院或管理链接', async ({ page }) => {
  await household(page, 'admin')
  const media: string[] = []
  page.on('request', request => {
    const path = new URL(request.url()).pathname
    if (/^\/api\/(admin|cinema)\//.test(path)) media.push(path)
  })
  await page.route(url => url.pathname === '/', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html', '<html data-home-lan') })
  })
  await login(page, '管理员')
  await expect(page.getByRole('link', { name: /家庭影院|影院设置/ })).toHaveCount(0)
  expect(media).toEqual([])
})
