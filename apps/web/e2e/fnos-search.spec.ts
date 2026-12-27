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
  await page.route('**/api/admin/fnos/official', route => route.fulfill({ json: {
    available: true, connected: false, revision: 0, origin: '',
  } }))
  await page.route('**/api/admin/fnos/search', route => route.fulfill({ json: {
    revision: 4, mode: 'manual', url: '', has_token: false, items: [],
  } }))
  await page.goto('/setup')
  await page.locator('summary').filter({ hasText: '飞牛片库' }).click()
  await button(page, '管理飞牛片库').click()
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

const drives = ['115', 'quark', 'baidu'].map(drive => ({ drive, enabled: false, destination: '' }))
const simulated = { enabled: false, url: '', library: '', home: '' }

test('同剧多个追剧范围共用一次演示更新，真实来源不显示模拟按钮', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 820 })
  const data = {
    revision: 4, mode: 'demo', url: '', has_token: false, items: [],
    follows: ['season', 'all'].map(mode => ({
      id: mode, mode, target: { id: 'sample-orbit', title: '回声航线' }, season: 2, release: 0,
      episodes: [{ status: 'present', aired: true }], message: '已追平',
    })),
  }
  await page.route(search, route => route.fulfill({ json: data }))
  await page.route('**/api/admin/fnos/follows/season/release', route => {
    expect(route.request().method()).toBe('POST')
    expect(route.request().headers()['x-smart-home']).toBe('1')
    expect(route.request().postDataJSON()).toEqual({})
    data.follows.forEach(rule => rule.release++)
    return route.fulfill({ json: { ok: true } })
  })
  await button(page, '管理自动找片').click()
  await expect(page.getByRole('article', { name: '回声航线追剧进度' })).toContainText('追剧 · 2 项')
  await button(page, '模拟更新一集').click()
  await button(page, '模拟新季上线').click()
  await expect(page.getByText('示例新季已上线')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  data.mode = 'pansou'
  data.follows.forEach(rule => { rule.release = 0 })
  await button(page, '刷新').click()
  await expect(page.getByText('示例新季已上线')).toHaveCount(0)
  await expect(button(page, '模拟更新一集')).toHaveCount(0)
})

test('手机从模拟合集只选一个文件，重新选择需再次确认，转存后只读复查', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 })
  const candidate = {
    id: 'clip', drive: '115', provider: '115 网盘', label: '第七个秋天 2025 合集', reason: '核对版本',
    url: 'https://115.com/s/local', code: '', expires_at: Date.now() / 1000 + 3600, files: [],
  }
  const item = {
    id: 'autumn', status: 'review', message: '请先核对', attempts: 1, next_run: null,
    target: { id: 'sample-autumn', title: '第七个秋天', year: '2025', kind: 'movie' }, candidates: [candidate],
  }
  await page.route(search, route => route.fulfill({ json: {
    revision: 4, mode: 'manual', url: '', has_token: false, live: simulated, drives, items: [item],
  } }))
  let writes = 0
  await page.route('**/api/admin/fnos/candidates/clip/inspect', route => {
    expect(route.request().postDataJSON()).toEqual({ revision: 4 })
    return route.fulfill({ json: { demo: true, destination: '模拟目录', provider: '115 网盘', files: [
      { ticket: 'a', name: '第七个秋天.2025.1080p.mkv', path: '合集', size: 1024000000 },
      { ticket: 'b', name: '第七个秋天.2025.4K.mkv', path: 'long-path'.repeat(20), size: 4096000000 },
    ] } })
  })
  await page.route('**/api/admin/fnos/candidates/clip/save', route => {
    writes++
    expect(route.request().postDataJSON()).toEqual({ revision: 4, ticket: 'b', authorized: true })
    Object.assign(item, { status: 'verifying', message: '正在核对目标目录', candidates: [] })
    return route.fulfill({ json: { ok: true } })
  })
  await page.route('**/api/admin/fnos/requests/autumn/retry', route => {
    item.status = 'submitted'
    return route.fulfill({ json: { ok: true } })
  })
  await button(page, '管理自动找片').click()
  await page.getByText('核对分享 · 115 网盘').click()
  await button(page, '读取模拟文件').click()
  const check = field(page, '已核对所选文件，开始模拟转存')
  const submit = button(page, '确认模拟转存')
  await page.getByRole('radio', { name: /1080p/ }).check()
  await check.check()
  await expect(submit).toBeEnabled()
  await page.getByRole('radio', { name: /4K/ }).check()
  await expect(submit).toBeDisabled()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  expect(writes).toBe(0)
  await check.check()
  await submit.click()
  await expect(page.getByText('核对网盘')).toBeVisible()
  await button(page, '立即复查').click()
  await expect(page.getByText('等待模拟收录')).toBeVisible()
  expect(writes).toBe(1)
})

test('用短时票据选择飞牛片库，三家网盘的会话互相隔离', async ({ page }) => {
  const url = 'https://nas.example.test/v/'
  const data = {
    revision: 4, mode: 'manual', url: '', has_token: false, items: [], tmdb_enabled: true,
    live: simulated, drives: drives.map(drive => ({ ...drive })),
  }
  await page.route(search, route => route.fulfill({ json: data }))
  await page.route('**/api/admin/fnos/libraries', route => {
    expect(route.request().postDataJSON()).toEqual({ revision: 4, url, username: 'media', password: 'dummy' })
    return route.fulfill({ json: { ticket: 'demo-access', libraries: [{ id: 'main', name: '影视库' }] } })
  })
  await page.route('**/api/admin/fnos/live', route => {
    expect(route.request().postDataJSON()).toEqual({ revision: 4, url, enabled: true, library: 'main', ticket: 'demo-access' })
    data.revision++
    data.live = { enabled: true, url, library: 'main', home: url }
    return route.fulfill({ json: data })
  })
  await page.route('**/api/admin/fnos/drives', route => {
    expect(route.request().postDataJSON()).toEqual({
      revision: 5, drive: 'baidu', enabled: true, destination: '/电影', credential: 'BDUSS=dummy',
    })
    data.revision++
    Object.assign(data.drives[2], { enabled: true, destination: '/电影' })
    return route.fulfill({ json: data })
  })
  await button(page, '管理自动找片').click()
  await page.getByText('连接已有飞牛影视').click()
  await field(page, '飞牛影视地址').fill(url)
  await field(page, '飞牛影视用户名').fill('media')
  await field(page, '飞牛影视密码').fill('dummy')
  await button(page, '登录并读取片库').click()
  await expect(field(page, '飞牛影视密码')).toHaveCount(0)
  await page.getByRole('combobox', { name: /共享片库/ }).selectOption('main')
  await button(page, '核对并连接片库').click()
  await field(page, '115 网盘网页会话 Cookie').fill('do-not-forward')
  await page.getByRole('button', { name: /夸克网盘 未设置/ }).click()
  await expect(field(page, '夸克网盘网页会话 Cookie')).toHaveValue('')
  await page.getByRole('button', { name: /百度网盘 未设置/ }).click()
  await field(page, '接收文件夹路径').fill('/电影')
  await field(page, '百度网盘网页会话 Cookie').fill('BDUSS=dummy')
  await button(page, '保存百度网盘设置').click()
  await expect(field(page, '百度网盘网页会话 Cookie')).toHaveValue('')
  await expect(page.getByRole('button', { name: /百度网盘 已配置/ })).toBeVisible()
  await expect(page.getByRole('radio', { name: '离线演示' })).toBeDisabled()
})
