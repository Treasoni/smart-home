import { expect, test, type Page, type Route } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page, name: string) => page.getByLabel(name, { exact: true })
const fits = (page: Page) => expect.poll(() => page.evaluate(
  () => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy()
const folders = '/api/admin/fnos/folders'
const local = '/api/cinema/local'
const ticket = 'a'.repeat(32)
const id = 'b'.repeat(32)
const series = { title: '回声航线', year: '2026', season: 1, episode: 1 }
const videos = [
  { ...series, id: '1'.repeat(32) }, { ...series, id: '2'.repeat(32), episode: 2 },
  { id: '3'.repeat(32), title: '归途', year: '2025', season: 0, episode: 0 },
]

async function entry(page: Page, admin: boolean, owner = false) {
  await page.setViewportSize({ width: 320, height: 800 })
  await page.route('**/*', route => {
    expect(new URL(route.request().url()).hostname).toBe('127.0.0.1')
    return route.continue()
  })
  await page.route(admin ? '**/setup' : /\/cinema(?:\?.*)?$/, async route => {
    const response = await route.fetch()
    const html = admin || owner ? '<html data-fnos ' : '<html data-fnos data-cinema-lan '
    await route.fulfill({ response, body: (await response.text()).replace('<html ', html) })
  })
}

async function setup(page: Page, mounted = true) {
  await entry(page, true)
  const config = {
    player: 'none', configured: false, wall_only: true, revision: 0, mode: 'simulation', library_id: 'family',
    libraries: [], tmdb_enabled: false, family_enabled: false, family_port: '18622', proxy: '', organizer_enabled: false,
  }
  const roots: Record<string, string> = mounted ? { library: '本机片库', downloads: '本机下载' } : {}
  function label(place: { kind: string; root: string; path?: string }) {
    const name = place.kind === 'local' ? roots[place.root] : '192.168.1.20'
    return name + (place.path ? ' / ' + place.path : '')
  }
  let pending = { name: '', target: '' }
  const state = { config, previews: [] as object[], confirmations: [] as object[], actions: [] as string[], browsed: [] as object[] }
  const saved = { id, name: '', paused: false, target: '', busy: false, status: '已收录 2 部' }
  const info = () => ({ roots, revision: config.revision, devices: [], entries: saved.name ? [saved] : [] })
  await page.route('**/api/**', route => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (req.method() === 'GET') {
      switch (path) {
        case '/api/admin/session':
          return route.fulfill({ json: { enabled: true, authenticated: true, claimed: true, bundled: false } })
        case '/api/admin/fnos/config': return route.fulfill({ json: config })
        case '/api/admin/fnos/search': return route.fulfill({ json: {
          mode: 'manual', url: '', has_token: false, wall_only: true, items: [], live: { enabled: false }, drives: [],
          bundled_pansou: true, using_bundled: false, search_configured: false, revision: config.revision,
          discovery: { sources: [], ai: { url: '', model: '', has_key: false } },
        } })
        case folders: return route.fulfill({ json: info() })
        default: throw new Error('意外读取 ' + path)
      }
    }
    expect(req.method()).toBe('POST')
    expect(req.headers()['x-smart-home']).toBe('1')
    const body = req.postDataJSON()
    if (path === folders + '/browse') {
      state.browsed.push(body)
      if (body.password === 'wrong') return route.fulfill({ status: 422, json: { detail: '权限不足，请检查共享账号' } })
      const dirs = body.root ? [body.root === 'downloads' ? '已完成' : '影片'] : ['影片', '已完成']
      return route.fulfill({ json: { label: label(body), folders: body.path ? [] : dirs } })
    }
    expect(body.revision).toBe(config.revision)
    if (path === folders + '/preview') {
      state.previews.push(body)
      pending = { name: label(body.folder), target: body.target ? label(body.target) : '' }
      return route.fulfill({ json: {
        ticket, ...pending, free: body.target ? 8 * 1024 ** 3 : undefined,
        count: 2, review: 1, size: 1024 ** 3, sample: [series], unknown: ['未命名.mkv'],
      } })
    }
    if (path === folders + '/confirm') {
      state.confirmations.push(body)
      Object.assign(saved, pending)
    } else {
      expect(path).toBe(folders + '/action')
      expect(body.id).toBe(id)
      state.actions.push(body.action)
      if (body.action === 'remove') saved.name = ''
      else saved.paused = body.action === 'pause'
    }
    config.revision++
    return route.fulfill({ json: info() })
  })
  await page.goto('/setup')
  await expect(page.getByRole('heading', { name: '本机与 NAS 片库' })).toBeVisible()
  return state
}

test('已有目录先预览再只读收录，重选会清空手工片名，移除前提示保留文件', async ({ page }) => {
  const state = await setup(page)
  await button(page, '扫描已有影片').click()
  await expect(page.locator('.fl-folder').first()).toHaveText('连接局域网 NAS')
  await button(page, '本机片库').click()
  await button(page, '影片').click()
  await button(page, '上一级').click()
  await button(page, '影片').click()
  const root = { kind: 'local', root: 'library' }
  const folder = { ...root, path: '影片' }
  await button(page, '预览此文件夹').click()
  await expect(page.getByText(/只读扫描这个目录/)).toBeVisible()
  await expect(page.getByText('回声航线 2026 · 第 1 季第 1 集')).toBeVisible()
  expect(state.browsed).toEqual([root, folder, { ...root, path: '' }, folder])
  expect(state.previews).toEqual([{ revision: 0, folder, target: null }])
  const review = page.locator('summary').filter({ hasText: '待核对' })
  await review.click()
  await field(page, '未命名.mkv').fill('旧片名')
  await button(page, '重新选择').click()
  await button(page, '预览此文件夹').click()
  await review.click()
  await expect(field(page, '未命名.mkv')).toHaveValue('')
  await field(page, '未命名.mkv').fill('归途')
  await fits(page)
  expect(state.confirmations).toEqual([])
  await button(page, '确认加入片库').click()
  await expect(page.getByText('已收录 2 部')).toBeVisible()
  expect(state.confirmations).toEqual([{ revision: 0, ticket, titles: { '未命名.mkv': '归途' } }])
  await button(page, '暂停').click()
  await button(page, '恢复').click()
  await button(page, '移除').click()
  await expect(page.getByText('这会移除片库记录，保留所有文件。')).toBeVisible()
  expect(state.actions).toEqual(['pause', 'resume'])
  await button(page, '确认移除').click()
  await expect(page.getByText('还没有连接文件夹。')).toBeVisible()
  expect(state.actions).toEqual(['pause', 'resume', 'remove'])
})

for (const organize of [false, true]) {
  test(organize ? '无挂载时通过同一 WebDAV 共享整理新下载，只需填写一次账号'
    : '无挂载时直接用 SMB 收录已有影片，挂载帮助默认折叠', async ({ page }) => {
    const state = await setup(page, false)
    await button(page, organize ? '整理新下载' : '扫描已有影片').click()
    const panel = page.locator('.fl-folders')
    await expect(panel.getByText(/同一台 NAS.*SMB.*WebDAV/)).toBeVisible()
    await expect(panel).not.toContainText(/安装助手|桌面|Docker|命令/)
    await expect(button(page, '本机片库')).toHaveCount(0)
    await expect(button(page, '本机下载')).toHaveCount(0)
    const help = panel.locator('details')
    await expect(help.getByText('/media/library')).toBeHidden()
    await help.locator('summary').click()
    await expect(help).toContainText('NAS 的容器管理')
    await expect(help.getByText('/media/library')).toBeVisible()
    await expect(help.locator('li').filter({ hasText: '/media/downloads' })).toContainText('只读')
    await fits(page)
    await help.locator('summary').click()
    await button(page, '连接局域网 NAS').click()
    await expect(panel.getByText('共享账号有读取权限即可。')).toBeVisible()
    const share = {
      kind: organize ? 'webdav' : 'smb', user: 'family', password: 'fixture-password',
      url: organize ? 'https://192.168.1.20:5006/共享' : 'smb://192.168.1.20/共享',
    }
    if (organize) await button(page, 'WebDAV').click()
    await field(page, organize ? 'WebDAV 地址' : 'NAS 地址和共享名').fill(share.url)
    await field(page, '共享账号').fill(share.user)
    await field(page, '共享密码').fill(share.password)
    await button(page, '连接并浏览').click()
    if (organize) {
      await button(page, '已完成').click()
      await button(page, '选好下载目录，下一步').click()
      await button(page, '在同一共享中选择其他文件夹').click()
      await expect(field(page, '共享密码')).toHaveCount(0)
    }
    await button(page, '影片').click()
    await button(page, '预览此文件夹').click()
    await expect(panel.getByText('确认收录范围')).toBeVisible()
    expect(state.previews).toEqual([{
      revision: 0, folder: { ...share, path: organize ? '已完成' : '影片' },
      target: organize ? { ...share, path: '影片' } : null,
    }])
    expect(state.confirmations).toEqual([])
    await button(page, organize ? '确认开启整理' : '确认加入片库').click()
    await expect(panel.getByText('已收录 2 部')).toBeVisible()
    expect(state.confirmations).toEqual([{ revision: 0, ticket, titles: {} }])
    await expect(page).toHaveURL(/\/setup$/)
    expect(page.context().pages()).toHaveLength(1)
  })
}

for (const kind of ['smb', 'webdav']) {
  test(kind + ' 权限错误可重试，取消预览不写入，确认整理时只提交预览票据', async ({ page }) => {
    const state = await setup(page)
    const smb = kind === 'smb'
    const url = smb ? 'smb://192.168.1.20/共享' : 'https://192.168.1.20:5006/共享'
    const password = field(page, '共享密码')
    for (const cancel of [true, false]) {
      await button(page, '整理新下载').click()
      await button(page, '本机下载').click()
      await button(page, '已完成').click()
      await button(page, '选好下载目录，下一步').click()
      await expect(button(page, '本机下载')).toHaveCount(0)
      await expect(page.getByText('下载来源 · 本机下载 / 已完成')).toBeVisible()
      await button(page, '连接局域网 NAS').click()
      if (!smb) await button(page, 'WebDAV').click()
      await expect(password).toHaveValue('')
      await field(page, smb ? 'NAS 地址和共享名' : 'WebDAV 地址').fill(smb ? '\\\\192.168.1.20\\共享' : url)
      await field(page, '共享账号').fill('family')
      if (cancel) {
        await password.fill('wrong')
        await button(page, '连接并浏览').click()
        await expect(page.getByRole('alert')).toHaveText('权限不足，请检查共享账号')
        expect(state.previews).toEqual([])
      }
      await password.fill('fake-nas-secret')
      await button(page, '连接并浏览').click()
      await button(page, '影片').click()
      await button(page, '预览此文件夹').click()
      await expect(page.getByText('片库可用空间 8.0 GB')).toBeVisible()
      await expect(page.getByText(/保留原件，遇到同名文件跳过/)).toBeVisible()
      await fits(page)
      expect(state.previews.at(-1)).toEqual({
        revision: 0, folder: { kind: 'local', root: 'downloads', path: '已完成' },
        target: { kind, url, path: '影片', user: 'family', password: 'fake-nas-secret' },
      })
      expect(state.confirmations).toEqual([])
      await button(page, cancel ? '取消' : '确认开启整理').click()
    }
    await expect(page.getByText('本机下载 / 已完成 → 192.168.1.20 / 影片')).toBeVisible()
    expect(state.confirmations).toEqual([{ revision: 0, ticket, titles: {} }])
    expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain('fake-nas-secret')
  })
}

// One minute of silent 16×16 VP8 black frames. Each cluster starts one second later.
const header = Buffer.from('GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwH/////////FUmpZqAq17GDD0JATYCETGF2ZldBhExhdmZEiYhA7UwAAAAAABZUrmvMrgEAAAAAAABD14EBc8WIAAAAAAAAAAGcgQAitZyDdW5kiIEAhoVWX1ZQOIOBASPjg4Q7msoA4JSwgRC6gRCagQJVsIhVt4ECVbiBAg==', 'base64')
const video = Buffer.concat([header, ...Array.from({ length: 60 }, (_, second) => {
  const frame = Buffer.from('H0O2dannggAAo6OBAACAEAIAnQEqEAAQAABHCIWFiIWEiAICAAwNYAD+/6tQgA==', 'base64')
  frame.writeUInt16BE(second * 1000, 7)
  return frame
})])


function clip(route: Route) {
  const range = route.request().headers().range?.match(/^bytes=(\d+)-(\d*)$/)
  const from = Number(range?.[1] || 0)
  const to = range?.[2] ? Math.min(Number(range[2]), video.length - 1) : video.length - 1
  return route.fulfill({
    status: range ? 206 : 200, body: video.subarray(from, to + 1), contentType: 'video/webm',
    headers: { 'Accept-Ranges': 'bytes',
      ...(range && { 'Content-Range': 'bytes ' + from + '-' + to + '/' + video.length }) },
  })
}

const session = (index: number) => String(index).padStart(32, 'f')

async function library(page: Page, deny = false, items: object[] = videos, owner = false, libretv = '') {
  await entry(page, false, owner)
  const state = { played: [] as object[], stopped: [] as string[], failMedia: false }
  await page.route('**/api/**', route => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (path === '/api/cinema/libretv') return route.fulfill({ json: { url: libretv } })
    if (path === '/api/cinema/requests') return route.fulfill({ json: { wall_only: true, items: [], follows: [] } })
    if (path === '/api/cinema/trending') return route.fulfill({ json: { source: 'collection', items: [] } })
    if (path === '/api/cinema/fnos/availability') {
      const results = req.postDataJSON().targets.map(() => ({ status: 'missing', reason: '', entry: 'none', episodes: [] }))
      return route.fulfill({ json: { mode: 'wall', configured: true, results } })
    }
    if (req.method() === 'GET') {
      if (path === local) {
        if (deny) { deny = false; return route.fulfill({ status: 403, json: { detail: '访问受限' } }) }
        return route.fulfill({ json: { items } })
      }
      if (path.startsWith(local + '/status/')) return route.fulfill({ json: { status: 'ready', message: '' } })
      expect(path).toMatch(/^\/api\/cinema\/local\/video\/[a-f0-9]{32}$/)
      return state.failMedia ? route.fulfill({ status: 404, body: '' }) : clip(route)
    }
    expect(req.method()).toBe('POST')
    expect(req.headers()['x-cinema-action']).toBe('local')
    const body = req.postDataJSON()
    if (path === local + '/stop') {
      state.stopped.push(body.token)
      return route.fulfill({ json: { stopped: true } })
    }
    expect(path).toBe(local + '/play')
    state.played.push(body)
    return route.fulfill({ json: {
      token: session(state.played.length), status: body.convert ? 'pending' : 'ready',
      message: body.convert ? '正在读取原文件' : '',
    } })
  })
  await page.goto('/cinema')
  await button(page, '本地片库').click()
  await expect(page).toHaveURL(/\/cinema\?section=local$/)
  return state
}

