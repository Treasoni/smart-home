import { expect, test, type Page, type Route } from '@playwright/test'

const api = '**/api/admin/fnos/'
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const toggle = (page: Page, text: string) => page.locator('summary').filter({ hasText: text }).click()
const fits = async (page: Page) => expect(await page.evaluate(
  () => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy()

function post(route: Route, expected: object) {
  expect(route.request().method()).toBe('POST')
  expect(route.request().headers()['x-smart-home']).toBe('1')
  expect(route.request().postDataJSON()).toEqual(expected)
}

async function setup(page: Page, bundled = true, items: object[] = [], organizer = false, legacy = false, player?: string) {
  const config = {
    player,
    configured: legacy, wall_only: !legacy, revision: 0, mode: 'simulation', library_id: 'family', libraries: [],
    tmdb_enabled: false, family_enabled: false, family_port: '18622', proxy: '', organizer_enabled: organizer,
  }
  const search = {
    mode: 'manual', url: '', has_token: false, wall_only: !legacy, items, live: { enabled: false }, drives: [],
    bundled_pansou: bundled, using_bundled: false, search_configured: false,
    discovery: { sources: [] as object[], ai: { url: '', model: '', has_key: false } },
  }
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('https://**', () => { throw new Error('本测试不访问任何网盘或外部服务') })
  await page.route('**/api/**', route => { throw new Error('意外请求 ' + new URL(route.request().url()).pathname) })
  await page.route('**/api/admin/session', route => route.fulfill({
    json: { enabled: true, authenticated: true, claimed: true, bundled: false },
  }))
  await page.route(api + 'official', route => route.fulfill({
    json: { available: true, connected: false, revision: 0, origin: '' },
  }))
  await page.route(api + 'config', route => {
    expect(route.request().method()).toBe('GET')
    return route.fulfill({ json: config })
  })
  const snapshot = () => ({ ...search, revision: config.revision })
  await page.route(api + 'search', route => {
    expect(route.request().method()).toBe('GET')
    return route.fulfill({ json: snapshot() })
  })
  await page.goto('/setup')
  await expect(page.getByText('已有 PanSou 吗？')).toBeVisible()
  if (player && player !== 'fnos') await expect(field(page, '飞牛 HTTPS 地址')).toHaveCount(0)
  else await expect(field(page, '飞牛 HTTPS 地址')).toBeVisible()
  return { config, search, snapshot }
}

test('新安装能直接选片，按用户选择启用配套 PanSou，网站试搜成功后才可启用', async ({ page }) => {
  const { config, search, snapshot } = await setup(page)
  await expect(page.getByRole('link', { name: '打开影视墙' })).toHaveAttribute('href', '/cinema')
  await expect(page.getByText(/模拟片库|连接家里的飞牛影视|独立转存/)).toHaveCount(0)
  await expect(field(page, 'TMDB API Key 或读取令牌')).not.toBeVisible()
  await expect(page.getByRole('radio', { checked: true })).toHaveCount(0)
  await page.setViewportSize({ width: 320, height: 780 })
  await fits(page)
  await field(page, '没有，使用配套服务').check()
  await expect(field(page, 'PanSou 服务地址')).toHaveCount(0)
  await page.route(api + 'search', route => {
    if (route.request().method() === 'POST') {
      post(route, { revision: 0, mode: 'pansou', bundled: true })
      config.revision++
      Object.assign(search, { mode: 'pansou', using_bundled: true, search_configured: true })
    }
    return route.fulfill({ json: snapshot() })
  })
  await button(page, '启用配套 PanSou').click()
  await expect(page.getByText(/当前正在使用/)).toBeVisible()
  await toggle(page, '添加其他网站')
  await expect(page.getByText(/PanSou 未命中时/)).toBeVisible()
  const url = 'https://example.test/find'
  const source = { name: '示例站', url, kind: 'html', parameter: 'q', plugin: '', enabled: true, id: 'one' }
  await page.route(api + 'sources/test', route => {
    post(route, { revision: 1, title: '测试影片', url, kind: 'auto', parameter: '', plugin: '', name: '' })
    return route.fulfill({ json: { source, ticket: 'one-use', count: 1, examples: ['测试影片 2025'] } })
  })
  await page.route(api + 'sources/enable', route => {
    post(route, { revision: 1, ticket: 'one-use' })
    search.discovery.sources.push(source)
    config.revision++
    return route.fulfill({ json: snapshot() })
  })
  await field(page, '网站或接口地址').fill(url)
  await field(page, '测试片名').fill('测试影片')
  await expect(button(page, '启用此来源')).toHaveCount(0)
  await button(page, '试搜').click()
  await expect(page.getByText('试搜找到 1 条候选')).toBeVisible()
  await fits(page)
  await button(page, '启用此来源').click()
  await expect(page.getByText('示例站')).toBeVisible()
  await expect(page.getByText('来源已启用', { exact: true })).toBeVisible()
})

test('无配套服务时提示安装，允许接入已有 PanSou，修改地址立即清空旧令牌', async ({ page }) => {
  const { config, search, snapshot } = await setup(page, false)
  await field(page, '没有，使用配套服务').check()
  await expect(button(page, '启用配套 PanSou')).toHaveCount(0)
  await toggle(page, '如何安装配套服务')
  await expect(page.getByText(/compose.fnos-easy.yaml/)).toBeVisible()
  await field(page, '有，接入现有服务').check()
  await field(page, 'PanSou 服务地址').fill('https://old.test')
  await field(page, 'PanSou 令牌').fill('remove-on-change')
  await field(page, 'PanSou 服务地址').fill('https://new.test')
  await expect(field(page, 'PanSou 令牌')).toHaveValue('')
  await field(page, 'PanSou 令牌').fill('test-only')
  await page.route(api + 'search', route => {
    if (route.request().method() === 'POST') {
      post(route, { revision: 0, mode: 'pansou', url: 'https://new.test', token: 'test-only' })
      config.revision++
      Object.assign(search, { mode: 'pansou', url: 'https://new.test', has_token: true, search_configured: true })
    }
    return route.fulfill({ json: snapshot() })
  })
  await button(page, '检查并保存').click()
  await expect(page.getByRole('status')).toContainText('已保存找片来源')
  await expect(field(page, 'PanSou 令牌')).toHaveValue('')
})

test('代理、TMDB、家人入口独立保存，不配置模拟片库，不串发凭据', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 820 })
  const { config } = await setup(page)
  const actions = [
    { body: { proxy: '192.168.1.25' }, change: { proxy: 'http://192.168.1.25:7890' } },
    { body: { tmdb_token: 'test-only' }, change: { tmdb_enabled: true } },
    { body: { family_enabled: true, family_password: 'test-only-example' }, change: { family_enabled: true } },
    { body: { proxy: '' }, change: { proxy: '' } },
    { body: { clear_token: true }, change: { tmdb_enabled: false } },
  ]
  await page.route(api + 'wall', route => {
    const { body, change } = actions.shift()!
    post(route, { revision: config.revision, ...body })
    Object.assign(config, change)
    config.revision++
    return route.fulfill({ json: config })
  })
  await toggle(page, '网络代理')
  await toggle(page, 'TMDB 影视资料')
  await field(page, 'TMDB API Key 或读取令牌').fill('test-only')
  await field(page, 'HTTP 代理地址').fill('192.168.1.25')
  await button(page, '保存代理').click()
  await expect(field(page, 'HTTP 代理地址')).toHaveValue('http://192.168.1.25:7890')
  await button(page, '保存 TMDB').click()
  await expect(field(page, 'TMDB API Key 或读取令牌')).toHaveValue('')
  await toggle(page, '家人入口')
  await field(page, '开放给家人').check()
  await field(page, '观看密码').fill('test-only-example')
  await button(page, '保存家人入口').click()
  await expect(page.getByRole('link', { name: /18622/ })).toHaveAttribute('href', /:18622\/cinema$/)
  await expect(field(page, '观看密码')).toHaveValue('')
  await field(page, 'HTTP 代理地址').fill('')
  await button(page, '保存代理').click()
  await expect(page.getByText('直连', { exact: true })).toBeVisible()
  await field(page, '清除已保存的 TMDB 凭据').check()
  await button(page, '确认清除').click()
  await expect(field(page, '清除已保存的 TMDB 凭据')).toHaveCount(0)
  await toggle(page, 'NAS 本地整理')
  await expect(page.getByText(/movie.nfo/)).toBeVisible()
  await fits(page)
  expect(actions).toHaveLength(0)
})

