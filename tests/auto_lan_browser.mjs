// Called by auto_lan_smoke.py --browser. Chrome sees the public IP:port and
// the gateway's real certificate. Only the transport is redirected to loopback.
import assert from 'node:assert/strict'
import { randomUUID, X509Certificate } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { createRequire } from 'node:module'
import { connect } from 'node:net'
import { connect as tlsConnect } from 'node:tls'

const { chromium, expect } = createRequire(new URL('../apps/web/package.json', import.meta.url))('@playwright/test')
const { hosts, routes, certificate } = JSON.parse(readFileSync(0, 'utf8'))
const pin = new X509Certificate(certificate).fingerprint256
const targets = new Map(hosts.flatMap(host => Object.entries(routes).map(([port, local]) => [host + ':' + port, local])))
const proxy = createServer((req, res) => res.writeHead(403).end())
proxy.on('connect', (req, client, head) => {
  const port = targets.get(req.url)
  if (!port) return client.destroy()
  const upstream = connect(port, '127.0.0.1', () => {
    client.write('HTTP/1.1 200 Connection established\r\n\r\n')
    if (head.length) upstream.write(head)
    upstream.pipe(client).pipe(upstream)
  })
  client.on('error', () => upstream.destroy())
  upstream.on('error', () => client.destroy())
  client.on('close', () => upstream.destroy())
})
await new Promise(resolve => proxy.listen(0, '127.0.0.1', resolve))
let browser
try {
  browser = await chromium.launch({
    channel: process.env.BROWSER_CHANNEL || 'chrome',
    proxy: { server: 'http://127.0.0.1:' + proxy.address().port },
  })
  const page = await browser.newPage({ viewport: { width: 390, height: 810 } })
  page.setDefaultTimeout(10000)
  const field = name => page.getByLabel(name, { exact: true })
  const button = name => page.getByRole('button', { name, exact: true })
  const link = name => page.getByRole('link', { name, exact: true })
  let warnings = 0
  async function open(url) {
    const port = targets.get(new URL(url).host)
    assert(port)
    // Authenticate this endpoint using the fingerprint from the test volume.
    await new Promise((resolve, reject) => {
      const socket = tlsConnect({ host: '127.0.0.1', port, ca: certificate, checkServerIdentity(_, cert) {
        if (cert.fingerprint256 !== pin) return new Error('Unexpected LAN certificate')
      } }, () => { socket.end(); resolve() })
      socket.on('error', reject)
    })
    try {
      const result = await page.goto(url)
      assert.equal(result.status(), 200)
    } catch (error) {
      if (!error.message.includes('net::ERR_CERT_')) throw error
      await page.locator('#details-button').click()
      await page.locator('#proceed-link').click()
      await page.waitForURL(url)
      warnings++
    }
  }
  const account = 'test' + randomUUID().slice(0, 8)
  const password = randomUUID()
  const cinema = randomUUID()
  for (const [index, host] of hosts.entries()) {
    const base = 'https://' + host
    const started = performance.now()
    await open(base + ':8443/')
    await field('用户名').fill(account)
    await field('密码').fill(password)
    if (!index) await field('确认密码').fill(password)
    else await expect(field('确认密码')).toHaveCount(0)
    await button(index ? '登录' : '创建并进入').click()
    const watch = base + ':18622/cinema'
    await expect(link('影视')).toHaveAttribute('href', watch)
    await button('我的账号').click()
    const setup = base + ':18621/setup'
    await expect(link('影视墙设置')).toHaveAttribute('href', setup)
    await open(setup)
    await field('管理员密码').fill(cinema)
    if (!index) await field('确认管理员密码').fill(cinema)
    await button(index ? '登录' : '创建管理员').click()
    await expect(link('打开影视墙')).toBeVisible()
    await open(watch)
    await expect(page.locator('html[data-cinema-lan] #root > *').first()).toBeVisible()
    console.log('Chrome', browser.version(), index ? 'new IP login' : 'fresh registration', 'and both cinema pages passed in', Math.round(performance.now() - started), 'ms')
  }
  assert(warnings >= hosts.length, 'Expected self-signed certificate warnings on both IPs')
  console.log('Accepted', warnings, 'Chrome certificate warnings after fingerprint verification')
} finally {
  await browser?.close()
  proxy.close()
}
