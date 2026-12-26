import { useRef, useState } from 'react'
import { Check, Images, Palette, RotateCcw, RotateCw, X } from 'lucide-react'
import { edges, metres, wallName, type PlanRoom, type Wall } from './plan'
import {
  applyFinish, defaultFinish, finishColor, finishes, repeatSize, textureIds, wallFinish, type Finish, type Target,
} from './surfaces'
import { patternImage } from './surfacePatterns'
import { TextureLibrary } from './TextureLibrary'
import { validColor } from './furniture'
import './surfaces.css'

const tabs = { walls: '全部墙面', wall: '单面墙', floor: '地板', ceiling: '天花板' }
const palette = {
  月白: '#ffffff', 象牙: '#f6e9d4', 燕麦: '#d4b895', 蜂蜜: '#cf9456', 陶土: '#bc7254',
  '干玫瑰': '#ca9694', 鼠尾草: '#93ab99', 海盐蓝: '#87a8bc', 雾灰: '#abaead', 岩黑: '#43484b',
}

type Props = {
  room: PlanRoom; rooms: PlanRoom[]; wall: Wall; pickWall: (wall: Wall) => void
  target: Target; select: (target?: Target) => void
  images: ReadonlyMap<string, HTMLImageElement>
  edit: (next: PlanRoom, merge?: boolean) => void; forget: (id: string) => void
}

export default function SurfaceEditor({ room, rooms, wall, pickWall, target, select, images, edit, forget }: Props) {
  const [library, setLibrary] = useState(false)
  const surfaces = room.surfaces
  const overrides = surfaces?.overrides ?? []
  const assigned = target === 'wall' ? overrides.find(o => o.wall === wall)?.finish : surfaces?.[target]
  const current = (target === 'wall' ? wallFinish(room, wall) : assigned) ?? defaultFinish(target)
  const image = current.texture_id && images.get(current.texture_id)
  function apply(next?: Finish, merge?: boolean) {
    edit(applyFinish(room, target, wall, next), merge)
  }
  return <div role="group" aria-label="装修设置" className="fp-decor">
    <div className="fp-decor-head">
      <div role="group" aria-label="装修部位">
        {(Object.keys(tabs) as Target[]).map(key =>
          <button key={key} aria-pressed={target === key} onClick={() => select(key)}>{tabs[key]}</button>)}
      </div>
      {target === 'wall' && <select aria-label="装修墙面" value={wall}
        onChange={e => pickWall(room.vertices ? +e.target.value : e.target.value as Wall)}>
        {edges(room).map(edge => <option key={edge.wall} value={edge.wall}>
          {wallName(edge.wall)} · {metres(edge.length)} m
        </option>)}
      </select>}
      <button className="fp-surface-reset" onClick={() => apply()} disabled={!assigned}>
        <RotateCcw />{target === 'wall' ? '跟随全部墙面' : '恢复默认'}
      </button>
      <button aria-label="收起装修" onClick={() => select()}><X /></button>
    </div>
    {target === 'walls' && overrides.length > 0 && <div className="fp-override-note">
      {overrides.length} 面墙有独立设置，不随整体修改。
      <button onClick={() => edit(applyFinish(room, 'walls', wall, assigned, true))}>统一所有墙面</button>
    </div>}
    <div className="fp-finishes" role="group" aria-label="装修材质">
      {(Object.keys(finishes) as Finish['material'][]).map(material => {
        const custom = material === 'texture'
        const pressed = current.material === material
        const url = custom ? image && image.src : patternImage(material)
        const sample = { backgroundColor: pressed ? finishColor(current) : finishes[material].color,
          backgroundImage: url ? 'url("' + url + '")' : undefined }
        return <button key={material} aria-pressed={pressed} aria-label={custom ? '本地贴图库' : finishes[material].label}
          onClick={() => {
            if (custom) setLibrary(true)
            else if (!pressed || !assigned) apply(pressed ? { ...current } : { material })
          }}>
          <span className="fp-sample" style={sample}>
            {custom && !image && <Images />}
            {pressed && <i><Check /></i>}
          </span>
          {custom && image ? '更换贴图' : finishes[material].label}
        </button>
      })}
    </div>
    <FinishSettings key={room.room_id + target + (target === 'wall' ? wall : '') + current.material}
      finish={current} apply={apply} />
    {library && <TextureLibrary selected={current.texture_id} used={textureIds(rooms)} close={() => setLibrary(false)}
      apply={id => {
        if (current.texture_id !== id) apply({ material: 'texture', texture_id: id })
        setLibrary(false)
      }} forget={forget} />}
  </div>
}

