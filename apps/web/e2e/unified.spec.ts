import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'

type Drive = '115' | 'quark'
type Options = {
  enabled: Drive[]; legacy?: boolean; pending?: boolean; expired?: boolean; verify?: string; local?: boolean
}
const names = { '115': '115 网盘', quark: '夸克网盘' }
const host = 'confirm.partner.test'
const service = 'token.partner.test'
const verify = 'https://' + host + '/device'
const folder = '家庭影院'
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
// Only a local pixel is needed to exercise the QR rendering and removal.
const image = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='

async function setup(page: Page, options: Options) {
  const cloud: Record<string, string> = {}
  const authorized = new Set<Drive>()
  const calls: string[] = []
  const challenges = new Map<string, Drive>()
  let pending = options.pending
  let expired = options.expired
  let revision = 1
  await page.route('https://**', route => route.abort())
  await page.route('**/api/admin/**', route => {
    const request = route.request()
    const url = new URL(request.url())
    expect(url.search).toBe('')
    const action = url.pathname.split('/').at(-1)!
    if (action === 'session') return route.fulfill({ json: {
      enabled: true, claimed: true, authenticated: true, bundled: true,
    } })
    if (action === 'settings') {
      const managed = !options.legacy && authorized.size > 0
      return route.fulfill({ json: {
        cloud, revision, bundled: true, values: {}, secrets: [],
        baidu_connect: { available: false, host: '', resumable: false, managed },
        drive_connect: Object.fromEntries(options.enabled.map(type => [type, {
          available: true, managed, resumable: authorized.has(type),
          ...(type === '115' ? { host: '115.com' } : options.local
            ? { local: true, host: 'pan.quark.cn' } : { host, service_host: service }),
        }])),
      } })
    }
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-smart-home']).toBe('1')
    expect(request.headers()['content-type']).toBe('application/json')
    const body = request.postDataJSON()
    const { drive, id, path, method } = body
    calls.push(drive + '/' + (method ?? action))
    expect(options.enabled).toContain(drive)
    if (action === 'connect') {
      expect(body.revision).toBe(revision)
      const extra = options.legacy && body.username ? ['username', 'password'] : []
      if (drive === 'quark' && options.local && method === 'unified') {
        expect(body.local_consent).toBe(true)
        extra.push('local_consent')
      }
      expect(Object.keys(body).sort()).toEqual(['drive', 'method', 'revision', ...extra].sort())
      if (options.legacy && !body.password) {
        return route.fulfill({ status: 428, json: { detail: '使用原管理员验证' } })
      }
      const draft = randomUUID()
      challenges.set(draft, drive)
      if (method === 'resume') {
        expect(authorized.has(drive)).toBe(true)
        return route.fulfill({ json: { id: draft, status: 'ready' } })
      }
      expect(method).toBe('unified')
      const partner = drive === 'quark' && (!options.local || options.verify)
        ? { user_code: 'mock-CODE', verification_uri: options.verify ?? verify } : {}
      return route.fulfill({ json: { id: draft, status: 'waiting', interval: 1, expires_in: 60, image, ...partner } })
    }
    expect(Object.keys(body).every(key => ['revision', 'drive', 'id', 'path'].includes(key))).toBe(true)
    expect(challenges.get(id)).toBe(drive)
    if (action === 'cancel') return route.fulfill({ json: { status: 'cancelled' } })
    if (action === 'poll') {
      if (expired) {
        expired = false
        return route.fulfill({ status: 410, json: { detail: '二维码已过期' } })
      }
      authorized.add(drive)
      if (pending) {
        pending = false
        return route.fulfill({ status: 503, json: { detail: '网盘尚未就绪' } })
      }
      return route.fulfill({ json: { status: 'ready' } })
    }
    if (action === 'folders') return route.fulfill({ json: {
      path, selectable: true, folders: path === '/' ? [folder, '电视剧'] : [], videos: 2,
    } })
    if (action === 'publish') {
      cloud[drive] = path
      revision++
      return route.fulfill({ json: { message: '已共享所选目录' } })
    }
    return route.abort()
  })
  await page.goto('/setup')
  await button(page, '网盘直放').click()
  return { calls, cloud }
}

async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
}

