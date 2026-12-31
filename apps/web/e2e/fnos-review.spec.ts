import { expect, test, type Page } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const job = 'a'.repeat(32)
const path = '/api/admin/fnos/requests/' + job
const target = { id: 'sample-autumn', title: '第七个秋天', kind: 'movie', year: '2025', quality: '1080p' }
const item = { id: job, target, attempts: 1, updated_at: 1800000000, status: 'review',
  message: '等待核对', next_run: 1900000000, candidate_count: 2 }
const candidate = { ticket: 'unknown-ticket', name: '零柒.2025.mkv', label: '秋日 · 2025',
  provider: '夸克网盘', quality: null, size: 6 * 1024 ** 2 + 4, matched: false, can_save: true,
  destination: '/家庭片库/电影', reason: '未识别片名' }
const other = { ...candidate, ticket: 'other-ticket', matched: true, can_save: false, name: '第七个秋天.mkv',
  reason: '没有转存目录' }
const frame = 'data:image/jpeg;base64,/9j/2Q=='
const video = { status: 'ok', width: 1920, height: 1080, duration: 4111, frames: [frame, 'https://bad.invalid/a', frame] }

async function gateway(page: Page, family = false) {
  const state = { calls: [] as object[], ai: true, probe: video as object, sample: undefined as undefined | {
    ticket: string; size: number; header: string; tail: string
  } }
  await page.route(/\/(cinema|setup)(\?.*)?$/, async route => {
    const response = await route.fetch()
    const attrs = family ? 'data-fnos data-cinema-lan' : 'data-fnos'
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html ' + attrs + ' ') })
  })
  await page.route('https://**', () => { throw new Error('不能连接外部服务') })
  await page.route('**/api/**', route => {
    const request = route.request()
    const url = new URL(request.url()).pathname
    const json = (data: object) => route.fulfill({ json: data })
    if (url === '/api/cinema/libretv') return route.fulfill({ json: { url: '' } })
    if (url === '/api/cinema/trending') return json({ source: 'unconfigured', items: [] })
    if (url === '/api/cinema/requests') return json({ items: [item], wall_only: true })
    if (url === '/api/cinema/fnos/availability') return json({ mode: 'wall', configured: true,
      results: request.postDataJSON().targets.map(() => ({ status: 'missing', entry: 'none', reason: '', episodes: [] })) })
    if (url === '/api/cinema/requests/' + job + '/resources') return json({
      items: [{ provider: candidate.provider, size: candidate.size, quality: '1080p' }],
      unchecked: 0, expires_in: 60, review_count: 2,
    })
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-smart-home']).toBe('1')
    const body = request.postDataJSON()
    if (url === path + '/sample') {
      state.sample = body
      return json(video)
    }
    expect(url).toBe(path + '/review')
    state.calls.push(body)
    if (body.action === 'list') return json({ items: [other, candidate], original: 'Seventh Autumn',
      ai_enabled: state.ai, expires_in: 300 })
    if (body.action === 'probe') return json(state.probe)
    if (body.action === 'identify') return json({ status: 'unsure', reasons: ['片名缺少有效线索'] })
    return json({ ok: true })
  })
  await page.goto('/cinema?section=saved')
  await button(page, '查看可用资源').click()
  await expect(page.getByText('已核验 1 条可用资源')).toBeVisible()
  expect(state.calls).toEqual([])
  return state
}

