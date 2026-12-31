import { expect, test, type Page } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const series = { id: 'sample-orbit', title: '回声航线', kind: 'tv', year: '2026' }
type Pick = { season: number; episode: number }
type Rule = { target: typeof series; mode: string; season?: number; episodes?: Pick[] }

async function home(page: Page) {
  const state = {
    subscription: undefined as Rule | undefined, previews: 0, writes: 0, cancels: 0, checks: 0,
    unavailable: false, ready: false, released: false, lostResponse: false,
  }
  const rows = () => [1, 2].flatMap(season =>
    Array.from({ length: season === 1 ? 13 : 14 }, (_, i) => {
      const episode = i + 1
      const aired = season === 1 || episode !== 14 || state.released
      const child = season === 2 && episode === 13
      return { season, episode, aired, air_date: aired ? null : '2030-01-21',
        status: !aired ? 'upcoming' : child && !state.ready ? 'missing' : 'present',
        ...(child && state.subscription ? { job: 'child' } : {}) }
    }))
  function follow(rule: Rule) {
    const episodes = rows().filter(ep => rule.mode === 'all' || rule.season === ep.season ||
      rule.episodes?.some(row => row.season === ep.season && row.episode === ep.episode))
    const pending = episodes.some(ep => ep.status === 'missing')
    return { ...rule, id: 'orbit', episodes, next_run: 1900000000,
      status: pending ? 'tracking' : rule.mode === 'episodes' && state.released ? 'complete' : 'caught_up',
      message: pending ? '正在补齐 1 集' : state.released ? '选中的剧集已全部入库' : '等待播出，更新后会自动查库' }
  }
  await page.route(/\/cinema(\?.*)?$/, async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html data-fnos data-cinema-lan ') })
  })
  await page.route('**/api/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/cinema/libretv') return route.fulfill({ json: { url: '' } })
    if (path === '/api/cinema/trending') return route.fulfill({ json: { source: 'unconfigured', items: [] } })
    if (path === '/api/cinema/fnos/availability') {
      const results = request.postDataJSON().targets.map(() => ({ status: 'present', entry: 'detail', reason: '模拟核对',
        episodes: state.released ? [{ season: 2, episode: 14 }, { season: 3, episode: 1 }] : [] }))
      return route.fulfill({ json: { mode: 'simulation', configured: true, results } })
    }
    if (path === '/api/cinema/requests' && request.method() === 'GET') {
      const follows = state.subscription ? [follow(state.subscription)] : []
      const items = follows[0]?.episodes.some(ep => ep.job) ? [{
        id: 'child', managed: true, target: { ...series, season: 2, episode: 13 },
        status: state.ready ? 'ready' : 'searching', message: '正在查找第 13 集', attempts: 1, next_run: null,
      }] : []
      return route.fulfill({ json: { live: false, follows, items } })
    }
    expect(request.method()).toBe('POST')
    expect(request.headers()['x-cinema-action']).toBe('request')
    const body = request.postDataJSON()
    if (path === '/api/cinema/requests/episodes') {
      expect(body).toEqual({ target: series })
      state.previews++
      if (state.unavailable) return route.fulfill({ status: 503, json: { detail: '剧集暂不可用' } })
      return route.fulfill({ json: { target: series, episodes: rows() } })
    }
    if (path === '/api/cinema/requests/follows') {
      state.subscription = body
      state.writes++
      if (state.lostResponse) return route.abort()
      return route.fulfill({ status: 201, json: follow(body) })
    }
    expect(body).toEqual({})
    if (path === '/api/cinema/requests/follows/orbit/refresh') state.checks++
    else {
      expect(path).toBe('/api/cinema/requests/follows/orbit/cancel')
      state.subscription = undefined
      state.cancels++
    }
    return route.fulfill({ json: { ok: true } })
  })
  await page.goto('/cinema')
  await button(page, '查看回声航线详情').click()
  await expect(button(page, '智能追剧')).toBeVisible()
  expect(state.previews).toBe(0)
  await button(page, '智能追剧').click()
  return state
}

async function saved(page: Page) {
  await expect(page.getByText('已加入家庭追剧')).toBeVisible()
  await button(page, '完成').click()
  await button(page, '关闭详情').click()
  await button(page, '想看').click()
}

