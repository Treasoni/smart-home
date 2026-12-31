import { expect, test, type Page } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })

async function setup(page: Page, existing = false) {
  await page.setViewportSize({ width: 320, height: 810 })
  const calls: string[] = []
  const sources = [{ key: 'one', label: '/历史片库', shared: true, scanned: true }]
  const collection = { source: sources[0].label, sources, target: '', shared: true, automatic: false, running: false,
    copy: false, resume: true, scanned: true, count: 3500, review: 0, ignored: 0,
    progress: { folders: 432, files: 2134, resumed: 128, remaining: 300, reused: 91, root: '/历史片库' } }
  const profile = { drive: 'quark', installed: true, connected: true, running: false, web_session: true,
    automatic: false, receiving: existing, destination: existing ? '/影视墙新片' : '',
    collection: existing ? collection : undefined, inbox: '', library: '' }
  const state = { revision: 1, ai_enabled: false, drives: [profile, ...['baidu', '115'].map(drive => ({
    drive, connected: false, installed: false, running: false, inbox: '', library: '', destination: '',
  }))] }
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('https://**', route => route.abort())
  await page.route('**/api/**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    const send = (json: object) => route.fulfill({ json })
    if (path.endsWith('/session')) return send({ enabled: true, authenticated: true, claimed: true })
    if (path.endsWith('/config')) return send({ revision: state.revision, configured: false, wall_only: true,
      player: 'none', player_drives: [], tmdb_enabled: false, family_enabled: false, family_port: '18622', libraries: [] })
    if (path.endsWith('/search')) return send({ revision: state.revision, mode: 'manual', items: [], wall_only: true,
      discovery: { sources: [], ai: { model: '', url: '', has_key: false } } })
    if (path.endsWith('/skills')) return send(state)
    if (path.endsWith('/items')) return send({ items: [], total: 0 })
    const body = request.postDataJSON()
    if (path.endsWith('/folders')) {
      if (body.ticket) return send({ parent: '', current: { ticket: 'movie', label: '/已有片库' }, entries: 521, folders: [] })
      const folders = [{ label: body.offset ? '已有片库' : '测试文件夹', ticket: 'movie' }]
      return send({ parent: null, current: { ticket: '', label: '/' }, folders, total: 101, offset: body.offset ?? 0 })
    }
    expect(body.drive).toBe('quark')
    expect(body.revision).toBe(state.revision)
    if (path.endsWith('/receive')) {
      expect(body.enabled).toBe(true)
      expect(body.library).toBe('')
      expect(body.dedicated).toBe(true)
      profile.receiving = true
      profile.destination = '/影视墙新片'
      calls.push('create')
    } else {
      expect(path.endsWith('/collection')).toBe(true)
      calls.push(body.action)
      if (body.action === 'add_saved') sources.push({ key: 'two', label: profile.destination, shared: false, scanned: true })
      if (body.action === 'show') sources[1].shared = true
      if (body.action === 'scan') collection.resume = false
      if (body.action === 'forget') {
        expect(body.source).toBe('two')
        sources.pop()
      }
    }
    state.revision++
    return send(state)
  })
  await page.goto('/setup')
  await page.locator('summary').filter({ hasText: /连接网盘/ }).click()
  return calls
}

test('新片目录必须明确创建，也能翻页选择现有非空库', async ({ page }) => {
  const calls = await setup(page)
  await button(page, '选择保存目录').click()
  await button(page, '下一页').click()
  await button(page, '已有片库').click()
  await expect(page.getByText(/当前目录已有 521 项/)).toBeVisible()
  await expect(button(page, '确认并开启自动转存')).toBeEnabled()
  await button(page, '返回上级').click()
  expect(calls).toEqual([])
  await button(page, '创建「影视墙新片」并开启转存').click()
  await expect(button(page, '选择保存目录')).toContainText('/影视墙新片')
  await expect(button(page, '只读扫描保存目录')).toBeVisible()
  expect(calls).toEqual(['create'])
})

test('断点恢复、添加保存目录与共享互相独立，移除一个索引不影响其他库', async ({ page }) => {
  const calls = await setup(page, true)
  await expect(page.getByText(/已检查 432 个目录/)).toBeVisible()
  await button(page, '继续上次扫描').click()
  await expect(button(page, '重新扫描')).toBeVisible()
  await button(page, '加入保存目录并预览').click()
  await expect(page.getByText('部分家庭可见')).toBeVisible()
  expect(calls).toEqual(['scan', 'add_saved'])
  await button(page, '共享全部目录').click()
  await expect(button(page, '共享全部目录')).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true)
  await button(page, '移除此目录').last().click()
  await button(page, '确认移除此目录').click()
  await expect(button(page, '加入保存目录并预览')).toBeVisible()
  expect(calls).toEqual(['scan', 'add_saved', 'show', 'forget'])
})