test('管理员逐份核对，模型只在同意后请求，视频画面只用本机数据，确认后仅转存所选文件', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 })
  const state = await gateway(page)
  await button(page, '核对文件（2）').click()
  const panel = page.getByRole('dialog', { name: '人工核对' })
  await expect(panel).toContainText('最低画质 1080p')
  await expect(panel).toContainText('Seventh Autumn')
  await expect(panel.getByRole('combobox')).toHaveValue('0')
  await expect(panel.getByText(candidate.reason)).toBeVisible()
  await panel.getByRole('combobox').selectOption('1')
  await expect(button(page, '转存这一个')).toHaveCount(0)
  await panel.getByRole('combobox').selectOption('0')
  await button(page, 'AI 辅助识别').click()
  await expect(panel).toContainText('可能产生模型费用')
  expect(state.calls).toEqual([{ action: 'list' }])
  await expect(panel).toContainText('仍可能含有私人信息')
  await button(page, '仅本次同意并识别').click()
  await expect(panel).toContainText('AI 建议 · 线索不足')
  await expect(panel).toContainText('片名缺少有效线索')
  await button(page, '核验视频').click()
  await expect(panel).toContainText('1920 × 1080 · 时长 01:08:31')
  await expect(panel.getByRole('img')).toHaveAttribute('src', frame)
  await button(page, '画面 2').click()
  await expect(panel.getByRole('img')).toHaveAttribute('alt', '视频画面 2')
  await expect(button(page, '画面 3')).toHaveCount(0)
  await button(page, '转存这一个').click()
  await expect(panel).toContainText(candidate.destination)
  await expect(panel).toContainText('不会开启持续转存')
  expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
  await button(page, '返回核对').click()
  expect(state.calls).toHaveLength(3)
  await button(page, '转存这一个').click()
  await button(page, '确认转存这一个文件').click()
  await expect(panel).toContainText('已提交一次转存')
  await expect(panel).not.toContainText(candidate.name)
  expect(state.calls).toEqual([{ action: 'list' },
    { action: 'identify', ticket: candidate.ticket, confirmed: true },
    { action: 'probe', ticket: candidate.ticket },
    { action: 'save', ticket: candidate.ticket, confirmed: true }])
  await button(page, '返回订阅').click()
  await expect(button(page, '查看可用资源')).toBeVisible()
})

test('视频冲突禁止转存，忽略整条分享先确认范围，可取消', async ({ page }) => {
  const state = await gateway(page)
  state.probe = { ...video, warning: '实测画质过低' }
  await button(page, '核对文件（2）').click()
  await button(page, '核验视频').click()
  await expect(page.getByRole('alert')).toHaveText('实测画质过低')
  await expect(button(page, '转存这一个')).toHaveCount(0)
  await button(page, '忽略这条分享 24 小时').click()
  await expect(page.getByRole('dialog')).toContainText('所有文件 24 小时')
  await button(page, '返回核对').click()
  expect(state.calls).toHaveLength(2)
  await button(page, '忽略这条分享 24 小时').click()
  await button(page, '确认忽略 24 小时').click()
  await expect(page.getByRole('status')).toContainText('已忽略这条分享')
  expect(state.calls[2]).toEqual({ action: 'dismiss', ticket: candidate.ticket, confirmed: true })
})

test('网盘不可抽样时可自选本机样本，核对大小，首尾不重叠，不发本机文件名', async ({ page }) => {
  const state = await gateway(page)
  state.probe = { status: 'unavailable' }
  await button(page, '核对文件（2）').click()
  await button(page, '核验视频').click()
  const file = page.locator('input[type=file]')
  const local = { name: 'private.mkv', mimeType: 'video/x-matroska', buffer: Buffer.from('wrong') }
  await file.setInputFiles(local)
  await expect(page.getByRole('alert')).toContainText('文件大小与分享不符')
  expect(state.sample).toBeUndefined()
  const buffer = Buffer.alloc(candidate.size, 1)
  buffer.write('tail', buffer.length - 4)
  await file.setInputFiles({ ...local, buffer })
  await expect(page.getByText('本机样本仅供对照，无法证明网盘中是同一文件。')).toBeVisible()
  expect(Object.keys(state.sample!).sort()).toEqual(['header', 'size', 'tail', 'ticket'])
  expect(state.sample!.ticket).toBe(candidate.ticket)
  expect(state.sample!.size).toBe(candidate.size)
  expect(Buffer.from(state.sample!.header, 'base64').equals(buffer.subarray(0, -4))).toBe(true)
  expect(Buffer.from(state.sample!.tail, 'base64').toString()).toBe('tail')
})

test('核对面板独立过期，不因摘要过期自动重查，过期清除文件和画面', async ({ page }) => {
  await page.clock.install()
  const state = await gateway(page)
  await button(page, '核对文件（2）').click()
  await button(page, '核验视频').click()
  const panel = page.getByRole('dialog')
  await expect(panel.getByRole('img')).toBeVisible()
  await page.clock.fastForward(61000)
  await expect(panel.getByText(candidate.reason)).toBeVisible()
  await page.clock.fastForward(240000)
  await expect(panel).toContainText('核对信息已过期')
  await expect(panel.getByRole('img')).toHaveCount(0)
  await expect(panel).not.toContainText(candidate.name)
  expect(state.calls).toHaveLength(2)
})