test('选片模式下的管理员能核对任务号和画质，不会进入模拟转存', async ({ page }) => {
  await setup(page, true, [{
    id: 'task-example', status: 'review', attempts: 1, message: '请核对候选',
    target: { kind: 'movie', title: '测试影片', year: '2025', quality: '4k' },
    candidates: [{ id: 'candidate', label: '测试影片 2025', provider: '夸克网盘', reason: '标注画质',
      expires_at: Date.now() / 1000 + 3600, files: [], qualities: ['1080p'], url: 'https://example.test/demo' }],
  }])
  await toggle(page, '高级设置')
  await expect(button(page, '旧版片库设置')).toHaveCount(0)
  await button(page, '管理自动找片').click()
  await expect(page.getByText('task-example')).toBeVisible()
  await expect(field(page, '离线演示')).toHaveCount(0)
  await page.getByText('核对分享 · 夸克网盘').click()
  await expect(page.getByText(/未确认达到最低画质 4K/)).toBeVisible()
  await expect(page.getByText(/确认模拟提交|添加模拟合集|检查模拟合集|独立转存/)).toHaveCount(0)
})

test('网盘偏好保存后更新找片范围，管理员能区分优先候选、其他网盘和手动分享', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 })
  const candidate = { label: '测试影片 2025', reason: '待核对', files: [], expires_at: Date.now() / 1000 + 3600 }
  const { config, search } = await setup(page, true, [{
    id: 'task-example', status: 'review', attempts: 1, message: '已选网盘暂未找到符合要求的资源，后台会继续寻找',
    target: { kind: 'movie', title: '测试影片', year: '2025', quality: '4k' },
    candidates: [
      { ...candidate, id: 'manual', provider: '夸克网盘', source: '手动提供', url: 'https://example.test/manual' },
      { ...candidate, id: 'other', provider: '百度网盘', preference: 'alternative', qualities: ['4k'] },
      { ...candidate, id: 'mine', provider: '115 网盘', preference: 'preferred', qualities: ['1080p'] },
    ],
  }], false, false, 'none')
  const priority = page.getByText(/优先搜索 115 网盘、夸克网盘/)
  await expect(page.getByText(/不选则不限网盘/)).toBeVisible()
  await field(page, '115 网盘').check()
  await field(page, '夸克网盘').check()
  await expect(priority).toHaveCount(0)
  await page.route(api + 'wall', route => {
    const changes = { player_drives: ['115', 'quark'], player_environment: 'direct' }
    post(route, { revision: 0, ...changes })
    Object.assign(config, changes, { revision: 1 })
    Object.assign(search, { player_drives: changes.player_drives, mode: 'sites' })
    return route.fulfill({ json: config })
  })
  await button(page, '仅保存偏好').click()
  await expect(priority).toBeVisible()
  await toggle(page, '高级设置')
  await button(page, '管理自动找片').click()
  await expect(priority).toBeVisible()
  const task = page.locator('.fs-job')
  await expect(task.locator('h4')).toHaveText(['所选网盘', '其他网盘备选', '手动分享'])
  await expect(task.locator('summary')).toHaveText(['核对分享 · 115 网盘', '核对分享 · 百度网盘', '核对分享 · 夸克网盘'])
  await task.getByText('核对分享 · 115 网盘').click()
  await expect(task.locator('.fs-candidate[open]')).toContainText('未确认达到最低画质 4K')
  await task.getByText('核对分享 · 夸克网盘').click()
  await expect(task.getByText('https://example.test/manual')).toBeVisible()
  await fits(page)
})

