import { expect, type Browser, type Page, type TestInfo } from '@playwright/test'
import { writeFile } from 'node:fs/promises'

// Bounded repetitions only on the local fixture. CI checks the same path with one pair.
const production = process.env.SMART_HOME_BASELINE === '1'
const loads = production ? 20 : 1
const pairs = production ? 50 : 1
const fixture = ('http://127.0.0.1:' + (process.env.SMART_HOME_E2E_HA_PORT ?? '18733'))
const pin = '[aria-label="切换客厅的落地灯1"]'
const toggle = '[role="switch"][aria-label="落地灯"]'

declare global {
  interface Window { bufferCreations: number }
}

// Count real WebGL buffer allocations in the test browser only.
function observeBuffers() {
  window.bufferCreations = 0
  if (!window.WebGL2RenderingContext) return
  const gl = WebGL2RenderingContext.prototype
  const create = gl.createBuffer
  gl.createBuffer = function () {
    window.bufferCreations++
    return create.call(this)
  }
}

function observeStartup() {
  // Retain the room-list readiness mark so T-24's navigation-to-switch
  // measurement remains comparable after removing the intermediate click.
  const observer = new MutationObserver(() => {
    if (document.querySelector('.topbar .status.online') && !performance.getEntriesByName('rooms').length) {
      performance.mark('rooms')
    }
    const button = document.querySelector<HTMLButtonElement>('[role="switch"][aria-label="落地灯"]')
    if (button && !button.disabled && button.getClientRects().length) {
      performance.mark('usable')
      observer.disconnect()
    }
  })
  observer.observe(document, { childList: true, subtree: true, attributes: true })
}