test('家人能在站内重试、搜索和选集，兼容播放及重进片库后保留进度，离开释放会话', async ({ page }) => {
  const state = await library(page, true)
  await expect(page.getByRole('alert')).toContainText('读取失败')
  await button(page, '刷新片库').click()
  const search = page.getByPlaceholder('搜索本地影片')
  const film = page.getByRole('button', { name: /归途.*电影/ })
  const show = page.getByRole('button', { name: /回声航线.*2 集/ })
  await expect(film).toBeVisible()
  await search.fill('无匹配')
  await expect(page.getByText('没有匹配到本地影片。')).toBeVisible()
  await search.fill('回声')
  await expect(film).toHaveCount(0)
  await show.click()
  await expect(button(page, '第 1 季 · 第 1 集')).toHaveAttribute('aria-pressed', 'true')
  const player = page.locator('video')
  await expect(player).toHaveAttribute('src', local + '/video/' + session(1))
  await button(page, '第 1 季 · 第 2 集').click()
  await expect(player).toHaveAttribute('src', local + '/video/' + session(2))
  await expect.poll(() => player.evaluate((v: HTMLVideoElement) => v.readyState >= 3)).toBeTruthy()
  await player.evaluate((v: HTMLVideoElement) => { v.pause(); v.currentTime = 24 })
  const progress = (key: string) => page.evaluate(k => localStorage.getItem('cinema.local.' + k), key)
  await expect.poll(() => progress(videos[1].id)).toBe('24')
  await button(page, '没有声音或画面？切换兼容播放').click()
  await expect(page.getByText(/正在读取原文件/)).toBeVisible()
  await expect(player).toHaveAttribute('src', local + '/video/' + session(3))
  const time = () => player.evaluate((v: HTMLVideoElement) => v.currentTime)
  await expect.poll(time).toBeGreaterThanOrEqual(24)
  await fits(page)
  await button(page, '关闭播放器').click()
  await expect(player).toHaveCount(0)
  await expect.poll(() => state.stopped).toEqual([session(1), session(2), session(3)])
  await page.reload()
  await expect(show).toContainText('续播')
  await show.click()
  await expect(button(page, '第 1 季 · 第 2 集')).toHaveAttribute('aria-pressed', 'true')
  await expect.poll(time).toBeGreaterThanOrEqual(24)
  expect(state.played).toEqual([
    { id: videos[0].id, convert: false }, { id: videos[1].id, convert: false },
    { id: videos[1].id, convert: true }, { id: videos[1].id, convert: false },
  ])
  expect(page.context().pages()).toHaveLength(1)
  await button(page, '发现').click()
  await expect.poll(() => state.stopped).toContain(session(4))
  await expect(page).toHaveURL(/\/cinema$/)
})

