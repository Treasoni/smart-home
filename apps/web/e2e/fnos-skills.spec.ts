import { expect, test, type Page } from '@playwright/test'

const endpoint = '**/api/admin/fnos/skills'
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const heading = (page: Page) => page.locator('summary').filter({ hasText: /连接网盘/ })
const toggle = (page: Page) => heading(page).click()
const advanced = (page: Page) => page.locator('summary').filter({ hasText: '用 AI 整理已有影片' })
const fits = async (page: Page) => expect(await page.evaluate(
  () => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy()
const consent = (page: Page) => page.getByLabel(/同意将「待整理」/)
const image = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII='

async function setup(page: Page, legacy = false) {
  const state = { revision: 1, ai_enabled: true,
    drives: ['quark', 'baidu', '115'].map(drive => ({
      drive, web_session: false, connected: false, installed: true, app_ready: false,
      ai_supported: true, receiving: false, destination: '',
      inbox: '', library: '', running: false, automatic: false,
    })) }
  const stats = { gets: 0, receives: [] as object[], starts: [] as object[], cancels: 0, saves: [] as object[], runs: 0 }
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('https://**', () => { throw new Error('不能连接外部服务') })
  await page.route('**/api/**', () => { throw new Error('意外接口调用') })
  await page.route('**/api/admin/session', route => route.fulfill({ json: { enabled: true, authenticated: true, claimed: true } }))
  await page.route('**/api/admin/fnos/config', route => route.fulfill({ json: {
    revision: state.revision, configured: legacy, wall_only: !legacy, player: 'none', player_drives: [],
    tmdb_enabled: false, family_enabled: false, family_port: '18622', libraries: [],
  } }))
  await page.route('**/api/admin/fnos/search', route => route.fulfill({ json: {
    revision: state.revision, mode: 'manual', url: '', has_token: false, items: [], wall_only: true,
    discovery: { sources: [], ai: { url: '', model: '', has_key: false } },
  } }))
  await page.route(endpoint, route => {
    stats.gets++
    return route.fulfill({ json: state })
  })
  await page.route(endpoint + '/*', route => {
    const request = route.request()
    expect(request.headers()['x-smart-home']).toBe('1')
    const { drive, revision, ...fields } = request.postDataJSON()
    expect(revision).toBe(state.revision)
    const profile = state.drives.find(item => item.drive === drive)!
    switch (request.url().split('/').pop()) {
      case 'install':
        expect(profile.connected).toBe(true)
        expect(profile.installed).toBe(false)
        profile.installed = true
        state.revision++
        break
      case 'connect':
        expect(fields).toEqual(profile.app_ready && fields.oauth ? { oauth: true } : {})
        stats.starts.push({ drive, ...fields })
        return route.fulfill({ json: { ticket: 'qr', interval: 1, expires_in: 20, image } })
      case 'poll':
        expect(fields).toEqual({ ticket: 'qr' })
        profile.connected = true
        profile.web_session = !('oauth' in stats.starts.at(-1)!)
        state.revision++
        return route.fulfill({ json: { status: 'connected', interval: 1, state } })
      case 'cancel':
        expect(fields).toEqual({ ticket: 'qr' })
        stats.cancels++
        return route.fulfill({ json: { ok: true } })
      case 'folders': {
        const folders = [{ label: '源目录', ticket: 'a' }, { label: '家庭片库', ticket: 'b' }]
        const folder = folders.find(row => row.ticket === fields.ticket)
        return route.fulfill({ json: folder ? {
          current: { ticket: folder.ticket, label: '/' + folder.label }, parent: '', folders: [],
        } : { current: { ticket: '', label: '/' }, parent: null, folders } })
      }
      case 'receive':
        stats.receives.push({ drive, ...fields })
        Object.assign(profile, { destination: '/家庭片库', receiving: fields.enabled, receipt: {
          at: 1800000000, message: '已按影片建立目录',
        } })
        state.revision++
        break
      case 'save':
        stats.saves.push(fields)
        Object.assign(profile, { inbox: '/源目录', library: '/家庭片库', automatic: fields.automatic })
        state.revision++
        break
      case 'run':
        expect(fields).toEqual({})
        stats.runs++
        profile.running = true
        break
      case 'disconnect':
        state.revision++
        profile.connected = false
        profile.receiving = false
        break
      default: throw new Error('意外操作')
    }
    return route.fulfill({ json: state })
  })
  await page.goto('/setup')
  await expect(heading(page)).toBeVisible()
  expect(stats.gets).toBe(0)
  return { state, stats }
}

test('仅点击后发起授权，取消或收起时停止扫码，三盘无需安装或填写应用信息', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 768 })
  const { state, stats } = await setup(page)
  state.ai_enabled = false
  await toggle(page)
  await expect(button(page, '扫码连接百度网盘')).toBeVisible()
  await expect(page.getByText(/安装.*Skill|申请应用|开放平台/)).toHaveCount(0)
  await expect(page.getByLabel(/百度 API Key|百度 Secret Key|115 App ID/)).toHaveCount(0)
  expect(stats.starts).toHaveLength(0)
  await button(page, '扫码连接百度网盘').click()
  await expect(page.getByAltText('百度网盘授权二维码')).toBeVisible()
  await expect(button(page, '扫码连接夸克网盘')).toBeDisabled()
  await fits(page)
  await button(page, '取消授权').click()
  await expect(page.getByAltText('百度网盘授权二维码')).toHaveCount(0)
  expect(stats.cancels).toBe(1)
  await button(page, '扫码连接115 网盘').click()
  await expect(page.getByAltText('115 网盘授权二维码')).toBeVisible()
  await expect(page.getByText(/可能会退出其他网页端/)).toBeVisible()
  await toggle(page)
  await expect.poll(() => stats.cancels).toBe(2)
  expect(stats.starts).toEqual([{ drive: 'baidu' }, { drive: '115' }])
  expect(stats.receives).toHaveLength(0)
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain('qr')
})

