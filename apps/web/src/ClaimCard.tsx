import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { ArrowRight, CircleAlert, Image, RotateCw, ScanLine, ShieldCheck } from 'lucide-react'
import type { Claim } from './accounts'

const cardPattern = /^HOME1:([A-HJ-NP-Z2-9]{16}):([A-HJ-NP-Z2-9]{20})$/
const unreadable = '未识别到认领卡，请选清晰的二维码图片或手动输入。'

async function read(source: HTMLVideoElement | ImageBitmap, width: number, height: number) {
  const { default: jsQR } = await import('jsqr')
  const scale = Math.min(1, 1280 / Math.max(width, height))
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(width * scale)
  canvas.height = Math.round(height * scale)
  const context = canvas.getContext('2d')!
  context.drawImage(source, 0, 0, canvas.width, canvas.height)
  const data = context.getImageData(0, 0, canvas.width, canvas.height)
  return jsQR(data.data, data.width, data.height, { inversionAttempts: 'attemptBoth' })?.data
}

function Camera({ onRead, close }: { onRead: (text: string) => void; close: (message?: string) => void }) {
  const video = useRef<HTMLVideoElement>(null)
  const found = useEffectEvent(onRead)
  const stop = useEffectEvent(close)
  useEffect(() => {
    let stopped = false
    let timer: number | undefined
    let stream: MediaStream | undefined
    const element = video.current!
    const release = () => {
      stopped = true
      clearTimeout(timer)
      stream?.getTracks().forEach(track => track.stop())
      element.srcObject = null
    }
    async function scan() {
      if (stopped) return
      try {
        if (element.readyState >= 2) {
          const result = await read(element, element.videoWidth, element.videoHeight)
          if (stopped) return
          if (result) return found(result)
        }
        timer = window.setTimeout(scan, 240)
      } catch {
        if (!stopped) stop(unreadable)
      }
    }
    async function start() {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' }, audio: false })
        if (stopped) return release()
        element.srcObject = stream
        await element.play()
        void scan()
      } catch {
        if (!stopped) stop('无法打开相机，请选择图片或手动输入认领码。')
      }
    }
    const hide = () => { if (document.hidden) { release(); stop() } }
    void start()
    document.addEventListener('visibilitychange', hide)
    return () => { release(); document.removeEventListener('visibilitychange', hide) }
  }, [])
  return <div className="claim-camera">
    <video muted playsInline ref={video} aria-label="将认领卡二维码对准相机" />
    <button type="button" className="secondary" onClick={() => close()}>停止扫描</button>
  </div>
}

export function ClaimCard({ claim, accept, refresh, message }: {
  claim: Claim; accept: (code: string) => void; refresh: () => void; message: string
}) {
  const [error, setError] = useState(message)
  const [camera, setCamera] = useState(false)
  const [reading, setReading] = useState(false)
  const file = useRef<HTMLInputElement>(null)
  const device = claim.device_id.match(/.{4}/g)?.join('-')

  function scan(text: string) {
    setCamera(false)
    const match = cardPattern.exec(text)
    if (!match) return setError('请扫描 Home 认领卡上的二维码。')
    if (match[1] !== claim.device_id) return setError('设备编号不符，请检查卡片和家庭入口。')
    accept(match[2])
  }

  async function fromImage(image: File) {
    if (image.size > 12 * 1024 * 1024 || !/^image\/(jpeg|png|webp)$/.test(image.type)) {
      return setError('请选择 12 MB 以内的 JPG、PNG 或 WebP 图片。')
    }
    setReading(true)
    setError('')
    try {
      const bitmap = await createImageBitmap(image)
      try {
        const text = await read(bitmap, bitmap.width, bitmap.height)
        if (text) scan(text)
        else setError(unreadable)
      } finally {
        bitmap.close()
      }
    } catch {
      setError(unreadable)
    } finally {
      setReading(false)
    }
  }

  return <form className="login-form claim-form" onSubmit={event => {
    event.preventDefault()
    if (reading || camera || !claim.issued) return
    const code = String(new FormData(event.currentTarget).get('card')).replace(/[ -]/g, '')
    if (!/^[A-HJ-NP-Z2-9]{20}$/i.test(code)) return setError('请输入卡片上的 20 位认领码。')
    accept(code.toUpperCase())
  }}>
    <h1>认领这台 Home</h1>
    <p className="subtitle">首次使用，先核对认领卡上的设备编号。</p>
    <div className="claim-device"><span>设备编号</span><code>{device}</code></div>
    {!claim.issued ? <>
      <p className="subtitle">本机还没有认领卡。预装盒子请联系安装人员，NAS 自装请在中枢容器终端运行以下命令，妥善保管输出。</p>
      <code className="claim-command">python -m app.claim issue</code>
      <button type="button" className="primary" onClick={refresh}><RotateCw />已领卡，重新检查</button>
    </> : camera ? <Camera onRead={scan} close={reason => { setCamera(false); setError(reason ?? '') }} /> : <>
      <div className="claim-actions">
        <button type="button" disabled={reading} className="secondary" onClick={() => {
          setError(''); setCamera(true)
        }}><ScanLine size={19} />扫描认领卡</button>
        <button type="button" disabled={reading} className="secondary" onClick={() => file.current?.click()}>
          <Image size={18} />{reading ? '识别中…' : '选择图片'}
        </button>
        <input ref={file} hidden type="file" accept="image/jpeg,image/png,image/webp" onChange={event => {
          const image = event.target.files?.[0]
          event.target.value = ''
          if (image) void fromImage(image)
        }} />
      </div>
      <label className="field">认领码
        <input name="card" autoComplete="off" autoCapitalize="characters" spellCheck={false} disabled={reading}
          maxLength={40} placeholder="也可手动输入 20 位认领码" onChange={() => setError('')} />
      </label>
      {error && <p role="alert" className="error-text"><CircleAlert size={16} />{error}</p>}
      <button type="submit" className="primary" disabled={reading}>下一步<ArrowRight /></button>
    </>}
    <p className="local-note"><ShieldCheck size={16} />本地认领，无需互联网</p>
  </form>
}