test('原片不能播放时仅自动转换一次，兼容失败可在影视墙重试，播放结束能进入下一集', async ({ page }) => {
  const state = await library(page)
  state.failMedia = true
  await page.getByRole('button', { name: /回声航线/ }).click()
  await expect(page.getByRole('alert')).toContainText('无法播放转换后的影片')
  expect(state.played).toEqual([{ id: videos[0].id, convert: false }, { id: videos[0].id, convert: true }])
  state.failMedia = false
  await button(page, '重试播放').click()
  const player = page.locator('video')
  await expect(player).toHaveAttribute('src', local + '/video/' + session(3))
  await expect.poll(() => player.evaluate((v: HTMLVideoElement) => v.readyState >= 3)).toBeTruthy()
  await player.evaluate((v: HTMLVideoElement) => { v.currentTime = v.duration - 0.1 })
  await button(page, '播放下一集').click()
  await expect(player).toHaveAttribute('src', local + '/video/' + session(4))
  expect(state.played.at(-1)).toEqual({ id: videos[1].id, convert: false })
  await expect.poll(() => page.evaluate(k => localStorage.getItem('cinema.local.' + k), videos[0].id)).toBe('0')
  await expect(page).toHaveURL(/\/cinema\?section=local$/)
  await button(page, '关闭播放器').click()
  await expect.poll(() => state.stopped).toContain(session(4))
})

