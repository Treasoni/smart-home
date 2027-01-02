// UI/transport selection only. The phone validates the origin, server key and
// allowed request on every connection. A user agent never grants permissions.
export const isAndroidHome = navigator.userAgent.includes('SmartHomeLink/1 Android')
export const isNativeHome = isAndroidHome || navigator.userAgent.includes('SmartHomeLink/1 iOS')

let next = 0
const waiting = new Map<number, (response?: Response) => void>()
const channel = isAndroidHome ? new Promise<MessagePort>(resolve => {
  function attached(event: MessageEvent) {
    if (event.source !== null || event.data !== 'home-lan-v1' || event.ports.length !== 1) return
    window.removeEventListener('message', attached)
    const port = event.ports[0]
    port.onmessage = ({ data }) => {
      const reply = JSON.parse(data)
      const done = waiting.get(reply.id)
      if (!done) return
      if (!reply.status) return done()
      done(new Response(reply.status === 204 ? null : reply.body, {
        status: reply.status,
        headers: reply.code ? { 'X-Error-Code': reply.code } : {},
      }))
    }
    resolve(port)
  }
  window.addEventListener('message', attached)
}) : undefined

// WebView's shouldInterceptRequest cannot expose a POST body. Transfer writes
// once, on a port delivered to the verified top frame. No fallback/replay.
export async function androidWrite(path: string, options: RequestInit) {
  if (!channel) throw Error()
  const signal = options.signal ?? AbortSignal.timeout(30000)
  const headers: Record<string, string> = {}
  new Headers(options.headers).forEach((value, name) => { headers[name] = value })
  const body = options.body
  const binary = body instanceof Blob || body instanceof ArrayBuffer
  const bytes = binary ? new Uint8Array(body instanceof Blob ? await body.arrayBuffer() : body) : null
  if (bytes && bytes.length > 20 * 1024 * 1024) throw Error()
  signal.throwIfAborted()
  const id = ++next
  return new Promise<Response>((resolve, reject) => {
    let active: MessagePort | undefined
    function cancel() {
      try { active?.postMessage(JSON.stringify({ id, cancel: true })) } finally { finish() }
    }
    function finish(response?: Response) {
      waiting.delete(id)
      signal.removeEventListener('abort', cancel)
      window.removeEventListener('offline', cancel)
      if (response) resolve(response)
      else reject(Error())
    }
    waiting.set(id, finish)
    signal.addEventListener('abort', cancel, { once: true })
    window.addEventListener('offline', cancel, { once: true })
    channel.then(port => {
      if (!waiting.has(id)) return
      active = port
      if (bytes) {
        for (let offset = 0; offset < bytes.length; offset += 24576) {
          const chunk = btoa(String.fromCharCode(...bytes.subarray(offset, offset + 24576)))
          port.postMessage(JSON.stringify({ id, chunk }))
        }
      }
      port.postMessage(JSON.stringify({ id, method: options.method, path, headers, binary, body: binary ? '' : body }))
    }).catch(cancel)
  })
}