test('长轮询中可立即取消，迟到的响应不会恢复旧二维码', async ({ page }) => {
  const { stats } = await setup(page)
  let release!: () => void
  const delayed = new Promise<void>(resolve => { release = resolve })
  await page.route(endpoint + '/poll', async route => {
    await delayed
    await route.fulfill({ json: { status: 'scanned', interval: 1 } })
  })
  await toggle(page)
  const poll = page.waitForRequest(endpoint + '/poll')
  await button(page, '扫码连接百度网盘').click()
  await poll
  try {
    await button(page, '取消授权').click({ timeout: 2000 })
    await expect(page.getByAltText('百度网盘授权二维码')).toHaveCount(0)
    expect(stats.cancels).toBe(1)
  } finally { release() }
  await button(page, '扫码连接夸克网盘').click()
  await expect(page.getByAltText('夸克网盘授权二维码')).toBeVisible()
  await expect(page.getByAltText('百度网盘授权二维码')).toHaveCount(0)
})

for (const [drive, name] of [['quark', '夸克网盘'], ['baidu', '百度网盘'], ['115', '115 网盘']]) {
  test(name + '扫码后直接选目录，无需 AI 即可开启、暂停和恢复自动转存', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 820 })
    const { state, stats } = await setup(page)
    state.ai_enabled = false
    await toggle(page)
    await button(page, '扫码连接' + name).click()
    await expect(page.getByAltText(name + '授权二维码')).toBeVisible()
    const start = button(page, '确认并开启自动转存')
    await expect(start).toBeDisabled()
    await button(page, '家庭片库').click()
    await expect(page.getByText(/已有想看和目录里的文件/)).toBeVisible()
    await expect(start).toBeEnabled()
    await fits(page)
    expect(stats.receives).toHaveLength(0)
    await start.click()
    await expect(page.getByText('已按影片建立目录')).toBeVisible()
    await expect(button(page, '选择保存目录')).toBeDisabled()
    await page.getByText('其他播放器设置（可选）').click()
    const player = button(page, drive === 'quark' ? '夸克网盘 App' : '网易爆米花')
    await expect(player.locator('small')).toHaveText('推荐')
    await button(page, '暂停自动转存').click()
    await expect(button(page, '选择保存目录')).toBeEnabled()
    await expect(player.locator('small')).toHaveCount(0)
    await button(page, '重新开启自动转存').click()
    await expect(button(page, '暂停自动转存')).toBeVisible()
    expect(stats.receives).toEqual([
      { drive, enabled: true, library: 'b' },
      { drive, enabled: false, library: '' },
      { drive, enabled: true, library: '' },
    ])
    expect(stats.runs).toBe(0)
    expect(stats.saves).toHaveLength(0)
    await fits(page)
  })
}

