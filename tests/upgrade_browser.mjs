// The loopback port can change when the real hub is restarted. Re-resolve
// only this disposable container and pin the test home's TLS public key.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash, X509Certificate } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { createRequire } from 'node:module'
import { connect } from 'node:net'

const { chromium, expect } = createRequire(new URL('../apps/web/package.json', import.meta.url))('@playwright/test')
const { host, certificate, project, owner, version, expected, mobile, claimImage } = JSON.parse(readFileSync(0, 'utf8'))
assert.match(project, /^upgrade-test-[a-f0-9]{24}$/)
const key = new X509Certificate(certificate).publicKey.export({ type: 'spki', format: 'der' })
const pin = createHash('sha256').update(key).digest('base64')
const proxy = createServer((req, res) => res.writeHead(403).end())
proxy.on('connect', (req, client, head) => {
  if (req.url !== host + ':8443') return client.destroy()
  let binding
  try {
    binding = execFileSync('docker', ['port', project + '-hub', '8443/tcp'],
      { encoding: 'utf8', timeout: 4000, stdio: ['ignore', 'pipe', 'ignore'] }).trim()
  } catch { return client.destroy() }
  const match = /^127[.]0[.]0[.]1:([0-9]+)$/.exec(binding)
  if (!match) return client.destroy()
  const server = connect(Number(match[1]), '127.0.0.1', () => {
    client.write('HTTP/1.1 200 Connection established\r\n\r\n')
    if (head.length) server.write(head)
    server.pipe(client).pipe(server)
  })
  client.on('error', () => server.destroy())
  server.on('error', () => client.destroy())
  client.on('close', () => server.destroy())
})
await new Promise(resolve => proxy.listen(0, '127.0.0.1', resolve))
let browser
try {
  browser = await chromium.launch({
    channel: process.env.BROWSER_CHANNEL || 'chrome',
    args: ['--ignore-certificate-errors-spki-list=' + pin],
    proxy: { server: 'http://127.0.0.1:' + proxy.address().port },
  })
  const page = await browser.newPage({ viewport: mobile ? { width: 390, height: 810 } : { width: 1360, height: 860 } })
  const button = name => page.getByRole('button', { name, exact: true })
  let submissions = 0
  page.on('request', req => {
    if (req.url().endsWith('/api/updates/apply')) submissions++
  })
  await page.goto('https://' + host + ':8443/')
  if (claimImage) {
    await expect(page.getByRole('heading', { name: '认领这台 Home' })).toBeVisible()
    await page.locator('input[type=file]').setInputFiles({
      name: 'home.png', mimeType: 'image/png', buffer: Buffer.from(claimImage, 'base64'),
    })
  }
  await page.getByLabel('用户名', { exact: true }).fill(owner.username)
  await page.getByLabel('密码', { exact: true }).fill(owner.password)
  if (claimImage) {
    await page.getByLabel('确认密码', { exact: true }).fill(owner.password)
    await button('创建并进入').click()
    await expect(button('我的账号')).toBeVisible()
    console.log('Local card decoded and claimed in Chrome', browser.version())
  } else {
    await button('登录').click()
    await expect(button('我的账号').locator('.update-dot')).toBeVisible()
    await button('我的账号').click()
    await button('系统更新').click()
    await expect(page.getByText('隔离演练', { exact: true })).toBeVisible()
    await expect(page.locator('.update-summary')).toContainText(version)
    const submitted = page.waitForResponse(res => res.url().endsWith('/api/updates/apply'))
    await button('一键升级').click()
    const response = await submitted
    assert.equal(response.status(), 200)
    const { taskId } = await response.json()
    assert.match(taskId, /^[a-f0-9]{32}$/)
    await expect(page.locator('.update-summary')).toContainText(
      expected === 'restored' ? '已恢复原版本' : '升级成功', { timeout: 180000 })
    assert.equal(submissions, 1)
    console.log(JSON.stringify({ taskId, chrome: browser.version() }))
  }
} finally {
  await browser?.close()
  proxy.close()
}
