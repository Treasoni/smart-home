import { expect, test } from '@playwright/test'

test('影视墙首次认领、退出与已有账号登录仅访问影视墙管理服务', async ({ page }) => {
  const session = { enabled: true, authenticated: false, claimed: false }
  const actions: string[] = []
  const password = 'test-wall-password'
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  const field = (name: string) => page.getByLabel(name, { exact: true })
  await page.setViewportSize({ width: 320, height: 780 })
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('https://**', route => route.abort())
  await page.route('**/api/**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/admin/session') return route.fulfill({ json: session })
    if (request.method() === 'POST') {
      expect(request.headers()['x-smart-home']).toBe('1')
      actions.push(path)
      if (path === '/api/admin/claim') {
        expect(request.postDataJSON()).toEqual({ code: 'fixture-code', password })
        session.claimed = true
      } else if (path === '/api/admin/login') expect(request.postDataJSON()).toEqual({ password })
      else expect(path).toBe('/api/admin/logout')
      session.authenticated = !path.endsWith('/logout')
      return route.fulfill({ json: { ok: true } })
    }
    expect(session.authenticated).toBe(true)
    if (path === '/api/admin/fnos/config') return route.fulfill({ json: {
      revision: 1, wall_only: true, player: 'none', player_drives: [], configured: false, tmdb_enabled: false,
      family_enabled: false, family_port: '18622', libraries: [],
    } })
    expect(path).toBe('/api/admin/fnos/search')
    return route.fulfill({ json: {
      revision: 1, mode: 'manual', wall_only: true, items: [], drives: [], live: { enabled: false }, url: '',
      discovery: { sources: [], ai: { url: '', model: '', has_key: false } },
    } })
  })
  await page.goto('/setup')
  await field('一次性配对码').fill(' fixture-code ')
  await field('管理员密码').fill(password)
  await field('确认管理员密码').fill('mistyped-password')
  await button('创建管理员').click()
  await expect(page.getByRole('alert')).toContainText('两次输入的密码不一致')
  expect(actions).toEqual([])
  await field('确认管理员密码').fill(password)
  await button('创建管理员').click()
  await expect(page.getByText('已有 PanSou 吗？')).toBeVisible()
  await button('退出登录').click()
  await expect(page.getByRole('heading', { name: '管理员登录' })).toBeVisible()
  await expect(field('一次性配对码')).toHaveCount(0)
  await field('管理员密码').fill(password)
  await button('登录').click()
  await expect(page.getByRole('link', { name: '打开影视墙' })).toHaveAttribute('href', '/cinema')
  expect(actions).toEqual(['/api/admin/claim', '/api/admin/logout', '/api/admin/login'])
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain(password)
})
