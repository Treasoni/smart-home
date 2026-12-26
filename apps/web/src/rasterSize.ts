// Inspect dimensions before asking the browser to allocate a decoded bitmap.
export function imageSize(data: Uint8Array, mime: string) {
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength)
  if (mime === 'image/png' && view.getUint32(0) === 0x89504e47 && view.getUint32(12) === 0x49484452) {
    return [view.getUint32(16), view.getUint32(20)]
  }
  if (mime === 'image/jpeg' && view.getUint16(0) === 0xffd8) {
    let pos = 2
    while (pos + 8 < data.length && data[pos++] === 0xff) {
      if (data[pos] === 0xff) continue
      const marker = data[pos++]
      if ([0xc0, 0xc1, 0xc2].includes(marker)) return [view.getUint16(pos + 5), view.getUint16(pos + 3)]
      const length = view.getUint16(pos)
      if (length < 2) break
      pos += length
    }
  }
  throw new Error('贴图格式无效，仅支持 PNG 或 JPEG')
}