test('已启用整理时按需读取任务记录，未点击时不访问记录', async ({ page }) => {
  await setup(page, true, [], true)
  await toggle(page, 'NAS 本地整理')
  let reads = 0
  await page.route(api + 'organizer', route => {
    expect(route.request().method()).toBe('GET')
    reads++
    return route.fulfill({ json: { enabled: true, jobs: [{ id: 'task-1', message: '已生成电影目录' }] } })
  })
  await button(page, '查看整理记录').click()
  await expect(page.getByRole('status')).toContainText('已生成电影目录')
  await button(page, '刷新整理记录').click()
  await expect.poll(() => reads).toBe(2)
})

test('新用户按教程测试 TMDB，失败后保留输入，只在保存时提交', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 })
  const { config } = await setup(page)
  let tests = 0
  await page.route(api + 'tmdb/test', route => {
    post(route, { revision: 0, tmdb_token: 'api_key=' + 'a'.repeat(32) })
    if (!tests++) return route.fulfill({ status: 422, json: { detail: '无法解析 TMDB 域名，请检查 DNS。' } })
    return route.fulfill({ json: { message: '已获取 TMDB 中文周榜' } })
  })
  await expect(page.getByText(/旧版片库|切回旧版|管理飞牛片库/)).toHaveCount(0)
  await toggle(page, 'TMDB 影视资料')
  await toggle(page, '第一次申请')
  await expect(page.getByRole('link', { name: '打开 TMDB 的 API 设置页' }))
    .toHaveAttribute('href', 'https://www.themoviedb.org/settings/api')
  await expect(page.getByText(/Request an API Key/)).toBeVisible()
  const input = field(page, 'TMDB API Key 或读取令牌')
  await input.fill('api_key=' + 'a'.repeat(32))
  const form = page.locator('form').filter({ has: input })
  await form.getByRole('button', { name: '测试连接' }).click()
  await expect(form.getByRole('alert')).toContainText('DNS')
  await form.getByRole('button', { name: '测试连接' }).click()
  await expect(form.getByRole('status')).toContainText('请点「保存 TMDB」')
  await expect(input).toHaveValue('api_key=' + 'a'.repeat(32))
  expect(config.revision).toBe(0)
  await fits(page)
})