function FinishSettings({ finish, apply }: { finish: Finish; apply: (f: Finish, merge?: boolean) => void }) {
  const [typing, setTyping] = useState<string>()
  const [width, setWidth] = useState<string>()
  const [error, setError] = useState('')
  const picking = useRef(false)
  const color = finishColor(finish)
  const scale = repeatSize(finish)
  const rotation = finish.rotation ?? 0
  function tint(next: string, merge = false) {
    setError('')
    if (next.toLowerCase() === color.toLowerCase()) return
    const { color: original, ...base } = finish
    apply(next.toLowerCase() === finishes[base.material].color ? base : { ...base, color: next }, merge)
  }
  return <>
    <div className="fp-finish-options">
      <div className="fp-tint" role="group" aria-label="装修颜色">
        <span>{finish.material === 'texture' ? '叠色' : '颜色'}</span>
        <div className="fp-dots">
          {Object.entries(palette).map(([label, hex]) =>
            <button key={label} aria-label={'装修色' + label} title={label} style={{ backgroundColor: hex }}
              aria-pressed={hex === color.toLowerCase()} onClick={() => tint(hex)}>
              {hex === color.toLowerCase() && <Check />}
            </button>)}
        </div>
        <div className="fp-color-entry">
          <label title="自定义颜色" style={{ backgroundColor: color }}><Palette />
            <input type="color" aria-label="自定义装修颜色" value={color}
              onPointerDown={() => { picking.current = false }} onBlur={() => { picking.current = false }}
              onChange={e => {
                if (color.toLowerCase() === e.target.value.toLowerCase()) return
                tint(e.target.value, picking.current)
                picking.current = true
              }} />
          </label>
          <input aria-label="装修色号" value={typing ?? color.toUpperCase()} spellCheck={false}
            onFocus={e => e.target.select()} onChange={e => setTyping(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') e.currentTarget.blur()
              if (e.key === 'Escape') setTyping(undefined)
            }} onBlur={() => {
              if (typing === undefined) return
              setTyping(undefined)
              const hex = '#' + typing.trim().replace(/^#/, '')
              if (validColor(hex)) tint(hex)
              else setError('请填写六位十六进制颜色，例如 #B6C6A4')
            }} />
        </div>
        {finish.material === 'texture' && <button className="fp-uncolor" disabled={!finish.color}
          onClick={() => tint('#ffffff')}>原色</button>}
      </div>
      {finish.material !== 'paint' && <div className="fp-tiling">
        <label>平铺宽度<span>
          <input aria-label="平铺宽度（厘米）" inputMode="numeric" value={width ?? scale}
            onFocus={e => e.target.select()} onChange={e => setWidth(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') e.currentTarget.blur()
              if (e.key === 'Escape') setWidth(undefined)
            }} onBlur={() => {
              if (width === undefined) return
              setWidth(undefined)
              if (!/^\d+$/.test(width) || +width < 10 || +width > 600) return setError('平铺宽度须为 10 至 600 厘米的整数')
              setError('')
              if (scale !== +width) apply({ ...finish, scale: +width })
            }} />cm
        </span></label>
        <button aria-label="旋转纹理" title="顺时针旋转 90°" onClick={() => apply({
          ...finish, rotation: ((rotation + 90) % 360) as Finish['rotation'],
        })}><RotateCw />{rotation}°</button>
      </div>}
    </div>
    {error && <div className="fp-error" role="alert">{error}</div>}
  </>
}
