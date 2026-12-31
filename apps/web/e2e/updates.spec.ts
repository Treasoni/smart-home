import { expect, test, type Page } from '@playwright/test'
import { ground } from '../src/plan'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const release = {
  enabled: true, current: 'v1.3.0', latest: 'v1.4.0', notes: '改善影视墙的播放体验。', changes: ['cinema'],
  checkedAt: '2026-12-28T16:10:00Z', phase: 'idle', available: true, taskId: null as string | null, message: '',
}

async function household(page: Page, role = 'admin', combined = true, enabled = true) {
  const user = { id: role, username: '家人', role, enabled: true, cinema: combined ? true : undefined }
  const state = {
    status: { ...release }, offline: false, reads: 0, checks: 0, attempts: [] as unknown[], conflict: false,
    lostReply: false, revoked: false,
  }
  await page.route('**/api/**', route => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (path === '/api/auth/session') {
      if (state.offline) return route.fulfill({ status: 503, json: { detail: '系统维护中' } })
      return route.fulfill({ json: { user: state.revoked ? null : user, box: combined, setup_required: false } })
    }
    if (path === '/api/floor-plan') {
      return route.fulfill({ json: { revision: 0, levels: [{ ...ground, rooms: [] }] } })
    }
    if (!path.startsWith('/api/updates')) return route.fulfill({ json: [] })
    if (path === '/api/updates') {
      expect(req.method()).toBe('GET')
      state.reads++
      if (state.offline) return route.fulfill({ status: 503, json: { detail: '系统维护中' } })
      return route.fulfill({ json: enabled ? state.status : { enabled: false } })
    }
    expect(req.method()).toBe('POST')
    expect(req.headers()['x-smart-home']).toBe('1')
    if (path === '/api/updates/check') {
      state.checks++
      state.status = { ...release }
    } else {
      expect(path).toBe('/api/updates/apply')
      state.attempts.push(req.postDataJSON())
      if (state.conflict) return route.fulfill({ status: 409, json: { detail: '目标版本已变化' } })
      state.status = { ...release, phase: 'downloading', taskId: 'job-1' }
      if (state.lostReply) return route.abort()
    }
    return route.fulfill({ json: state.status })
  })
  return state
}

async function openAccount(page: Page) {
  await page.goto('/')
  await button(page, '我的账号').click()
  await expect(button(page, '修改密码')).toBeVisible()
}

for (const mode of ['家庭成员', '非合装管理员', '未启用更新']) {
  test(mode + ' 无升级入口，不触发后台检查', async ({ page }) => {
    const state = await household(page, mode === '家庭成员' ? 'member' : 'admin', mode !== '非合装管理员', false)
    await openAccount(page)
    await expect(button(page, '系统更新')).toHaveCount(0)
    await expect(page.locator('.update-dot')).toHaveCount(0)
    expect(state.reads > 0).toBe(mode === '未启用更新')
    expect(state.checks).toBe(0)
    expect(state.attempts).toEqual([])
  })
}

test('管理员只需点击一次升级，维护期间断连后自动显示结果并刷新', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 740 })
  const state = await household(page)
  await page.goto('/')
  await expect(button(page, '我的账号')).toHaveAccessibleDescription('有新版本')
  await expect(page.locator('.update-dot')).toBeVisible()
  await button(page, '我的账号').click()
  await button(page, '系统更新').click()
  const panel = page.getByRole('dialog', { name: '系统更新' })
  await expect(panel).toContainText('当前版本 v1.3.0 · 最新版本 v1.4.0')
  await expect(panel).toContainText('中枢、影视墙与 LibreTV 会短暂停止服务')
  await expect(panel).toContainText(release.notes)
  await expect(panel.getByText('影视墙与 LibreTV', { exact: true })).toBeVisible()
  await expect(panel.getByText('智能家居', { exact: true })).toHaveCount(0)
  expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true)
  expect(state.checks).toBe(0)
  await button(page, '检查更新').click()
  await expect.poll(() => state.checks).toBe(1)
  await button(page, '一键升级').click()
  await expect(panel).toContainText('正在下载更新')
  await expect(button(page, '一键升级')).toBeDisabled()
  await expect(button(page, '检查更新')).toBeDisabled()
  state.offline = true
  await expect(panel).toContainText('正在重新连接更新服务')
  await expect(panel).toContainText('无需重复操作')
  state.status = { ...state.status, phase: 'success', available: false, current: 'v1.4.0' }
  state.offline = false
  await expect(panel).toContainText('升级成功', { timeout: 7000 })
  await expect(panel).toContainText('当前版本 v1.4.0')
  await expect(panel).toContainText('页面即将自动刷新')
  await expect(panel).toHaveCount(0, { timeout: 7000 })
  await expect(button(page, '我的账号')).toBeVisible()
  await expect(page.locator('.update-dot')).toHaveCount(0)
  expect(state.attempts).toEqual([{ version: 'v1.4.0' }])
})

