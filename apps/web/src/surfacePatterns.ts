import type { Finish } from './surfaces'

type Kind = Finish['material']
const size = 512
const tiles = new Map<Kind, HTMLCanvasElement>()
const images = new Map<Kind, string>()

// Fixed seed and wrapped lattice coordinates make the grain repeat exactly,
// including at the boundaries of a cropped or rotated swatch.
function random(x: number, y: number) {
  const n = Math.imul(x + 729, 0x1f123bb5) ^ Math.imul(y + 3701, 0x5f356495)
  const value = Math.imul(n ^ n >>> 16, 0x45d9f3b)
  return ((value ^ value >>> 16) >>> 0) / 4294967296
}

function noise(x: number, y: number, cols: number, rows = cols) {
  const u = x * cols / size, v = y * rows / size
  const ix = Math.floor(u), iy = Math.floor(v)
  const x0 = (ix + cols) % cols, y0 = (iy + rows) % rows
  const x1 = (x0 + 1) % cols, y1 = (y0 + 1) % rows
  const a = u - ix, b = v - iy
  const s = a * a * (3 - 2 * a), t = b * b * (3 - 2 * b)
  return (1 - t) * (random(x0, y0) * (1 - s) + random(x1, y0) * s)
    + t * (random(x0, y1) * (1 - s) + random(x1, y1) * s) - .5
}

function oak(x: number, y: number) {
  // Two staggered planks per course. Bend the growth rings around occasional knots.
  const row = y >> 5, along = (x + row * 97) % size
  const board = along >> 8, u = along % 256, v = y % 32
  if (!u || !v) return 153 + 28 * random(x, y)
  const dx = (u - 40 - random(board, row + 8) * 176) / 3
  const dy = v - 8 - random(board, row + 61) * 16
  const r = Math.hypot(dx, dy)
  const knot = random(board, row + 17) < .35 ? Math.exp(-r * r / 65) : 0
  const grain = y + noise(x, y, 6, 24) * 6 + noise(x, y, 14, 64) * 2 - knot * dy * 1.8
  const ring = Math.sin(grain * 1.45 + noise(x, grain, 6, 64) * 4)
  return 223 + random(board, row) * 23 + noise(x, grain, 11, 231) * 28
    + noise(x, grain, 23, 89) * 16 + random(x, y) * 8 - 14 * ring ** 6
    - knot * (22 + 16 * Math.cos(r * 2.5)) + (v === 1 || u === 1 ? 14 : 0)
}

function marble(x: number, y: number) {
  const cloud = noise(x, y, 4) * 54 + noise(x, y, 8) * 23 + noise(x, y, 16) * 13
  const crack = cloud + noise(x, y, 36) * 7 + noise(x, y, 85) * 4 + noise(x, y, 190) * 2
  // Shear the grain along a diagonal and split the primary vein into filaments.
  const vein = noise(x, y + x + crack, 3, 5) * 96 + crack * .38
  const branch = vein + crack * .9
  const fine = noise(x - crack, y + crack, 5) * 120
  return 247 + cloud * .4 + random(x, y) * 4 - 66 / (1 + vein ** 2)
    - 29 / (1 + (vein / 7) ** 2) - 42 / (1 + branch ** 2) - 19 / (1 + fine ** 2)
}

function stone(x: number, y: number, material: Kind) {
  const cloud = noise(x, y, 4) * 21 + noise(x, y, 10) * 19 + noise(x, y, 24) * 14
    + noise(x, y, 66) * 11 + noise(x, y, 180) * 9
  const grain = random(x, y)
  if (material === 'tile') {
    const u = x % 256, v = y % 256
    const edge = Math.min(u, v, 255 - u, 255 - v)
    if (edge < 2) return 144 + grain * 23
    if (edge === 2) return u === 2 || v === 2 ? 255 : 191
    return 237 + random(x >> 8, y >> 8) * 9 + cloud * .58 + grain * 5
  }
  if (material === 'brick') {
    const row = Math.floor(y * 12 / size)
    const along = (x + row % 2 * 64) % size
    const u = along % 128, v = y - row * size / 12
    const edge = Math.min(u, 128 - u, v, size / 12 - v) + noise(x, y, 104) * 2
    if (edge < 2.6) return 243 + cloud * .6 + grain * 12
    const bevel = edge < 4.4 ? (u < 5 || v < 5 ? 21 : -41) : 0
    return 187 + random(along >> 7, row) * 43 + cloud * 1.6 + 24 * grain + bevel
  }
  return 230 + cloud * 1.5 + grain * 15 - (grain < .013 ? 40 : 0)
}

// Reuse one small neutral image per preset in the palette, plan and WebGL.
// Tint and physical repeat size are properties of each surface, not the pixels.
export function patternCanvas(material: Kind) {
  if (material === 'paint' || material === 'texture' || typeof document === 'undefined') return
  const cached = tiles.get(material)
  if (cached) return cached
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = size
  const context = canvas.getContext('2d')
  if (!context) return
  const pixels = context.createImageData(size, size)
  const { data } = pixels
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const tone = material === 'oak' ? oak(x, y) : material === 'marble' ? marble(x, y) : stone(x, y, material)
      const offset = (y * size + x) * 4
      data[offset] = data[offset + 1] = data[offset + 2] = tone
      data[offset + 3] = 255
    }
  }
  context.putImageData(pixels, 0, 0)
  tiles.set(material, canvas)
  return canvas
}

export function patternImage(material: Kind): string {
  const cached = images.get(material)
  if (cached) return cached
  const url = patternCanvas(material)?.toDataURL('image/webp', .92) ?? ''
  if (url) images.set(material, url)
  return url
}
