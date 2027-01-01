import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'
import { ground, roomAt, type HousePlan } from '../src/plan'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const room = { id: 'study', name: '南书房', kind: 'study', area: null, access: 'view' }

// Keep an empty home independent of other specs' rooms, accounts and fixtures.
async function household(page: Page, role: 'admin' | 'member', hasRoom = true, setup = false, cinema?: boolean) {
  const user = { id: role, username: role === 'admin' ? '管理员' : '家人', role, enabled: true, cinema }
  const plan: HousePlan = { revision: 0, levels: [{ ...ground, rooms: [] }] }
  const writes: string[] = []
  const loads: string[] = []
  const home = { plan, writes, loads, user, failRead: false, failSave: false }
  let signedIn = false
  await page.route('**/api/**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/auth/session') return route.fulfill({ json: {
      setup_required: setup && !signedIn, box: cinema !== undefined, user: signedIn ? user : null,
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
  await expect(page.getByRole('link', { name: /影视|影院/ })).toHaveCount(0)
  expect(media).toEqual([])
})

test('合装中枢可从手机设置管理员、管理影视墙并按人开放影视', async ({ page }) => {
  const admin = await household(page, 'admin', false, true, true)
  const member = { id: 'm', username: '小林', role: 'member', enabled: true, cinema: false }
  await page.route('**/api/users', route => route.fulfill({ json: [admin.user, member] }))
  await page.route('**/api/users/m', route => {
    const changes = route.request().postDataJSON()
    expect(changes).toEqual({ cinema: !member.cinema })
    member.cinema = changes.cinema
    return route.fulfill({ json: member })
  })
  await page.setViewportSize({ width: 375, height: 800 })
  await page.goto('/')
  await expect(page.getByText(/第一个注册成功/)).toBeVisible()
  const password = randomUUID()
  await page.getByLabel('用户名', { exact: true }).fill('管理员')
  for (const label of ['密码', '确认密码']) await page.getByLabel(label, { exact: true }).fill(password)
  await button(page, '创建并进入').click()
  await expectHome(page)
  const watch = page.getByRole('link', { name: '影视', exact: true })
  await expect(watch).toHaveAttribute('href', 'https://127.0.0.1:18622/cinema')
  for (const width of [320, 375, 540, 541, 810, 811, 871, 1041, 1121, 1280]) {
    await page.setViewportSize({ width, height: 800 })
    await expect(watch).toBeInViewport()
    expect(await page.locator('header').evaluate(el => el.scrollWidth), String(width)).toBeLessThanOrEqual(width)
  }
  await button(page, '我的账号').click()
  await expect(page.getByRole('link', { name: '影视墙设置' })).toHaveAttribute('href', 'https://127.0.0.1:18621/setup')
  await button(page, '成员管理').click()
  for (const expected of [true, false]) {
    await page.getByRole('button', { name: /^小林/ }).click()
    const access = page.getByRole('checkbox', { name: '影视访问' })
    await expect(access).toBeChecked({ checked: !expected })
    await access.click()
    await expect(page.getByText('影视权限保存后生效，无需重新登录。')).toBeVisible()
    await button(page, '保存修改').click()
    await expect(page.getByText('成员权限已更新')).toBeVisible()
    expect(member.cinema).toBe(expected)
  }
})

test('无房间的成员打开中枢后也能获得或失去影视入口，且看不到影视管理页', async ({ page }) => {
  const home = await household(page, 'member', false, false, false)
  await page.setViewportSize({ width: 360, height: 780 })
  await login(page, '家人')
  const watch = page.getByRole('link', { name: '影视', exact: true })
  await expect(watch).toHaveCount(0)
  home.user.cinema = true
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(watch).toBeInViewport()
  await button(page, '我的账号').click()
  await expect(page.getByRole('link', { name: '影视墙设置' })).toHaveCount(0)
  await page.keyboard.press('Escape')
  home.user.cinema = false
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(watch).toHaveCount(0)
  await expectHome(page)
})

test('T-38 空家演示可旋转，连接手机和画图入口可见，演示零写入', async ({ page }) => {
  const home = await household(page, 'admin', false)
  await page.setViewportSize({ width: 1440, height: 900 })
  await login(page, '管理员')
  const scene = page.getByRole('img', { name: '3D 户型预览' })
  await expect(page.getByText('演示户型', { exact: true })).toBeVisible({ timeout: 5500 })
  await expect(scene.locator('canvas, svg')).toBeVisible()
  const before = await scene.screenshot()
  await page.screenshot({ path: 'test-results/t38-demo.png' })
  const rect = (await scene.boundingBox())!
  await page.mouse.move(rect.x + rect.width / 2, rect.y + rect.height / 2)
  await page.mouse.down()
  await page.mouse.move(rect.x + rect.width * .75, rect.y + rect.height * .62, { steps: 10 })
  await page.mouse.up()
  expect((await scene.screenshot()).equals(before)).toBe(false)
  await button(page, '重置 3D 视角').click()
  for (const width of [1024, 390, 320]) {
    await page.setViewportSize({ width, height: 844 })
    await expect(button(page, '连接手机和平板')).toBeInViewport()
    await expect(button(page, '去户型设计')).toBeInViewport()
    await expect(button(page, '导入底图')).toBeInViewport()
    await expect(page.getByRole('switch')).toHaveCount(0)
    await expect(page.locator('[data-room-marker], [data-lamp-marker]')).toHaveCount(0)
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    await page.screenshot({ path: 'test-results/t38-demo-' + width + '.png' })
  }
  await button(page, '导入底图').click()
  await expect(page.getByRole('dialog', { name: '导入底图与校准' })).toBeVisible()
  expect(home.writes).toEqual([])
})

test('T-38 多层先看常用层，切到全屋再上下展开，刷新记得常用层', async ({ page }) => {
  const home = await household(page, 'admin')
  home.plan.levels[0].rooms = [roomAt(room.id, 0, 0)]
  home.plan.levels.push({ id: 'attic', name: '阁楼', elevation: 310, rooms: [roomAt('loft', 0, 0)] })
  await login(page, '管理员')
  await expect(button(page, '聚焦楼层 1F')).toHaveAttribute('aria-pressed', 'true')
  await button(page, '聚焦楼层 阁楼').click()
  await button(page, '设为常用层').click()
  await button(page, '全屋').click()
  await expect(button(page, '全屋')).toHaveAttribute('aria-pressed', 'true')
  await page.reload()
  await expect(button(page, '聚焦楼层 阁楼')).toHaveAttribute('aria-pressed', 'true')
  expect(home.writes).toEqual([])
})
