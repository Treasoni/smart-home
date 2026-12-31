import { expect, test, type Page } from '@playwright/test'

const job = 'a'.repeat(32)
const target = { id: 'sample-coast', title: '海岸来信', kind: 'movie', year: '2025', quality: '1080p' }
const item = { id: job, target, status: 'review', attempts: 2, candidate_count: 1,
  message: '一条线索待核对', updated_at: 1800000000, next_run: 1900000000 }
const desk = '/api/admin/fnos/desk'
const stock = { id: 'b'.repeat(32), title: '岛屿来信', year: '2024', season: 2, episode: 6,
  provider: 'quark', quality: '1080p', size: 2 * 1024 ** 3, subtitles: '发现中文外挂字幕', shared: true, higher: ['4k'] }
const candidate = { ticket: 'one-file', name: '海岸.来信.2025.4k.mkv', provider: '夸克网盘', label: '海岸 2025',
  quality: '4k', size: 3 * 1024 ** 3, matched: true, can_save: true, destination: '/家庭/电影',
  reason: '片名相符', duplicate: true, score: 81, clues: ['年份相符'], subtitle: '发现中文外挂字幕' }
const event = { at: 1800000000, id: job, title: target.title, message: '正在核实清单' }
const panel = (page: Page) => page.locator('.fd-desk')
const button = (page: Page, name: string) => panel(page).getByRole('button', { name, exact: true })

async function visit(page: Page, family = false) {
  const state = { reads: [] as string[], writes: [] as object[], blocked: false, upgrading: false }
  const overview = { mode: 'smart', revision: 5, folders: 2, pending: [{ drive: 'quark', count: 3 },
    { drive: '115', count: 1 }], upgrades: [], history: [event] }
  const aliases: { name: string; id: string }[] = []
  await page.setViewportSize({ width: 320, height: 780 })
  await page.route(/\/cinema(\?.*)?$/, async route => {
    const response = await route.fetch()
    const attrs = family ? 'data-fnos data-cinema-lan' : 'data-fnos'
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html ' + attrs + ' ') })
  })
  await page.route('https://**', route => route.abort())
  await page.route('**/api/**', route => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname
    const send = (json: object) => route.fulfill({ json })
    if (path === '/api/cinema/libretv') return route.fulfill({ json: { url: '' } })
    if (path === '/api/cinema/trending') return send({ source: 'unconfigured', items: [] })
    if (path === '/api/cinema/requests') return send({ items: [item], wall_only: true })
    if (path === '/api/cinema/fnos/availability') return send({ mode: 'wall', configured: true,
      results: request.postDataJSON().targets.map(() => ({ status: 'missing', entry: 'none', reason: '', episodes: [] })) })
    if (path === '/api/cinema/requests/' + job + '/resources') return send({ review_count: 1, unchecked: 0,
      items: [{ quality: candidate.quality, provider: candidate.provider, size: candidate.size }], expires_in: 60 })
    if (request.method() === 'GET') {
      state.reads.push(path + url.search)
      if (path === desk) return send(overview)
      if (path === desk + '/stock') return send({ revision: overview.revision,
        items: url.searchParams.get('q') ? [stock] : [{ ...stock, higher: [], shared: false }], total: 1 })
      expect(path).toBe(desk + '/' + job)
      return send({ aliases, generation: 42, original: 'From The Coast', revision: overview.revision, ai: true,
        tmdb: true, events: [event], edition: stock, higher: [], upgrading: state.upgrading, can_verify: false })
    }
    expect(request.headers()['x-smart-home']).toBe('1')
    const body = request.postDataJSON()
    state.writes.push(body)
    if (path === desk + '/mode') {
      if (state.blocked) return route.fulfill({ status: 409, json: { detail: '当前有文件任务正在进行，请稍后切换。' } })
      overview.mode = body.mode
      overview.revision++
      return send(overview)
    }
    if (path === desk + '/stock') return send({ ok: true })
    if (path === desk + '/' + job) {
      if (body.action === 'translations') return send({ names: ['海边寄语'] })
      if (body.action === 'suggest') return send({ names: ['沿岸来信'] })
      if (body.action === 'alias') aliases.push({ name: body.value, id: 'alias-id' })
      if (body.action === 'forget') aliases.length = 0
      if (body.action === 'restore') state.upgrading = false
      return send({ ok: true })
    }
    expect(path).toBe('/api/admin/fnos/requests/' + job + '/review')
    if (body.action === 'list') return send({ items: [candidate], original: '', ai_enabled: false, expires_in: 300 })
    return send({ ok: true })
  })
  await page.goto('/cinema?section=saved')
  await expect(page.getByText(target.title, { exact: true }).first()).toBeVisible()
  expect(state.reads).toEqual([])
  if (!family) {
    await panel(page).getByRole('button', { name: /审核中心.*1 项待核对/ }).click()
    await expect(panel(page).getByRole('link', { name: '网盘待识别 4 项' })).toHaveAttribute('href', '/setup#drive-library')
    await expect(panel(page).getByRole('link', { name: /核对本机与 NAS/ })).toHaveAttribute('href', '/setup#folder-library')
  }
  return state
}

