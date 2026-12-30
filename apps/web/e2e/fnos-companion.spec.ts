import { expect, test, type Page } from '@playwright/test'

const api = '**/api/admin/fnos/'
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })

test.use({ viewport: { width: 320, height: 820 }, isMobile: true, hasTouch: true })

async function setup(page: Page, pending = 0) {
  const config = { player: 'none', wall_only: true, configured: false, revision: 0, mode: 'simulation',
    libraries: [], family_enabled: false, family_port: '18622', tmdb_enabled: false, organizer_enabled: false }
  const impact = { pending, follows: pending ? 1 : 0, external: !!pending, receiving: !!pending, websites: false }
  const companion = { enabled: false, paused: false, running: false, ready: false, impact,
    films: [{ id: 'movie-129', title: '千与千寻' }] }
  const calls: string[] = []
  const replies = [1, 0, -1]
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('https://**', () => { throw new Error('不访问外部服务') })
  await page.route('**/api/**', route => { throw new Error('意外请求 ' + new URL(route.request().url()).pathname) })
  await page.route('**/api/admin/session', route => route.fulfill({
    json: { enabled: true, authenticated: true, claimed: true, bundled: false },
  }))
  await page.route(api + 'official', route => route.fulfill({
    json: { available: true, connected: false, revision: 0, origin: '' },
  }))
  await page.route(api + 'config', route => route.fulfill({ json: config }))
  await page.route(api + 'search', route => {
    if (route.request().method() === 'POST') {
      calls.push('external')
      expect(route.request().postDataJSON()).toEqual({
        revision: config.revision, mode: 'pansou', url: 'https://example.test', token: 'test-only',
      })
      impact.external = true
      Object.assign(companion, { enabled: false, ready: false, running: false, paused: false })
      config.revision++
    }
    return route.fulfill({ json: {
      revision: config.revision, mode: companion.enabled || impact.external ? 'pansou' : 'manual',
      url: impact.external ? 'https://example.test' : '', has_token: impact.external,
      wall_only: true, items: [], live: { enabled: false }, drives: [], bundled_pansou: true,
      using_bundled: companion.enabled || companion.paused, companion,
    } })
  })
  await page.route(api + 'companion/*', route => {
    expect(route.request().method()).toBe('POST')
    const action = route.request().url().split('/').pop()!
    calls.push(action)
    const revision = config.revision
    if (action === 'probe') {
      expect(route.request().postDataJSON()).toEqual({ revision, film: 'movie-129' })
      const count = replies.shift()
      return count === -1 ? route.fulfill({ status: 503, json: { detail: '试搜超时，来源响应较慢。请稍后重试。' } })
        : route.fulfill({ json: { count } })
    }
    expect(['enable', 'pause']).toContain(action)
    const confirm = action === 'enable' && (pending || impact.external)
    expect(route.request().postDataJSON()).toEqual({ revision, ...(confirm ? { confirm: impact } : {}) })
    if (pending && calls.length === 1) return route.fulfill({ status: 503, json: { detail: '启动失败，原设置已保留。' } })
    const enabled = action === 'enable'
    impact.external = false
    Object.assign(companion, { enabled, ready: enabled, running: enabled, paused: !enabled })
    return route.fulfill({ json: { revision: ++config.revision, stopped: !enabled } })
  })
  await page.goto('/setup')
  return calls
}

