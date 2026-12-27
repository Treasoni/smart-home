// Optional T-27 browser probe. Credentials are supplied only by the disposable Compose fixture.
import { execFileSync } from 'node:child_process'
import { once } from 'node:events'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { createServer } from 'node:http'
import { connect, isIPv4 } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { firefox, expect } from '../apps/web/node_modules/@playwright/test/index.mjs'

// Tunnel only the fixture authority to its loopback publication. Firefox, not the relay,
// performs TLS and verifies both the CA and the private address in the certificate.
async function tunnel(ip, port) {
  const local = '127.0.0.1'
  const sockets = new Set()
  const server = createServer((_, response) => response.writeHead(403).end())
  server.on('connection', socket => {
    sockets.add(socket)
    socket.on('error', () => socket.destroy())
    socket.on('close', () => sockets.delete(socket))
  })
  server.on('connect', (request, client, head) => {
    if (request.url !== ip + ':' + port) {
      client.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n')
      return
    }
    const target = connect(port, local, () => {
      client.write('HTTP/1.1 200 Connection Established\r\n\r\n')
      if (head.length) target.write(head)
      client.pipe(target).pipe(client)
    })
    target.on('error', () => client.destroy())
    target.on('close', () => client.destroy())
    client.on('close', () => target.destroy())
  })
  server.listen(0, local)
  await once(server, 'listening')
  return {
    proxy: { server: 'http://' + local + ':' + server.address().port },
    close() {
      server.close()
      for (const socket of sockets) socket.destroy()
    },
  }
}

const button = (page, name) => page.getByRole('button', { name, exact: true })
let stage = '读取临时配置'

async function run() {
  const { ip, port, caFile, reader, roomName, lampName } = JSON.parse(readFileSync(0, 'utf8'))
  if (!isIPv4(ip) || !/^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(ip) ||
      !Number.isInteger(port) || port < 1 || port > 65535 || port === 443) throw new Error()
  const origin = 'https://' + ip + ':' + port
  const relay = await tunnel(ip, port)
  const profiles = []
  const contexts = []
  const writes = []
  const roundTrips = []

  async function login(width, height) {
    stage = width + ' 初始化 Firefox 临时信任库'
    const profile = mkdtempSync(join(tmpdir(), 'smart-home-lan-'))
    profiles.push(profile)
    const db = 'sql:' + profile
    execFileSync('certutil', ['-N', '-d', db, '--empty-password'], { stdio: 'pipe' })
    execFileSync('certutil', ['-A', '-d', db, '-t', 'C,,', '-n', 'T27 fixture', '-i', caFile], { stdio: 'pipe' })
    stage = width + ' 启动 Firefox'
    const context = await firefox.launchPersistentContext(profile, {
      headless: true, hasTouch: true, viewport: { width, height }, reducedMotion: 'reduce', proxy: relay.proxy,
      firefoxUserPrefs: {
        'network.proxy.no_proxies_on': '', 'network.proxy.failover_direct': false,
        'browser.formfill.enable': false, 'signon.rememberSignons': false, 'browser.privatebrowsing.autostart': true,
      },
    })
    contexts.push(context)
    context.setDefaultTimeout(15000)
    await context.route('**/*', route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort())
    const page = context.pages()[0] ?? await context.newPage()
    const lamp = page.getByRole('switch', { name: lampName, exact: true })
    const pin = page.locator('.fp-lamp-pin').and(button(page, '切换' + roomName + '的落地灯1'))
    page.on('request', request => {
      if (request.method() === 'POST' && request.url().endsWith('/control')) writes.push(request.postDataJSON().state)
    })
    page.on('requestfinished', request => {
      if (request.method() === 'POST' && request.url().endsWith('/control')) {
        roundTrips.push({ width, milliseconds: request.timing().responseEnd })
      }
    })
    stage = width + ' 验证 HTTPS 连接'
    await page.goto(origin)
    expect(await page.evaluate(() => window.isSecureContext && location.protocol === 'https:')).toBe(true)
    stage = width + ' 登录'
    await page.getByLabel('用户名', { exact: true }).fill(reader.username)
    await page.getByLabel('密码', { exact: true }).fill(reader.password)
    await button(page, '登录').tap()
    await expect(lamp).toBeChecked({ timeout: 15000 })
    const session = (await context.cookies(origin + '/api/auth/session')).find(c => c.name === 'smart_home_session')
    expect(session?.secure && session.httpOnly && session.sameSite === 'Strict').toBe(true)
    stage = width + ' 刷新会话与视图'
    await page.reload()
    await expect(lamp).toBeChecked({ timeout: 15000 })
    await expect(pin).toHaveAttribute('data-state', 'on', { timeout: 15000 })
    await expect(pin).toBeInViewport({ ratio: 1 })
    await expect(lamp).toBeInViewport({ ratio: 1 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    return { page, lamp, pin }
  }

  async function logout({ page }) {
    await button(page, '我的账号').tap()
    await button(page, '退出登录').tap()
    await expect(button(page, '登录')).toBeVisible()
    await page.reload()
    await expect(button(page, '登录')).toBeVisible()
    await expect(page.getByRole('switch')).toHaveCount(0)
  }

  try {
    const phone = await login(390, 844)
    const tablet = await login(1180, 820)
    stage = '手机轻点灯具标签关灯与平板同步'
    await phone.pin.tap()
    for (const { lamp, pin } of [phone, tablet]) {
      await expect(pin).toHaveAttribute('data-state', 'linked', { timeout: 12000 })
      await expect(lamp).not.toBeChecked()
    }
    stage = '手机退出与平板会话隔离'
    await logout(phone)
    await tablet.page.reload()
    await expect(tablet.pin).toHaveAttribute('data-state', 'linked', { timeout: 15000 })
    stage = '平板面板开灯'
    await tablet.lamp.tap()
    await expect(tablet.pin).toHaveAttribute('data-state', 'on', { timeout: 12000 })
    await expect(tablet.lamp).toBeChecked()
    stage = '平板退出与写入计数'
    await logout(tablet)
    expect(writes).toEqual(['off', 'on'])
    console.log('模拟单灯 HTTPS POST 耗时（含 TLS 传输，不含实灯动作）', roundTrips)
    console.log('Firefox 双触控视口 HTTPS 登录、刷新、灯控、同步及独立退出通过。')
  } finally {
    await Promise.allSettled(contexts.map(context => context.close()))
    relay.close()
    for (const profile of profiles) rmSync(profile, { recursive: true, force: true, maxRetries: 3 })
  }
}

// Browser exceptions may contain form values. Keep diagnostics limited to the current step.
run().catch(() => {
  console.error('Firefox 局域网验收失败，步骤为' + stage + '。')
  process.exitCode = 1
})
