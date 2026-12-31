import { expect, test, type Page } from '@playwright/test'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const series = { id: 'tv-3109', title: '星海小队', kind: 'tv', year: '2020' }

async function wall(page: Page, family = false) {
  const state = { mapped: false, saved: 0, checks: 0, resources: 0, expires: false }
  const path = '/api/admin/fnos/follows/series/numbering'
  const episodes = Array.from({ length: 254 }, (_, index) => ({
    episode: index + 1, season: 2, aired: index < 253, air_date: null,
    status: index === 253 ? 'upcoming' : index === 0 ? 'present' : 'missing',
    ...(index === 0 ? { indexed: true, quality: '720p' } : index === 1 ? { job: 'child' } : {}),
  }))
  await page.route(/\/cinema(\?.*)?$/, async route => {
    const res = await route.fetch()
    const attrs = family ? 'data-fnos data-cinema-lan' : 'data-fnos'
    await route.fulfill({ response: res, body: (await res.text()).replace('<html ', '<html ' + attrs + ' ') })
  })
  await page.route('https://**', route => route.abort())
  await page.route('**/api/**', async route => {
    const req = route.request()
    const url = new URL(req.url()).pathname
    const json = (payload: object) => route.fulfill({ json: payload })
    if (url === '/api/cinema/libretv') return json({ url: '' })
    if (url === '/api/cinema/trending') return json({ source: 'unconfigured', items: [] })
    if (url === '/api/cinema/fnos/availability') return json({ mode: 'wall', configured: true,
      results: req.postDataJSON().targets.map(() => ({ status: 'missing', entry: 'none', reason: '', episodes: [] })) })
    if (url === '/api/cinema/requests') {
      return json({ wall_only: true, items: [
        { target: { ...series, season: 2, episode: 2 }, id: 'child', managed: true, status: 'review',
          attempts: 1, updated_at: 1234, candidate_count: 2, message: '待核对', next_run: null },
      ], follows: [{ id: 'series', status: 'tracking', target: series, mode: 'all', message: '正在补集',
        next_run: null, episodes, numbering: state.mapped ? [{ season: 2, offset: 36 }] : [], coverage: [
          { provider: '夸克网盘', episodes: [[2, 2], [2, 3]] }, { provider: '百度网盘', episodes: [[2, 201]] },
        ] }] })
    }
    if (url === '/api/cinema/requests/child/resources') {
      state.resources++
      return json({ items: [], review_count: 1, expires_in: 30, unchecked: 0, unmatched: 1 })
    }
    expect(url).toBe(path)
    expect(req.headers()['x-smart-home']).toBe('1')
    const data = req.postDataJSON()
    expect(data.season).toBe(2)
    if (data.action === 'preview') {
      state.checks++
      if (data.first != null) expect(data.first).toBe(37)
      return json({ season: 2, offset: 36, ticket: 'ticket', episodes: episodes.map(row => row.episode), configured: state.mapped })
    }
    expect(data).toEqual({ season: 2, ticket: 'ticket', confirmed: true, action: state.mapped ? 'clear' : 'apply' })
    if (state.expires) return route.fulfill({ status: 409, json: { detail: '目录已更新，请重新预览' } })
    state.mapped = data.action === 'apply'
    state.saved++
    return json({ ok: true })
  })
  await page.goto('/cinema?section=saved')
  await button(page, '查看进度').click()
  return state
}

test('长番按百集翻页，已播缺口分给不同分享，逐集可展开人工核验', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 })
  const state = await wall(page)
  const rule = page.getByRole('article', { name: '星海小队 · 全集' })
  await expect(rule).toContainText('已有 1 / 253 集')
  await expect(rule).toContainText('本季还缺 252 集')
  await expect(rule).toContainText('预计可补 3 集')
  await expect(rule).toContainText('仍在寻找第 4–200、202–253 集')
  await expect(rule.locator('.fn-ep')).toHaveCount(100)
  expect(state.resources).toBe(0)
  await button(page, '查看可用资源').click()
  await expect(button(page, '核对文件（1）')).toBeVisible()
  expect(state.resources).toBe(1)
  await page.getByRole('button', { name: /百度网盘 · 分享 2/ }).click()
  await expect(rule.locator('.fn-ep')).toHaveCount(54)
  await expect(button(page, '第2季第201集 · 缺集')).toHaveAttribute('aria-pressed', 'true')
  await expect(button(page, '查看可用资源')).toHaveCount(0)
  await page.getByLabel('选择集数范围').selectOption('0')
  await expect(button(page, '第2季第1集 · 已入库')).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: /百度网盘 · 分享 2/ }).click()
  await expect(button(page, '第2季第201集 · 缺集')).toHaveAttribute('aria-pressed', 'true')
  await page.getByLabel('选择集数范围').selectOption('0')
  await expect(rule).toContainText('已有共享片库记录 · 720p')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})

test('连续编号核对后才保存，可移除，过期不自动重试', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const state = await wall(page)
  await page.getByText('动漫连续编号').click()
  const numbering = page.getByLabel('第 2 季第 1 集在资源中是第几集？')
  await numbering.fill('37.5')
  await expect(button(page, '预览编号')).toBeDisabled()
  expect(state.checks).toBe(0)
  await numbering.fill('37')
  await button(page, '预览编号').click()
  await expect(page.getByLabel('编号对照')).toContainText('资源第 37 集 → 第 2 季第 1 集')
  expect(state.checks).toBe(1)
  expect(state.saved).toBe(0)
  await button(page, '返回修改').click()
  expect(state.saved).toBe(0)
  await button(page, '预览编号').click()
  state.expires = true
  await button(page, '确认使用编号').click()
  await expect(page.getByRole('alert')).toContainText('目录已更新')
  expect(state.saved).toBe(0)
  state.expires = false
  await button(page, '预览编号').click()
  await button(page, '确认使用编号').click()
  await expect(page.getByText('现有规则 · 第 2 季第 1 集对应资源第 37 集')).toBeVisible()
  await button(page, '移除编号规则').click()
  await expect(button(page, '确认移除编号规则')).toBeVisible()
  expect(state.saved).toBe(1)
  await button(page, '确认移除编号规则').click()
  await expect(page.getByText('已移除编号规则。')).toBeVisible()
  expect(state.saved).toBe(2)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})

test('家人只能查看追剧线索，不能改编号或打开管理员文件面板', async ({ page }) => {
  const state = await wall(page, true)
  await button(page, '查看可用资源').click()
  await expect(page.getByText(/暂未核验到/)).toBeVisible()
  await expect(page.getByText('动漫连续编号')).toHaveCount(0)
  await expect(button(page, '核对文件（1）')).toHaveCount(0)
  expect([state.checks, state.saved]).toEqual([0, 0])
})
