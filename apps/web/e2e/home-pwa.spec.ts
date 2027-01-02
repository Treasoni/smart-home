import { expect, test, type Page } from '@playwright/test'
import { ground } from '../src/plan'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const manifest = (page: Page) => page.locator('link[rel=manifest]')

async function family(page: Page, remote = false) {
  const session = {
    setup_required: false, box: true, remote,
    user: { id: '1', username: '家人测试', role: remote ? 'admin' : 'member', enabled: true, cinema: true },
  }
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    const json = path === '/api/auth/session' ? session
      : path === '/api/floor-plan' ? { revision: 0, levels: [{ ...ground, rooms: [] }] }
      : path === '/api/admin/session' ? { enabled: true, combined: true, home_admin: true, claimed: true }
      : path === '/api/cinema/libretv' ? { url: '' }
      : path === '/api/cinema/requests' ? { items: [] } : []
    return route.fulfill({ json })
  })
  await page.goto('/')
  await expect(button(page, '我的账号')).toBeVisible()
}

async function openInstall(page: Page) {
  await button(page, '我的账号').click()
  await button(page, '添加到主屏幕').click()
  return page.getByRole('dialog', { name: '添加到主屏幕' })
}

test('Home 图标从当前地址根路径独立启动，不带账号、认领码或其他参数', async ({ page }) => {
  // The browser can reload a hidden copy of the page for installation and
  // inspect it before the account UI or Service Worker has finished loading.
  await page.addInitScript(() => document.addEventListener('DOMContentLoaded', () => {
    document.documentElement.dataset.earlyManifest = document.querySelector('link[rel=manifest]')?.getAttribute('href') || ''
  }))
  await page.goto('/?source=qr#pair')
  await expect(page.locator('html')).toHaveAttribute('data-early-manifest', '/home.webmanifest')
  await expect(manifest(page)).toHaveAttribute('href', '/home.webmanifest')
  const app = await page.evaluate(async () => {
    const response = await fetch('/home.webmanifest')
    const data = await response.json()
    const sizes = []
    for (const url of [...data.icons.map((icon: {src: string}) => icon.src),
      document.querySelector<HTMLLinkElement>('link[rel=apple-touch-icon]')!.href]) {
      const image = new Image()
      image.src = url
      await image.decode()
      sizes.push([image.naturalWidth, image.naturalHeight])
    }
    const registration = await navigator.serviceWorker.ready
    return { data, sizes, scope: registration.scope, script: registration.active?.scriptURL }
  })
  expect(app.data).toMatchObject({ id: '/', name: 'Smart Home', short_name: 'Home', start_url: '/',
    scope: '/', display: 'standalone' })
  expect(app.sizes).toEqual([[192, 192], [512, 512], [180, 180]])
  expect(app.scope).toBe(new URL('/', page.url()).href)
  expect(app.script).toBe(new URL('/home-sw.js', page.url()).href)
})

for (const [platform, menu] of [['iPhone', '在 Safari'], ['Android', '在 Chrome']]) {
  test(platform + ' 窄屏家庭成员可手动添加图标，不需要管理员权限', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 568 })
    await page.addInitScript(value => Object.defineProperty(navigator, 'userAgent', { value }), platform)
    await family(page)
    const dialog = await openInstall(page)
    await expect(dialog).toContainText('本地入口')
    await expect(dialog).toContainText(menu)
    expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
    await button(page, '返回').click()
    await expect(button(page, '手机连接')).toHaveCount(0)
    await page.keyboard.press('Escape')
    await expect(button(page, '我的账号')).toBeFocused()
  })
}

