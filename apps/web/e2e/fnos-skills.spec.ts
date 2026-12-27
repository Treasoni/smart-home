import { expect, test, type Page } from '@playwright/test'

const endpoint = '**/api/admin/fnos/skills'
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const toggle = (page: Page) => page.locator('summary').filter({ hasText: '原生网盘 Skill 管理中心' }).click()
const tab = (page: Page, name: string) => page.getByRole('group', { name: '原生整理网盘' })
  .getByRole('button', { name: new RegExp(name) })
const consent = (page: Page) => page.getByLabel(/同意将「待整理」/)
const image = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII='

async function setup(page: Page) {
  const state = { revision: 1, ai_enabled: true,
    drives: ['quark', 'baidu', '115'].map(drive => ({
      drive, app_ready: drive === 'quark', connected: false,
      inbox: '', library: '', running: false, automatic: false,
    })) }
  const stats = { gets: 0, starts: [] as object[], cancels: 0, saves: [] as object[], runs: 0 }
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('https://**', () => { throw new Error('不能连接外部服务') })
  await page.route('**/api/**', () => { throw new Error('意外接口调用') })
  await page.route('**/api/admin/session', route => route.fulfill({ json: { enabled: true, authenticated: true, claimed: true } }))
  await page.route('**/api/admin/fnos/config', route => route.fulfill({ json: {
    revision: state.revision, configured: false, wall_only: true, player: 'none', player_drives: ['baidu'],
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
      case 'start':
        stats.starts.push({ drive, ...fields })
        return route.fulfill({ json: { ticket: 'qr', interval: 1, expires_in: 20, image } })
      case 'poll':
        expect(fields).toEqual({ ticket: 'qr' })
        profile.connected = true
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
        break
      default: throw new Error('意外操作')
    }
    return route.fulfill({ json: state })
  })
  await page.goto('/setup')
  await expect(page.getByText('已有 PanSou 吗？')).toBeVisible()
  expect(stats.gets).toBe(0)
  return { state, stats }
}

test('优先已有网盘，取消授权后清除凭据，配置模型回到现有表单', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 768 })
  const { state, stats } = await setup(page)
  state.ai_enabled = false
  await toggle(page)
  await expect(tab(page, '百度')).toHaveAttribute('aria-pressed', 'true')
  await button(page, '去配置模型').click()
  await expect(page.getByLabel('AI 接口地址')).toBeFocused()
  await page.getByLabel('百度 API Key').fill('app-test')
  await page.getByLabel('百度 Secret Key', { exact: true }).fill('secret-test')
  await button(page, '扫码授权百度网盘').click()
  await expect(page.getByAltText('百度网盘授权二维码')).toBeVisible()
  await expect(tab(page, '夸克')).toBeDisabled()
  await button(page, '取消授权').click()
  await expect(page.getByLabel('百度 Secret Key', { exact: true })).toHaveValue('')
  expect(stats.cancels).toBe(1)
  await tab(page, '115').click()
  await page.getByLabel('115 App ID').fill('abc')
  await expect(button(page, '扫码授权115 网盘')).toBeDisabled()
  await page.getByLabel('115 App ID').fill('123')
  await button(page, '扫码授权115 网盘').click()
  await expect(page.getByAltText('115 网盘授权二维码')).toBeVisible()
  await toggle(page)
  await expect.poll(() => stats.cancels).toBe(2)
  expect(stats.starts).toEqual([{ drive: 'baidu', client_id: 'app-test', client_secret: 'secret-test' },
    { drive: '115', client_id: '123' }])
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain('secret-test')
})

test('夸克扫码，不能选根目录或同目录，仅显式同意后同盘整理和开关定时任务', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 820 })
  const { state, stats } = await setup(page)
  await toggle(page)
  await tab(page, '夸克').click()
  await button(page, '扫码授权夸克网盘').click()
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
  await expect(button(page, '扫码授权夸克网盘')).toBeVisible()
})

test('预配应用免填密钥，拒绝外站二维码，版本冲突后不能再操作', async ({ page }) => {
  const { state } = await setup(page)
  state.drives[1].app_ready = true
  await page.route(endpoint + '/start', route => route.fulfill({
    json: { ticket: 'q', interval: 1, expires_in: 15, image: 'https://evil.example/image.png' },
  }))
  await toggle(page)
  await expect(page.getByLabel('百度 API Key')).toHaveCount(0)
  const start = button(page, '扫码授权百度网盘')
  await start.click()
  await expect(page.getByRole('alert')).toContainText('未拿到有效')
  await expect(page.getByAltText('百度网盘授权二维码')).toHaveCount(0)
  await page.route(endpoint + '/start', route => route.fulfill({ status: 409, json: { detail: '设置冲突' } }))
  await start.click()
  await expect(page.getByRole('alert')).toContainText('设置冲突')
  await expect(start).toBeDisabled()
  await expect(button(page, '重新加载设置')).toBeVisible()
})
