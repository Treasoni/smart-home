import { expect, test, type Page } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const search = '**/api/admin/fnos/search'
const config = {
  mode: 'simulation', configured: true, revision: 4, library_id: 'family', scenario: 'normal', imported: false,
  libraries: [{ id: 'family', name: '家庭片库', description: '电影和剧集' }],
  tmdb_enabled: false, family_enabled: false, family_port: '18622',
}

test.beforeEach(async ({ page }) => {
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('**/api/**', route => {
    throw new Error('不应请求 ' + new URL(route.request().url()).pathname)
  })
  await page.route('**/api/admin/session', route => route.fulfill({
    json: { enabled: true, authenticated: true, claimed: true, bundled: false },
  }))
  await page.route('**/api/admin/fnos/config', route => route.fulfill({ json: config }))
  await page.goto('/setup')
  await expect(button(page, '管理自动找片')).toBeVisible()
})

test('保存自管 PanSou 时不回显令牌，更换地址不带出旧令牌，同步设置版本', async ({ page }) => {
  const state = { revision: 4, mode: 'pansou', url: 'https://old.test', has_token: true, items: [] }
  await page.route(search, route => {
    if (route.request().method() === 'POST') {
      expect(route.request().headers()['x-smart-home']).toBe('1')
      expect(route.request().postDataJSON()).toEqual({ revision: 4, mode: 'pansou', url: 'https://new.test', token: '' })
      Object.assign(state, { revision: 5, url: 'https://new.test', has_token: false })
    }
    return route.fulfill({ json: state })
  })
  await button(page, '管理自动找片').click()
  await expect(field(page, 'PanSou 令牌')).toHaveValue('')
  await field(page, 'PanSou 令牌').fill('do-not-forward')
  await field(page, 'PanSou 服务地址').fill('https://new.test')
  await expect(field(page, 'PanSou 令牌')).toHaveValue('')
  await button(page, '检查并保存').click()
  await expect(page.getByRole('status')).toContainText('已保存找片来源')
  await button(page, '返回影视墙设置').click()
  await page.route('**/api/admin/fnos/config', route => {
    expect(route.request().postDataJSON().revision).toBe(5)
    return route.fulfill({ json: { ...config, revision: 6 } })
  })
  await button(page, '修改设置').click()
  await button(page, '下一步').click()
  await button(page, '下一步').click()
  await button(page, '检查并保存').click()
  await expect(page.getByRole('heading', { name: '影视墙已就绪' })).toBeVisible()
})

test('手动来源只在明确核对后生成模拟回执，页面不访问网盘链接', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 })
  const share = {
    url: 'https://pan.quark.cn/s/test-only', label: '回声航线 2026 S02E13', code: 'aaaa',
    files: ['回声航线 2026 S02E13.mkv', '回声航线 2026 S02E13.srt'],
  }
  const evidence = {
    id: 'offer', provider: '夸克网盘', reason: '请核对实际文件', expires_at: Date.now() / 1000 + 3600, ...share,
  }
  const item = {
    id: 'job', status: 'waiting', message: '仍在寻找', attempts: 1, next_run: Date.now() / 1000 + 10,
    target: { id: 'sample-orbit', title: '回声航线', year: '2026', kind: 'tv', season: 2, episode: 13 },
    candidates: [] as typeof evidence[],
  }
  await page.route('https://pan.quark.cn/**', () => { throw new Error('审核界面不应访问分享地址') })
  await page.route(search, route => route.fulfill({ json: {
    revision: 4, mode: 'manual', url: '', has_token: false, items: [item],
  } }))
  await page.route('**/api/admin/fnos/requests/job/manual', route => {
    expect(route.request().postDataJSON()).toEqual(share)
    item.status = 'review'
    item.candidates = [evidence]
    return route.fulfill({ json: { ok: true } })
  })
  await page.route('**/api/admin/fnos/candidates/offer/confirm', route => {
    expect(route.request().postDataJSON()).toEqual({})
    item.status = 'submitted'
    item.candidates = []
    return route.fulfill({ json: { ok: true } })
  })
  await button(page, '管理自动找片').click()
  await button(page, '添加手动来源').click()
  await field(page, '分享链接').fill(share.url)
  await field(page, '分享标题').fill(share.label)
  await field(page, '提取码').fill(share.code)
  await field(page, '文件清单（可选）').fill(share.files.join('\n'))
  await button(page, '添加来源').click()
  await page.getByText('核对分享 · 夸克网盘').click()
  await expect(page.getByText(share.url)).toBeVisible()
  await expect(page.getByText(share.files[0])).toBeVisible()
  await expect(button(page, '确认模拟提交')).toBeDisabled()
  await field(page, '我已核对影片和分享内容').check()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await button(page, '确认模拟提交').click()
  await expect(page.getByText('等待模拟收录')).toBeVisible()
  await expect(button(page, '确认模拟提交')).toHaveCount(0)
})