test('主动点击才唤起安装，取消不重复使用旧请求，系统确认才显示安装成功', async ({ page }) => {
  await family(page, true)
  await expect(manifest(page)).toHaveCount(1)
  const offer = (outcome: 'dismissed' | 'accepted') => page.evaluate(value => {
    const event = Object.assign(new Event('beforeinstallprompt', { cancelable: true }), {
      prompt: () => { document.body.dataset.asked = value },
      userChoice: Promise.resolve({ outcome: value }),
    })
    return !window.dispatchEvent(event)
  }, outcome)
  expect(await offer('dismissed')).toBe(true)
  const panel = await openInstall(page)
  await expect(panel).toContainText('公网入口')
  expect(await page.locator('body').getAttribute('data-asked')).toBeNull()
  await button(page, '安装 Home').click()
  await expect(panel).toContainText('已取消')
  await expect(button(page, '安装 Home')).toHaveCount(0)
  expect(await offer('accepted')).toBe(true)
  await button(page, '安装 Home').click()
  await expect(panel).toContainText('已提交安装请求')
  await expect(panel).not.toContainText('已安装')
  await page.evaluate(() => window.dispatchEvent(new Event('appinstalled')))
  await expect(panel).toContainText('已安装')
})

test('从独立窗口打开后不再推荐安装', async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator, 'standalone', { value: true }))
  await family(page)
  await expect(page.getByRole('link', { name: '影视', exact: true })).toHaveAttribute('href', /:18622\/cinema#home$/)
  await button(page, '我的账号').click()
  await expect(button(page, '添加到主屏幕')).toHaveCount(0)
  await expect(button(page, '退出登录')).toBeVisible()
})

test('从桌面进入局域网影视后提供固定的中枢入口，忽略任意返回地址', async ({ page }) => {
  await page.route(/\/cinema\?next=.*/, async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos data-cinema-lan ') })
  })
  await page.route('**/api/**', route => route.fulfill({ json: {} }))
  await page.goto('/cinema?next=https://example.com/#home')
  await expect(page.getByRole('link', { name: '返回家庭中枢' })).toHaveAttribute('href', 'https://127.0.0.1:8443/')
  await expect(page.getByRole('link', { name: '影院设置' })).toHaveCount(0)
  expect(await page.evaluate(() => navigator.serviceWorker.getRegistrations().then(items => items.length))).toBe(0)
})

test('注册受阻时保留正常网页，不提示跳过证书错误', async ({ page }) => {
  await page.addInitScript(() => {
    navigator.serviceWorker.register = async () => { throw new DOMException('Failed', 'SecurityError') }
  })
  await family(page)
  const panel = await openInstall(page)
  await expect(panel).toContainText('受信任的 HTTPS')
  await expect(button(page, '安装 Home')).toHaveCount(0)
  await expect(manifest(page)).toHaveCount(0)
  await page.keyboard.press('Escape')
  await button(page, '房间').click()
  await expect(button(page, '房间')).toHaveAttribute('aria-current', 'page')
})

test('断连后重开只显示无数据的重连页，联网后重新检查会话', async ({ page, context }) => {
  await family(page)
  await expect(manifest(page)).toHaveCount(1)
  await page.evaluate(async () => { await navigator.serviceWorker.ready })
  await page.close()
  const home = await context.newPage()
  await home.route('**/api/auth/session', route => route.fulfill({ json: { setup_required: false, user: null } }))
  await context.setOffline(true)
  const offline = await home.goto('/')
  expect(offline?.fromServiceWorker()).toBe(true)
  expect(offline?.headers()['cache-control']).toBe('no-store')
  await expect(home.getByRole('heading', { name: '暂时连不上家庭中枢' })).toBeVisible()
  await expect(home.locator('body')).not.toContainText('家人测试')
  await expect(home.locator('input')).toHaveCount(0)
  await expect(home.getByRole('link', { name: '重新连接' })).toHaveAttribute('href', '/')
  expect(await home.evaluate(() => caches.keys())).toEqual([])
  await context.setOffline(false)
  await expect(home.getByRole('heading', { name: '欢迎回家' })).toBeVisible()
  await expect(button(home, '我的账号')).toHaveCount(0)
})