for (const [drive, local] of [['115', false], ['quark', false], ['quark', true]] as const) {
  const title = names[drive] + (local ? '本机登录' : '')
  test(title + ' 快捷扫码、选择目录、确认共享和立即观看', async ({ page }) => {
    const { cloud, calls } = await setup(page, { enabled: [drive], local })
    await expect(button(page, names[drive])).toHaveAttribute('aria-pressed', 'true')
    await expect(page.locator('input:not([type=checkbox])')).toHaveCount(0)
    await expect(page.getByText(drive === '115' ? '115.com' : local ? 'pan.quark.cn' : host)).toBeVisible()
    if (local) {
      await expect(page.getByText(/可能访问整个网盘/)).toBeVisible()
      await expect(page.getByText(/合作服务|验证页面/)).toHaveCount(0)
      await expect(button(page, '生成授权二维码')).toBeDisabled()
      expect(calls).toEqual([])
      await page.getByRole('checkbox', { name: /已获准使用夸克本机登录/ }).check()
    } else if (drive === 'quark') {
      await expect(page.getByText(service)).toBeVisible()
      await expect(page.getByText(/已获许可的夸克合作服务/)).toBeVisible()
    }
    for (const width of [1280, 768, 390, 320]) {
      await page.setViewportSize({ width, height: width === 320 ? 1040 : 844 })
      await fits(page)
      if (width === 320 || width === 1280) {
        await page.screenshot({ path: 'test-results/unified-' + drive + (local ? '-local' : '') + '-' + width + '.png' })
      }
    }
    await page.setViewportSize({ width: 320, height: 740 })
    await button(page, '生成授权二维码').click()
    await expect(page.getByAltText(names[drive] + '授权二维码')).toBeVisible()
    if (local) {
      await expect(page.getByText(/请用夸克 App 扫码/)).toBeVisible()
      await expect(page.locator('.scan-area a')).toHaveCount(0)
      await expect(page.getByText(/合作服务|确认码/)).toHaveCount(0)
    } else if (drive === '115') {
      await expect(page.getByText(/请用 115 App 扫码/)).toBeVisible()
      await expect(page.getByText(/在这台手机上授权/)).toHaveCount(0)
    } else {
      const link = page.getByRole('link', { name: '打开夸克验证页' })
      await expect(link).toHaveAttribute('href', verify)
      await expect(link).toHaveAttribute('rel', 'noreferrer')
      await expect(link).toHaveAttribute('target', '_blank')
      await expect(page.getByText('mock-CODE')).toBeVisible()
    }
    await fits(page)
    await button(page, '共享整个' + names[drive]).click()
    await expect(page.getByRole('alertdialog')).toContainText('确认共享整个' + names[drive])
    await button(page, '取消').click()
    await button(page, folder).click()
    expect(cloud).toEqual({})
    await button(page, '共享此文件夹').click()
    await expect(page.getByRole('alertdialog')).toContainText('/' + folder)
    await button(page, '确认共享').click()
    await expect(page.getByRole('link', { name: '立即观看' })).toHaveAttribute('href', '/cinema?section=cloud&drive=' + drive)
    expect(cloud).toEqual({ [drive]: '/' + folder })
    expect(calls).toEqual(['unified', 'poll', 'folders', 'folders', 'publish'].map(action => drive + '/' + action))
    await button(page, '网盘直放').click()
    await expect(page.getByRole('checkbox')).toHaveCount(0)
    await button(page, '选择共享文件夹').click()
    await expect(button(page, folder)).toBeVisible()
    expect(calls.slice(-2)).toEqual([drive + '/resume', drive + '/folders'])
    if (local) {
      await button(page, '重新选择连接方式').click()
      await button(page, '重新扫码授权').click()
      await expect(page.getByRole('checkbox')).not.toBeChecked()
      await expect(button(page, '生成授权二维码')).toBeDisabled()
    }
  })
}

