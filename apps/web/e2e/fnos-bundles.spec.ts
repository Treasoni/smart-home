import { expect, test, type Page, type Route } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const provider = '百度网盘'
const GB = 1024 ** 3
const target = { id: 'sample-orbit', title: '回声航线', year: '2026', kind: 'tv', season: 2, episode: 13 }
const title = '回声航线 · 第2季第13集'
const candidate = {
  id: 'clip', drive: 'baidu', provider, label: '回声航线 2026 第二季合集', reason: '核对版本',
  url: 'https://pan.baidu.com/s/1simulation', code: '', expires_at: Date.now() / 1000 + 3600, files: [],
}
const files = ['1080p', '4K'].map((ticket, n) => ({
  ticket, name: '回声航线.2026.S02E13.' + ticket + '.mkv', path: '合集/第2季/13.' + ticket + '.mkv', size: (n + 1) * GB,
}))
const task = {
  id: 'task1', title, provider, demo: true, phase: 'moving', message: '核对接收目录', folder: '临时目录/' + 'a'.repeat(80),
  name: files[1].name, count: 5, bytes: 15 * GB, removed: 0,
}

function verify(route: Route, body: object) {
  expect(route.request().method()).toBe('POST')
  expect(route.request().headers()['x-smart-home']).toBe('1')
  expect(route.request().postDataJSON()).toEqual(body)
}

async function boot(page: Page, live = false) {
  const item = {
    id: 'job', status: 'waiting', message: '等待提供分享', attempts: 1, next_run: null,
    target, candidates: live ? [candidate] : [] as typeof candidate[],
  }
  const data = {
    revision: 4, mode: 'manual', url: '', has_token: false, items: [item], tmdb_enabled: live, bundles: [] as typeof task[],
    live: { enabled: live, url: '', library: '', home: '' },
    drives: ['115', 'quark', 'baidu'].map(drive => ({ drive, enabled: live, destination: '/电影', staging: '' })),
  }
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('**/api/**', route => { throw new Error('意外请求 ' + new URL(route.request().url()).pathname) })
  await page.route('**/api/admin/session', route => route.fulfill({
    json: { enabled: true, authenticated: true, claimed: true, bundled: false },
  }))
  await page.route('**/api/admin/fnos/config', route => route.fulfill({ json: {
    configured: true, revision: data.revision, library_id: 'family', libraries: [{ id: 'family', name: '家庭片库' }],
    scenario: 'normal', imported: false, tmdb_enabled: live, family_enabled: false, family_port: '18622', live,
  } }))
  await page.route('**/api/admin/fnos/search', route => route.fulfill({ json: data }))
  await page.route('**/api/admin/fnos/official', route => route.fulfill({ json: {
    available: true, connected: false, revision: 0, origin: '',
  } }))
  await page.goto('/setup')
  await page.locator('summary').filter({ hasText: '飞牛片库' }).click()
  await button(page, '管理飞牛片库').click()
  await button(page, '管理自动找片').click()
  await expect(button(page, '刷新')).toBeVisible()
  return data
}

test('手机演练从模拟合集提取一集，重新选择需再次授权，暂停时可复查独立清理任务', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 })
  const data = await boot(page)
  const item = data.items[0]
  let writes = 0
  await page.route('**/api/admin/fnos/requests/job/sample-bundle', route => {
    verify(route, { revision: 4, drive: 'baidu' })
    item.candidates = [candidate]
    item.status = 'review'
    return route.fulfill({ json: { ok: true } })
  })
  await page.route('**/api/admin/fnos/candidates/clip/inspect', route => {
    verify(route, { revision: 4, bundle: true })
    return route.fulfill({ json: {
      demo: true, provider, destination: '/模拟片库', files, bundle: { count: 5, bytes: 15 * GB, staging: '/模拟临时区' },
    } })
  })
  await page.route('**/api/admin/fnos/candidates/clip/save', route => {
    verify(route, { revision: 4, ticket: '4K', authorized: true, bundle: true })
    writes++
    data.items = []
    data.bundles = [{ ...task, phase: 'paused', message: '清单有变化，已保留临时目录' }]
    return route.fulfill({ json: { ok: true } })
  })
  await page.route('**/api/admin/fnos/bundles/task1/retry', route => {
    verify(route, { revision: 4 })
    Object.assign(data.bundles[0], { phase: 'cleaning', message: '正在复查临时目录' })
    return route.fulfill({ json: { ok: true } })
  })
  await expect(field(page, '模拟合集网盘')).toHaveValue('115')
  await field(page, '模拟合集网盘').selectOption('baidu')
  await button(page, '添加模拟合集').click()
  await expect(button(page, '添加模拟合集')).toHaveCount(0)
  await page.getByText('核对分享 · 百度网盘').click()
  await button(page, '检查模拟合集').click()
  await expect(page.getByText('预计占用 15.00 GB')).toBeVisible()
  await expect(page.getByText('模拟整包转存 · 5 个文件')).toBeVisible()
  await expect(page.getByText('/模拟临时区')).toBeVisible()
  await expect(page.getByText(/整包存入独立子目录/)).toBeVisible()
  const approval = field(page, '已核对目标，同意模拟整包转存、保留所选文件并清理其余临时文件')
  const submit = button(page, '确认模拟提取')
  await expect(submit).toHaveCount(0)
  await page.getByRole('radio', { name: /1080p/ }).check()
  await approval.check()
  await expect(submit).toBeEnabled()
  await page.getByRole('radio', { name: /4K/ }).check()
  await expect(submit).toBeDisabled()
  await approval.check()
  expect(writes).toBe(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await submit.click()
  const progress = field(page, '合集提取 · ' + title)
  await expect(progress).toContainText('已暂停')
  await expect(progress).toContainText('清单有变化')
  await expect(progress).toContainText(task.folder)
  await expect(progress).toContainText(task.name)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await button(page, '复查临时任务').click()
  await expect(progress).toContainText('清理中')
  Object.assign(data.bundles[0], { phase: 'done', message: '已提取选定视频', removed: 4 })
  await button(page, '刷新').click()
  await page.getByText('清理完成', { exact: true }).click()
  await expect(page.getByText(/已清理 4 项/)).toBeVisible()
  await expect(button(page, '复查临时任务')).toHaveCount(0)
  expect(writes).toBe(1)
})

