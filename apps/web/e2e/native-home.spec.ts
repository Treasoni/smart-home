import { expect, test } from '@playwright/test'
import { ground } from '../src/plan'

for (const platform of ['Android', 'iOS']) {
  test.describe('Home 轻量端 ' + platform, () => {
    test.use({ userAgent: 'SmartHomeLink/1 ' + platform, viewport: { width: 360, height: 720 } })
    test('不重复安装 PWA，受信任的窗口只保留家庭入口', async ({ page }) => {
      await page.route('**/api/**', async route => {
        const path = new URL(route.request().url()).pathname
        if (path === '/api/auth/session') {
          return route.fulfill({ json: {
            setup_required: false, box: true,
            user: { id: '1', username: '家人', role: 'member', enabled: true, cinema: true },
          } })
        }
        if (path === '/api/floor-plan') return route.fulfill({ json: { revision: 0, levels: [{ ...ground, rooms: [] }] } })
        return route.fulfill({ json: [] })
      })
      await page.goto('/')
      await page.getByRole('button', { name: '我的账号' }).click()
      await expect(page.getByRole('button', { name: '添加到主屏幕' })).toHaveCount(0)
      await expect(page.getByRole('button', { name: '连接手机和平板' })).toHaveCount(0)
      await expect(page.locator('a[href*=":18622"]')).toHaveCount(0)
      expect(await page.evaluate(() => navigator.serviceWorker.getRegistrations().then(items => items.length))).toBe(0)
    })
  })
}

test.describe('Android 固定来源请求', () => {
  test.use({ userAgent: 'SmartHomeLink/1 Android' })
  test('传输端口超时不降级到浏览器登录，不重发已经取消的写入', async ({ page }) => {
    const writes: string[] = []
    await page.route('**/api/**', async route => {
      if (route.request().method() !== 'GET') writes.push(route.request().url())
      return route.fulfill({ json: { setup_required: false, user: null, box: true } })
    })
    await page.goto('/')
    await page.getByLabel('用户名', { exact: true }).fill('family')
    await page.getByLabel('密码', { exact: true }).fill('test-home-code')
    await page.getByRole('button', { name: /登录/ }).click()
    await page.evaluate(() => window.dispatchEvent(new Event('offline')))
    await expect(page.getByText(/无法连接本地服务/)).toBeVisible()
    const requests = await page.evaluate(async () => {
      const channel = new MessageChannel()
      let count = 0
      channel.port1.onmessage = () => { count++ }
      window.dispatchEvent(new MessageEvent('message', { data: 'home-lan-v1', ports: [channel.port2] }))
      window.dispatchEvent(new Event('online'))
      await new Promise(resolve => setTimeout(resolve, 100))
      return count
    })
    expect(requests).toBe(0)
    expect(writes).toEqual([])
  })
})

// The HTML can arrive on the old address even when a later script cannot.
// Test both the entry itself and the lazy import, in dev and built previews.
for (const [name, script, automatic] of [
  ['入口', /\/(?:src\/entry\.ts|assets\/index-[\w-]+\.js)(?:\?.*)?$/, true],
  ['首页', /\/(?:src\/main\.tsx|assets\/main-[\w-]+\.js)(?:\?.*)?$/, false],
] as const) {
  test(name + '脚本加载中断后可以重新打开，已输入的内容不因重连丢失', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 620 })
    if (automatic) await page.addInitScript(() =>
      Object.defineProperty(navigator, 'userAgent', { value: 'SmartHomeLink/1 Android' }))
    let blocked = 0
    let available = false
    const writes: string[] = []
    await page.route(script, route => {
      if (available) return route.continue()
      blocked++
      return route.abort('internetdisconnected')
    })
    await page.route('**/api/**', route => {
      if (route.request().method() !== 'GET') writes.push(route.request().method())
      return route.fulfill({ json: { setup_required: false, user: null, box: true } })
    })
    await page.goto('/')
    await expect.poll(() => blocked).toBeGreaterThan(0)
    const retry = page.getByRole('link', { name: '重新连接' })
    await expect(retry).toBeVisible()
    await expect(retry).toHaveAttribute('href', '/')
    await expect(page.locator('input')).toHaveCount(0)
    available = true
    if (automatic) await page.evaluate(() => window.dispatchEvent(new Event('online')))
    else await retry.click()
    const input = page.getByLabel('用户名', { exact: true })
    await input.fill('family')
    await page.evaluate(() => window.dispatchEvent(new Event('online')))
    await expect(input).toHaveValue('family')
    await expect(retry).toHaveCount(0)
    expect(writes).toEqual([])
  })
}

test('换址恢复早于旧会话请求超时，晚到的失败不能覆盖新结果', async ({ page }) => {
  let restored = false
  let blocked = 0
  const writes: string[] = []
  let release!: () => void
  const hold = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/**', async route => {
    if (route.request().method() !== 'GET') writes.push(route.request().method())
    if (!restored) {
      blocked++
      await hold
      return route.abort('timedout')
    }
    return route.fulfill({ json: { setup_required: false, user: null, box: true } })
  })
  await page.goto('/')
  await expect.poll(() => blocked).toBeGreaterThan(0)
  await expect(page.getByText('正在连接本地服务…')).toBeVisible()
  restored = true
  try {
    await page.evaluate(() => window.dispatchEvent(new Event('online')))
    await expect(page.getByRole('heading', { name: '欢迎回家' })).toBeVisible()
  } finally {
    release()
  }
  await page.waitForLoadState('networkidle')
  await expect(page.getByRole('heading', { name: '欢迎回家' })).toBeVisible()
  await expect(page.getByText('无法连接本地服务')).toHaveCount(0)
  expect(writes).toEqual([])
})