test('夸克本机扫码取消或过期后重新确认，拒绝混入外部授权链接', async ({ page }) => {
  const options = { enabled: ['quark'] as Drive[], local: true, expired: true, verify: '' }
  const { calls, cloud } = await setup(page, options)
  const consent = page.getByRole('checkbox')
  const submit = button(page, '生成授权二维码')
  const image = page.getByAltText('夸克网盘授权二维码')
  await consent.check()
  await submit.click()
  await button(page, '取消扫码').click()
  await expect.poll(() => calls).toContain('quark/cancel')
  await expect(image).toHaveCount(0)
  await expect(consent).not.toBeChecked()
  await consent.check()
  await submit.click()
  await expect(page.getByRole('alert')).toContainText('二维码已过期')
  await expect(submit).toBeDisabled()
  await expect(image).toHaveCount(0)
  options.verify = 'https://pan.quark.cn/device'
  await consent.check()
  await submit.click()
  await expect(page.getByRole('alert')).toContainText('请重新生成')
  await expect(image).toHaveCount(0)
  await expect(page.getByRole('link', { name: '打开夸克验证页' })).toHaveCount(0)
  expect(calls.filter(call => call === 'quark/poll')).toHaveLength(1)
  expect(cloud).toEqual({})
  options.verify = ''
  await consent.check()
  await submit.click()
  await expect(button(page, folder)).toBeVisible()
})

test('未启用快捷服务时保留原有 115 应用和夸克挂载路径', async ({ page }) => {
  const { calls } = await setup(page, { enabled: [] })
  await expect(page.getByLabel('115 应用 ID', { exact: true })).toBeVisible()
  await expect(page.getByLabel('OpenList 管理密码', { exact: true })).toBeVisible()
  await button(page, '夸克网盘').click()
  await expect(button(page, '生成授权二维码')).toHaveCount(0)
  await expect(button(page, '内置 OpenList 已挂载')).toBeVisible()
  await expect(button(page, '已有 WebDAV')).toBeVisible()
  expect(calls).toEqual([])
})

test('切盘取消旧授权，另一盘挂载未就绪时刷新后继续原盘，不会重扫或误共享', async ({ page }) => {
  const { calls, cloud } = await setup(page, { enabled: ['115', 'quark'], pending: true })
  await button(page, '115 网盘').click()
  await button(page, '生成授权二维码').click()
  await expect(page.getByAltText('115 网盘授权二维码')).toBeVisible()
  await button(page, '夸克网盘').click()
  await expect.poll(() => calls).toContain('115/cancel')
  await expect(page.getByRole('img')).toHaveCount(0)
  await button(page, '生成授权二维码').click()
  await expect(page.getByRole('alert')).toContainText('尚未就绪')
  await button(page, '重新加载设置').click()
  await expect(button(page, '夸克网盘')).toHaveAttribute('aria-pressed', 'true')
  await button(page, '选择共享文件夹').click()
  await expect(button(page, folder)).toBeVisible()
  expect(calls.filter(call => call.endsWith('/unified'))).toEqual(['115/unified', 'quark/unified'])
  expect(calls).toContain('quark/resume')
  expect(cloud).toEqual({})
})

test('原 OpenList 管理员按需验证，115 过期后重新扫码时不复用原密码', async ({ page }) => {
  const { calls } = await setup(page, { enabled: ['115'], legacy: true, expired: true })
  for (let attempt = 0; attempt < 2; attempt++) {
    await button(page, '生成授权二维码').click()
    await expect(page.getByText('请验证原 OpenList 账号')).toBeVisible()
    const password = page.getByLabel('OpenList 管理密码', { exact: true })
    await expect(password).toHaveValue('')
    await page.getByLabel('OpenList 管理员', { exact: true }).fill('owner')
    await password.fill(randomUUID())
    await button(page, '生成授权二维码').click()
    if (!attempt) await expect(page.getByRole('alert')).toContainText('二维码已过期')
  }
  await expect(button(page, folder)).toBeVisible()
  expect(calls.filter(action => action === '115/poll')).toHaveLength(2)
  expect(calls).not.toContain('115/publish')
})

test('夸克验证页只接受已配置的 HTTPS 站点', async ({ page }) => {
  const options = { enabled: ['quark'] as Drive[], verify: '' }
  const { calls } = await setup(page, options)
  const invalid = ['http://' + host, 'https://' + host + '.other.test', 'https://test@' + host]
  for (const [index, url] of invalid.entries()) {
    options.verify = url
    await button(page, '生成授权二维码').click()
    await expect.poll(() => calls.filter(call => call === 'quark/cancel').length).toBe(index + 1)
    await expect(page.getByRole('alert')).toContainText('安全地址不符')
    await expect(page.getByRole('link', { name: '打开夸克验证页' })).toHaveCount(0)
    await expect(page.getByRole('img')).toHaveCount(0)
  }
  expect(calls).not.toContain('quark/poll')
})
