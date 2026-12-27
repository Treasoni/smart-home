import { expect, test, type Page } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const autumn = { id: 'sample-autumn', title: '第七个秋天', kind: 'movie', year: '2025' }
const orbit = { id: 'sample-orbit', title: '回声航线', kind: 'tv', year: '2026', season: 2, episode: 13 }
type Card = { id: string; title: string; kind: string; year: string; season?: number; episode?: number }

async function gateway(page: Page) {
  const state = {
    status: '', target: autumn as Card, writes: 0, cancels: 0, checks: 0, loseResponse: false, offline: false,
  }
  const item = () => ({
    id: 'family-film', target: state.target, status: state.status, message: '模拟测试进度', attempts: 1,
    next_run: state.status === 'ready' ? null : 1900000000, updated_at: 1800000000,
  })
  await page.route(/\/cinema(\?.*)?$/, async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos data-cinema-lan ') })
  })
  await page.route('**/api/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/cinema/trending') return route.fulfill({ json: { source: 'unconfigured', items: [] } })
    if (path === '/api/cinema/fnos/availability') {
      state.checks++
      const results = request.postDataJSON().targets.map((row: Card) => {
        const present = state.status === 'ready' && state.target.id === row.id ||
          row.id === 'sample-orbit' && !(row.season === 2 && row.episode === 13)
        return { status: state.offline ? 'unverified' : present ? 'present' : 'missing',
          entry: present && !state.offline ? 'detail' : 'none', reason: '模拟核对', episodes: [] }
      })
      return route.fulfill({ json: { mode: 'simulation', configured: true, results } })
    }
    if (path === '/api/cinema/requests' && request.method() === 'GET') {
      return route.fulfill({ json: { items: state.status && state.status !== 'cancelled' ? [item()] : [] } })
    }
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-cinema-action']).toBe('request')
    if (path === '/api/cinema/requests') {
      state.writes++
      state.target = request.postDataJSON()
      state.status = 'waiting'
      if (state.loseResponse) return route.abort()
      return route.fulfill({ status: 202, json: item() })
    }
    expect(path).toBe('/api/cinema/requests/family-film/cancel')
    expect(request.postDataJSON()).toEqual({})
    state.status = 'cancelled'
    state.cancels++
    return route.fulfill({ json: item() })
  })
  return state
}

test('本机收藏不触发订阅，点片后可刷新恢复，取消需全家提示与确认', async ({ page }) => {
  const state = await gateway(page)
  await page.setViewportSize({ width: 320, height: 844 })
  await page.addInitScript(() => localStorage.setItem('cinema.demo.saved.v1', JSON.stringify([{ id: 'sample-autumn' }])))
  await page.goto('/cinema')
  await button(page, '想看').click()
  await button(page, '查看第七个秋天详情').click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('button', { name: '已收藏' })).toBeVisible()
  expect(state.writes).toBe(0)
  await dialog.getByRole('button', { name: '想看' }).click()
  await expect(dialog).toContainText('已加入家庭订阅')
  expect(state.target).toEqual(autumn)
  await page.reload()
  const list = page.getByRole('region', { name: '家庭订阅' })
  await expect(list).toContainText('第七个秋天')
  await expect(list).toContainText('等待重试')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await button(page, '取消订阅').click()
  await button(page, '保留订阅').click()
  expect(state.cancels).toBe(0)
  await button(page, '取消订阅').click()
  await button(page, '确认取消').click()
  await expect(list).not.toContainText('第七个秋天')
  await expect(button(page, '查看第七个秋天详情')).toBeVisible()
  expect([state.writes, state.cancels]).toEqual([1, 1])
})

test('只订阅缺失的指定集，模拟回执不会提前显示已收录，完成后复核一次', async ({ page }) => {
  const state = await gateway(page)
  await page.clock.install()
  await page.goto('/cinema')
  await button(page, '查看回声航线详情').click()
  await page.getByLabel('集号').selectOption('13')
  await expect(button(page, '查看模拟详情')).toBeVisible()
  await expect(button(page, '想看这集')).toHaveCount(0)
  await page.getByLabel('季号').selectOption('2')
  await page.getByLabel('集号').selectOption('13')
  await button(page, '想看这集').click()
  await expect(page.getByRole('dialog')).toContainText('已加入家庭订阅')
  expect(state.target).toEqual(orbit)
  state.status = 'submitted'
  await page.clock.fastForward(5000)
  await expect(page.getByRole('dialog')).toContainText('尚未确认入库')
  await expect(button(page, '查看模拟详情')).toHaveCount(0)
  state.status = 'ready'
  await page.clock.fastForward(5000)
  await expect(button(page, '查看模拟详情')).toBeVisible()
  const checks = state.checks
  await page.clock.fastForward(31000)
  expect(state.checks).toBe(checks)
  await button(page, '关闭详情').click()
  await button(page, '想看').click()
  await button(page, '查看影片').click()
  await button(page, '查看模拟详情').click()
  await expect(page.getByRole('dialog', { name: '飞牛影视 · 模拟详情' })).toContainText('第2季第13集')
  expect(state.writes).toBe(1)
})

test('片库待核实时允许登记，提交结果不明只读取进度，不重复发送', async ({ page }) => {
  const state = await gateway(page)
  state.offline = true
  state.loseResponse = true
  await page.goto('/cinema')
  await button(page, '查看第七个秋天详情').click()
  const detail = page.getByRole('dialog')
  await expect(detail).toContainText('片库待核实')
  await detail.getByRole('button', { name: '想看' }).click()
  await expect(detail.getByRole('alert')).toContainText('操作结果待核实')
  await button(page, '刷新订阅').click()
  await expect(detail).toContainText('已加入家庭订阅')
  await expect(detail.getByRole('button', { name: '想看' })).toHaveCount(0)
  expect(state.writes).toBe(1)
})

test('网盘待核实时没有提醒，飞牛确认后才可打开家庭入口，已读提醒不重复出现', async ({ page }) => {
  const state = await gateway(page)
  const home = 'https://nas.example.test/v/'
  state.status = 'verifying'
  await page.route('**/api/cinema/requests', route => route.fulfill({ json: {
    live: true, items: [{ id: 'movie', target: autumn, status: state.status, attempts: 1,
      message: '等待确认', updated_at: 1800000000, next_run: null }],
  } }))
  await page.route('**/api/cinema/fnos/availability', route => route.fulfill({ json: {
    mode: 'live', configured: true, home_url: home,
    results: route.request().postDataJSON().targets.map(() => ({
      status: state.status === 'ready' ? 'present' : 'missing', reason: '已检查', entry: 'home', episodes: [],
    })),
  } }))
  await page.goto('/cinema?section=saved')
  await expect(page.getByText('核对网盘')).toBeVisible()
  await expect(button(page, '查看订阅')).toHaveCount(0)
  state.status = 'ready'
  await button(page, '刷新订阅').click()
  await button(page, '查看订阅').click()
  await button(page, '查看影片').click()
  await expect(page.getByRole('link', { name: '打开飞牛影视' })).toHaveAttribute('href', home)
  await page.reload()
  await expect(button(page, '查看影片')).toBeVisible()
  await expect(button(page, '查看订阅')).toHaveCount(0)
})