test('已有片库重新核对整季，保留原集号并确认后才保存', async ({ page }) => {
  const state = await setup(page)
  await button(page, '扫描已有影片').click()
  await button(page, '本机片库').click()
  await button(page, '预览此文件夹').click()
  await button(page, '确认加入片库').click()
  await expect(button(page, '核对影片')).toBeVisible()
  const rows = [1, 3].map(episode => ({
    path: '电视剧/错片名.S01E0' + episode + '.mkv', match: { ...series, episode }, size: 1024 ** 3,
  }))
  await page.route('**' + folders + '/review', route => {
    expect(route.request().postDataJSON()).toEqual({ revision: 1, id, target: false })
    return route.fulfill({ json: {
      ticket, name: '本机片库', target: '', count: 2, review: 0, size: 2 * 1024 ** 3, sample: [], unknown: [],
      page: 0, more: false, skipped: 0, total: rows.length, rows,
    } })
  })
  await button(page, '核对影片').click()
  await page.locator('.fl-files input[type=checkbox]').first().check()
  await button(page, '勾选本页同季 2 个').click()
  await button(page, '纠正所选 2 个').click()
  await field(page, '正确片名').fill('归港')
  await field(page, '季号').fill('2')
  await expect(button(page, '确认保存更正')).toBeDisabled()
  await fits(page)
  await button(page, '应用纠正').click()
  await expect(page.getByText(/有 2 个更正待保存/)).toBeVisible()
  expect(state.confirmations).toHaveLength(1)
  await button(page, '确认保存更正').click()
  await expect(page.getByText('已保存更正，扫描后会更新片库。')).toBeVisible()
  expect(state.confirmations[1]).toEqual({ revision: 1, ticket, titles: {}, edits:
    Object.fromEntries(rows.map(row => [row.path, { ...row.match, title: '归港', season: 2 }])) })
})

