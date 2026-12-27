import { expect, test, type Page } from '@playwright/test'
import { readFile } from 'node:fs/promises'

const cloud = '**/api/admin/fnos/cloud'
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const toggle = (page: Page) => page.locator('summary').filter({ hasText: 'WebDAV 手动整理' }).click()
const url = 'https://example.test/dav/家庭电影'

async function setup(page: Page) {
  const config = { configured: false, wall_only: true, player: 'none', revision: 2, player_drives: ['baidu', '115'],
    tmdb_enabled: false, family_enabled: false, family_port: '18622', libraries: [] }
  const drives = ['115', 'baidu', 'quark'].map(drive => ({ drive, user: drive === 'baidu' ? 'test' : '',
    url: drive === 'baidu' ? url : '', configured: drive === 'baidu' }))
  const state = { reads: 0, posts: [] as object[], revision: 2, ai: true }
  await page.route('**/setup', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos ') })
  })
  await page.route('https://**', () => { throw new Error('禁止浏览器连接真实网盘、模型或教程网站') })
  await page.route('**/api/**', () => { throw new Error('出现额外接口请求') })
  await page.route('**/api/admin/session', route => route.fulfill({ json: { enabled: true, authenticated: true, claimed: true } }))
  await page.route('**/api/admin/fnos/config', route => route.fulfill({ json: config }))
  await page.route('**/api/admin/fnos/search', route => route.fulfill({ json: {
    revision: config.revision, mode: 'manual', url: '', has_token: false, items: [], wall_only: true,
  } }))
  await page.route(cloud, route => {
    const request = route.request()
    if (request.method() === 'GET') state.reads++
    else {
      const body = request.postDataJSON()
      state.posts.push(body)
      expect(request.headers()['x-smart-home']).toBe('1')
      expect(body.revision).toBe(config.revision)
      config.revision = ++state.revision
      Object.assign(drives.find(row => row.drive === body.drive)!, {
        user: body.user || '', url: body.url || '', configured: body.enabled,
      })
    }
    return route.fulfill({ json: { revision: state.revision, drives, ai_enabled: state.ai } })
  })
  await page.goto('/setup')
  await page.locator('summary').filter({ hasText: '高级设置' }).click()
  await expect(page.getByText('已有 PanSou 吗？')).toBeVisible()
  expect(state.reads).toBe(0)
  return state
}

test('展开才读网盘，每盘单独配置，切盘、改地址和改账号均清除密码', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 })
  const state = await setup(page)
  state.ai = false
  await toggle(page)
  const tabs = page.getByRole('group', { name: '整理网盘' })
  const address = field(page, 'WebDAV 专用目录地址')
  const user = field(page, 'WebDAV 用户名')
  const password = field(page, 'WebDAV 密码')
  await expect(tabs.getByRole('button').first()).toHaveAttribute('aria-pressed', 'true')
  await expect(address).toHaveValue(url)
  expect(state.reads).toBe(1)
  await expect(page.getByText(/使用个人模型给匿名候选排序/)).toHaveCount(0)
  await expect(password).toHaveAttribute('autocomplete', 'off')
  await expect(password).toHaveValue('')
  await page.getByText('如何准备整理目录？').click()
  await expect(page.getByText(/强 ETag/)).toBeVisible()
  await password.fill('test-pass')
  await address.fill(url + '/new')
  await expect(password).toHaveValue('')
  await expect(button(page, '保存连接')).toBeDisabled()
  await password.fill('test-pass')
  await user.fill('new')
  await expect(password).toHaveValue('')
  await password.fill('test-pass')
  await tabs.getByRole('button', { name: /夸克网盘/ }).click()
  await expect(password).toHaveValue('')
  await expect(address).toHaveValue('')
  await address.fill(url)
  await user.fill('test-quark')
  await password.fill('test-quark-pass')
  await button(page, '保存连接').click()
  await expect(page.getByText('连接已保存。')).toBeVisible()
  await expect(password).toHaveValue('')
  expect(state.posts).toEqual([{ revision: 2, drive: 'quark', url, user: 'test-quark', password: 'test-quark-pass', enabled: true }])
  await page.getByLabel(/停用并清除本机保存的连接/).check()
  await button(page, '确认停用').click()
  await expect(page.getByText('已清除本机连接。')).toBeVisible()
  expect(state.posts[1]).toEqual({ revision: 3, drive: 'quark', enabled: false })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain('test-quark-pass')
})