test('旧片库到纯影视墙可逆切换，明确确认任务保留并暂停后才提交', async ({ page }) => {
  const { config, search } = await setup(page, true, [], false, true)
  await page.route(api + 'wall', route => {
    post(route, { revision: config.revision, wall_only: !config.wall_only })
    config.wall_only = !config.wall_only
    search.wall_only = config.wall_only
    config.revision++
    return route.fulfill({ json: config })
  })
  await toggle(page, '高级设置')
  await expect(page.locator('summary').filter({ hasText: 'WebDAV 手动整理' })).toBeVisible()
  await expect(page.getByText(/旧版片库|切回旧版/)).toHaveCount(0)
  await toggle(page, '飞牛片库')
  await button(page, '暂停片库查找').click()
  await expect(page.getByText(/任务将暂停并保留/)).toBeVisible()
  await button(page, '取消').click()
  expect(config.revision).toBe(0)
  await button(page, '暂停片库查找').click()
  await button(page, '确认切换').click()
  await expect(page.getByText('片库查找已暂停。')).toBeVisible()
  await expect(button(page, '旧版片库设置')).toHaveCount(0)
  await button(page, '恢复片库查找').click()
  await button(page, '确认切换').click()
  await expect(button(page, '管理飞牛片库')).toBeVisible()
  expect(config.revision).toBe(2)
})

test('切换为网盘播放器只保存偏好，不再访问飞牛接口，刷新后仍可阅读教程', async ({ page }) => {
  const { config } = await setup(page)
  let selected = 'fnos'
  let unexpected = 0
  await page.route(api + 'official**', route => { unexpected++; return route.abort() })
  await page.route(api + 'wall', route => {
    post(route, { revision: config.revision, player: selected })
    config.revision++
    Object.assign(config, { player: selected })
    return route.fulfill({ json: config })
  })
  await page.setViewportSize({ width: 320, height: 800 })
  for (const [name, key] of [['Infuse', 'infuse'], ['网易爆米花', 'filmly'], ['暂不选择', 'none']]) {
    selected = key
    await toggle(page, '手动选择播放器')
    await button(page, name).click()
    await expect(button(page, name)).toHaveAttribute('aria-pressed', 'true')
    await page.reload()
    await expect(page.locator('.fw-manual summary span')).toHaveText(name)
    await expect(field(page, '飞牛 HTTPS 地址')).toHaveCount(0)
    await expect(page.locator('summary').filter({ hasText: 'NAS 本地整理' })).toHaveCount(0)
    await expect(page.locator('summary').filter({ hasText: '网盘自动整理' })).toBeVisible()
    if (key !== 'none') await expect(page.getByText(/WebDAV 或 SMB/)).toBeVisible()
    await fits(page)
  }
  expect(unexpected).toBe(0)
})

