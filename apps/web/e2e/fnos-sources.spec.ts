import { expect, test, type Page } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const url = 'https://search.example.test/' + 'demo-'.repeat(22)
const website = { id: 'a', name: '测试网站', url, kind: 'html', parameter: 'q', plugin: '', enabled: true, status: '已通过试搜' }
const preview = { ticket: 'one-use', source: website, count: 1, examples: ['夸克网盘 · 第七个秋天 2025'] }
const endpoint = '**/api/admin/fnos/sources/'

async function setup(page: Page, mode = 'manual', items: object[] = [], simple = false) {
  await page.setViewportSize({ width: 320, height: 830 })
  const state = {
    revision: 4, mode, items, url: mode === 'pansou' ? 'https://pan.example.test' : '', has_token: false,
    discovery: { sources: [] as typeof website[], ai: { url: '', model: '', has_key: false } },
  }
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('https://**', () => { throw new Error('浏览器不得自行访问推荐、AI、网盘和资源站点') })
  await page.route('**/api/**', route => { throw new Error('意外请求 ' + new URL(route.request().url()).pathname) })
  await page.route('**/api/admin/session', route => route.fulfill({
    json: { enabled: true, authenticated: true, claimed: true, bundled: false },
  }))
  await page.route('**/api/admin/fnos/config', route => route.fulfill({ json: {
    mode: 'simulation', configured: !simple, revision: state.revision, library_id: 'family', scenario: 'normal', imported: false,
    wall_only: simple, player: simple ? 'none' : 'fnos',
    libraries: [{ id: 'family', name: '家庭片库', description: '电影和剧集' }],
    tmdb_enabled: false, family_enabled: false, family_port: '18622',
  } }))
  await page.route('**/api/admin/fnos/search', route => {
    if (route.request().method() === 'POST') {
      expect(route.request().postDataJSON()).toEqual({ revision: state.revision, mode: 'sites', url: '', token: '' })
      state.mode = 'sites'
      state.revision++
    }
    return route.fulfill({ json: state })
  })
  await page.route('**/api/admin/fnos/official', route => route.fulfill({ json: {
    available: true, connected: false, revision: 0, origin: '',
  } }))
  await page.goto('/setup')
  if (simple) return state
  await page.locator('summary').filter({ hasText: '飞牛片库' }).click()
  await button(page, '管理飞牛片库').click()
  await button(page, '管理自动找片').click()
  await expect(page.getByRole('heading', { name: '补充来源' })).toBeVisible()
  return state
}

test('首页可单独测试模型，需另行保存，更换地址后不沿用密钥', async ({ page }) => {
  const state = await setup(page, 'manual', [], true)
  const address = 'https://assistant.example.test/v1/chat/completions'
  const model = 'test-model'
  const panel = page.locator('main.fw-settings > details.fw-setting > summary').filter({ hasText: 'AI 模型 API' })
  const inputs = { enabled: true, url: address, model, key: 'test-only-key' }
  let tests = 0
  let release!: () => void
  const pending = new Promise<void>(resolve => { release = resolve })
  await page.route(endpoint + 'ai/test', async route => {
    const request = route.request()
    expect(request.headers()['x-smart-home']).toBe('1')
    expect(request.postDataJSON()).toEqual({ ...inputs, revision: state.revision,
      key: state.discovery.ai.has_key ? '' : inputs.key })
    if (++tests === 1) await pending
    return tests === 2 ? route.fulfill({ status: 422, json: { detail: '服务已响应，但格式不兼容' } })
      : route.fulfill({ json: { ok: true } })
  })
  await page.route(endpoint + 'ai', route => {
    expect(route.request().postDataJSON()).toEqual({ ...inputs, revision: 4 })
    state.discovery.ai = { url: address, model, has_key: true }
    state.revision++
    return route.fulfill({ json: state })
  })
  await panel.click()
  await expect(page.getByText(/可能产生费用/)).toBeVisible()
  await expect(button(page, '测试连接')).toBeDisabled()
  await field(page, 'AI 接口地址').fill(address)
  await field(page, '模型名称').fill(model)
  await field(page, 'API 密钥').fill(inputs.key)
  await button(page, '测试连接').click()
  await expect(button(page, '保存个人 AI')).toBeDisabled()
  await expect(field(page, 'AI 接口地址')).toBeDisabled()
  release()
  await expect(page.getByRole('status')).toContainText('连接成功')
  expect(state.revision).toBe(4)
  await field(page, '模型名称').fill('changed')
  await expect(page.getByText(/连接成功/)).toHaveCount(0)
  await field(page, '模型名称').fill(model)
  await button(page, '保存个人 AI').click()
  await expect(page.getByRole('status')).toContainText('已保存个人 AI')
  await expect(field(page, 'API 密钥')).toHaveValue('')
  await page.reload()
  await expect(panel).toContainText(model)
  await panel.click()
  await expect(field(page, 'API 密钥')).toHaveValue('')
  await button(page, '测试连接').click()
  await expect(page.getByRole('alert')).toContainText('格式不兼容')
  await field(page, 'AI 接口地址').fill('https://other.example.test/v1/chat/completions')
  await expect(button(page, '测试连接')).toBeDisabled()
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect(state.revision).toBe(5)
  expect(tests).toBe(2)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})

