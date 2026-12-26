import { useEffect, useRef, useState } from 'react'
import { Check, Palette, Plus, RotateCcw, Search, X } from 'lucide-react'
import { Modal } from './Dialogs'
import { appearance, categories, furniture, materials, validColor, type Material } from './furniture'
import { FurnitureSymbol } from './FurnitureSymbol'
import type { Item, ItemKind } from './plan'
import './model-library.css'

const kinds = Object.keys(furniture) as ItemKind[]
const swatches = {
  奶油白: '#efe7d8', 亚麻灰: '#b7aea0', 胡桃棕: '#835638', 焦糖: '#c6834f', 赤陶: '#b35e49',
  雾粉: '#daa79d', 苔绿: '#768d77', 湖蓝: '#51818c', 靛蓝: '#465b79', 炭黑: '#363735',
}

export function ModelLibrary({ replacing, choose, close }: {
  replacing?: Item; choose: (kind: ItemKind) => string; close: () => void
}) {
  const [category, setCategory] = useState('全部')
  const [query, setQuery] = useState('')
  const [error, setError] = useState('')
  const [images, setImages] = useState<Map<ItemKind, string>>()
  const shelf = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let open = true
    import('./modelThumbnails').then(m => m.thumbnails())
      .then(result => { if (open) setImages(result) })
      .catch(() => { /* Keep usable 2D symbols if 3D cannot load. */ })
    return () => { open = false }
  }, [])
  const words = query.trim().toLowerCase().split(/\s+/)
  const matches = kinds.filter(kind => {
    const { label, category: group, keywords } = furniture[kind]
    const search = [label, group, kind, keywords].join(' ')
    return (category === '全部' || category === group) && words.every(word => search.includes(word))
  })
  function filter(group: string, text: string) {
    setCategory(group)
    setQuery(text)
    setError('')
    if (shelf.current) shelf.current.scrollTop = 0
  }
  return <Modal title={replacing ? '更换家具模型' : '家具模型库'} close={close}>
    <div className="fp-library">
      <div className="fp-library-tools">
        <div className="fp-categories" role="group" aria-label="家具分类">
          {['全部', ...categories].map(group => <button key={group} aria-pressed={group === category}
            onClick={() => filter(group, query)}>{group}</button>)}
        </div>
        <label className="fp-model-search">
          <Search size={17} />
          <input aria-label="搜索家具" placeholder="搜索名称、用途或房间" value={query}
            onChange={e => filter(category, e.target.value)} />
          {query && <button aria-label="清空家具搜索" onClick={() => filter(category, '')}><X size={15} /></button>}
        </label>
      </div>
      {error && <div role="alert" className="fp-error">{error}</div>}
      <div className="fp-model-grid" ref={shelf}>
        {matches.map(kind => {
          const { label, width, depth, height, material } = furniture[kind]
          const selected = kind === replacing?.kind
          const src = images?.get(kind)
          return <button key={kind} data-model-kind={kind} disabled={selected}
            aria-label={selected ? '当前模型' + label : (replacing ? '更换为' : '添加') + label}
            onClick={() => {
              const issue = choose(kind)
              if (issue) setError(issue)
              else close()
            }}>
            <span className="fp-model-image">
              {src ? <img src={src} alt="" draggable="false" /> :
                <svg viewBox={`${-width * .65} ${-depth * .65} ${width * 1.3} ${depth * 1.3}`} aria-hidden="true"
                  stroke="#766550" strokeWidth="1">
                  <FurnitureSymbol item={{ kind, x: 0, y: 0, rotation: 0, binding_id: null }} />
                </svg>}
            </span>
            <span className="fp-model-info">
              <strong>{label}</strong><small>{materials[material]}</small>
              {selected ? <Check size={17} /> : <Plus size={17} />}
            </span>
            <span className="fp-model-size">{width} × {depth} × {height} cm</span>
          </button>
        })}
        {!matches.length && <div className="fp-no-models">
          <Search size={24} />没有匹配的家具
          <button className="secondary" onClick={() => filter('全部', '')}>查看全部模型</button>
        </div>}
      </div>
      <div className="fp-library-note">
        <span aria-live="polite">{matches.length} 款 · 宽 × 深 × 高</span>
        <span>{replacing ? '沿用中心、方向和自定义外观，尺寸使用新模型默认值' : '点选后自动放入当前房间'}</span>
      </div>
    </div>
  </Modal>
}

export function FinishFields({ item, edit, invalid }: {
  item: Item; edit: (next: Item, merge?: boolean) => void; invalid: (message: string) => void
}) {
  const { material, color } = appearance(item)
  const base = furniture[item.kind]
  const { material: customMaterial, color: customColor, ...plain } = item
  const [typing, setTyping] = useState<string>()
  const picking = useRef(false)
  function setColor(value: string, merge = false) {
    if (color.toLowerCase() === value.toLowerCase()) return
    const next = { ...item }
    if (base.color === value.toLowerCase()) delete next.color
    else next.color = value
    edit(next, merge)
  }
  return <div className="fp-finish">
    <div role="group" aria-label="家具材质" className="fp-materials">
      <b>材质</b>
      {(Object.keys(materials) as Material[]).map(m =>
        <button key={m} aria-pressed={m === material} onClick={() => {
          if (m === material) return
          const next = { ...item }
          if (m === base.material) delete next.material
          else next.material = m
          edit(next)
        }}>
          <i data-texture={m} />{materials[m]}
        </button>)}
    </div>
    <div role="group" aria-label="家具颜色" className="fp-colors">
      <b>颜色</b>
      <div className="fp-swatches">
        {Object.entries(swatches).map(([name, value]) => <button key={name} title={name}
          aria-label={name} aria-pressed={color.toLowerCase() === value} style={{ backgroundColor: value }}
          onClick={() => setColor(value)}>{color.toLowerCase() === value && <Check size={15} />}</button>)}
      </div>
      <div className="fp-color-entry">
        <label title="自定义颜色" style={{ backgroundColor: color }}><Palette size={16} />
          <input type="color" aria-label="自定义颜色" value={color}
            onPointerDown={() => { picking.current = false }} onBlur={() => { picking.current = false }}
            onChange={e => {
              setColor(e.target.value, picking.current)
              picking.current = true
            }} />
        </label>
        <input aria-label="家具色号" autoComplete="off" spellCheck={false} value={typing ?? color.toUpperCase()}
          onFocus={e => e.target.select()} onChange={e => setTyping(e.target.value)}
          onBlur={() => {
            if (typing === undefined) return
            setTyping(undefined)
            const value = '#' + typing.trim().replace(/^#/, '')
            if (!validColor(value)) return invalid('请填写六位十六进制颜色，例如 #A46C52')
            setColor(value)
          }}
          onKeyDown={e => {
            if (e.key === 'Enter') e.currentTarget.blur()
            if (e.key === 'Escape') setTyping(undefined)
          }} />
      </div>
    </div>
    <button className="fp-reset-finish" disabled={!customMaterial && !customColor} onClick={() => edit(plain)}>
      <RotateCcw />恢复默认外观
    </button>
  </div>
}
