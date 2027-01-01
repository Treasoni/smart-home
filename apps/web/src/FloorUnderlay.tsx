import { useEffect, useRef, useState, type PointerEvent } from 'react'
import { ImagePlus, Eye, EyeOff, Ruler, Trash2 } from 'lucide-react'
import { Modal } from './Dialogs'
import { imageSize } from './rasterSize'
import { clamp, type Point } from './plan'

type Picture = { url: string; width: number; height: number }
type RulerPoints = [Point, Point]
export type Underlay = Point & {
  url: string; width: number; depth: number; opacity: number; hidden: boolean
  picture: Picture; ruler: RulerPoints; cm: number
}

export function useUnderlays(level: string, open: boolean) {
  const [layers, setLayers] = useState<Map<string, Underlay>>(new Map())
  const [editing, setEditing] = useState(open)
  const refs = useRef(new Set<string>())
  useEffect(() => {
    const urls = refs.current
    return () => { for (const url of urls) URL.revokeObjectURL(url) }
  }, [])
  const value = layers.get(level)
  function change(next?: Underlay) {
    if (value && value.url !== next?.url) {
      URL.revokeObjectURL(value.url)
      refs.current.delete(value.url)
    }
    const copy = new Map(layers)
    if (next) { copy.set(level, next); refs.current.add(next.url) }
    else copy.delete(level)
    setLayers(copy)
    setEditing(false)
  }
  return { value, controls: <>
    <div className="fp-underlay">
      <button onClick={() => setEditing(true)}>{value ? <Ruler /> : <ImagePlus />}{value ? '校准底图' : '导入底图'}</button>
      {value && <>
        <label>透明度<input type="range" min={0} max={95} value={100 - value.opacity}
          onChange={e => change({ ...value, opacity: 100 - e.currentTarget.valueAsNumber })} /></label>
        <button onClick={() => change({ ...value, hidden: !value.hidden })}>
          {value.hidden ? <Eye /> : <EyeOff />}{value.hidden ? '显示底图' : '隐藏底图'}</button>
        <button aria-label="移除底图" title="移除底图" onClick={() => change()}><Trash2 /></button>
      </>}
    </div>
    {editing && <Calibrate original={value} close={() => setEditing(false)} apply={change} />}
  </> }
}

