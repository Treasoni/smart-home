import { expect, test, type Page } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const movie = {
  id: 'movie-27205', title: '盗梦空间', year: '2010', kind: 'movie',
  poster: null, backdrop: null, rating: null, original: 'Inception', genres: [], overview: '',
}

// The production proxy marks HTML on the two different HTTPS listeners.
async function gateway(page: Page, family = false) {
  await page.route(/\/(setup|cinema)$/, async route => {
    const response = await route.fetch()
    const attrs = family ? 'data-fnos data-cinema-lan' : 'data-fnos'
    await route.fulfill({ response, body: (await response.text()).replace('<html ', '<html ' + attrs + ' ') })
  })
  await page.route('**/api/**', route => {
    throw new Error('飞牛模式不得请求其他接口 ' + new URL(route.request().url()).pathname)
  })
  await page.route('**/api/cinema/requests', route => {
    expect(route.request().method()).toBe('GET')
    return route.fulfill({ json: { items: [] } })
  })
}

test('网页向导可改正错误令牌，切换片库并设置独立家庭入口', async ({ page }) => {
  await gateway(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('**/api/admin/session', route => route.fulfill({
    json: { enabled: true, authenticated: true, claimed: true, bundled: false },
  }))
  const config = {
    mode: 'simulation', configured: false, revision: 0, library_id: 'family', scenario: 'normal', imported: false,
    libraries: [{ id: 'family', name: '家庭片库', description: '电影和剧集' },
      { id: 'animation', name: '动画片库', description: '动画' }],
    tmdb_enabled: false, family_enabled: false, family_port: '18622',
  }
  await page.route('**/api/admin/fnos/config', route => {
    const request = route.request()
    if (request.method() === 'GET') return route.fulfill({ json: config })
    const body = request.postDataJSON()
    if (body.tmdb_token === 'invalid') return route.fulfill({ status: 422, json: { detail: '请核对 TMDB 令牌' } })
    expect(body).toEqual({
      revision: 0, library_id: 'animation', scenario: 'normal', imported: false, tmdb_enabled: true,
      tmdb_token: 'test-token', family_enabled: true, family_password: 'test-only-password',
    })
    return route.fulfill({ json: { ...config, configured: true, library_id: 'animation',
      revision: 1, family_enabled: true, tmdb_enabled: true } })
  })
  await page.route('**/api/admin/fnos/official', route => route.fulfill({ json: {
    available: true, connected: false, revision: 0, origin: '',
  } }))
  await page.route('**/api/admin/fnos/search', route => route.fulfill({ json: {
    revision: 0, mode: 'manual', url: '', has_token: false, items: [],
  } }))
  await page.goto('/setup')
  await page.locator('summary').filter({ hasText: '飞牛片库' }).click()
  await button(page, '管理飞牛片库').click()
  await field(page, '动画片库').check()
  await button(page, '下一步').click()
  await field(page, 'TMDB').check()
  await field(page, 'TMDB 读取令牌').fill('invalid')
  await button(page, '下一步').click()
  await field(page, '开放给家人').check()
  await field(page, '观看密码').fill('test-only-password')
  await button(page, '检查并保存').click()
  await expect(page.getByRole('alert')).toContainText('请核对 TMDB 令牌')
  await field(page, 'TMDB 读取令牌').fill('test-token')
  await button(page, '下一步').click()
  await button(page, '检查并保存').click()
  await expect(page.getByRole('heading', { name: '影视墙已就绪' })).toBeVisible()
  await expect(page.getByText(/试着搜索/)).toContainText('千与千寻')
  await expect(page.getByRole('link', { name: '打开影视墙' })).toHaveAttribute('href', '/cinema')
  await expect(page.getByRole('link', { name: /18622/ })).toHaveAttribute('href', /:18622\/cinema$/)
  await button(page, '修改设置').click()
  await button(page, '下一步').click()
  await expect(field(page, 'TMDB 读取令牌')).toHaveValue('')
  await button(page, '下一步').click()
  await expect(field(page, '观看密码')).toHaveValue('')
})

test('家人在 TMDB 搜索后按编号查库，故障时保留待核实，重试使用首页回退', async ({ page }) => {
  await gateway(page, true)
  await page.route('**/api/cinema/trending', route => route.fulfill({
    json: { source: 'tmdb', items: [{ ...movie, id: 'movie-303', title: '另一部影片' }] },
  }))
  await page.route('**/api/cinema/search', route => {
    expect(route.request().postDataJSON()).toEqual({ query: movie.title, kind: 'all' })
    return route.fulfill({ json: { source: 'tmdb', items: [movie] } })
  })
  let failure = false
  await page.route('**/api/cinema/fnos/availability', route => {
    const { targets } = route.request().postDataJSON()
    if (failure) return route.fulfill({ status: 503 })
    if (targets[0].id === movie.id) expect(targets).toEqual([
      { id: 'movie-27205', kind: 'movie', year: '2010', title: '盗梦空间' },
    ])
    return route.fulfill({ json: { mode: 'simulation', configured: true, results: [
      { status: 'present', reason: '已核对', entry: 'home', episodes: [] },
    ] } })
  })
  await page.goto('/cinema')
  await field(page, '搜索片名').fill(movie.title)
  await expect(page.getByRole('link', { name: '影院设置' })).toHaveCount(0)
  const card = button(page, '查看盗梦空间详情')
  await expect(card).toContainText('已入库')
  failure = true
  await card.click()
  await expect(page.getByRole('dialog')).toContainText('片库待核实')
  await expect(button(page, '打开模拟首页')).toHaveCount(0)
  failure = false
  await button(page, '重新核对').click()
  await button(page, '打开模拟首页').click()
  await expect(page.getByRole('dialog', { name: '飞牛影视 · 模拟首页' })).toContainText('盗梦空间')
})

test('示例片单内按季集核对，在手机窄屏区分跨季的第 13 集', async ({ page }) => {
  await gateway(page)
  await page.setViewportSize({ width: 320, height: 844 })
  await page.route('**/api/cinema/trending', route => route.fulfill({ json: { source: 'unconfigured', items: [] } }))
  await page.route('**/api/cinema/fnos/availability', route => {
    const { targets } = route.request().postDataJSON()
    return route.fulfill({ json: { mode: 'simulation', configured: true, results: targets.map(
      (row: {season?: number; episode?: number}) => row.season === 2 && row.episode === 13
        ? { status: 'missing', reason: '未收录', entry: 'none', episodes: [] }
        : { status: 'present', reason: '已核对', entry: 'detail', episodes: [] },
    ) } })
  })
  await page.goto('/cinema')
  await button(page, '查看回声航线详情').click()
  await field(page, '集号').selectOption('13')
  await button(page, '查看模拟详情').click()
  await expect(page.getByRole('dialog', { name: '飞牛影视 · 模拟详情' })).toContainText('第1季第13集')
  await page.keyboard.press('Escape')
  await field(page, '季号').selectOption('2')
  await field(page, '集号').selectOption('13')
  await expect(page.getByRole('dialog')).toContainText('未入库')
  await expect(button(page, '查看模拟详情')).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})

test('只在已核对的飞牛地址打开电影，单集按选中的集号更新', async ({ page }) => {
  await gateway(page, true)
  await page.setViewportSize({ width: 320, height: 844 })
  const series = { ...movie, id: 'tv-303', kind: 'tv', title: '远方' }
  const home = 'https://nas.example.test/v/'
  const film = 'f'.repeat(32), show = 'a'.repeat(32)
  await page.route('**/api/cinema/trending', route => route.fulfill({ json: { source: 'tmdb', items: [movie, series] } }))
  await page.route('**/api/cinema/fnos/availability', route => {
    const results = route.request().postDataJSON().targets.map((row: { kind: string; episode?: number }) => {
      const id = row.kind === 'movie' ? film : row.episode ? String(row.episode).repeat(32) : show
      const segment = row.kind === 'movie' ? 'movie/' : row.episode ? 'tv/episode/' : 'tv/'
      return {
        status: 'present', reason: '已核对', entry: 'detail', home: 'https://unrelated.test/v/',
        detail_path: row.episode === 4 ? '//unrelated.test/v/movie/' + id : '/v/' + segment + id,
        play_path: '/v/video/' + (row.episode === 3 ? film : id),
        episodes: row.kind === 'tv' && !row.episode ? [1, 2, 3, 4].map(episode => ({ season: 1, episode })) : [],
      }
    })
    return route.fulfill({ json: { mode: 'live', configured: true, home_url: home, results } })
  })
  const link = (name: string) => page.getByRole('link', { name, exact: true })
  await page.goto('/cinema')
  await button(page, '查看盗梦空间详情').click()
  await expect(link('在飞牛播放')).toHaveAttribute('href', home + 'video/' + film)
  await expect(link('在飞牛播放')).toHaveAttribute('rel', 'noreferrer')
  await expect(link('影片详情')).toHaveAttribute('href', home + 'movie/' + film)
  await expect(link('飞牛首页')).toHaveAttribute('href', home)
  await page.keyboard.press('Escape')
  await button(page, '查看远方详情').click()
  await expect(link('整剧详情')).toHaveAttribute('href', home + 'tv/' + show)
  await expect(link('在飞牛播放')).toHaveAttribute('href', home + 'video/' + '1'.repeat(32))
  await field(page, '集号').selectOption('2')
  await expect(link('在飞牛播放')).toHaveAttribute('href', home + 'video/' + '2'.repeat(32))
  await expect(link('本集详情')).toHaveAttribute('href', home + 'tv/episode/' + '2'.repeat(32))
  await field(page, '集号').selectOption('3')
  await expect(link('本集详情')).toHaveAttribute('href', home + 'tv/episode/' + '3'.repeat(32))
  await expect(link('在飞牛播放')).toHaveCount(0)
  await field(page, '集号').selectOption('4')
  await expect(link('打开飞牛影视')).toHaveAttribute('href', home)
  await expect(link('在飞牛播放')).toHaveCount(0)
  await expect(link('本集详情')).toHaveCount(0)
})


test('TMDB 剧集可单独核对片库中缺少的集数后发起想看', async ({ page }) => {
  await gateway(page, true)
  const series = { ...movie, id: 'tv-200', title: '远方', kind: 'tv' }
  const target = { id: series.id, title: series.title, kind: series.kind, year: movie.year, season: 3, episode: 8 }
  await page.setViewportSize({ width: 320, height: 844 })
  await page.route('**/api/cinema/trending', route => route.fulfill({ json: { source: 'tmdb', items: [series] } }))
  await page.route('**/api/cinema/requests', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { live: true, items: [] } })
    expect(route.request().postDataJSON()).toEqual(target)
    return route.fulfill({ json: { id: 'episode', target, attempts: 0, status: 'queued', next_run: null, message: '等待复查' } })
  })
  await page.route('**/api/cinema/fnos/availability', route => {
    const current = route.request().postDataJSON().targets[0]
    const missing = current.season === target.season && current.episode === target.episode
    return route.fulfill({ json: { mode: 'live', configured: true, results: [
      { status: missing ? 'missing' : 'present', reason: '核对完成', entry: missing ? 'none' : 'home',
        home: 'https://nas.example.test/v/', episodes: [{ season: 1, episode: 1 }] },
    ] } })
  })
  await page.goto('/cinema')
  await button(page, '查看远方详情').click()
  await page.getByText('指定季集').click()
  await field(page, '指定季号').fill('3')
  await field(page, '指定集号').fill('8')
  await button(page, '核对这集').click()
  await button(page, '想看这集').click()
  await expect(page.getByRole('dialog')).toContainText('已加入家庭订阅')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})