test('同一集多个版本只计一集，选择另一版本在站内播放', async ({ page }) => {
  const alternate = { ...videos[0], id: '5'.repeat(32), quality: '1080p', size: 1024 ** 3 }
  const state = await library(page, false, [
    { ...videos[0], quality: '4k', size: 2 * 1024 ** 3 }, alternate, videos[1],
  ])
  await page.getByRole('button', { name: /回声航线.*2 集.*多版本/ }).click()
  await button(page, '版本 2 · 1080P · 1.0 GB').click()
  await expect.poll(() => state.played.at(-1)).toEqual({ id: alternate.id, convert: false })
  await expect(button(page, '第 1 季 · 第 1 集')).toHaveAttribute('aria-pressed', 'true')
  await fits(page)
  await button(page, '第 1 季 · 第 2 集').click()
  await expect(page.getByRole('group', { name: '选择版本' })).toHaveCount(0)
  await expect.poll(() => state.played.at(-1)).toEqual({ id: videos[1].id, convert: false })
})

test('主动查找 TMDB 只发送片名，选中同名影片后以预览票据保存编号', async ({ page }) => {
  const state = await setup(page)
  const path = '未命名目录/未知文件.mkv'
  await page.route('**' + folders + '/preview', route => route.fulfill({ json: {
    ticket, name: '本机片库', target: '', count: 0, review: 1, size: 0, sample: [], unknown: [path],
    page: 0, more: false, skipped: 0, total: 1, rows: [{ path, match: null, size: 1024 ** 3 }],
  } }))
  const queries: object[] = []
  await page.route('**/api/cinema/search', route => {
    queries.push(route.request().postDataJSON())
    return route.fulfill({ json: { source: 'tmdb', items: ['晨光', '晚霞'].map((original, index) => ({
      kind: 'movie', id: 'movie-' + (123 + index), title: '归港', year: '2024', original, poster: null,
    })) } })
  })
  await button(page, '扫描已有影片').click()
  await button(page, '本机片库').click()
  await button(page, '预览此文件夹').click()
  await button(page, '跳过此文件').click()
  await expect(page.locator('.fl-files')).toContainText('待保存 · 已跳过')
  await button(page, '恢复收录').click()
  await expect(page.locator('.fl-files')).not.toContainText('待保存')
  await page.locator('.fl-files').getByRole('button', { name: '核对', exact: true }).click()
  await field(page, '正确片名').fill('归港')
  expect(queries).toEqual([])
  await button(page, '查找 TMDB').click()
  await page.getByRole('button', { name: /归港.*晚霞/ }).click()
  await expect(page.getByText('已匹配 TMDB · 124')).toBeVisible()
  expect(queries).toEqual([{ query: '归港', kind: 'all' }])
  await button(page, '应用纠正').click()
  expect(state.confirmations).toEqual([])
  await button(page, '确认加入片库').click()
  await expect.poll(() => state.confirmations).toEqual([{ revision: 0, ticket, titles: {},
    edits: { [path]: { title: '归港', year: '2024', season: 0, episode: 0, tmdb: 124 } } }])
})