test('实际模式需另设临时目录，更改与移除均需重新填写网盘凭据', async ({ page }) => {
  const data = await boot(page, true)
  const config = data.drives[2]
  const staging = field(page, '临时文件夹路径')
  const cookie = field(page, '百度网盘网页会话 Cookie')
  const save = button(page, '保存百度网盘设置')
  await page.route('**/api/admin/fnos/drives', route => {
    const next = config.staging ? '' : '/暂存'
    verify(route, { revision: data.revision, drive: 'baidu', enabled: true, destination: '/电影', staging: next, credential: 'BDUSS=dummy' })
    config.staging = next
    data.revision++
    return route.fulfill({ json: data })
  })
  await expect(button(page, '添加模拟合集')).toHaveCount(0)
  await page.getByText('核对分享 · 百度网盘').click()
  await expect(button(page, '读取网盘文件')).toBeVisible()
  await expect(button(page, '检查合集')).toHaveCount(0)
  await page.getByRole('button', { name: /百度网盘 已配置/ }).click()
  await cookie.fill('discarded')
  await staging.fill('/暂存')
  await expect(cookie).toHaveValue('')
  await expect(cookie).toHaveAttribute('required', '')
  await cookie.fill('BDUSS=dummy')
  await save.click()
  await expect(button(page, '检查合集')).toBeVisible()
  await staging.clear()
  await expect(cookie).toHaveAttribute('required', '')
  await cookie.fill('BDUSS=dummy')
  await save.click()
  await expect(button(page, '检查合集')).toHaveCount(0)
  await expect(cookie).toHaveValue('')
})

test('切换到合集读取后丢弃单文件授权，拒绝不匹配的检查响应', async ({ page }) => {
  const data = await boot(page)
  data.items[0].candidates = [candidate]
  await page.route('**/api/admin/fnos/candidates/clip/inspect', route => route.fulfill({
    json: { demo: true, provider, destination: '/模拟片库', files },
  }))
  await button(page, '刷新').click()
  await page.getByText('核对分享 · 百度网盘').click()
  await button(page, '读取模拟文件').click()
  await page.getByRole('radio', { name: /1080p/ }).check()
  await field(page, '已核对所选文件，开始模拟转存').check()
  await expect(button(page, '确认模拟转存')).toBeEnabled()
  await button(page, '检查模拟合集').click()
  await expect(page.getByRole('alert')).toContainText('转存方式或设置有变化')
  await expect(button(page, '确认模拟转存')).toHaveCount(0)
  await expect(button(page, '确认模拟提取')).toHaveCount(0)
})

test('单文件读取失败时只提示，手动检查合集后核对原路径、保存名与授权', async ({ page }) => {
  const data = await boot(page, true)
  data.drives[2].staging = '/暂存'
  let checks = 0
  let saves = 0
  await page.route('**/api/admin/fnos/candidates/clip/inspect', route => {
    if (!route.request().postDataJSON().bundle) {
      verify(route, { revision: 4 })
      return route.fulfill({ status: 422, json: { detail: '不能单独保存' } })
    }
    checks++
    verify(route, { revision: 4, bundle: true })
    return route.fulfill({ json: {
      demo: false, provider, destination: '/电影', files, bundle: { count: 5, bytes: 15 * GB, staging: '/暂存' },
    } })
  })
  await page.route('**/api/admin/fnos/candidates/clip/save', route => {
    verify(route, { revision: 4, ticket: '1080p', authorized: true, bundle: true })
    saves++
    data.items[0].status = 'transferring'
    data.items[0].candidates = []
    data.bundles = [{ ...task, demo: false, name: files[0].name }]
    return route.fulfill({ json: { ok: true } })
  })
  await button(page, '刷新').click()
  await page.getByText('核对分享 · 百度网盘').click()
  await button(page, '读取网盘文件').click()
  await expect(page.getByRole('alert')).toContainText('不能单独保存')
  expect(checks).toBe(0)
  await button(page, '检查合集').click()
  await expect(page.getByText(/百度网盘按路径操作/)).toBeVisible()
  await expect(page.getByText('· 原文件 ' + files[0].path)).toBeVisible()
  await expect(page.getByText(files[0].name)).toBeVisible()
  await page.getByRole('radio', { name: /1080p/ }).check()
  const submit = button(page, '确认整包转存并提取')
  await expect(submit).toBeDisabled()
  expect(saves).toBe(0)
  await field(page, '我有权保存此合集，同意整包转存、保留所选文件并清理其余临时文件').check()
  await submit.click()
  await expect(field(page, '合集提取 · ' + title)).toContainText('提取目标')
  expect([checks, saves]).toEqual([1, 1])
  Object.assign(data.bundles[0], { phase: 'paused', retryable: false, message: '订阅已取消' })
  await button(page, '刷新').click()
  await expect(field(page, '合集提取 · ' + title)).toContainText('订阅已取消')
  await expect(button(page, '复查临时任务')).toHaveCount(0)
})
