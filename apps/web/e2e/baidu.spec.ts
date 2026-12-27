import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const host = 'auth.cinema.test'
const folder = '海边的夏天'
const image = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='

type Options = { managed?: boolean; resumable?: boolean; legacy?: boolean; pending?: boolean }

async function start(page: Page, options: Options = {}) {
  const calls: string[] = []
  const originalPassword = randomUUID()
  const cloud: Record<string, string> = options.legacy ? { baidu: '/原来的影片' } : {}
  let revision = 4
  let draft = ''
  let selected = ''
  let managed = options.managed ?? false
  let resumable = options.resumable ?? false
  // Never contact the real identity provider, even during the same-phone flow.
  await page.route('https://**', route => route.abort())
  await page.route('**/api/admin/**', route => {
    const req = route.request()
    const url = new URL(req.url())
    expect(url.search).toBe('')
    const action = url.pathname.split('/').at(-1)!
    if (action === 'session') return route.fulfill({ json: {
      enabled: true, claimed: true, authenticated: true, bundled: true,
    } })
    if (action === 'settings') return route.fulfill({ json: {
      cloud, revision, bundled: true, values: {}, secrets: [],
      baidu_connect: { available: true, host, managed, resumable },
    } })
    expect(req.method()).toBe('POST')
    expect(req.headers()['x-smart-home']).toBe('1')
    expect(req.headers()['content-type']).toBe('application/json')
    const body = req.postDataJSON()
    const { drive, id, method, path } = body
    calls.push(method ?? action)
    if (action === 'cancel') return route.fulfill({ json: { status: 'cancelled' } })
    expect(body.revision).toBe(revision)
    if (action === 'connect') {
      const extra = method === 'qr' ? drive === '115' ? ['client_id'] : ['client_id', 'client_secret'] :
        options.legacy && body.username ? ['username', 'password'] : []
      expect(Object.keys(body).sort()).toEqual(['drive', 'revision', 'method', ...extra].sort())
      if (options.legacy) {
        if (!body.username) return route.fulfill({ status: 428, json: { detail: '请验证原管理员' } })
        if (body.password !== originalPassword) return route.fulfill({ status: 422, json: { detail: '原密码不正确' } })
      }
      draft = randomUUID()
      if (method === 'resume' || method === 'builtin') return route.fulfill({ json: { id: draft, status: 'ready' } })
      return route.fulfill({ json: {
        id: draft, status: 'waiting', image, user_code: 'demo-CODE', interval: 1, expires_in: 60,
      } })
    }
    expect(id).toBe(draft)
    expect(Object.keys(body).every(key => ['drive', 'revision', 'id', 'path'].includes(key))).toBe(true)
    if (action === 'poll') {
      managed = !options.legacy
      resumable = true
      if (options.pending) return route.fulfill({ status: 503, json: { detail: '网盘尚未就绪，请重新加载设置' } })
      return route.fulfill({ json: { status: 'ready' } })
    }
    if (action === 'folders') {
      selected = path
      return route.fulfill({ json: {
        path, selectable: true, folders: path === '/' ? [folder, '纪录片'] : [], videos: 3,
      } })
    }
    if (action === 'publish') {
      expect(path).toBe(selected)
      cloud[drive] = path
      revision++
      return route.fulfill({ json: { message: '已共享所选目录，可在影院的「网盘」中打开影片' } })
    }
    return route.abort()
  })
  await page.goto('/setup')
  await button(page, '网盘直放').click()
  return { calls, cloud, originalPassword }
}

async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
}

test('百度快捷授权无需开发者凭据，手机可打开官方页，确认共享后立即观看且能退到网盘列表', async ({ page }) => {
  const { calls, cloud } = await start(page)
  await expect(button(page, '百度网盘')).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('input')).toHaveCount(0)
  await expect(page.getByText(host)).toBeVisible()
  await expect(page.getByText(/刷新你的百度授权令牌/)).toBeVisible()
  for (const width of [1280, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 820 })
    await fits(page)
    if (width !== 768) await page.screenshot({ path: 'test-results/baidu-' + width + '.png', fullPage: true })
  }
  await button(page, '生成授权二维码').click()
  await expect(page.getByAltText('百度网盘授权二维码')).toBeVisible()
  const official = page.getByRole('link', { name: '打开百度授权页' })
  await expect(official).toHaveAttribute('href', 'https://openapi.baidu.com/device')
  await expect(official).toHaveAttribute('target', '_blank')
  await expect(official).toHaveAttribute('rel', 'noreferrer')
  await expect(page.getByText('demo-CODE', { exact: true })).toBeVisible()
  await fits(page)
  await button(page, '共享整个百度网盘').click()
  await expect(page.getByRole('alertdialog')).toContainText('确认共享整个百度网盘？')
  await button(page, '取消').click()
  expect(cloud).toEqual({})
  await expect(button(page, '共享此文件夹')).toHaveCount(0)
  await button(page, folder).click()
  await expect(page.getByText('/' + folder, { exact: true })).toBeVisible()
  expect(calls).toEqual(['unified', 'poll', 'folders', 'folders'])
  expect(cloud).toEqual({})
  await button(page, '共享此文件夹').click()
  await expect(page.getByRole('alertdialog')).toContainText('/' + folder)
  await button(page, '确认共享').click()
  const now = page.getByRole('link', { name: '立即观看' })
  await expect(now).toHaveAttribute('href', '/cinema?section=cloud&drive=baidu')
  await fits(page)
  await page.screenshot({ path: 'test-results/baidu-published.png' })
  expect(cloud).toEqual({ baidu: '/' + folder })
  await page.route('**/api/cinema/cloud', route => route.fulfill({ json: { drives: ['115', 'baidu'] } }))
  await page.route('**/api/cinema/cloud/list', route => {
    expect(route.request().postDataJSON()).toEqual({ drive: 'baidu' })
    return route.fulfill({ json: { items: [{ kind: 'video', name: '家里的电影.mp4', id: 'x'.repeat(32) }] } })
  })
  await now.click()
  await expect(button(page, '播放 家里的电影.mp4')).toBeVisible()
  await button(page, '返回上一级').click()
  await expect(button(page, '115 网盘')).toBeVisible()
  await expect(page).toHaveURL(/\/cinema\?section=cloud$/)
})

