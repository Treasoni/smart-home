import { expect, test, type Page } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const cloud = '/api/cinema/cloud'
const title = '星海小队 01.webm'
const folder = '家庭电影 · 春季收藏'
const long = '雪山与海岸'.repeat(18)
const drives = ['115', 'quark', 'baidu']
// Same locally generated silent 16x16 VP8 frame as the playback tests.
const frame = Buffer.from('GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwH/////////EU2bdKtNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIG7TbuMU6uEElTDZ1OsggEM7AEAAAAAAABoAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmlSrXsYMPQkBNgIRMYXZmV0GETGF2ZhZUrmvMrgEAAAAAAABD14EBc8WIAAAAAAAAAAGcgQAitZyDdW5kiIEAhoVWX1ZQOIOBASPjg4QCYloA4JSwgRC6gRCagQJVsIhVt4ECVbiBAhJUw2esc3OpY8CLY8WIAAAAAAAAAAFnyJhFo4dFTkNPREVSRIeLTGF2YyBsaWJ2cHgfQ7Z1qOeBAKOjgQAAgBACAJ0BKhAAEAAARwiFhYiFhIgCAgAMDWAA/v+rUIA=', 'base64')

async function browse(page: Page) {
  const folders: unknown[] = []
  const streams: string[] = []
  await page.route('**' + cloud + '**', route => {
    const request = route.request()
    const url = new URL(request.url())
    expect(url.search).toBe('')
    if (url.pathname === cloud) return route.fulfill({ json: { drives } })
    if (url.pathname === cloud + '/list') {
      expect(request.method()).toBe('POST')
      expect(request.headers()['x-smart-home']).toBe('1')
      const payload = request.postDataJSON()
      folders.push(payload)
      const items = !payload.folder ? [
        { id: 'opaque-a', kind: 'folder', name: folder },
        { id: 'opaque-b', kind: 'folder', name: long },
      ] : payload.folder === 'opaque-a' ? [{ id: 'media_01', name: title, kind: 'video' }] : []
      return route.fulfill({ json: { items } })
    }
    streams.push(url.pathname)
    return route.fulfill({ body: frame, contentType: 'video/webm' })
  })
  return { folders, streams }
}

async function decoded(page: Page) {
  await expect.poll(() => page.locator('video').evaluate((v: HTMLVideoElement) => v.videoWidth)).toBe(16)
  await expect(page.locator('video')).toHaveAttribute('src', cloud + '/play/media_01')
}

test('立即观看在切换手机尺寸时仍直达夸克目录，刷新和后退均保留正确层级', async ({ page }) => {
  const { folders } = await browse(page)
  await page.goto('/cinema?section=cloud&drive=quark', { waitUntil: 'commit' })
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(button(page, '打开 ' + folder)).toBeVisible()
  await page.reload()
  await expect(button(page, '打开 ' + folder)).toBeVisible()
  await button(page, '打开 ' + folder).click()
  await button(page, '播放 ' + title).click()
  await decoded(page)
  await button(page, '关闭播放').click()
  await button(page, '返回上一级').click()
  await expect(button(page, '打开 ' + folder)).toBeVisible()
  await button(page, '返回上一级').click()
  await expect(button(page, '夸克网盘')).toBeVisible()
  await expect(page).toHaveURL(/\/cinema\?section=cloud$/)
  expect(folders[0]).toEqual({ drive: 'quark' })
})