async function expand(page: Page) {
  await panel(page).getByRole('button', { name: /海岸来信/ }).click()
  await expect(button(page, '重新找片')).toBeVisible()
}

async function fits(page: Page) {
  expect(await panel(page).evaluate(e => e.scrollWidth <= e.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true)
}

test('家庭入口不会读取管理员审核中心或显示私有片库', async ({ page }) => {
  const state = await visit(page, true)
  await expect(panel(page)).toHaveCount(0)
  await expect(page.getByText('库存与升级')).toHaveCount(0)
  expect(state.reads).toEqual([])
  expect(state.writes).toEqual([])
})

test('模式切换需确认，可取消，谨慎恢复智能前提醒已有自动任务', async ({ page }) => {
  const state = await visit(page)
  const field = panel(page).getByRole('combobox', { name: '找片模式' })
  await expect(field).toHaveValue('smart')
  await field.selectOption('auto')
  await button(page, '取消切换').click()
  await expect(field).toHaveValue('smart')
  await field.selectOption('cautious')
  await expect(panel(page)).toContainText('暂停自动转存')
  expect(state.writes).toEqual([])
  await button(page, '确认切换至谨慎模式').click()
  await expect(panel(page)).toContainText('1 项待核对 · 谨慎模式')
  await field.selectOption('smart')
  await expect(panel(page)).toContainText('切换后会恢复此前已授权的自动任务')
  await fits(page)
  await button(page, '确认切换至智能模式').click()
  await expect(panel(page)).toContainText('1 项待核对 · 智能模式')
  expect(state.writes).toEqual([{ mode: 'cautious', confirmed: true, revision: 5 }, { mode: 'smart', confirmed: true, revision: 6 }])
  await button(page, '处理记录').click()
  await expect(panel(page)).toContainText(event.message)
})

test('切换受阻时仍保留当前模式，不自动重发', async ({ page }) => {
  const state = await visit(page)
  state.blocked = true
  await panel(page).getByRole('combobox').selectOption('cautious')
  await button(page, '确认切换至谨慎模式').click()
  await expect(panel(page).getByRole('alert')).toContainText('当前有文件任务正在进行')
  await button(page, '刷新审核中心').click()
  await expect(panel(page).getByRole('combobox')).toHaveValue('smart')
  expect(state.writes).toHaveLength(1)
})

test('模型建议与别名确认分开，只有确认后才用于补搜，可移除', async ({ page }) => {
  const state = await visit(page)
  await expand(page)
  await panel(page).getByText('搜索别名 · 已确认 0 个').click()
  await button(page, 'AI 建议别名').click()
  await expect(panel(page)).toContainText('可能产生费用')
  expect(state.writes).toEqual([])
  await button(page, '同意本次发送').click()
  await button(page, '沿岸来信').click()
  const input = panel(page).getByLabel('片名别名')
  await expect(input).toHaveValue('沿岸来信')
  const fields = { revision: 5, generation: 42, confirmed: true }
  expect(state.writes).toEqual([{ ...fields, action: 'suggest', value: '' }])
  await input.fill('  海边来信  ')
  await button(page, '确认并记住').click()
  await expect(panel(page)).toContainText('搜索别名 · 已确认 1 个')
  await fits(page)
  await button(page, '移除别名').click()
  await expect(panel(page)).toContainText('搜索别名 · 已确认 0 个')
  expect(state.writes.slice(1)).toEqual([{ ...fields, action: 'alias', value: '海边来信' },
    { ...fields, action: 'forget', value: 'alias-id' }])
})

test('发现重复影片时必须确认额外留存，勾选仅对当前转存有效', async ({ page }) => {
  const state = await visit(page)
  await expand(page)
  await button(page, '查看可用资源').click()
  await button(page, '核对文件（1）').click()
  const dialog = page.getByRole('dialog', { name: '人工核对' })
  await expect(dialog).toContainText('片库中已找到相同影片或集数')
  await expect(dialog).toContainText('排序分 81 / 100')
  await expect(dialog).toContainText('发现中文外挂字幕')
  await dialog.getByRole('button', { name: '转存这一个' }).click()
  const submit = dialog.getByRole('button', { name: '确认转存这一个文件' })
  const confirm = dialog.getByRole('checkbox', { name: '已检查库存，仍要额外保存一份' })
  await expect(submit).toBeDisabled()
  await confirm.check()
  await expect(submit).toBeEnabled()
  await confirm.uncheck()
  await expect(submit).toBeDisabled()
  await dialog.getByPlaceholder('仅填写别名，不填链接或提取码').fill(' 海岸速递 ')
  expect(state.writes).toEqual([{ action: 'list' }])
  await confirm.check()
  expect(await dialog.evaluate(e => e.scrollWidth <= e.clientWidth + 1)).toBe(true)
  await submit.click()
  await expect(dialog).toContainText('已提交一次转存')
  expect(state.writes[1]).toEqual({ ticket: candidate.ticket, confirmed: true, duplicate: true, action: 'save', alias: '海岸速递' })
})

test('库存检索区分私有版本，升级需单独确认并保留原版', async ({ page }) => {
  const state = await visit(page)
  await button(page, '库存与升级').click()
  await expect(panel(page)).toContainText('仅自己可见')
  await expect(button(page, '找 4K 版')).toHaveCount(0)
  await panel(page).getByLabel('搜索片库库存').fill(' 岛屿 ')
  await button(page, '查库存').click()
  await button(page, '找 4K 版').click()
  await expect(panel(page)).toContainText('保留原版，找到资源后由你确认转存')
  await expect(panel(page)).toContainText('第 2 季第 6 集')
  await expect(panel(page)).toContainText('夸克 · 1080p · 2.0 GB · 发现中文外挂字幕')
  expect(state.reads).toContain(desk + '/stock?page=0&q=' + encodeURIComponent('岛屿'))
  await button(page, '返回').click()
  expect(state.writes).toEqual([])
  await button(page, '找 4K 版').click()
  await fits(page)
  await button(page, '确认寻找升级版').click()
  await expect(panel(page)).toContainText('已开始寻找升级版')
  await expect(button(page, '找 4K 版')).toHaveCount(0)
  expect(state.writes).toEqual([{ item: stock.id, grade: '4k', revision: 5, confirmed: true }])
  state.upgrading = true
  await button(page, '全部订阅').click()
  await expand(page)
  await button(page, '停止升级并保留原版').click()
  await expect(panel(page)).toContainText('已停止升级，原版保留')
  expect(state.writes[1]).toEqual({ action: 'restore', value: '', generation: 42, revision: 5, confirmed: true })
})