test('未连接 PanSou 也能预览并启用网站，修改参数使旧试搜无效，启用后可切换为仅网站', async ({ page }) => {
  const state = await setup(page)
  let tests = 0
  await page.route(endpoint + 'test', route => {
    const request = route.request()
    expect(request.headers()['x-smart-home']).toBe('1')
    expect(request.postDataJSON()).toEqual({
      revision: 4, name: '测试网站', kind: 'auto', url, parameter: tests ? 'q' : '', plugin: '', title: '第七个秋天',
    })
    return route.fulfill({ json: { ...preview, ticket: 'preview-' + ++tests } })
  })
  await page.route(endpoint + 'enable', route => {
    expect(route.request().postDataJSON()).toEqual({ revision: 4, ticket: 'preview-2' })
    state.revision++
    state.discovery.sources = [website]
    return route.fulfill({ json: state })
  })
  const websitesOnly = field(page, '仅用已启用网站')
  await expect(websitesOnly).toBeDisabled()
  await button(page, '添加网站').click()
  await expect(field(page, '来源类型').locator('option[value="plugin"]')).toBeDisabled()
  await field(page, '来源名称').fill(website.name)
  await field(page, '网站或接口地址').fill(url)
  await field(page, '测试片名').fill('第七个秋天')
  await button(page, '试搜').click()
  await expect(page.getByText(preview.examples[0])).toBeVisible()
  expect(state.revision).toBe(4)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await field(page, '搜索参数名').fill('q')
  await expect(button(page, '启用此来源')).toHaveCount(0)
  await button(page, '试搜').click()
  await button(page, '启用此来源').click()
  await expect(page.getByText('已通过试搜')).toBeVisible()
  await websitesOnly.check()
  await button(page, '检查并保存').click()
  await expect(page.getByText('家庭找片会查询下方已启用的网站。')).toBeVisible()
  await page.route(endpoint + 'change', route => {
    const action = state.discovery.sources[0].enabled ? 'disable' : 'remove'
    expect(route.request().postDataJSON()).toEqual({ revision: state.revision, id: 'a', action })
    state.revision++
    state.discovery.sources = action === 'disable' ? [{ ...website, enabled: false }] : []
    return route.fulfill({ json: state })
  })
  await button(page, '停用').click()
  await button(page, '重新试搜').click()
  await expect(field(page, '网站或接口地址')).toHaveValue(url)
  await expect(field(page, '来源类型')).toHaveValue('html')
  await expect(button(page, '启用此来源')).toHaveCount(0)
  await button(page, '移除').click()
  await button(page, '确认移除').click()
  await expect(button(page, '重新试搜')).toHaveCount(0)
  expect(state.revision).toBe(8)
})