test('夸克扫码，不能选根目录或同目录，仅显式同意后同盘整理和开关定时任务', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 820 })
  const { state, stats } = await setup(page)
  await toggle(page)
  await button(page, '扫码连接夸克网盘').click()
  await button(page, '取消').click()
  await advanced(page).click()
  await expect(button(page, '选择待整理文件夹')).toBeVisible()
  expect(stats.starts).toEqual([{ drive: 'quark' }])
  await button(page, '选择待整理文件夹').click()
  await expect(button(page, '用作待整理')).toBeDisabled()
  await button(page, '源目录').click()
  await button(page, '用作待整理').click()
  await expect(button(page, '保存目录')).toBeDisabled()
  await button(page, '选择影视库文件夹').click()
  await button(page, '源目录').click()
  await expect(button(page, '用作影视库')).toBeDisabled()
  await button(page, '返回上级').click()
  await button(page, '家庭片库').click()
  await button(page, '用作影视库').click()
  await button(page, '保存目录').click()
  const run = button(page, '立即整理一次')
  const auto = button(page, '开启每 30 分钟自动整理')
  await expect(run).toBeDisabled()
  await expect(auto).toBeDisabled()
  expect(stats.saves).toEqual([{ inbox: 'a', library: 'b', automatic: false }])
  expect(stats.runs).toBe(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await consent(page).check()
  await run.click()
  await expect(page.getByText(/离开页面后仍会继续/)).toBeVisible()
  expect(stats.runs).toBe(1)
  Object.assign(state.drives[0], { running: false, report: { message: '已完成', copied: 2, skipped: 1, at: 1800000000 } })
  await expect(page.getByText(/复制 2 项，跳过 1 项/)).toBeVisible()
  await expect(consent(page)).not.toBeChecked()
  await consent(page).check()
  await auto.click()
  await button(page, '暂停自动整理').click()
  await expect(consent(page)).not.toBeChecked()
  expect(stats.saves.slice(1)).toEqual([true, false].map(automatic => ({ inbox: '', library: '', automatic })))
  await button(page, '断开夸克网盘').click()
  await button(page, '确认断开').click()
  await expect(button(page, '扫码连接夸克网盘')).toBeVisible()
  expect(stats.receives).toHaveLength(0)
})

test('拒绝外站二维码，版本冲突后不能再操作', async ({ page }) => {
  await setup(page)
  await page.route(endpoint + '/connect', route => route.fulfill({
    json: { ticket: 'q', interval: 1, expires_in: 15, image: 'https://evil.example/image.png' },
  }))
  await toggle(page)
  await expect(page.getByLabel('百度 API Key')).toHaveCount(0)
  const start = button(page, '扫码连接百度网盘')
  await start.click()
  await expect(page.getByRole('alert')).toContainText('未拿到有效')
  await expect(page.getByAltText('百度网盘授权二维码')).toHaveCount(0)
  await page.route(endpoint + '/connect', route => route.fulfill({ status: 409, json: { detail: '设置冲突' } }))
  await start.click()
  await expect(page.getByRole('alert')).toContainText('设置冲突')
  await expect(start).toBeDisabled()
  await expect(button(page, '重新加载设置')).toBeVisible()
})

test('扫码失败可重试，原有开放平台授权仍能暂停定时任务、配置个人模型', async ({ page }) => {
  const { state, stats } = await setup(page)
  state.ai_enabled = false
  Object.assign(state.drives[1], { connected: true, automatic: true, inbox: '/源目录', library: '/家庭片库' })
  await page.route(endpoint + '/connect', route => route.fulfill({
    status: 422, json: { detail: '连接暂不可用，请稍后再试。' },
  }), { times: 1 })
  await toggle(page)
  const connect = button(page, '扫码连接夸克网盘')
  await connect.click()
  await expect(page.getByRole('alert')).toContainText('连接暂不可用')
  await connect.click()
  await expect(page.getByAltText('夸克网盘授权二维码')).toBeVisible()
  await button(page, '取消授权').click()
  await button(page, '管理百度网盘').click()
  await expect(page.getByText(/当前开放平台授权/)).toBeVisible()
  await expect(button(page, '选择保存目录')).toHaveCount(0)
  await button(page, '暂停自动整理').click()
  await expect(button(page, '选择待整理文件夹')).toBeEnabled()
  await button(page, '去配置模型').click()
  await expect(page.getByLabel('AI 接口地址')).toBeFocused()
  expect(stats.starts).toEqual([{ drive: 'quark' }])
  expect(stats.receives).toHaveLength(0)
})