for (const resumable of [true, false]) {
  test((resumable ? '重新选目录' : '扫码') + '时遇到已有 OpenList 仅验证原账号，不覆盖旧目录', async ({ page }) => {
    const { calls, cloud, originalPassword } = await start(page, { legacy: true, resumable })
    const submit = button(page, resumable ? '选择共享文件夹' : '生成授权二维码')
    await expect(page.locator('input')).toHaveCount(0)
    await submit.click()
    await expect(page.getByText('请验证原 OpenList 账号')).toBeVisible()
    await expect(field(page, 'OpenList 管理员')).toHaveValue('')
    await field(page, 'OpenList 管理员').fill('owner')
    await field(page, 'OpenList 管理密码').fill(randomUUID())
    await submit.click()
    await expect(page.getByRole('alert')).toContainText('原密码不正确')
    await expect(field(page, 'OpenList 管理密码')).toHaveValue('')
    await field(page, 'OpenList 管理密码').fill(originalPassword)
    await submit.click()
    await expect(button(page, folder)).toBeVisible()
    expect(calls.includes('poll')).toBe(!resumable)
    expect(calls[0]).toBe(resumable ? 'resume' : 'unified')
    await button(page, '重新选择连接方式').click()
    await expect(page.locator('input')).toHaveCount(0)
    expect(cloud).toEqual({ baidu: '/原来的影片' })
    expect(calls).not.toContain('publish')
  })
}

test('统一扫码取消和过期后可重试，已授权时支持免扫码重新选择', async ({ page }) => {
  const { calls } = await start(page, { resumable: true, managed: true })
  await button(page, '重新扫码授权').click()
  await button(page, '生成授权二维码').click()
  await button(page, '取消扫码').click()
  await expect.poll(() => calls.includes('cancel')).toBe(true)
  await page.route('**/api/admin/cloud/poll', route => route.fulfill({
    status: 410, json: { detail: '二维码已过期，请重新生成。' },
  }), { times: 1 })
  await button(page, '生成授权二维码').click()
  await expect(page.getByRole('alert')).toContainText('二维码已过期')
  await expect(page.getByText('demo-CODE')).toHaveCount(0)
  await button(page, '使用已有授权').click()
  await button(page, '选择共享文件夹').click()
  await expect(button(page, folder)).toBeVisible()
  expect(calls).toContain('resume')
  expect(calls).not.toContain('publish')
})

test('高级选项保留 WebDAV 与自备应用，托管 OpenList 的百度、115 和夸克都免填管理员密码', async ({ page }) => {
  const { calls } = await start(page, { managed: true })
  await button(page, '高级选项').click()
  await button(page, '已有 WebDAV').click()
  await expect(field(page, 'WebDAV 根地址')).toBeVisible()
  await expect(field(page, 'WebDAV 密码')).toBeVisible()
  await button(page, '使用自有百度应用').click()
  await expect(field(page, 'OpenList 管理密码')).toHaveCount(0)
  await field(page, '百度应用 API Key').fill('test-only')
  await field(page, '百度应用 Secret Key').fill(randomUUID())
  await button(page, '生成授权二维码').click()
  await button(page, '取消扫码').click()
  await button(page, '返回百度快捷连接').click()
  await expect(page.locator('input')).toHaveCount(0)
  await button(page, '115 网盘').click()
  await expect(page.locator('input')).toHaveCount(1)
  await field(page, '115 应用 ID').fill('123456')
  await button(page, '生成授权二维码').click()
  await button(page, '取消扫码').click()
  await button(page, '夸克网盘').click()
  await expect(page.locator('input')).toHaveCount(0)
  await button(page, '浏览文件夹').click()
  await expect(button(page, folder)).toBeVisible()
  expect(calls.filter(action => action === 'qr')).toHaveLength(2)
  expect(calls).toContain('builtin')
})

test('未共享或未知的网盘链接只显示网盘列表', async ({ page }) => {
  let requested = false
  await page.route('**/api/cinema/cloud', route => route.fulfill({ json: { drives: ['115'] } }))
  await page.route('**/api/cinema/cloud/list', route => { requested = true; return route.abort() })
  for (const drive of ['baidu', 'unknown']) {
    await page.goto('/cinema?section=cloud&drive=' + drive)
    await expect(button(page, '115 网盘')).toBeVisible()
    await expect(page).toHaveURL(/\/cinema\?section=cloud$/)
  }
  expect(requested).toBe(false)
})

test('百度已授权但网盘挂载暂未就绪，刷新后直接选择文件夹，无需重复扫码', async ({ page }) => {
  const { calls } = await start(page, { pending: true })
  await button(page, '生成授权二维码').click()
  await expect(page.getByRole('alert')).toContainText('尚未就绪')
  await expect(button(page, '生成授权二维码')).toBeDisabled()
  await button(page, '重新加载设置').click()
  await button(page, '选择共享文件夹').click()
  await expect(button(page, folder)).toBeVisible()
  expect(calls.filter(value => ['unified', 'resume'].includes(value))).toEqual(['unified', 'resume'])
})