test('已打开首页但接口暂不可达时，恢复网络只重查登录状态', async ({ page }) => {
  let available = false
  const writes: string[] = []
  await page.route('**/api/**', route => {
    if (route.request().method() !== 'GET') writes.push(route.request().method())
    if (!available) return route.abort()
    return route.fulfill({ json: { setup_required: false, user: null } })
  })
  await page.goto('/')
  await expect(page.getByRole('alert')).toHaveText('无法连接本地服务')
  available = true
  await page.evaluate(() => window.dispatchEvent(new Event('online')))
  await expect(page.getByRole('heading', { name: '欢迎回家' })).toBeVisible()
  expect(writes).toEqual([])
})

test('设备报告外网离线时仍访问中枢，接口和服务端拒绝不被重连页替换', async ({ page, context }) => {
  await page.addInitScript(() => Object.defineProperty(navigator, 'onLine', { value: false }))
  await family(page)
  await expect(manifest(page)).toHaveCount(1)
  await page.evaluate(async () => { await navigator.serviceWorker.ready })
  const home = await page.reload()
  expect(home?.fromServiceWorker()).toBe(true)
  await expect(button(page, '我的账号')).toBeVisible()
  const response = page.waitForResponse('**/api/auth/session')
  await page.evaluate(() => fetch('/api/auth/session', { cache: 'no-store' }).then(r => r.json()))
  expect((await response).fromServiceWorker()).toBe(false)
  await context.route(page.url(), route => route.fulfill({
    status: 403, contentType: 'text/plain; charset=utf-8', body: '禁止访问',
  }))
  const denied = await page.reload()
  expect(denied?.status()).toBe(403)
  await expect(page.locator('body')).toContainText('禁止访问')
})

test('同域影视和设置在同一窗口往返，影视页面不发布 Home 安装入口', async ({ page, context }) => {
  await page.setViewportSize({ width: 320, height: 760 })
  await page.route(/\/wall\/(setup)?$/, async route => {
    const response = await route.fetch()
    const familyOnly = route.request().url().endsWith('/wall/')
    const attrs = familyOnly ? 'data-fnos data-cinema-lan' : 'data-fnos'
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html ' + attrs + ' ') })
  })
  await family(page, true)
  await expect(manifest(page)).toHaveCount(1)
  for (const name of ['影视', '影视墙设置']) {
    if (name === '影视墙设置') await button(page, '我的账号').click()
    await page.getByRole('link', { name, exact: true }).click()
    const back = page.getByRole('link', { name: '返回家庭中枢' })
    await expect(back).toBeVisible()
    await expect(manifest(page)).toHaveCount(0)
    expect(await back.evaluate(el => {
      const box = el.getBoundingClientRect()
      return box.width >= 44 && box.height >= 44 && box.left >= 0 && box.right <= innerWidth
    })).toBe(true)
    expect(await page.locator('header').evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
    await back.click()
    await expect(button(page, '我的账号')).toBeVisible()
    expect(context.pages()).toHaveLength(1)
  }
})

for (const name of ['影视', '影视墙设置']) {
  test('带着未保存的户型进入' + name + '，取消保留草稿，确认只问一次', async ({ page }) => {
    await page.route(/\/wall\/(setup)?$/, route => route.fulfill({
      contentType: 'text/html; charset=utf-8', body: '<h1>已进入影视</h1>',
    }))
    await family(page, true)
    await button(page, '户型设计').click()
    await button(page, '新增楼层').click()
    await button(page, '创建楼层').click()
    const draft = page.getByText('未保存', { exact: true })
    await expect(draft).toBeVisible()
    if (name === '影视墙设置') await button(page, '我的账号').click()
    const link = page.getByRole('link', { name, exact: true })
    let leave = false
    const prompts: string[] = []
    page.on('dialog', async dialog => {
      prompts.push(dialog.type())
      if (leave) await dialog.accept()
      else await dialog.dismiss()
    })
    await link.click()
    await expect(draft).toBeVisible()
    expect(prompts).toEqual(['confirm'])
    prompts.length = 0
    leave = true
    await link.click()
    await expect(page.getByRole('heading', { name: '已进入影视' })).toBeVisible()
    expect(prompts).toEqual(['confirm'])
  })
}