test('同名同年但 TMDB 编号不同的电影分开显示', async ({ page }) => {
  const item = { ...videos[2], ambiguous: true, size: 1024 ** 3 }
  const state = await library(page, false, [
    { ...item, tmdb: 123 }, { ...item, tmdb: 456, id: '6'.repeat(32) },
  ])
  await expect(page.getByRole('button', { name: /归途.*TMDB/ })).toHaveCount(2)
  await page.getByRole('button', { name: /归途.*TMDB 456/ }).click()
  await expect.poll(() => state.played.at(-1)).toEqual({ id: '6'.repeat(32), convert: false })
  await expect(page.getByRole('group', { name: '选择版本' })).toHaveCount(0)
})

for (const owner of [false, true]) {
  test((owner ? '管理员' : '家人') + '查看空网盘片库时只提供对应入口', async ({ page }) => {
    await library(page, false, videos, owner)
    await page.route('**/api/cinema/local/cloud', route => route.fulfill({ json: { items: [] } }))
    await page.goto('/cinema?section=local#drive-library')
    await page.reload()
    const shelf = page.locator('.fm-shelf')
    if (owner) {
      await expect(shelf.getByRole('link', { name: '设置网盘片库' })).toHaveAttribute('href', '/setup#drive-library')
    } else {
      await expect(shelf).toContainText('尚无已共享的影片')
      await expect(shelf.getByRole('link')).toHaveCount(0)
    }
    await fits(page)
  })
}

