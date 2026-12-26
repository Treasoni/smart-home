import { useId, useRef, useState } from 'react'
import { Link2, Move, RotateCcw, RotateCw, Unlink2 } from 'lucide-react'
import { clamp } from './plan'
import { surfacePaint } from './surfacePaint'
import {
  finishes, tileFieldError, tileFields, tileLayout, tilingModes, type Finish, type TileField,
} from './surfaces'

type Props = {
  finish: Finish; image?: HTMLImageElement
  apply: (finish: Finish, merge?: boolean) => void
  error: (message: string) => void
}

function Measure({ field, value, disabled, change, error }: {
  field: TileField; value: number; disabled?: boolean
  change: (value: number) => void; error: Props['error']
}) {
  const [text, setText] = useState<string>()
  const { label, min, unit } = tileFields[field]
  const axis = field === 'offset_x' ? 'X' : field === 'offset_y' ? 'Y' : ''
  return <span className="fp-tile-value">
    {axis && <b>{axis}</b>}
    <input aria-label={label + '（' + unit + '）'} inputMode={min < 0 ? 'text' : 'numeric'}
      disabled={disabled} value={text ?? +value.toFixed(2)} onFocus={e => e.target.select()}
      onChange={e => setText(e.target.value)}
      onKeyDown={e => {
        if (e.key === 'Enter') e.currentTarget.blur()
        if (e.key === 'Escape') setText(undefined)
      }}
      onBlur={() => {
        if (text === undefined) return
        setText(undefined)
        const n = /^-?\d+$/.test(text) ? +text : NaN
        const issue = tileFieldError(field, n)
        error(issue)
        if (!issue && n !== value) change(n)
      }} />
    {unit === '度' ? '°' : 'cm'}
  </span>
}

function Slider({ label, field, value, change }: {
  label: string; field: 'rotation' | 'scale'; value: number; change: (n: number, merge: boolean) => void
}) {
  // All values from one pointer gesture share an undo step. Arrow keys
  // and subsequent drags always start a new step.
  const { min, max, unit } = tileFields[field]
  const dragging = useRef(false)
  const moved = useRef(false)
  return <input type="range" aria-label={label} min={min} max={max} value={value}
    aria-valuetext={value + ' ' + unit}
    onPointerDown={() => { dragging.current = true; moved.current = false }}
    onLostPointerCapture={() => { dragging.current = false }}
    onPointerUp={() => { dragging.current = false }} onBlur={() => { dragging.current = false }}
    onChange={e => {
      change(+e.target.value, dragging.current && moved.current)
      moved.current = true
    }} />
}

type Drag = { id: number; x: number; y: number; dx?: number; dy?: number; unit: number; moved: boolean }

export function TextureControls({ finish, image, apply, error }: Props) {
  const id = useId()
  const sample = surfacePaint(id, finish, image)
  const drag = useRef<Drag | undefined>(undefined)
  const { width, height, rotation, offsetX, offsetY } =
    tileLayout(finish, image ? image.naturalHeight / image.naturalWidth : 1)
  const { material, color, texture_id, ...transform } = finish
  const locked = finish.tile_height === undefined
  const ready = material !== 'texture' || !!image
  const base = finishes[material].scale
  const { min: minHeight, max: maxHeight } = tileFields.tile_height
  function update(values: Partial<Finish>, merge = false) {
    error('')
    apply({ ...finish, ...values }, merge)
  }
  function scale(n: number, merge = false) {
    update({ scale: n === base ? undefined : n }, merge)
  }
  function turn(n: number, merge = false) {
    update({ rotation: n || undefined }, merge)
  }
  function shift(x: number, y: number, merge = false) {
    const dx = clamp(Math.round(x), tileFields.offset_x.min, tileFields.offset_x.max)
    const dy = clamp(Math.round(y), tileFields.offset_y.min, tileFields.offset_y.max)
    if (dx === offsetX && dy === offsetY) return false
    update({ offset_x: dx || undefined, offset_y: dy || undefined }, merge)
    return true
  }
  return <>
    <div className="fp-tile-tools">
      <label>平铺方式
        <select aria-label="平铺方式" value={finish.tiling ?? 'repeat'} onChange={e => {
          const mode = e.target.value as Finish['tiling']
          update({ tiling: mode === 'repeat' ? undefined : mode })
        }}>
          {Object.entries(tilingModes).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select>
      </label>
      <button disabled={!Object.values(transform).some(v => v !== undefined)}
        onClick={() => { error(''); apply({ material, color, texture_id }) }}>
        <RotateCcw />重置纹理
      </button>
    </div>
    <div className="fp-tile-controls" role="group" aria-label="纹理调整">
      <div className="fp-tile-preview">
        <svg viewBox="0 0 320 180" preserveAspectRatio="xMinYMin slice" role="img" aria-label="纹理平铺预览"
          onPointerDown={e => {
            if (!ready || e.button !== 0 || !e.isPrimary || drag.current) return
            // Touch drags may never fire mousedown. Commit any typed value now
            // and read the updated offsets on the first move, after React renders.
            if (document.activeElement instanceof HTMLInputElement) document.activeElement.blur()
            const rect = e.currentTarget.getBoundingClientRect()
            e.currentTarget.setPointerCapture(e.pointerId)
            drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY,
              unit: Math.min(320 / rect.width, 180 / rect.height), moved: false }
          }}
          onPointerMove={e => {
            const d = drag.current
            if (!d || d.id !== e.pointerId) return
            d.dx ??= offsetX
            d.dy ??= offsetY
            if (shift(d.dx + (e.clientX - d.x) * d.unit, d.dy + (e.clientY - d.y) * d.unit, d.moved)) d.moved = true
          }}
          onLostPointerCapture={e => { if (drag.current?.id === e.pointerId) drag.current = undefined }}>
          {sample.definition}
          <rect width="320" height="180" fill={sample.paint} />
        </svg>
        {ready && <span><Move />拖动偏移</span>}
      </div>
      <div className="fp-tile-sliders">
        <div><span>{locked ? '缩放' : '宽度缩放'}</span>
          <Slider label="纹理缩放" field="scale" value={width} change={scale} />
          <span>{Math.round(width / base * 100)}%</span>
        </div>
        <div><span>旋转</span>
          <Slider label="纹理旋转" field="rotation" value={rotation} change={turn} />
          <Measure field="rotation" value={rotation} change={turn} error={error} />
          <button aria-label="旋转纹理" title="顺时针旋转 90°" onClick={() => turn((rotation + 90) % 360)}>
            <RotateCw />90°
          </button>
        </div>
      </div>
      <div className="fp-tile-fields">
        <div><span>平铺尺寸</span>
          <Measure field="scale" value={width} change={scale} error={error} />
          <button aria-label="锁定纹理比例" aria-pressed={locked} disabled={!ready}
            title={locked ? '解锁，单独调整高度' : '恢复原图比例'}
            onClick={() => update({ tile_height: locked ? clamp(Math.round(height), minHeight, maxHeight) : undefined })}>
            {locked ? <Link2 /> : <Unlink2 />}
          </button>
          <Measure field="tile_height" value={height} disabled={locked}
            change={tile_height => update({ tile_height })} error={error} />
        </div>
        <div><span>偏移</span>
          <Measure field="offset_x" value={offsetX}
            change={n => shift(n, offsetY)} error={error} />
          <span />
          <Measure field="offset_y" value={offsetY}
            change={n => shift(offsetX, n)} error={error} />
        </div>
      </div>
    </div>
  </>
}
