import { expect, test, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'

const device = 'ABCD2345EFGH6789'
const code = 'F2JKL3MN4PQ5RS6TU7VW'
const qr = (id: string) => {
  const python = process.platform === 'win32' ? '../api/.venv/Scripts/python.exe' : '../api/.venv/bin/python'
  const card = execFileSync(python, ['-c',
    "import sys; sys.path.insert(0, '../api'); from app.claim import print_card; print_card(sys.argv[1], sys.argv[2], html=True)",
    id, code], { encoding: 'utf8' })
  return { name: 'card.png', mimeType: 'image/png', buffer: Buffer.from(card.match(/base64,([^"]+)/)![1], 'base64') }
}

async function setup(page: Page, issued = true) {
  const state = { issued, requests: [] as Record<string, string>[] }
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    if (path === '/api/auth/session') return route.fulfill({ json: {
      setup_required: true, box: true, user: null, claim: { device_id: device, issued: state.issued },
    } })
    if (path === '/api/auth/setup') {
      expect(route.request().headers()['x-smart-home']).toBe('1')
      state.requests.push(route.request().postDataJSON())
      return route.fulfill({ status: 403, json: { detail: '认领码不正确或已失效，请核对本机认领卡' } })
    }
    return route.abort()
  })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '认领这台 Home' })).toBeVisible({ timeout: 4000 })
  await expect(page.getByText('ABCD-2345-EFGH-6789')).toBeVisible()
  return state
}

test('安装端发卡后可手输，仅在创建管理员时提交，失败可换卡', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 })
  const state = await setup(page, false)
  await expect(page.getByLabel('认领码', { exact: true })).toHaveCount(0)
  await expect(page.getByText(/app.claim issue/)).toBeVisible()
  state.issued = true
  await page.getByRole('button', { name: '已领卡，重新检查' }).click()
  const input = page.getByLabel('认领码', { exact: true })
  await input.fill('wrong')
  await page.getByRole('button', { name: '下一步' }).click()
  await expect(page.getByRole('alert')).toContainText('20 位')
  await input.fill('f2jk-l3mn-4pq5-rs6t-u7vw')
  await page.getByRole('button', { name: '下一步' }).click()
  await expect(page.getByRole('heading', { name: '创建管理员' })).toBeVisible()
  expect(state.requests).toHaveLength(0)
  const password = process.env.SMART_HOME_E2E_PASSWORD!
  await page.getByLabel('用户名').fill('家人')
  await page.getByLabel('密码', { exact: true }).fill(password)
  await page.getByLabel('确认密码', { exact: true }).fill(password)
  await page.getByRole('button', { name: '创建并进入' }).click()
  await expect(page.getByRole('alert')).toContainText('已失效')
  expect(state.requests).toEqual([{ username: '家人', password, claim_code: code }])
  await expect(input).toHaveValue('')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})

test('本机识别打印卡，错卡与普通网址不会提交或跳转', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 760 })
  const state = await setup(page)
  const input = page.locator('input[type=file]')
  await input.setInputFiles(qr('ZZZZ2345EFGH6789'))
  await expect(page.getByRole('alert')).toContainText('设备编号不符')
  await input.setInputFiles({ name: 'invalid.png', mimeType: 'image/png', buffer: Buffer.from('invalid') })
  await expect(page.getByRole('alert')).toContainText('未识别')
  const python = process.platform === 'win32' ? '../api/.venv/Scripts/python.exe' : '../api/.venv/bin/python'
  const buffer = execFileSync(python, ['-c', "import sys, qrcode; qrcode.make('https://other.invalid/').save(sys.stdout.buffer, format='PNG')"])
  await input.setInputFiles({ name: 'url.png', mimeType: 'image/png', buffer })
  await expect(page.getByRole('alert')).toContainText('请扫描 Home 认领卡')
  await input.setInputFiles(qr(device))
  await expect(page.getByRole('heading', { name: '创建管理员' })).toBeVisible()
  await page.getByRole('button', { name: '重新选卡' }).click()
  await expect(page.getByLabel('认领码', { exact: true })).toHaveValue('')
  expect(state.requests).toHaveLength(0)
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage, location.href]))).not.toContain(code)
})

test('关掉相机权限后可改为手动输入', async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {
    value: () => Promise.reject(new DOMException('unavailable', 'NotAllowedError')),
  }))
  await setup(page)
  await page.getByRole('button', { name: '扫描认领卡' }).click()
  await expect(page.getByRole('alert')).toContainText('相机')
  await expect(page.getByLabel('认领码', { exact: true })).toBeEditable()
})

test('相机识别深色终端的反色认领卡，完成后立即停止取景', async ({ page }) => {
  await page.addInitScript(src => {
    Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {
      value: async () => {
        const image = document.createElement('img')
        image.src = src
        await image.decode()
        const canvas = document.createElement('canvas')
        canvas.width = canvas.height = image.width
        const context = canvas.getContext('2d')!
        context.filter = 'invert(1)'
        const stream = canvas.captureStream(12)
        const track = stream.getVideoTracks()[0]
        const timer = window.setInterval(() => {
          if (track.readyState === 'ended') {
            document.documentElement.dataset.cameraStopped = 'true'
            clearInterval(timer)
          } else context.drawImage(image, 0, 0)
        }, 70)
        return stream
      },
    })
  }, 'data:image/png;base64,' + qr(device).buffer.toString('base64'))
  const state = await setup(page)
  await page.getByRole('button', { name: '扫描认领卡' }).click()
  await expect(page.getByRole('heading', { name: '创建管理员' })).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('data-camera-stopped', 'true')
  expect(state.requests).toHaveLength(0)
})