test('三种网盘的七种组合立即更新推荐，按设备调整，确认之前不保存也不连接飞牛', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 780 })
  let official = 0
  page.on('request', request => { if (request.url().includes('/fnos/official')) official++ })
  const { config } = await setup(page, true, [], false, false, 'none')
  const suggestion = page.locator('.fw-recommend')
  const player = suggestion.getByRole('heading')
  await expect(suggestion).toHaveCount(0)
  await page.route(api + 'wall', route => {
    const changes = { player: 'quark', player_drives: ['quark'], player_environment: 'direct' }
    post(route, { revision: 0, ...changes })
    Object.assign(config, changes, { revision: 1 })
    return route.fulfill({ json: config })
  })
  const all = ['115 网盘', '夸克网盘', '百度网盘']
  for (const mask of [1, 5, 4, 6, 7, 3, 2]) {
    for (const [index, name] of all.entries()) await field(page, name).setChecked(!!(mask & (1 << index)))
    await expect(player).toHaveText(mask === 2 ? '推荐 夸克网盘 App' : '推荐 网易爆米花')
    for (const [index, name] of all.entries()) {
      if (mask & (1 << index)) await expect(suggestion).toContainText(name)
      else await expect(suggestion).not.toContainText(name)
    }
    if ((mask & 2) && mask !== 2) await expect(suggestion).toContainText('请用夸克网盘 App')
    await fits(page)
  }
  const mode = page.getByRole('combobox', { name: '观看方式' })
  await mode.selectOption('fnos')
  await expect(player).toHaveText('推荐 飞牛影视')
  await expect(suggestion).toContainText('先在飞牛上挂载网盘')
  await mode.selectOption('apple_share')
  await expect(player).toHaveText('推荐 Infuse')
  await expect(suggestion).toContainText('WebDAV 或 SMB')
  await fits(page)
  await mode.selectOption('direct')
  await expect(page.locator('.fw-manual summary span')).toHaveText('暂不选择')
  expect(config.revision).toBe(0)
  await button(page, '使用推荐').click()
  await expect(page.getByRole('heading', { name: '用夸克网盘 App 观看' })).toBeVisible()
  await page.reload()
  await expect(field(page, '夸克网盘')).toBeChecked()
  await expect(page.locator('.fw-manual summary span')).toHaveText('夸克网盘 App')
  await expect(suggestion).toContainText('已选用')
  await fits(page)
  expect(official).toBe(0)
})

test('可仅保存网盘与观看方式、切换推荐、清空偏好，互不覆盖', async ({ page }) => {
  const { config } = await setup(page)
  const updates = [
    { player_drives: ['baidu', '115'], player_environment: 'apple_share' },
    { player: 'infuse' },
    { player_drives: [], player_environment: 'direct' },
  ]
  await page.route(api + 'wall', route => {
    const changes = updates.shift()
    post(route, { revision: config.revision, ...changes })
    Object.assign(config, changes)
    config.revision++
    return route.fulfill({ json: config })
  })
  await field(page, '百度网盘').check()
  await field(page, '115 网盘').check()
  await page.getByRole('combobox', { name: '观看方式' }).selectOption('apple_share')
  await button(page, '仅保存偏好').click()
  await expect(button(page, '仅保存偏好')).toHaveCount(0)
  await page.reload()
  await expect(field(page, '百度网盘')).toBeChecked()
  await expect(field(page, '115 网盘')).toBeChecked()
  await expect(field(page, '飞牛 HTTPS 地址')).toBeVisible()
  await expect(page.getByRole('combobox', { name: '观看方式' })).toHaveValue('apple_share')
  await button(page, '使用推荐').click()
  await expect(page.locator('.fw-manual summary span')).toHaveText('Infuse')
  await expect(field(page, '飞牛 HTTPS 地址')).toHaveCount(0)
  await field(page, '百度网盘').uncheck()
  await field(page, '115 网盘').uncheck()
  await button(page, '清除网盘偏好').click()
  await expect(button(page, '清除网盘偏好')).toHaveCount(0)
  await page.reload()
  await expect(page.locator('.fw-manual summary span')).toHaveText('Infuse')
  await expect(field(page, '百度网盘')).not.toBeChecked()
  await expect(field(page, '115 网盘')).not.toBeChecked()
  expect(updates).toHaveLength(0)
})

test('旧版片库推荐飞牛，版本冲突时保留草稿并提示重载', async ({ page }) => {
  await setup(page, true, [], false, true)
  await page.route(api + 'wall', route => {
    post(route, { revision: 0, player_drives: ['115'], player_environment: 'direct' })
    return route.fulfill({ status: 409, json: { detail: '其他页面已修改设置' } })
  })
  await field(page, '115 网盘').check()
  await expect(page.locator('.fw-recommend')).toContainText('推荐 飞牛影视')
  await toggle(page, '手动选择播放器')
  await expect(button(page, '网易爆米花')).toBeDisabled()
  await button(page, '保存偏好').click()
  await expect(page.getByText('其他页面已修改设置')).toBeVisible()
  await expect(field(page, '115 网盘')).toBeChecked()
  await expect(button(page, '保存偏好')).toBeDisabled()
  await button(page, '重新加载设置').click()
  await expect(field(page, '115 网盘')).not.toBeChecked()
})