test('配套服务默认关闭，一键启用，试搜不建立订阅，可以暂停并恢复', async ({ page }) => {
  const calls = await setup(page)
  await expect(button(page, '启用自动找片')).toBeVisible()
  await expect(page.getByText(/docker compose/i)).toHaveCount(0)
  expect(calls).toEqual([])
  await button(page, '启用自动找片').click()
  await expect(page.getByText('自动找片已启用')).toBeVisible()
  await expect(button(page, '试搜')).toBeDisabled()
  await page.getByLabel('试搜一部').selectOption('movie-129')
  await button(page, '试搜').click()
  await expect(page.getByText('找到 1 条可核对的分享。')).toBeVisible()
  await button(page, '试搜').click()
  await expect(page.getByText(/暂无匹配/)).toBeVisible()
  await button(page, '试搜').click()
  await expect(page.getByRole('alert')).toContainText('试搜超时')
  await expect(page.getByLabel('试搜一部')).toHaveValue('movie-129')
  await expect(button(page, '试搜')).toBeEnabled()
  await page.getByLabel('试搜一部').selectOption('')
  await expect(page.getByText(/试搜超时/)).toHaveCount(0)
  await button(page, '暂停自动找片').click()
  await expect(page.getByText(/自动找片已暂停/)).toBeVisible()
  await expect(button(page, '试搜')).toHaveCount(0)
  await button(page, '恢复自动找片').click()
  await expect(page.getByText('自动找片已启用')).toBeVisible()
  expect(calls).toEqual(['enable', 'probe', 'probe', 'probe', 'pause', 'enable'])
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})

test('内置 PanSou 在两个入口均免配置，仅明确切换才检查并保存外接服务', async ({ page }) => {
  const calls = await setup(page)
  const address = page.getByLabel('PanSou 服务地址', { exact: true })
  const token = page.getByLabel('PanSou 令牌', { exact: true })
  const builtIn = async () => {
    await expect(page.getByText('自动找片已启用')).toBeVisible()
    await expect(page.getByText(/内置 PanSou 已随影视墙安装，无需填写服务地址或令牌/)).toBeVisible()
    await expect(page.getByRole('radio', { name: 'PanSou', exact: true })).toHaveCount(0)
    await expect(page.getByText(/保存后会移除|保存后将停用/)).toHaveCount(0)
    await expect(address).toHaveCount(0)
    await expect(token).toHaveCount(0)
  }
  await button(page, '启用自动找片').click()
  await builtIn()
  await button(page, '切换到外接 PanSou').click()
  await address.fill('https://cancelled.test')
  await token.fill('discard')
  await button(page, '取消编辑').click()
  await builtIn()
  await page.locator('summary').filter({ hasText: '高级设置' }).click()
  await button(page, '管理自动找片').click()
  await builtIn()
  await button(page, '切换到外接 PanSou').click()
  await address.fill('https://cancelled.test')
  await token.fill('discard')
  await button(page, '取消编辑').click()
  await button(page, '切换到外接 PanSou').click()
  await expect(address).toHaveValue('')
  await expect(token).toHaveValue('')
  await address.fill('https://example.test')
  await token.fill('test-only')
  expect(calls).toEqual(['enable'])
  await button(page, '检查并切换到外接服务').click()
  await expect(page.getByText(/正在使用外接 PanSou/)).toBeVisible()
  await expect(address).toHaveCount(0)
  await button(page, '管理外接 PanSou').click()
  await expect(address).toHaveValue('https://example.test')
  await expect(token).toHaveValue('')
  await button(page, '切换到内置服务').click()
  await button(page, '确认启用').click()
  await builtIn()
  expect(calls).toEqual(['enable', 'external', 'enable'])
})

test('有外接服务和旧任务时须确认，取消不发送请求，失败可重试', async ({ page }) => {
  const calls = await setup(page, 3)
  await button(page, '切换到内置服务').click()
  await expect(page.getByText(/3 项待办和 1 项追剧/)).toContainText('可能自动保存到网盘')
  await expect(page.getByText(/将移除原服务地址和令牌/)).toBeVisible()
  await button(page, '取消').click()
  expect(calls).toEqual([])
  await button(page, '切换到内置服务').click()
  await button(page, '确认启用').click()
  await expect(page.getByText(/原设置已保留/)).toBeVisible()
  await button(page, '确认启用').click()
  await expect(page.getByText('自动找片已启用')).toBeVisible()
  expect(calls).toEqual(['enable', 'enable'])
})