test('家庭入口即使收到核对数量也不显示管理员操作', async ({ page }) => {
  const state = await gateway(page, true)
  await expect(button(page, '核对文件（2）')).toHaveCount(0)
  expect(state.calls).toEqual([])
})

test('未设置 AI 时可直达并展开模型配置，不发起识别', async ({ page }) => {
  const state = await gateway(page)
  state.ai = false
  await page.route('**/api/admin/session', route => route.fulfill({ json: { enabled: true, authenticated: true, claimed: true } }))
  await page.route('**/api/admin/fnos/config', route => route.fulfill({ json: {
    revision: 1, configured: false, wall_only: true, player: 'none', player_drives: [],
    tmdb_enabled: false, family_enabled: false, family_port: '18622', libraries: [],
  } }))
  await page.route('**/api/admin/fnos/search', route => route.fulfill({ json: {
    revision: 1, mode: 'manual', url: '', has_token: false, items: [], wall_only: true,
    discovery: { sources: [], ai: { url: '', model: '', has_key: false } },
  } }))
  await button(page, '核对文件（2）').click()
  await expect(button(page, 'AI 辅助识别')).toHaveCount(0)
  await page.getByRole('link', { name: '影视墙设置' }).click()
  await expect(page.locator('#fnos-model input').first()).toBeFocused()
  expect(state.calls).toEqual([{ action: 'list' }])
})

test('关闭后迟到的清单不覆盖下一次核对，转存结果不明时清掉票据且不重试', async ({ page }) => {
  const state = await gateway(page)
  let release!: () => void
  const pending = new Promise<void>(resolve => { release = resolve })
  let stale = false
  await page.route('**' + path + '/review', async route => {
    stale = true
    await pending
    await route.fulfill({ json: { items: [{ ...candidate, name: '旧的结果.mkv' }],
      original: 'Stale result', ai_enabled: true, expires_in: 300 } })
  }, { times: 1 })
  await button(page, '核对文件（2）').click()
  await expect.poll(() => stale).toBe(true)
  await button(page, '关闭核对').click()
  await button(page, '核对文件（2）').click()
  const panel = page.getByRole('dialog')
  await expect(panel).toContainText(candidate.name)
  const arrived = page.waitForResponse('**' + path + '/review')
  release()
  await arrived
  await button(page, '转存这一个').click()
  await expect(panel).not.toContainText('旧的结果')
  let saves = 0
  await page.route('**' + path + '/review', route => {
    saves++
    expect(route.request().postDataJSON()).toEqual({ action: 'save', ticket: candidate.ticket, confirmed: true })
    return route.abort()
  })
  await button(page, '确认转存这一个文件').click()
  await expect(panel.getByRole('alert')).toContainText('勿重复提交')
  await expect(panel).not.toContainText(candidate.name)
  await expect(button(page, '转存这一个')).toHaveCount(0)
  expect(saves).toBe(1)
  expect(state.calls).toEqual([{ action: 'list' }])
})

test('抽样区显示编码与轨道标记，不把缺失的字幕信息说成无字幕', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 })
  const state = await gateway(page)
  state.probe = { ...video, video_codec: 'H.265', hdr: 'PQ', bitrate_kbps: 9230, audio_tracks: 3,
    audio_codecs: ['AAC', 'private'], chinese_audio: 1, subtitle_tracks: 2, chinese_subtitles: 1 }
  await button(page, '核对文件（2）').click()
  const panel = page.getByRole('dialog')
  await button(page, '核验视频').click()
  await expect(panel).toContainText('H.265 · HDR 标记 PQ · 总码率约 9.2 Mb/s')
  await expect(panel).toContainText('音轨 3 条 · 中文标记 1 条 · AAC')
  await expect(panel).toContainText('内封字幕 2 条 · 中文标记 1 条')
  await expect(panel).not.toContainText('private')
  state.probe = { ...video, subtitle_tracks: 0 }
  await button(page, '核验视频').click()
  await expect(panel).toContainText('样本未识别到内封字幕')
  await expect(panel).not.toContainText('无字幕')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})
