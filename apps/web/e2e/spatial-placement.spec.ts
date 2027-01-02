import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'
import { disconnectHA, loginAdmin } from './homeSession'
import type { LoadedPlan } from '../src/plan'

const fixture = 'http://127.0.0.1:' + (process.env.SMART_HOME_E2E_HA_PORT ?? '18733')
const path = '/api/floor-plan?version=3'
const write = { headers: { 'X-Smart-Home': '1' }, failOnStatusCode: true }
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const read = async (page: Page): Promise<LoadedPlan> => (await page.request.get(path, { failOnStatusCode: true })).json()

test('T-38 从整层发布到两路同机灯独立布置，成员只能开本房间的灯', async ({ page, browser, baseURL }) => {
  test.setTimeout(90000)
  page.setDefaultTimeout(6500)
  await loginAdmin(page)
  const { request } = page
  const before = await read(page)
  const existing = new Set(before.levels.flatMap(l => l.rooms.map(r => r.room_id)))
  const guest = await browser.newPage({ baseURL, viewport: { width: 390, height: 844 }, hasTouch: true })
  const calls = async () => (await request.get(fixture + '/calls', { failOnStatusCode: true })).json()
  const click = (name: string) => button(page, name).click({ timeout: 6500 })
  let version: number | undefined, account = ''
  try {
    await request.get(fixture + '/mode/dual', { failOnStatusCode: true })
    const connect = await request.put('/api/ha', {
      ...write, data: { url: fixture, token: process.env.SMART_HOME_E2E_HA_TOKEN },
    })
    version = (await connect.json()).config_version
    await page.setViewportSize({ width: 1380, height: 880 })
    await page.goto('/')
    await click('设备中心')
    await click('按实体分配 · 2 路 · 双路控制器')
    await expect(button(page, '绑定房间 · 主灯')).toBeEnabled()
    await expect(button(page, '绑定房间 · 灯带')).toBeEnabled()
    await expect(button(page, '绑定房间 · 双路控制器')).toHaveCount(0)
    // The sensor model also contains the controller's device ID.
    await expect(button(page, '绑定房间 · 书房温度')).toHaveCount(0)
    await click('查看全部实体')
    await expect(button(page, '绑定房间 · 书房温度')).toBeVisible()
    await click('户型设计')
    await click('按尺寸生成')
    await page.getByLabel('区域名称').fill('起居室')
    await click('画隔墙')
    await click('按尺寸划分')
    await page.getByLabel('区域名称').fill('小书房')
    await click('保存户型')
    await expect(button(page, '3D 家庭')).toHaveAttribute('aria-current', 'page')
    await page.reload()
    const scene = page.getByRole('img', { name: '3D 户型预览' })
    await expect(scene.locator('canvas, svg')).toBeVisible()
    await expect(page.locator('[data-room-marker]')).toHaveCount(2)
    const positions = await page.locator('[data-room-marker]').evaluateAll(nodes => nodes.map(node => {
      const b = node.getBoundingClientRect()
      return { x: b.x + b.width / 2, y: b.y + b.height / 2, id: node.getAttribute('data-room-marker')! }
    }))
    await click('布置设备')
    const panel = page.getByRole('complementary', { name: '布置设备' })
    await expect(page.getByRole('switch')).toHaveCount(0)
    await page.screenshot({ path: 'test-results/t38-place.png' })
    await click('墙面')
    // The rear wall above the footprint, deliberately outside the floor projection.
    await page.mouse.click(495, 262)
    await expect(panel.getByLabel('高度（厘米）')).toBeVisible()
    expect(Number(await panel.getByLabel('高度（厘米）').inputValue())).toBeGreaterThan(150)
    await expect(page.locator('[data-point=draft]')).toBeVisible()
    await click('天花板')
    const [one, two] = positions
    await page.mouse.click(one.x, one.y)
    await expect(panel).toContainText('双路控制器')
    await panel.getByLabel('搜索实体').fill('light.floor')
    await panel.getByRole('button', { name: /light\.floor_lamp/ }).click()
    await expect(panel).toContainText('可控')
    await page.screenshot({ path: 'test-results/t38-confirm.png' })
    await click('确认绑定')
    await expect(panel).toContainText('已布置')
    await expect(page.getByRole('switch')).toHaveCount(0)
    await click('地面')
    await page.mouse.click(two.x, two.y)
    await expect(panel.getByRole('button', { name: /light\.floor_lamp/ })).toHaveCount(0)
    await panel.getByRole('button', { name: /light\.strip/ }).click()
    await click('确认绑定')
    await expect.poll(async () => (await read(page)).levels[0].rooms.flatMap(r => r.points ?? []).length).toBe(2)
    const rooms = (await read(page)).levels[0].rooms
    const primary = rooms.find(r => r.room_id === one.id)?.points?.[0]
    const strip = rooms.find(r => r.room_id === two.id)?.points?.[0]
    expect(primary).toMatchObject({ anchor: 'ceiling', z: 280 })
    expect(strip).toMatchObject({ anchor: 'floor', z: 0 })
    expect(primary?.binding_id).not.toBe(strip?.binding_id)
    expect(await calls()).toEqual([])
    await click('完成布置')
    await page.reload()
    const first = button(page, '切换主灯')
    const second = button(page, '切换灯带')
    await expect(first).toBeVisible()
    await expect(second).toBeVisible()
    await expect(page.locator('.im-section .im-heading')).toContainText('2 路')
    await page.screenshot({ path: 'test-results/t38-placed.png' })
    await second.click()
    await expect(second).toHaveAttribute('data-state', 'on')
    await first.click()
    await expect(first).toHaveAttribute('data-state', 'linked')
    expect(await calls()).toEqual([
      { entity_id: 'light.strip', service: 'turn_on' },
      { entity_id: 'light.floor_lamp', service: 'turn_off' },
    ])

    const member = { username: '家人' + randomUUID().slice(0, 6), password: randomUUID() }
    const response = await request.post('/api/users', { ...write, data: { ...member, role: 'member' } })
    account = '/api/users/' + (await response.json()).id
    await request.patch(account + '/room-permissions', { ...write, data: {
      changes: [{ room_id: one.id, previous: 'none', access: 'control' }],
    } })
    await guest.request.post('/api/auth/login', { ...write, data: member })
    await guest.goto('/')
    await expect(button(guest, '切换主灯')).toBeVisible()
    await expect(button(guest, '布置设备')).toHaveCount(0)
    await expect(guest.getByText(/灯带/)).toHaveCount(0)
    const visible = await (await guest.request.get('/api/floor-plan/visible')).text()
    expect(visible).toContain(primary!.binding_id)
    expect(visible).not.toContain(strip!.binding_id)
    await button(guest, '切换主灯').tap()
    await expect(button(guest, '切换主灯')).toHaveAttribute('data-state', 'on')
    expect((await calls()).slice(2)).toEqual([{ entity_id: 'light.floor_lamp', service: 'turn_on' }])
    await page.setViewportSize({ width: 390, height: 844 })
    await click('布置设备')
    await expect(page.getByRole('switch')).toHaveCount(0)
    const attached = panel.locator('.placement-list button').filter({ hasText: 'light.floor_lamp' })
    await expect(attached).toContainText('可控')
    await expect(attached).toContainText('已开启')
    await page.screenshot({ path: 'test-results/t38-place-phone.png' })
    await attached.click()
    await expect(panel.locator('.placement-review')).toContainText('light.floor_lamp')
    await expect(button(page, '确认移动')).toBeEnabled()
    await click('完成布置')
    expect(await calls()).toHaveLength(3)
    await page.setViewportSize({ width: 1380, height: 880 })
    await click('详细视图')
    const marker = button(page, '查看主灯')
    await expect(marker).toBeVisible()
    await marker.click()
    await expect(page.locator('.live-panel .live-linked')).toContainText('主灯')
    await expect(page.getByLabel('选择真实灯具')).toHaveCount(0)

    // A wall across the ceiling marker must require explicit consent and
    // preserve the room binding even if the marker is removed on save.
    await click('户型设计')
    const board = page.locator('svg.fp-board')
    await expect(board).toBeVisible()
    await click('连续画墙')
    const original = rooms.find(r => r.room_id === one.id)!
    const x = original.x + Math.floor(primary!.x / 20) * 10
    async function divide(accept: boolean) {
      await board.scrollIntoViewIfNeeded()
      const [a, b] = await board.evaluate((el: SVGSVGElement, { x, y, depth }) => [y, y + depth].map(py => {
        const p = new DOMPoint(x, py).matrixTransform(el.getScreenCTM()!)
        return { x: p.x, y: p.y }
      }), { x, y: original.y, depth: original.depth })
      let message = ''
      page.once('dialog', async d => {
        message = d.message()
        if (accept) await d.accept()
        else await d.dismiss()
      })
      await page.mouse.move(a.x, a.y)
      await page.mouse.down()
      await page.mouse.move(b.x, b.y, { steps: 6 })
      await page.mouse.up()
      expect(message).toContain('light.floor_lamp')
      expect(message).toContain('保留原房间和权限')
    }
    await divide(false)
    await expect(page.locator('.fp-space')).toHaveCount(2)
    await divide(true)
    await expect(page.locator('.fp-space')).toHaveCount(3)
    await click('结束画墙')
    await click('保存户型')
    await expect.poll(async () => (await read(page)).levels[0].rooms.flatMap(r => r.points ?? []))
      .toEqual([strip])
    const preserved = await (await guest.request.get('/api/rooms/' + one.id + '/devices')).json()
    expect(preserved.devices[0].binding_id).toBe(primary!.binding_id)
    expect(await calls()).toHaveLength(3)
    expect(await page.pageErrors()).toEqual([])
    expect(await guest.pageErrors()).toEqual([])
  } finally {
    await guest.close()
    if (account) await request.patch(account, { ...write, data: { enabled: false } })
    if (version !== undefined) await disconnectHA(page, version)
    await request.get(fixture + '/mode/normal', { failOnStatusCode: true })
    const after = await read(page)
    const created = after.levels.flatMap(l => l.rooms.map(r => r.room_id)).filter(id => !existing.has(id))
    if (created.length) await request.put(path, { ...write, data: {
      revision: after.revision, levels: before.levels, removed_room_ids: created,
    } })
    for (const id of created) await request.delete('/api/rooms/' + id, write)
  }
})