test('手机按季追更，进度包含缺集和待播，核对后查看已入库集，停止前须确认', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 })
  const state = await home(page)
  const picker = page.getByRole('dialog', { name: '智能追剧' })
  await expect(picker.getByLabel('追剧季号')).toHaveValue('2')
  await expect(picker).toContainText('缺 1 集 · 1 集待播')
  expect(await picker.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
  await button(page, '追这季').click()
  await saved(page)
  expect(state.subscription).toEqual({ target: series, mode: 'season', season: 2 })
  const rule = page.getByRole('article', { name: '回声航线 · 第 2 季' })
  await expect(rule).toContainText('已入库 12 / 13 集')
  await expect(button(page, '取消订阅')).toHaveCount(0)
  await button(page, '查看进度').click()
  await expect(rule).toContainText('正在查找第 13 集')
  expect(await rule.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
  await button(page, '第2季第14集 · 待播').click()
  await expect(rule).toContainText('2030-01-21 预计播出')
  await button(page, '立即复查').click()
  await expect(rule).toContainText('已请求复查')
  expect(state.checks).toBe(1)
  state.ready = true
  await button(page, '刷新订阅').click()
  await expect(rule).toContainText('已追平')
  await button(page, '关闭入库提醒').click()
  await button(page, '第2季第13集 · 已入库').click()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await button(page, '查看影片').click()
  await button(page, '查看模拟详情').click()
  await expect(page.getByRole('dialog', { name: '飞牛影视 · 模拟详情' })).toContainText('第2季第13集')
  await button(page, '返回影片详情').click()
  await button(page, '返回订阅').click()
  await button(page, '停止追剧').click()
  await button(page, '继续追剧').click()
  expect(state.cancels).toBe(0)
  await button(page, '停止追剧').click()
  await button(page, '确认停止').click()
  await expect(rule).toHaveCount(0)
  expect([state.writes, state.cancels]).toEqual([1, 1])
})

test('指定集数可跨季选择待播集，播出后自动完成，刷新后能查看新季', async ({ page }) => {
  const state = await home(page)
  await button(page, '指定集数').click()
  await expect(button(page, '订阅已选集数')).toBeDisabled()
  await button(page, '第2季第14集 · 待播').click()
  await page.getByLabel('追剧季号').selectOption('1')
  await button(page, '第1季第13集 · 已入库').click()
  await expect(page.getByText('已选 2 集')).toBeVisible()
  await button(page, '订阅已选集数').click()
  await saved(page)
  expect(state.subscription).toEqual({ target: series, mode: 'episodes',
    episodes: [{ season: 1, episode: 13 }, { season: 2, episode: 14 }] })
  const rule = page.getByRole('article', { name: '回声航线 · 指定 2 集' })
  await expect(rule).toContainText('另有 1 集待播')
  await button(page, '查看进度').click()
  state.released = true
  await page.reload()
  await expect(rule).toContainText('已完成')
  await expect(rule).toContainText('已入库 2 / 2 集')
  await page.goto('/cinema')
  await button(page, '查看回声航线详情').click()
  await page.getByLabel('季号', { exact: true }).selectOption('2')
  await page.getByLabel('集号', { exact: true }).selectOption('14')
  await page.getByLabel('季号', { exact: true }).selectOption('3')
  await expect(page.getByLabel('集号', { exact: true })).toHaveValue('1')
})

test('全集追更新季，读取失败允许重试，提交回执丢失后检查已有规则避免重复', async ({ page }) => {
  const state = await home(page)
  await button(page, '关闭追剧设置').click()
  state.unavailable = true
  await button(page, '智能追剧').click()
  await expect(page.getByRole('alert')).toBeVisible()
  state.unavailable = false
  await button(page, '重新读取').click()
  await button(page, '全集').click()
  await expect(page.getByText('全集 · 共 27 集')).toBeVisible()
  state.lostResponse = true
  await button(page, '追全集').click()
  await expect(page.getByRole('alert')).toContainText('提交结果待核实')
  await expect(button(page, '已订阅此范围')).toBeDisabled()
  expect(state.subscription).toEqual({ target: series, mode: 'all' })
  expect(state.writes).toBe(1)
})