test('升级冲突不重发，重新打开可跟踪回退结果和人工处理提示', async ({ page }) => {
  const state = await household(page)
  state.conflict = true
  await openAccount(page)
  await button(page, '系统更新').click()
  await button(page, '一键升级').click()
  await expect(page.getByRole('alert')).toContainText('目标版本已变化')
  await button(page, '关闭').click()
  state.status = { ...release, taskId: 'job-2', phase: 'rollback', available: false }
  await button(page, '我的账号').click()
  await button(page, '系统更新').click()
  const panel = page.getByRole('dialog')
  await expect(panel).toContainText('正在自动回退')
  await expect(button(page, '检查更新')).toBeDisabled()
  state.status.phase = 'restored'
  await expect(panel).toContainText('已恢复原版本')
  await expect(panel).toContainText('当前版本 v1.3.0')
  state.status.phase = 'attention'
  await page.evaluate(() => window.dispatchEvent(new Event('online')))
  await expect(panel).toContainText('请保留设备上的备份并联系维护人员')
  await expect(button(page, '一键升级')).toHaveCount(0)
  await expect(button(page, '检查更新')).toBeDisabled()
  expect(state.attempts).toHaveLength(1)
})

test('检查发现新版本，升级请求的响应丢失后只查询原任务', async ({ page }) => {
  const state = await household(page)
  state.status = { ...release, latest: 'v1.3.0', available: false }
  state.lostReply = true
  await openAccount(page)
  await button(page, '系统更新').click()
  const panel = page.getByRole('dialog')
  await expect(panel).toContainText('已是最新版本')
  await expect(button(page, '一键升级')).toHaveCount(0)
  await button(page, '检查更新').click()
  await expect(panel).toContainText('发现新版本')
  await button(page, '一键升级').click()
  await expect(panel).toContainText('正在下载更新')
  state.status.phase = 'backup'
  await expect(panel).toContainText('正在备份数据')
  state.status = { ...state.status, phase: 'failed', available: false, message: '备份未完成，已保留原版本。' }
  await expect(panel).toContainText('备份未完成，已保留原版本。')
  expect(state.checks).toBe(1)
  expect(state.attempts).toEqual([{ version: 'v1.4.0' }])
})

for (const revoked of [false, true]) {
  test('后台返回遇维护，自动重连后' + (revoked ? '已撤权的会话只能重新登录' : '管理员可查看原任务结果'), async ({ page }) => {
    const state = await household(page)
    await openAccount(page)
    await button(page, '系统更新').click()
    await button(page, '一键升级').click()
    await expect(page.getByRole('dialog')).toContainText('正在下载更新')
    state.offline = true
    await page.evaluate(() => {
      window.dispatchEvent(new Event('pagehide'))
      window.dispatchEvent(new Event('pageshow'))
    })
    await expect(page.getByText(/正在自动重新连接/)).toBeVisible()
    await expect(page.getByText(release.notes)).toHaveCount(0)
    await expect(button(page, '我的账号')).toHaveCount(0)
    const reads = state.reads
    state.status = { ...state.status, phase: 'restored', available: false }
    state.revoked = revoked
    state.offline = false
    if (revoked) {
      await expect(button(page, '登录')).toBeVisible({ timeout: 9000 })
      await expect(button(page, '我的账号')).toHaveCount(0)
      expect(state.reads).toBe(reads)
    } else {
      await expect(button(page, '我的账号')).toHaveAccessibleDescription('已回退', { timeout: 9000 })
      await button(page, '我的账号').click()
      await button(page, '系统更新').click()
      await expect(page.getByRole('dialog')).toContainText('已恢复原版本')
    }
    expect(state.attempts).toHaveLength(1)
  })
}