async function open(page: Page) {
  await page.goto('/', { waitUntil: 'domcontentloaded' })
  await page.locator('.topbar .status.online').waitFor()
  await expect(page.getByRole('button', { name: '3D 家庭', exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(page.locator(toggle)).toBeEnabled()
  await expect(page.locator(pin)).toBeVisible()
  await expect(page.locator(pin)).toHaveAttribute('data-state', 'on')
  const timing = await page.evaluate(() => {
    const at = (key: string) => performance.getEntriesByName(key, 'mark')[0].startTime
    return { rooms: at('rooms'), navigationWait: 0,
      homeToSwitch: at('usable') - at('rooms'), navigationToSwitch: at('usable') }
  })
  expect(timing.homeToSwitch).toBeGreaterThanOrEqual(0)
  return timing
}

// Browser timestamps share performance.now(). Neither Node waits nor browser/API
// wall-clock differences enter these durations. A frame boundary is a proxy,
// not a measurement of display scanout or the physical bulb.
async function observeLamp(page: Page, on: boolean, external: boolean) {
  return page.evaluateHandle(({ pin, toggle, on, external, fixture }) => {
    const button = document.querySelector<HTMLButtonElement>(toggle)!
    let start: number | undefined
    let feedback: number | undefined
    const done = new Promise<{ feedback: number | null; marker: number; frame: number }>((resolve, reject) => {
      const observer = new MutationObserver(() => {
        if (start === undefined) return
        if (feedback === undefined && button.getAttribute('aria-busy') === 'true') {
          feedback = performance.now() - start
        }
        if (button.getAttribute('aria-checked') !== String(on) ||
            document.querySelector(pin)?.getAttribute('data-state') !== (on ? 'on' : 'linked')) return
        const marker = performance.now() - start
        observer.disconnect()
        requestAnimationFrame(() => requestAnimationFrame(() => {
          clearTimeout(timeout)
          const lamp = document.querySelector(pin)
          if (!button.getClientRects().length || !lamp?.getClientRects().length ||
              lamp.getAttribute('data-state') !== (on ? 'on' : 'linked')) {
            reject(new Error('帧回调时开关或灯具标记未显示预期状态'))
            return
          }
          const frame = performance.now() - start!
          resolve({ feedback: feedback ?? null, marker, frame })
        }))
      })
      const timeout = setTimeout(() => {
        observer.disconnect()
        reject(new Error('未同时观察到目标开关和灯具标记'))
      }, 12000)
      observer.observe(document.body, {
        subtree: true, childList: true, attributeFilter: ['aria-checked', 'aria-busy', 'data-state'],
      })
      if (external) {
        start = performance.now()
        void fetch(fixture + '/external/' + (on ? 'on' : 'off'), { mode: 'no-cors', cache: 'no-store' }).catch(reject)
      } else {
        button.addEventListener('click', () => { start = performance.now() }, { capture: true, once: true })
      }
    })
    return { done }
  }, { pin, toggle, on, external, fixture })
}

async function operate(page: Page, on: boolean) {
  const observation = await observeLamp(page, on, false)
  const [response] = await Promise.all([
    page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/control')),
    page.locator(toggle).tap(),
  ])
  expect(response.ok()).toBeTruthy()
  const result = await response.json()
  expect(result).toEqual({ confirmed: expect.any(Boolean) })
  const headers = response.headers()
  const stages = Object.fromEntries(headers['server-timing'].split(', ').map(entry => {
    const [name, value] = entry.split(';dur=')
    return [name, Number(value)]
  }))
  expect(stages.dispatch).toBeGreaterThanOrEqual(0)
  expect(stages.accepted).toBeGreaterThanOrEqual(stages.dispatch)
  expect(stages.done).toBeGreaterThanOrEqual(stages.accepted)
  const writes = Number(headers['x-test-ha-writes'])
  const reads = Number(headers['x-test-ha-reads'])
  expect(writes).toBe(1)
  expect(Number.isSafeInteger(reads)).toBeTruthy()
  // A racing snapshot may defer confirmation to the next inventory refresh.
  // Never retry or count that response as confirmed. The UI must still converge.
  const screen = await observation.evaluate(s => s.done)
  await observation.dispose()
  expect(screen.feedback).not.toBeNull()
  expect(screen.marker).toBeGreaterThanOrEqual(screen.feedback!)
  expect(screen.frame).toBeGreaterThanOrEqual(screen.marker)
  await expect(page.locator(toggle)).toBeEnabled()
  return { ...screen, feedback: screen.feedback!, dispatch: stages.dispatch, accepted: stages.accepted, response: stages.done,
    confirmed: result.confirmed as boolean, reads, writes, on }
}

function stats(values: number[]) {
  const sorted = [...values].sort((a, b) => a - b)
  const percentile = (p: number) => Number(sorted[Math.ceil(sorted.length * p) - 1].toFixed(2))
  return { n: sorted.length, p50: percentile(.5), p95: percentile(.95), max: percentile(1) }
}

export async function homeBaseline(admin: Page, browser: Browser, info: TestInfo) {
  // Reuse only this run's synthetic login. Each cold sample has an empty browser
  // cache, and the following warm navigation reuses that exact context.
  const storageState = await admin.context().storageState()
  const viewport = admin.viewportSize()!
  const cold: Awaited<ReturnType<typeof open>>[] = []
  const warm: typeof cold = []
  const actions: Awaited<ReturnType<typeof operate>>[] = []
  const outside: { frame: number; marker: number }[] = []
  const externalCount = production ? 5 : 1
  let phase = 'startup'
  let summary
  try {
    for (let i = 0; i < loads; i++) {
      const page = await browser.newPage({ baseURL: info.project.use.baseURL, storageState, viewport, hasTouch: true })
      try {
        await page.addInitScript(observeStartup)
        cold.push(await open(page))
        warm.push(await open(page))
      } finally {
        await page.close()
      }
    }
    await admin.addInitScript(observeStartup)
    await admin.addInitScript(observeBuffers)
    await open(admin)
    const scene = admin.getByRole('img', { name: '3D 户型预览' }).locator('canvas, svg')
    await expect(scene).toBeVisible()
    const counters = () => scene.evaluate(el => {
      const host = el.parentElement!
      return { builds: Number(host.dataset.modelBuilds), batches: Number(host.dataset.lightUpdates),
        buffers: window.bufferCreations, webgl: el instanceof HTMLCanvasElement }
    })
    const start = await counters()
    expect(start.builds).toBeGreaterThan(0)
    phase = 'control'
    // Push separately so a failed second click doesn't lose the first sample.
    for (let i = 0; i < pairs * 2; i++) {
      actions.push(await operate(admin, i % 2 === 1))
    }
    await expect.poll(async () => (await counters()).batches - start.batches).toBe(actions.length)
    const end = await counters()
    const rendering = { webgl: end.webgl, builds: end.builds - start.builds,
      lightUpdates: end.batches - start.batches, buffers: end.buffers - start.buffers }
    console.log('T-30 rendering', viewport.width, rendering)
    expect(rendering.builds).toBe(0)
    if (rendering.webgl) {
      expect(start.buffers).toBeGreaterThan(0)
      expect(rendering.buffers).toBe(0)
    }
    const lit = await scene.screenshot()
    phase = 'external'
    for (let i = 0; i < externalCount; i++) {
      const external = await observeLamp(admin, i % 2 === 1, true)
      outside.push(await external.evaluate(s => s.done))
      await external.dispose()
    }
    // An odd number of external changes leaves the lamp off. Compare the scene
    // itself outside the timed samples. No household screenshots are persisted.
    expect(lit.equals(await scene.screenshot())).toBe(false)
    phase = 'sequence'
    const calls = await (await admin.request.get(fixture + '/calls', { failOnStatusCode: true })).json()
    expect(calls).toEqual(actions.map(a => ({
      entity_id: 'light.floor_lamp', service: a.on ? 'turn_on' : 'turn_off',
    })))
    const confirmed = actions.filter(v => v.confirmed)
    expect(confirmed.length).toBeGreaterThan(0)
    summary = {
      coldRooms: stats(cold.map(v => v.rooms)), warmRooms: stats(warm.map(v => v.rooms)),
      coldWait: stats(cold.map(v => v.navigationWait)), warmWait: stats(warm.map(v => v.navigationWait)),
      coldToSwitch: stats(cold.map(v => v.navigationToSwitch)), warmToSwitch: stats(warm.map(v => v.navigationToSwitch)),
      coldHome: stats(cold.map(v => v.homeToSwitch)), warmHome: stats(warm.map(v => v.homeToSwitch)),
      feedback: stats(actions.map(v => v.feedback)), dispatch: stats(actions.map(v => v.dispatch)),
      accepted: stats(actions.map(v => v.accepted)), confirmed: stats(confirmed.map(v => v.response)),
      pendingAtResponse: actions.length - confirmed.length,
      marker: stats(actions.map(v => v.marker)), frame: stats(actions.map(v => v.frame)),
      externalFrame: stats(outside.map(v => v.frame)), writes: calls.length,
      reads: actions.reduce((count, v) => count + v.reads, 0), rendering,
    }
    phase = 'complete'
    console.log('home-baseline', viewport.width, JSON.stringify(summary))
  } finally {
    // Never store an exception's request data or publish partial runs as successful.
    const report = { unit: 'ms', simulatedHA: true, production, browser: browser.version(), viewport,
      phase, expected: { cold: loads, warm: loads, actions: pairs * 2, outside: externalCount },
      summary, cold, warm, actions, outside }
    const path = info.outputPath('home-baseline.json')
    await writeFile(path, JSON.stringify(report, null, 2) + '\n')
    await info.attach('home-baseline', { path, contentType: 'application/json' })
  }
}
