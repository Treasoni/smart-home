import assert from 'node:assert/strict'
import { createHash, X509Certificate } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium, expect } = createRequire(new URL('../apps/web/package.json', import.meta.url))('@playwright/test')
const { port, profile, certificate, password, initialize } = JSON.parse(readFileSync(0, 'utf8'))
const key = new X509Certificate(certificate).publicKey.export({ type: 'spki', format: 'der' })
const pin = createHash('sha256').update(key).digest('base64')
const base = 'https://127.0.0.1:' + port
const source = { key: 'upgrade-source', name: '升级演练点播源', url: 'https://example.invalid/api.php/provide/vod' }
const context = await chromium.launchPersistentContext(profile, {
  channel: process.env.BROWSER_CHANNEL || 'chrome',
  args: ['--ignore-certificate-errors-spki-list=' + pin],
})
try {
  // Use a fresh login each time while keeping this device's browser settings.
  await context.clearCookies()
  const page = context.pages()[0] || await context.newPage()
  await page.goto(base, { waitUntil: 'domcontentloaded' })
  const { passwordRequired, verified } = await page.evaluate(async () => {
    const status = await fetch('/api/status')
    if (!status.ok) throw new Error('Status request failed')
    return status.json()
  })
  assert.equal(passwordRequired, true)
  assert.equal(verified, false)
  const field = page.locator('input[type=password]')
  await field.fill(password)
  const posted = page.waitForResponse(response => new URL(response.url()).pathname === '/api/auth'
    && response.request().method() === 'POST')
  await field.press('Enter')
  assert.equal((await posted).status(), 200)
  await expect(field).toBeHidden()
  const cookie = (await context.cookies(base)).find(cookie => cookie.name === 'ltv_session')
  assert(cookie?.secure && cookie.httpOnly)
  if (initialize) {
    await page.evaluate(source => {
      const saved = JSON.parse(localStorage.getItem('libretv-settings') || '{"state":{},"version":0}')
      saved.state.customAPIs = [source]
      saved.state.selectedKeys = [source.key]
      localStorage.setItem('libretv-settings', JSON.stringify(saved))
    }, source)
    await page.reload({ waitUntil: 'domcontentloaded' })
  }
  const saved = await page.evaluate(() => JSON.parse(localStorage.getItem('libretv-settings'))?.state)
  assert(saved.customAPIs.some(item => item.key === source.key && item.url === source.url))
  assert(saved.selectedKeys.includes(source.key))
  console.log('LibreTV login and the original browser source passed')
} finally {
  await context.close()
}
