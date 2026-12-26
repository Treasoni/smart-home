import { expect, type Page } from '@playwright/test'

export async function restoreWebGL(page: Page) {
  const canvas = page.getByRole('img', { name: '3D 户型预览' }).locator('canvas')
  const restored = await canvas.evaluate(element => {
    const gl = (element as HTMLCanvasElement).getContext('webgl2')
    const extension = gl?.getExtension('WEBGL_lose_context')
    if (!extension) return false
    return new Promise<boolean>(resolve => {
      const timer = setTimeout(() => resolve(false), 5000)
      element.addEventListener('webglcontextlost', event => {
        event.preventDefault()
        setTimeout(() => extension.restoreContext(), 160)
      }, { once: true })
      element.addEventListener('webglcontextrestored', () => {
        clearTimeout(timer)
        requestAnimationFrame(() => requestAnimationFrame(() => resolve(true)))
      }, { once: true })
      extension.loseContext()
    })
  })
  expect(restored).toBe(true)
}
