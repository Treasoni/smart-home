// Isolated mobile preview only. A scripted click is never production authorization.
const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium } = require(require.resolve('playwright', { paths: [path.resolve(__dirname, '../../apps/web')] }))

const version = process.argv[2]
assert.ok(['1.0.0', '1.1.0'].includes(version), '仅支持 cn_probe 测试版本 1.0.0 和 1.1.0')

const preview = `<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  body { margin: 20px; color: #20302d; font: 16px/1.55 system-ui, sans-serif }
  small { color: #516763 }
  h1 { font-size: 22px; margin: 12px 0 0 }
  label, footer { display: flex; align-items: center; gap: 10px; margin-top: 16px }
  label { min-height: 44px }
  input { width: 20px; height: 20px; accent-color: #066555 }
  button { flex: 1; min-height: 48px; font: inherit; border-radius: 10px;
           border: 1px solid #b3c6c1; color: inherit; background: white }
  #confirm { background: #066555; color: white; border: none }
  #confirm:disabled { background: #e2e8e6; color: #53635e }
</style>
<main>
  <small>离线测试 · 自研模拟灯</small>
  <h1>确认集成版本</h1>
  <strong>cn_probe · ${version}</strong>
  <p>安装、升级或恢复此版本会在 Home Assistant 中运行集成代码。应用更改时需要重启，设备控制会短暂中断。</p>
  <label><input type="checkbox">我已核对来源和版本，接受风险</label>
  <footer>
    <button id="cancel">取消</button>
    <button id="confirm" disabled>应用此版本</button>
  </footer>
</main>
<output></output>
<script>
{
  const check = document.querySelector('input')
  const apply = document.querySelector('#confirm')
  check.onchange = () => { apply.disabled = !check.checked }
  function finish(consent) {
    document.querySelector('main').hidden = true
    document.querySelector('output').textContent = consent ? '已确认应用 ${version}' : '已取消，保留当前版本'
  }
  document.querySelector('#cancel').onclick = () => finish(false)
  apply.onclick = () => { if (check.checked) finish(true) }
}
</script></html>`

async function run() {
  const browser = await chromium.launch({ headless: true })
  try {
    for (const width of [390, 320]) {
      const page = await browser.newPage({
        viewport: { width, height: 680 }, isMobile: true, hasTouch: true, offline: true,
      })
      page.setDefaultTimeout(5000)
      const check = page.getByRole('checkbox')
      const apply = page.getByRole('button', { name: '应用此版本' })
      // Each retry starts without consent, including after a checked cancellation.
      for (const accept of [false, true]) {
        await page.setContent(preview)
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
        assert.ok(await page.getByText('cn_probe · ' + version).isVisible())
        assert.equal(await check.isChecked(), false)
        assert.ok(await apply.isDisabled())
        await check.tap()
        assert.ok(await apply.isEnabled())
        if (accept) {
          await apply.tap()
          assert.equal(await page.locator('output').textContent(), '已确认应用 ' + version)
        } else {
          await page.getByRole('button', { name: '取消' }).tap()
          assert.equal(await page.locator('output').textContent(), '已取消，保留当前版本')
        }
      }
      await page.close()
    }
  } finally {
    await browser.close()
  }
  console.log(JSON.stringify({version, consent: true}))
}

run().catch(error => { console.error(error); process.exitCode = 1 })