test('模型须主动勾选，预览不写入，确认时只发送单条票据，失效不重试', async ({ page }) => {
  const calls: object[] = []
  await setup(page)
  await page.route(cloud + '/preview', route => {
    calls.push(route.request().postDataJSON())
    const plans = ['A', 'B'].map(ticket => ({ ticket, source: '待整理/' + ticket + '.mkv',
      target: '影视库/测试影片/' + ticket + '.mkv', ai: route.request().postDataJSON().use_ai }))
    return route.fulfill({ json: { plans, skipped: 3 } })
  })
  await page.route(cloud + '/copy', route => {
    const body = route.request().postDataJSON()
    calls.push(body)
    return body.ticket === 'B' ? route.fulfill({ status: 410, json: { detail: '票据已过期。' } })
      : route.fulfill({ json: { message: '已生成副本，原件已保留。' } })
  })
  await toggle(page)
  const ai = page.getByLabel(/使用个人模型给匿名候选排序/)
  await expect(ai).not.toBeChecked()
  await button(page, '预览整理结果').click()
  await expect(page.getByText(/已跳过 3 项/)).toBeVisible()
  await expect(page.getByText('待整理/A.mkv')).toBeVisible()
  await expect(page.getByText('影视库/测试影片/A.mkv')).toBeVisible()
  expect(calls).toEqual([{ revision: 2, drive: 'baidu', use_ai: false }])
  await ai.check()
  await expect(button(page, '确认复制')).toHaveCount(0)
  await button(page, '预览整理结果').click()
  await expect(page.getByText('个人模型参与排序')).toHaveCount(2)
  await button(page, '确认复制').first().click()
  await expect(page.getByText('已生成副本，原件已保留。')).toBeVisible()
  await expect(button(page, '确认复制')).toHaveCount(1)
  await button(page, '确认复制').click()
  await expect(page.getByRole('alert')).toContainText('票据已过期')
  await expect(button(page, '确认复制')).toHaveCount(0)
  await expect(button(page, '重新预览')).toBeVisible()
  expect(calls.slice(1)).toEqual([{ revision: 2, drive: 'baidu', use_ai: true },
    { revision: 2, drive: 'baidu', ticket: 'A' }, { revision: 2, drive: 'baidu', ticket: 'B' }])
})

test('其他页面修改配置后不再使用旧预览，关闭面板丢弃输入', async ({ page }) => {
  const state = await setup(page)
  await toggle(page)
  const password = field(page, 'WebDAV 密码')
  await password.fill('temp-only')
  await toggle(page)
  await expect(password).toHaveCount(0)
  await toggle(page)
  await expect(password).toHaveValue('')
  expect(state.reads).toBe(2)
  await page.route(cloud + '/preview', route => route.fulfill({ status: 409, json: { detail: '设置已变化' } }))
  await button(page, '预览整理结果').click()
  await expect(button(page, '重新加载设置')).toBeVisible()
  await expect(button(page, '重新预览')).toBeDisabled()
  await button(page, '重新加载设置').click()
  await expect(password).toHaveCount(0)
})

test('按网盘本地下载整理 Skill，不带账号、密码或预览中的私有文件名', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 })
  const state = await setup(page)
  await page.route(cloud + '/preview', route => route.fulfill({ json: {
    plans: [{ ticket: 'ticket-only', source: 'private-film.mkv', target: 'target-only.mkv', ai: false }], skipped: 0,
  } }))
  await toggle(page)
  await button(page, '预览整理结果').click()
  await expect(page.getByText('private-film.mkv')).toBeVisible()
  await page.getByText('使用已有的网盘 Skill').click()
  await expect(page.getByText(/文件名可能发送给外部服务/)).toBeVisible()
  await expect(page.getByRole('link', { name: '115 社区 Skill' })).toHaveAttribute('href', /115-netdisk-skill/)
  await expect(page.getByRole('link', { name: '夸克官方 Skill' })).toHaveAttribute('href', /quarkclouddrive_offical/)
  const tabs = page.getByRole('group', { name: '整理网盘' })
  for (const [drive, label, limit] of [['baidu', '百度网盘', '/apps/bdpan/'],
    ['quark', '夸克网盘', '能否复制视频'], ['115', '115 网盘', '浏览和搜索']]) {
    if (drive !== 'baidu') {
      await tabs.getByRole('button', { name: new RegExp(label) }).click()
      await field(page, 'WebDAV 专用目录地址').fill(url)
      await field(page, 'WebDAV 用户名').fill('test-user')
      await field(page, 'WebDAV 密码').fill('secret-pass')
    }
    const pending = page.waitForEvent('download')
    await page.getByRole('link', { name: '下载' + label + '整理指引 SKILL.md' }).click()
    const download = await pending
    expect(download.suggestedFilename()).toBe('SKILL.md')
    const body = await readFile(await download.path(), 'utf8')
    expect(body.startsWith('---\nname: cinema-organize-' + drive + '\ndescription: ')).toBe(true)
    expect(body).toContain('\n---\n\n# 整理' + label)
    expect(body).toContain(limit)
    expect(body).toContain('每一项明确确认')
    expect(body).toContain('同盘无覆盖复制')
    expect(body).not.toMatch(/https?:|test|secret-pass|家庭电影|ticket-only|private-film|target-only/)
  }
  expect(state.posts).toHaveLength(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})