test('自动转存目录不能与已有整理目录重复，无法整理的网盘不显示 AI 操作', async ({ page }) => {
  const { state, stats } = await setup(page)
  Object.assign(state.drives[0], { connected: true, web_session: true, inbox: '/源目录', library: '/归档' })
  Object.assign(state.drives[1], { connected: true, web_session: true, ai_supported: false })
  await toggle(page)
  await button(page, '选择保存目录').click()
  await button(page, '源目录').click()
  await expect(button(page, '确认并开启自动转存')).toBeDisabled()
  await expect(page.getByText(/与另一项整理目录相同/)).toBeVisible()
  await button(page, '管理百度网盘').click()
  await expect(advanced(page)).toHaveCount(0)
  await expect(button(page, '选择保存目录')).toBeEnabled()
  expect(stats.receives).toHaveLength(0)
})

test('已启用飞牛片库时说明限制，避免同时走两种转存流程', async ({ page }) => {
  const { state, stats } = await setup(page, true)
  Object.assign(state.drives[0], { connected: true, web_session: true })
  await toggle(page)
  await expect(page.getByText(/当前启用了飞牛片库查找/)).toBeVisible()
  await expect(button(page, '选择保存目录')).toHaveCount(0)
  expect(stats.receives).toHaveLength(0)
})

test('已有连接可以原地修复，管理员预设的开放平台授权仅放在高级选项', async ({ page }) => {
  const { state, stats } = await setup(page)
  Object.assign(state.drives[0], { connected: true, installed: false, web_session: true, destination: '/家庭片库' })
  state.drives[1].app_ready = true
  await toggle(page)
  await button(page, '修复连接').click()
  await expect(button(page, '选择保存目录')).toContainText('/家庭片库')
  await expect(button(page, '重新开启自动转存')).toBeEnabled()
  expect(stats.receives).toHaveLength(0)
  expect(stats.starts).toHaveLength(0)
  await expect(button(page, '授权百度网盘整理')).toHaveCount(0)
  await page.getByText('高级选项 · 开放平台授权').click()
  await button(page, '授权百度网盘整理').click()
  await expect(page.getByAltText('百度网盘授权二维码')).toBeVisible()
  await expect(page.getByText(/当前开放平台授权/)).toBeVisible()
  await expect(button(page, '选择保存目录')).toHaveCount(0)
  await expect(button(page, '选择待整理文件夹')).toBeVisible()
  expect(stats.starts).toEqual([{ drive: 'baidu', oauth: true }])
})

test('网盘智能整理无需模型，先预览和纠正，另行确认家庭共享、定时复制与移除', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 810 })
  const { state, stats } = await setup(page)
  state.ai_enabled = false
  const drive = Object.assign(state.drives[0], { connected: true, web_session: true })
  const collection = {
    source: '/源目录', target: '', shared: false, running: false, automatic: false, copy: false,
    count: 0, review: 1, ignored: 0, scanned: true, message: '扫描完成，未修改网盘文件。',
  }
  const row = { id: 'entry', path: '剧集/错误文件名很长'.repeat(12) + '.mkv', quality: '4k', size: 5280000 }
  const requests: object[] = []
  await page.route(endpoint + '/collection**', route => {
    const request = route.request()
    const { revision, drive: selected, ...fields } = request.postDataJSON()
    expect(request.headers()['x-smart-home']).toBe('1')
    expect(selected).toBe('quark')
    expect(revision).toBe(state.revision)
    if (request.url().endsWith('/items')) return route.fulfill({ json: { total: 1, items: [row] } })
    requests.push(fields)
    if (request.url().endsWith('/correct')) {
      Object.assign(row, { film: fields.match, edited: true })
      Object.assign(collection, { count: 1, review: 0 })
    } else {
      switch (fields.action) {
        case 'preview': Object.assign(drive, { collection }); break
        case 'show': collection.shared = true; break
        case 'watch': Object.assign(collection, { target: '/家庭片库', copy: true, automatic: true }); break
        case 'pause': collection.automatic = false; break
        case 'remove': Object.assign(drive, { collection: undefined }); break
        default: throw new Error('意外的整理请求')
      }
    }
    state.revision++
    return route.fulfill({ json: state })
  })
  await toggle(page)
  await button(page, '选择影视文件夹').click()
  await button(page, '源目录').click()
  await button(page, '只读扫描并预览').click()
  await button(page, '补充片名').click()
  await page.getByLabel('正确片名').fill('海边来信')
  await page.locator('.ns-index .fm-match select').selectOption('tv')
  await page.getByLabel('季号').fill('2')
  await page.getByLabel('集号').fill('6')
  await fits(page)
  await button(page, '应用纠正').click()
  await expect(page.getByText('海边来信 · 第 2 季 第 6 集')).toBeVisible()
  await button(page, '共享到网盘片库').click()
  await expect(button(page, '关闭家庭共享')).toBeVisible()
  await page.getByLabel(/同时在本盘/).check()
  await expect(button(page, '每 30 分钟整理并复制')).toBeDisabled()
  await button(page, '选择副本目录').click()
  await button(page, '源目录').click()
  await expect(button(page, '用作副本目录')).toBeDisabled()
  await button(page, '返回上级').click()
  await button(page, '家庭片库').click()
  await button(page, '用作副本目录').click()
  await button(page, '每 30 分钟整理并复制').click()
  await button(page, '暂停定时整理').click()
  await button(page, '移除索引或更换目录').click()
  await button(page, '确认移除索引').click()
  await expect(button(page, '选择影视文件夹')).toBeVisible()
  expect(requests).toEqual([
    { action: 'preview', source: 'a' },
    { item: 'entry', match: { title: '海边来信', year: '', season: 2, episode: 6 }, ignore: false },
    { action: 'show' }, { action: 'watch', copy: true, target: 'b' }, { action: 'pause' }, { action: 'remove' },
  ])
  expect(stats.runs).toBe(0)
  expect(stats.receives).toHaveLength(0)
})