test('获取推荐默认不试搜，自动试搜仅展示结果，管理员确认启用单个插件', async ({ page }) => {
  const state = await setup(page, 'pansou')
  const plugin = { ...website, kind: 'plugin', name: '插件示例', plugin: 'sample', url: '', parameter: '' }
  const catalog = 'https://index.example.test/sources.json'
  let calls = 0
  await page.route(endpoint + 'discover', route => {
    const auto = !!calls++
    expect(route.request().postDataJSON()).toEqual({ revision: 4, title: auto ? '第七个秋天' : '', catalog, ai: false, auto_test: auto })
    return route.fulfill({ json: { suggestions: [
      { ...plugin, reason: '来自目录', preview: auto ? { ...preview, source: plugin } : undefined },
      { ...website, reason: '来自目录', error: auto ? '试搜超时' : undefined },
    ] } })
  })
  await page.route(endpoint + 'enable', route => {
    expect(route.request().postDataJSON()).toEqual({ revision: 4, ticket: preview.ticket })
    state.revision++
    state.discovery.sources = [plugin]
    return route.fulfill({ json: state })
  })
  await button(page, '找推荐').click()
  await field(page, '共享目录地址').fill(catalog)
  await button(page, '获取推荐').click()
  await expect(page.getByText(plugin.name)).toBeVisible()
  await expect(button(page, '试搜此来源').first()).toBeDisabled()
  await expect(button(page, '启用此来源')).toHaveCount(0)
  await field(page, '测试片名').fill('第七个秋天')
  await expect(button(page, '试搜此来源').first()).toBeEnabled()
  await page.getByRole('checkbox', { name: /自动试搜前三个建议/ }).check()
  await button(page, '获取推荐并试搜').click()
  await expect(page.getByRole('alert')).toHaveText('试搜超时')
  expect(state.revision).toBe(4)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await button(page, '启用此来源').click()
  await expect(page.getByText('已通过试搜')).toBeVisible()
  await expect(button(page, '启用此来源')).toHaveCount(0)
  await expect(field(page, '仅用已启用网站')).toBeDisabled()
})