function Calibrate({ original, close, apply }: {
  original?: Underlay; close: () => void; apply: (v: Underlay) => void
}) {
  const [picture, setPicture] = useState(original?.picture)
  const [ruler, setRuler] = useState<RulerPoints>(original?.ruler ?? [{ x: 0, y: 0 }, { x: 0, y: 0 }])
  const [value, setValue] = useState(original ? String(original.cm / 100) : '')
  const [units, setUnits] = useState('m')
  const [offset, setOffset] = useState({ x: original?.x ?? 0, y: original?.y ?? 0 })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const grab = useRef<{ index: number; id: number; start: Point; points: RulerPoints } | undefined>(undefined)
  const uploaded = useRef('')
  const disposed = useRef(false)
  useEffect(() => {
    disposed.current = false
    return () => {
      disposed.current = true
      if (uploaded.current) URL.revokeObjectURL(uploaded.current)
    }
  }, [])
  async function load(file: File) {
    setBusy(true)
    setError('')
    let url = ''
    try {
      if (file.size > 16 * 1024 * 1024) throw new Error('请选择小于 16 MB 的户型图')
      const bytes = new Uint8Array(await file.arrayBuffer())
      const [w, h] = imageSize(bytes, file.type)
      if (!w || !h || w * h > 24000000 || Math.max(w, h) > 12000) throw new Error('底图尺寸过大，请先缩小图片')
      url = URL.createObjectURL(file)
      const image = new Image()
      image.src = url
      await image.decode()
      if (disposed.current) return
      const width = image.naturalWidth, height = image.naturalHeight
      if (uploaded.current) URL.revokeObjectURL(uploaded.current)
      uploaded.current = url
      setPicture({ url, width, height })
      setRuler([{ x: width * .25, y: height / 2 }, { x: width * .75, y: height / 2 }])
      setValue('')
      url = ''
    } catch (e) {
      setError(e instanceof Error && /请选择|尺寸过大/.test(e.message) ? e.message : '图片无法读取，请使用有效的 JPG 或 PNG 图片')
    } finally {
      if (url) URL.revokeObjectURL(url)
      if (!disposed.current) setBusy(false)
    }
  }
  const [a, b] = ruler
  const pixels = Math.hypot(a.x - b.x, a.y - b.y)
  const cm = Number(value) * (units === 'm' ? 100 : .1)
  const width = Math.round((picture?.width ?? 0) * cm / pixels)
  const depth = Math.round((picture?.height ?? 0) * cm / pixels)
  const valid = cm >= 10 && cm <= 5000 && pixels >= 3 && width >= 50 && depth >= 50 && Math.max(width, depth) <= 10000
  function move(event: PointerEvent<SVGSVGElement>) {
    const drag = grab.current
    if (!picture || !drag || drag.id !== event.pointerId) return
    const p = local(event)
    const [left, right] = drag.points
    const dx = clamp(p.x - drag.start.x, -Math.min(left.x, right.x), picture.width - Math.max(left.x, right.x))
    const dy = clamp(p.y - drag.start.y, -Math.min(left.y, right.y), picture.height - Math.max(left.y, right.y))
    setRuler(drag.points.map((point, i) => drag.index === -1 ? { x: point.x + dx, y: point.y + dy } :
      i === drag.index ? { x: clamp(p.x, 0, picture.width), y: clamp(p.y, 0, picture.height) } : point) as RulerPoints)
  }
  function local(e: PointerEvent<SVGSVGElement>) {
    return new DOMPoint(e.clientX, e.clientY).matrixTransform(e.currentTarget.getScreenCTM()!.inverse())
  }
  return <Modal title="导入底图与校准" close={close}>
    <form className="fp-ruler" onSubmit={e => {
      e.preventDefault()
      if (!picture || !valid || busy || error) return
      uploaded.current = ''
      apply({ ...offset, width, depth, url: picture.url, picture, ruler, cm, opacity: original?.opacity ?? 65, hidden: false })
    }}>
      <label className="fp-upload"><ImagePlus size={20} />{picture ? '更换图片' : '选择 JPG 或 PNG 户型图'}
        <input type="file" accept="image/png,image/jpeg" disabled={busy} onChange={e => {
          const file = e.currentTarget.files?.[0]
          if (file) void load(file)
          e.currentTarget.value = ''
        }} />
      </label>
      {error && <p role="alert">{error}</p>}
      {picture && <>
        <p>把两个圆点拖到一段已知长度的墙的两端。拖中间可以平移标尺。</p>
        <svg role="img" aria-label="比例尺校准" viewBox={'0 0 ' + picture.width + ' ' + picture.height}
          onPointerDown={e => {
            if (!e.isPrimary || e.button !== 0) return
            const point = local(e)
            const distance = (p: Point) => Math.hypot(p.x - point.x, p.y - point.y)
            const nearest = distance(a) <= distance(b) ? 0 : 1
            const index = e.target instanceof SVGLineElement ? -1 : nearest
            e.currentTarget.setPointerCapture(e.pointerId)
            grab.current = { id: e.pointerId, start: point, index, points: ruler }
            if (index !== -1) move(e)
          }} onPointerMove={move} onPointerUp={e => { move(e); grab.current = undefined }}
          onPointerCancel={() => { grab.current = undefined }}>
          <image width={picture.width} height={picture.height} href={picture.url} />
          <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="white" strokeWidth="6" vectorEffect="non-scaling-stroke" />
          <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="var(--accent)" strokeWidth="3" vectorEffect="non-scaling-stroke" />
          {ruler.map((p, i) => <circle key={i} cx={p.x} cy={p.y} r="0.1" stroke="var(--accent)" strokeWidth="18"
            vectorEffect="non-scaling-stroke" />)}
        </svg>
        <div className="fp-ruler-entry">
          <label>实际长度<input inputMode="decimal" type="number" min="0" step="any" required value={value}
            placeholder={units === 'm' ? '例如 3.68' : '例如 3680'} onChange={e => setValue(e.target.value)} /></label>
          <select aria-label="长度单位" value={units} onChange={e => {
            setUnits(e.target.value)
            if (cm) setValue(String(Number((cm / (e.target.value === 'm' ? 100 : .1)).toFixed(4))))
          }}><option value="m">米</option><option value="mm">毫米</option></select>
        </div>
        {valid ? <p>整张底图约 {width / 100} × {depth / 100} 米，应用后沿墙角描图。</p> :
          value && <p role="alert">请拉开标尺并核对长度和单位，底图最长边应在 100 米内。</p>}
        <details><summary>对齐已有户型</summary><div className="fp-ruler-entry">
          {(['x', 'y'] as const).map(axis => <label key={axis}>{axis === 'x' ? '水平' : '垂直'}偏移（厘米）
            <input type="number" min={-5000} max={5000} defaultValue={offset[axis]}
              onChange={e => setOffset({ ...offset, [axis]: Number(e.target.value) })} /></label>)}
        </div></details>
      </>}
      <p>底图仅供当前编辑页描图。保存户型时只提交绘制的布局。</p>
      <div className="actions"><button type="button" className="secondary" onClick={close}>取消</button>
        <button type="submit" className="primary" disabled={!picture || busy || !!error || !valid}>应用底图</button></div>
    </form>
  </Modal>
}