test('网盘同目录连续纠正先按自然序预览，确认前不写入', async ({ page }) => {
  await page.setViewportSize({ width: 340, height: 800 })
  const { state } = await setup(page)
  const collection = { source: '/剧集', scanned: true, count: 0, review: 3, ignored: 0 }
  Object.assign(state.drives[0], { connected: true, web_session: true, collection })
  const rows = ['本季/错误10.mp4', '本季/错误2.mp4', '另一季/错误3.mp4'].map((path, i) =>
    ({ id: String(i + 1), path, quality: '', size: 12345 }))
  const edits: object[] = []
  await page.route(endpoint + '/collection/items', route => route.fulfill({ json: { total: rows.length, items: rows } }))
  await page.route(endpoint + '/collection/group', route => {
    const body = route.request().postDataJSON()
    edits.push(...body.edits)
    for (const change of body.edits) Object.assign(rows[Number(change.item) - 1], { film: change.match, edited: true })
    state.revision++
    return route.fulfill({ json: state })
  })
  await toggle(page)
  await page.getByLabel('本季/错误10.mp4').check()
  await expect(page.getByLabel('另一季/错误3.mp4')).toBeDisabled()
  await page.getByLabel('本季/错误2.mp4').check()
  await button(page, '纠正所选 2 个').click()
  await page.getByLabel('正确片名').fill('归航')
  await page.locator('.ns-index .fm-match select').selectOption('tv')
  await page.getByLabel('集号').fill('8')
  await button(page, '应用纠正').click()
  await expect(page.locator('.ns-group li').first()).toContainText('本季/错误2.mp4')
  await expect(page.locator('.ns-group li').last()).toContainText('第 1 季 第 9 集')
  await fits(page)
  expect(edits).toHaveLength(0)
  await button(page, '确认纠正 2 个').click()
  await expect(page.getByText('归航 · 第 1 季 第 8 集')).toBeVisible()
  expect(edits).toEqual([
    { item: '2', match: { title: '归航', year: '', season: 1, episode: 8 } },
    { item: '1', match: { title: '归航', year: '', season: 1, episode: 9 } },
  ])
})

test('百度手机确认失败后保留具体提示并可直接换码', async ({ page }) => {
  const { stats } = await setup(page)
  let polls = 0
  await page.route(endpoint + '/poll', route => ++polls === 1
    ? route.fulfill({ json: { status: 'scanned', interval: 1 } })
    : route.fulfill({ status: 422, json: { detail: '百度网盘未能建立登录会话，请重新扫码。' } }))
  await toggle(page)
  await button(page, '扫码连接百度网盘').click()
  await expect(page.getByText(/正在等待百度返回登录结果/)).toBeVisible()
  await expect(page.getByText(/百度网盘未能建立登录会话/)).toBeVisible()
  await expect(page.getByAltText('百度网盘授权二维码')).toHaveCount(0)
  await button(page, '重新获取百度二维码').click()
  await expect(page.getByAltText('百度网盘授权二维码')).toBeVisible()
  expect(stats.starts).toEqual([{ drive: 'baidu' }, { drive: 'baidu' }])
  expect(stats.receives).toEqual([])
})