test('直接访问网盘不依赖热榜。手机逐层筛选、播放和返回，URL 不含文件信息', async ({ page }) => {
  const external: string[] = []
  await page.route('**/api/cinema/{trending,search,resolve,library}', route => {
    external.push(route.request().url())
    return route.abort()
  })
  const { folders, streams } = await browse(page)
  await page.goto('/cinema?section=cloud')
  await expect(button(page, '夸克网盘')).toBeVisible()
  await page.screenshot({ path: 'test-results/cloud-main.png' })
  for (const width of [320, 375, 680, 700, 860, 1024, 1121, 1280, 390]) {
    await page.setViewportSize({ width, height: 844 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  }
  await button(page, '夸克网盘').click()
  await expect(button(page, '打开 ' + folder)).toBeVisible()
  await page.screenshot({ path: 'test-results/cloud-folders.png' })
  await button(page, '打开 ' + long).click()
  await expect(page.getByText('这个目录里还没有可播放的视频或文件夹')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await button(page, '返回上一级').click()
  const search = page.getByRole('searchbox', { name: '搜索当前目录' })
  await search.fill('没有匹配项')
  await expect(button(page, '清除搜索')).toBeVisible()
  await search.fill('家庭')
  await button(page, '打开 ' + folder).click()
  await expect(search).toHaveValue('')
  expect(streams).toHaveLength(0)
  await button(page, '播放 ' + title).click()
  await decoded(page)
  const video = await page.locator('video').elementHandle()
  expect(streams).toEqual([cloud + '/play/media_01'])
  expect(folders).toEqual([{ drive: 'quark' }, { drive: 'quark', folder: 'opaque-b' },
    { drive: 'quark' }, { drive: 'quark', folder: 'opaque-a' }])
  expect(new URL(page.url()).search).toBe('?section=cloud')
  expect(external).toEqual([])
  await button(page, '关闭播放').click()
  await expect(page.locator('video')).toHaveCount(0)
  expect(await video!.evaluate(el => el.getAttribute('src'))).toBeNull()
  await expect(button(page, '播放 ' + title)).toBeFocused()
  await page.goBack()
  await expect(button(page, '打开 ' + folder)).toBeVisible()
  await button(page, '返回上一级').click()
  await expect(button(page, '夸克网盘')).toBeVisible()
})

test('影院入口可重试，管理端提示设置，家庭入口不提供管理链接', async ({ page }) => {
  let offline = true
  await page.route('**' + cloud, route => offline ? route.fulfill({ status: 503 }) :
    route.fulfill({ json: { drives: [] } }))
  await page.goto('/cinema')
  await button(page, '网盘').click()
  await expect(page).toHaveURL(/section=cloud$/)
  await expect(button(page, '重试')).toBeVisible()
  offline = false
  await button(page, '重试').click()
  await expect(page.getByRole('link', { name: '设置网盘' })).toHaveAttribute('href', '/setup')
  await page.route('**/cinema?section=cloud', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, body: (await response.text()).replace('<html', '<html data-cinema-lan') })
  })
  await page.reload()
  await expect(page.getByText('还没有共享的网盘')).toBeVisible()
  await expect(page.locator('a[href="/setup"]')).toHaveCount(0)
  await button(page, '发现').click()
  await expect(page.getByText('本周精选')).toBeVisible()
})

test('过期目录可从上一级重新打开，拒绝非短期标识', async ({ page }) => {
  const { streams } = await browse(page)
  let expired = true
  await page.route('**' + cloud + '/list', route => {
    if (!route.request().postDataJSON().folder) return route.fallback()
    return expired ? route.fulfill({ status: 410 }) :
      route.fulfill({ json: { items: [{ id: '../other', name: '不可用', kind: 'video' }] } })
  })
  await page.goto('/cinema?section=cloud')
  await button(page, '百度网盘').click()
  await button(page, '打开 ' + folder).click()
  await expect(page.getByText(/目录已过期/)).toBeVisible()
  await expect(button(page, '返回网盘列表')).toBeVisible()
  await button(page, '返回上一级').click()
  expired = false
  await button(page, '打开 ' + folder).click()
  await expect(page.getByText(/暂时无法读取目录/)).toBeVisible()
  await expect(button(page, '播放 不可用')).toHaveCount(0)
  expect(streams).toHaveLength(0)
})

test('播放失败提示可恢复，返回不会关闭所在目录', async ({ page }) => {
  const { streams } = await browse(page)
  await page.route('**' + cloud + '/play/*', route => route.fulfill({ status: 502 }), { times: 1 })
  await page.goto('/cinema?section=cloud')
  await button(page, '115 网盘').click()
  await button(page, '打开 ' + folder).click()
  await button(page, '播放 ' + title).click()
  await expect(page.getByRole('alert')).toContainText('无法播放')
  await button(page, '重试播放').click()
  await decoded(page)
  expect(streams).toEqual([cloud + '/play/media_01'])
  await page.goBack()
  await expect(button(page, '播放 ' + title)).toBeFocused()
})

test('电视遥控独立选择、直接播放，返回保留原焦点并逐级退出', async ({ page }) => {
  const { folders } = await browse(page)
  await page.goto('/cinema/tv')
  await button(page, '网盘').click()
  await expect(button(page, '115 网盘')).toBeFocused()
  await page.keyboard.press('ArrowRight')
  await expect(button(page, '夸克网盘')).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(button(page, '打开 ' + folder)).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(button(page, '播放 ' + title)).toBeFocused()
  await page.keyboard.press('Enter')
  await decoded(page)
  await page.keyboard.press('Escape')
  await expect(button(page, '播放 ' + title)).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(button(page, '打开 ' + folder)).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(button(page, '夸克网盘')).toBeFocused()
  expect(folders).toEqual([{ drive: 'quark' }, { drive: 'quark', folder: 'opaque-a' }, { drive: 'quark' }])
  await page.keyboard.press('Escape')
  await expect(button(page, '发现')).toBeFocused()
})
