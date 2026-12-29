import { expect, test } from '@playwright/test'

for (const mode of ['原有部署', '盒子单装', '中枢合装']) test(`${mode}的影视墙首次设置、退出和再次登录`, async ({ page }) => {
  const box = mode !== '原有部署'
  const combined = mode === '中枢合装'
  const session = { enabled: true, authenticated: false, claimed: false, box, combined, home_admin: true }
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
        expect(request.postDataJSON()).toEqual(box ? { password } : { code: 'fixture-code', password })
        session.claimed = true
      } else if (path === '/api/admin/login') expect(request.postDataJSON()).toEqual({ password })
      else expect(path).toBe('/api/admin/logout')
      session.authenticated = !path.endsWith('/logout')
      return route.fulfill({ json: { ok: true } })
    }
    expect(session.authenticated).toBe(true)
    if (path === '/api/admin/fnos/config') return route.fulfill({ json: {
      revision: 1, wall_only: true, player: 'none', player_drives: [], configured: false, tmdb_enabled: false,
      family_enabled: false, family_port: '18622', libraries: [], combined,
    } })
    expect(path).toBe('/api/admin/fnos/search')
    return route.fulfill({ json: {
      revision: 1, mode: 'manual', wall_only: true, items: [], drives: [], live: { enabled: false }, url: '',
      discovery: { sources: [], ai: { url: '', model: '', has_key: false } },
    } })
  })
  await page.goto('/setup')
  if (box) {
    await expect(field('一次性配对码')).toHaveCount(0)
    await expect(page.getByText(combined ? /请设置独立的影视墙管理员密码/ : /第一个成功设置密码/)).toBeVisible()
  } else await field('一次性配对码').fill(' fixture-code ')
  await field('管理员密码').fill(password)
  await field('确认管理员密码').fill('mistyped-password')
  await button('创建管理员').click()
  await expect(page.getByRole('alert')).toContainText('两次输入的密码不一致')
  expect(actions).toEqual([])
  await field('确认管理员密码').fill(password)
  await button('创建管理员').click()
  await expect(page.getByText('已有 PanSou 吗？')).toBeVisible()
  if (combined) {
    await page.getByText('由中枢管理', { exact: true }).click()
    await expect(page.getByText(/在智能家居中枢点头像/)).toBeVisible()
    await expect(page.getByRole('checkbox', { name: '开放给家人' })).toHaveCount(0)
    await expect(button('保存家人入口')).toHaveCount(0)
  }
  await button('退出登录').click()
  await expect(page.getByRole('heading', { name: '管理员登录' })).toBeVisible()
  await expect(field('一次性配对码')).toHaveCount(0)
  await field('管理员密码').fill(password)
  await button('登录').click()
  await expect(page.getByRole('link', { name: '打开影视墙' })).toHaveAttribute('href', '/cinema')
  expect(actions).toEqual(['/api/admin/claim', '/api/admin/logout', '/api/admin/login'])
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain(password)
})

test('合装时未登录中枢管理员不显示影视墙密码表单', async ({ page }) => {
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('**/api/admin/session', route => route.fulfill({ json: {
    enabled: true, authenticated: false, claimed: false, box: true, combined: true, home_admin: false,
  } }))
  await page.goto('/setup')
  await expect(page.getByRole('heading', { name: '请先登录智能家居中枢' })).toBeVisible()
  await expect(page.getByRole('link', { name: '前往中枢' })).toHaveAttribute('href', 'https://127.0.0.1:8443/')
  await expect(page.locator('input')).toHaveCount(0)
})