test('打开网盘片库设置，用转存目录只读预览，确认后才共享并更新', async ({ page }) => {
  const { config } = await setup(page)
  const requests: string[] = []
  const collection = { source: '/家庭电影', shared: false, scanned: true, automatic: false, running: false,
    count: 0, review: 0, ignored: 0, message: '扫描完成，未修改网盘文件。' }
  const drive = { drive: 'baidu', connected: true, web_session: true, receiving: true, installed: true,
    destination: collection.source, collection: undefined as typeof collection | undefined }
  const state = { ai_enabled: false, revision: 0, drives: [{ drive: 'quark', connected: false }, drive] }
  await page.route('**/api/admin/fnos/skills**', route => {
    const req = route.request()
    if (req.method() === 'GET') return route.fulfill({ json: state })
    if (req.url().endsWith('/items')) return route.fulfill({ json: { total: 0, items: [] } })
    const { action } = req.postDataJSON()
    expect(req.postDataJSON()).toEqual({ action, drive: 'baidu', revision: state.revision })
    requests.push(action)
    if (action === 'preview_saved') drive.collection = collection
    else if (action === 'share_watch') Object.assign(collection, { shared: true, automatic: true })
    else throw new Error('意外操作')
    state.revision = ++config.revision
    return route.fulfill({ json: state })
  })
  await page.goto('/setup#drive-library')
  await page.reload()
  await expect(button(page, '只读扫描保存目录')).toBeVisible()
  expect(requests).toEqual([])
  await button(page, '只读扫描保存目录').click()
  await expect(page.getByText(/尚未识别出影片/)).toBeVisible()
  expect(requests).toEqual(['preview_saved'])
  await fits(page)
  await button(page, '共享并每 30 分钟只读更新').click()
  await expect(page.getByRole('link', { name: '查看网盘片库' })).toHaveAttribute('href', '/cinema?section=local#drive-library')
  await expect(button(page, '关闭家庭共享')).toBeVisible()
  await expect(button(page, '暂停定时整理')).toBeVisible()
  expect(requests).toEqual(['preview_saved', 'share_watch'])
  await fits(page)
})

test('网盘片库按需读取，按季集合并多盘版本，按片名打开 LibreTV', async ({ page, context }) => {
  const libretv = 'https://libretv.test/'
  await library(page, false, videos, false, libretv)
  let reads = 0
  let lookups = 0
  await context.route('https://libretv.test/**', route => {
    expect(new URL(route.request().url()).searchParams.get('s')).toBe('雾港')
    lookups++
    return route.fulfill({ body: 'LibreTV' })
  })
  await page.route('**/api/cinema/local/cloud', route => {
    reads++
    return route.fulfill({ json: { items: [
      { ...series, id: 'q1', title: '雾港', drive: 'quark', size: 1342177280, quality: '1080p' },
      { ...series, id: 'b1', title: '雾港', drive: 'baidu', size: 2684354560, quality: '4k' },
      { ...series, id: 'b2', title: '雾港', drive: 'baidu', episode: 2, size: 2147483648, quality: '4k' },
    ] } })
  })
  expect(reads).toBe(0)
  await page.getByText('网盘片库', { exact: true }).click()
  await page.getByRole('button', { name: /雾港.*2 集/ }).click()
  expect(reads).toBe(1)
  const list = page.locator('.fm-versions li')
  await expect(list).toHaveCount(3)
  await expect(list.first()).toContainText('百度网盘 · 第 1 季 · 第 1 集 · 4K')
  await expect(list.nth(1)).toContainText('夸克网盘')
  await fits(page)
  expect(lookups).toBe(0)
  const popup = context.waitForEvent('page')
  await page.getByRole('link', { name: '在 LibreTV 搜索' }).click()
  const tab = await popup
  await tab.waitForURL(url => url.origin === new URL(libretv).origin)
  await tab.close()
  expect(lookups).toBe(1)
  await button(page, '刷新网盘片库').click()
  await expect(list).toHaveCount(0)
  await expect.poll(() => reads).toBe(2)
})