test('更换 AI 地址清除密钥，任务中可查看补搜经过与推荐理由', async ({ page }) => {
  const item = {
    id: 'job', status: 'review', message: '请核对', attempts: 1, next_run: null,
    target: { id: 'sample-autumn', title: '第七个秋天', year: '2025', kind: 'movie' },
    trace: ['PanSou · 无匹配', '测试网站 · 1 条待核对'],
    candidates: [{ id: 'one', provider: '夸克网盘', reason: '请核对实际文件', source: website.name,
      recommendation: 'AI 建议先核对这条分享。附文件清单。', expires_at: Date.now() / 1000 + 3600,
      files: [], label: '第七个秋天 2025', code: '', url: 'https://pan.quark.cn/s/example' }],
  }
  const state = await setup(page, 'pansou', [item])
  const model = 'example'
  const address = 'https://assistant.example.test/v1/chat/completions'
  await page.route(endpoint + 'ai', route => {
    const enabled = state.revision === 4
    const url = enabled ? address : ''
    const expected = { revision: state.revision, url, model: enabled ? model : '', key: enabled ? 'demo-key' : '', enabled }
    expect(route.request().postDataJSON()).toEqual(expected)
    state.revision++
    state.discovery.ai = { url, model: expected.model, has_key: enabled }
    return route.fulfill({ json: state })
  })
  await button(page, '个人 AI').click()
  await field(page, 'AI 接口地址').fill(address)
  await field(page, '模型名称').fill(model)
  await field(page, 'API 密钥').fill('demo-key')
  await button(page, '保存个人 AI').click()
  await expect(field(page, 'API 密钥')).toHaveCount(0)
  await button(page, '个人 AI').click()
  await expect(field(page, 'API 密钥')).toHaveValue('')
  await field(page, 'API 密钥').fill('do-not-forward')
  await field(page, 'AI 接口地址').fill('https://other.example.test')
  await expect(field(page, 'API 密钥')).toHaveValue('')
  await expect(field(page, 'API 密钥')).toHaveAttribute('required', '')
  await field(page, '停用并清除个人 AI 设置').check()
  await button(page, '确认停用个人 AI').click()
  await expect(page.getByRole('status')).toContainText('已停用个人 AI')
  await page.getByText('最近查找经过').click()
  await expect(page.getByText(item.trace[1])).toBeVisible()
  await page.getByText('AI 推荐').click()
  await expect(page.getByText(item.candidates[0].recommendation)).toBeVisible()
  await expect(page.getByText('来自 测试网站')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})

test('JSON 试搜期间锁定其他写入，失败时不出现启用按钮', async ({ page }) => {
  await setup(page)
  let resume!: () => void
  const pending = new Promise<void>(resolve => { resume = resolve })
  await page.route(endpoint + 'test', async route => {
    expect(route.request().postDataJSON().kind).toBe('json')
    await pending
    await route.fulfill({ status: 422, json: { detail: '未找到可核对的分享' } })
  })
  await button(page, '添加网站').click()
  await field(page, '来源类型').selectOption('json')
  await field(page, '网站或接口地址').fill(url)
  await field(page, '测试片名').fill('未收录影片')
  await button(page, '试搜').click()
  await expect(button(page, '检查并保存')).toBeDisabled()
  await expect(button(page, '试搜')).toBeDisabled()
  resume()
  await expect(page.getByRole('alert')).toContainText('未找到可核对的分享')
  await expect(button(page, '启用此来源')).toHaveCount(0)
  await expect(button(page, '试搜')).toBeEnabled()
})

test('DeepSeek 预设保留旧根地址，仅点击时列模型，选定后独立测试 JSON', async ({ page }) => {
  const state = await setup(page, 'manual', [], true)
  state.discovery.ai = { url: 'https://api.deepseek.com', has_key: true, model: 'deepseek-flash' }
  await page.reload()
  await page.locator('summary').filter({ hasText: 'AI 模型 API' }).waitFor()
  await page.evaluate(() => { location.hash = '#fnos-model' })
  const provider = field(page, '模型服务商')
  await expect(provider).toBeVisible()
  await expect(provider).toHaveValue('deepseek')
  await expect(page.getByText('https://api.deepseek.com/chat/completions', { exact: true })).toBeVisible()
  const calls: string[] = []
  await page.route(endpoint + 'ai/models', route => {
    calls.push('list')
    expect(route.request().postDataJSON()).toEqual({ revision: 4, enabled: true, key: '',
      url: 'https://api.deepseek.com', model: '' })
    return route.fulfill({ json: { models: ['deepseek-flash', 'deepseek-v4-pro'] } })
  })
  await page.route(endpoint + 'ai/test', route => {
    calls.push('test')
    expect(route.request().postDataJSON()).toEqual({ revision: 4, enabled: true, key: '',
      url: 'https://api.deepseek.com', model: 'deepseek-v4-pro' })
    return route.fulfill({ status: 422, json: { detail: '已连接服务（HTTP 402）。账号可用余额不足。' } })
  })
  await button(page, '获取模型列表').click()
  await expect(page.getByRole('status')).toContainText('获取到 2 个模型')
  expect(calls).toEqual(['list'])
  await field(page, '可选模型').selectOption('deepseek-v4-pro')
  await expect(field(page, '模型名称')).toHaveValue('deepseek-v4-pro')
  await button(page, '测试连接').click()
  await expect(page.getByRole('alert')).toContainText('HTTP 402')
  expect(calls).toEqual(['list', 'test'])
  await provider.selectOption('silicon')
  await expect(field(page, '可选模型')).toHaveCount(0)
  await expect(field(page, 'API 密钥')).toHaveAttribute('required', '')
  await expect(button(page, '获取模型列表')).toBeDisabled()
  await expect(field(page, 'AI 接口地址')).toHaveValue('https://api.siliconflow.cn/v1')
  await expect(page.getByText('https://api.siliconflow.cn/v1/chat/completions', { exact: true })).toBeVisible()
  await provider.selectOption('openai')
  await expect(field(page, 'AI 接口地址')).toHaveValue('https://api.openai.com/v1')
  await provider.selectOption('deepseek')
  await expect(field(page, '模型名称')).toHaveValue('deepseek-flash')
  expect(state.revision).toBe(4)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})

test('不提供模型列表的自定义服务仍可手填，切换服务清空已输入密钥', async ({ page }) => {
  await setup(page, 'manual', [], true)
  await page.locator('summary').filter({ hasText: 'AI 模型 API' }).click()
  await field(page, 'AI 接口地址').fill('https://proxy.example.test/tenant/v1')
  await field(page, 'API 密钥').fill('fake-token')
  await page.route(endpoint + 'ai/models', route => route.fulfill({ status: 422, json: { detail: '可直接填写模型 ID。' } }))
  await button(page, '获取模型列表').click()
  await expect(page.getByRole('alert')).toContainText('直接填写模型 ID')
  await field(page, '模型名称').fill('custom-demo')
  await expect(button(page, '测试连接')).toBeEnabled()
  await field(page, '模型服务商').selectOption('deepseek')
  await expect(field(page, 'API 密钥')).toHaveValue('')
  await expect(button(page, '测试连接')).toBeDisabled()
})
