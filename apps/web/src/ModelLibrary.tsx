import { useEffect, useRef, useState } from 'react'
import { Box, Boxes, Check, ChevronLeft, ChevronRight, FolderOpen, Palette, Pencil, Plus, RotateCcw, Search, Trash2, Upload, X } from 'lucide-react'
import { Modal } from './Dialogs'
import { appearance, categories, furniture, materials, preset, validColor, type Material } from './furniture'
import { FurnitureSymbol } from './FurnitureSymbol'
import type { Item, ItemKind, PlanRoom } from './plan'
import { groups, storageSize, usesModel, useThumbnails, type CustomModel, type Collection } from './customModels'
import { ModelEditor, type Editor } from './ModelEditor'
import './model-library.css'
import './custom-models.css'

const kinds = Object.keys(furniture) as ItemKind[]
const swatches = {
  奶油白: '#efe7d8', 亚麻灰: '#b7aea0', 胡桃棕: '#835638', 焦糖: '#c6834f', 赤陶: '#b35e49',
  雾粉: '#daa79d', 苔绿: '#768d77', 湖蓝: '#51818c', 靛蓝: '#465b79', 炭黑: '#363735',
}

const pageSize = 8
export function ModelLibrary({ replacing, choose, close, collection, rooms, placed, forget }: {
  replacing?: Item; choose: (kind: ItemKind | CustomModel) => string; close: () => void
  collection: Collection; rooms: PlanRoom[]; placed: PlanRoom[]; forget: (id: string) => void
}) {
  const [mine, setMine] = useState(!rooms.length || replacing?.kind === 'custom')
  const [editor, setEditor] = useState<Editor>()
  const [page, setPage] = useState(0)
  const [notice, setNotice] = useState('')
  const [category, setCategory] = useState('全部')
  const [query, setQuery] = useState('')
  const [error, setError] = useState('')
  const [images, setImages] = useState<Map<ItemKind, string>>()
  const shelf = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (mine || images) return
    let open = true
    import('./modelThumbnails').then(m => m.thumbnails())
      .then(result => { if (open) setImages(result) })
      .catch(() => { /* Keep usable 2D symbols if 3D cannot load. */ })
    return () => { open = false }
  }, [mine, images])
  const words = query.trim().toLowerCase().split(/\s+/)
  const matches = kinds.filter(kind => {
    const { label, category: group, keywords } = furniture[kind]
    const search = [label, group, kind, keywords].join(' ')
    return (category === '全部' || category === group) && words.every(word => search.includes(word))
  })
  const custom = collection.records.filter(row => {
    const search = [row.name, row.category, row.format].join(' ').toLowerCase()
    return (category === '全部' || category === row.category) && words.every(word => search.includes(word))
  })
  const pageCount = Math.ceil(custom.length / pageSize)
  const current = Math.min(page, Math.max(0, pageCount - 1))
  const visible = mine ? custom.slice(current * pageSize, (current + 1) * pageSize) : []
  const size = collection.records.reduce((sum, row) => sum + row.size, 0)
  useThumbnails(visible.map(m => m.id).join(), collection)
  function filter(group: string, text: string) {
    setCategory(group)
    setQuery(text)
    setError('')
    setNotice('')
    setPage(0)
    if (shelf.current) shelf.current.scrollTop = 0
  }
  function browse(personal: boolean, message = '') {
    setMine(personal)
    filter('全部', '')
    setNotice(message)
    setEditor(undefined)
  }
  function place(choice: ItemKind | CustomModel) {
    const issue = choose(choice)
    if (issue) { setError(issue); setNotice('') }
    else close()
  }
  if (editor) return <ModelEditor editor={editor} close={close} back={() => setEditor(undefined)}
    image={editor.action === 'import' ? undefined : collection.images.get(editor.model.id)}
    refresh={collection.refresh}
    saved={(row, image) => {
      collection.changed(row, image)
      browse(true, editor.action === 'import' ? '模型已导入' : '模型信息已更新')
    }} removed={id => { forget(id); browse(true, '已从本地模型库删除') }} />
  return <Modal title={replacing ? '更换家具模型' : '家具模型库'} close={close}>
    <div className="fp-library">
      <div className="fp-sources">
        <button aria-pressed={!mine} onClick={() => browse(false)}><Boxes />内置模型</button>
        <button aria-pressed={mine} onClick={() => browse(true)}><FolderOpen />我的模型</button>
        <button className="primary" onClick={() => setEditor({ action: 'import' })}><Upload />导入模型</button>
      </div>
      <div className="fp-library-tools">
        <div className="fp-categories" role="group" aria-label="家具分类">
          {['全部', ...(mine ? groups : categories)].map(group => <button key={group} aria-pressed={group === category}
            onClick={() => filter(group, query)}>{group}</button>)}
        </div>
        <label className="fp-model-search">
          <Search size={17} />
          <input aria-label="搜索家具" placeholder={mine ? '搜索名称、分类或格式' : '搜索名称、用途或房间'} value={query}
            onChange={e => filter(category, e.target.value)} />
          {query && <button aria-label="清空家具搜索" onClick={() => filter(category, '')}><X size={15} /></button>}
        </label>
      </div>
      {error && <div role="alert" className="fp-error">{error}</div>}
      {mine && collection.issue && <div role="alert" className="fp-error">
        {collection.issue}<button onClick={collection.retry}>重试</button>
      </div>}
      {mine && <div className="fp-storage">
        <span role="status">{notice || (rooms.length ? '点选模型放入房间' : '放入房间后即可布置家具')}</span>
        <span>{collection.records.length} / 100 款 · {storageSize(size)} / 200 MiB</span>
      </div>}
      <div className="fp-model-grid" ref={shelf}>
        {visible.map(row => {
          const selected = row.id === replacing?.model_id
          const used = usesModel(placed, row.id)
          const src = collection.images.get(row.id)
          return <div key={row.id} className="fp-my-card">
            <button data-model-kind="custom" disabled={!rooms.length || selected}
              aria-label={(selected ? '当前模型' : replacing ? '更换为' : '添加') + row.name} onClick={() => place(row)}>
              <span className="fp-model-image">
                {src ? <img src={src} alt="" draggable="false" /> : <Box size={32} />}
                <small>{row.format.toUpperCase()}</small>
              </span>
              <span className="fp-model-info">
                <strong title={row.name}>{row.name}</strong><small>{row.category}</small>
                {selected ? <Check size={17} /> : !!rooms.length && <Plus size={17} />}
              </span>
              <span className="fp-model-size">{row.width} × {row.depth} × {row.height} cm</span>
            </button>
            <div className="fp-card-actions">
              <small>{row.uses ? '已使用 ' + row.uses + ' 件' : used ? '草稿使用中' : storageSize(row.size)}</small>
              <button aria-label={'编辑' + row.name} title="编辑模型" onClick={() => setEditor({ action: 'edit', model: row })}><Pencil /></button>
              <button aria-label={'删除' + row.name} title={row.uses || used ? '请先移除户型中的家具并保存' : '删除模型'}
                disabled={!!row.uses || used} onClick={() => setEditor({ action: 'delete', model: row })}><Trash2 /></button>
            </div>
          </div>
        })}
        {!mine && matches.map(kind => {
          const { label, width, depth, height, material } = furniture[kind]
          const selected = kind === replacing?.kind
          const src = images?.get(kind)
          return <button key={kind} data-model-kind={kind} disabled={selected || !rooms.length}
            aria-label={selected ? '当前模型' + label : (replacing ? '更换为' : '添加') + label}
            onClick={() => place(kind)}>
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
        {mine && !collection.records.length && !collection.issue ? <div className="fp-no-models">
          <FolderOpen size={32} />
          <strong>在这里收藏常用的家具模型</strong>
          <span>导入 GLB 或 GLTF 后，可以在多个房间重复使用。</span>
          <button className="secondary" onClick={() => setEditor({ action: 'import' })}>选择第一个模型</button>
        </div> : !(mine ? custom : matches).length && <div className="fp-no-models">
          <Search size={24} />没有匹配的家具
          <button className="secondary" onClick={() => filter('全部', '')}>查看全部模型</button>
        </div>}
      </div>
      <div className="fp-library-note">
        <span aria-live="polite">{(mine ? custom : matches).length} 款 · 宽 × 深 × 高</span>
        {mine && pageCount > 1 && <div className="fp-pages">
          <button aria-label="上一页" disabled={!current} onClick={() => setPage(current - 1)}><ChevronLeft /></button>
          {current + 1} / {pageCount}
          <button aria-label="下一页" disabled={current + 1 >= pageCount} onClick={() => setPage(current + 1)}><ChevronRight /></button>
        </div>}
        <span>{replacing ? '沿用中心、方向和自定义外观，尺寸使用新模型默认值'
          : mine ? '删除使用中的模型前，请先移除家具并保存户型' : rooms.length ? '点选后自动放入当前房间' : '请先在户型中放入房间'}</span>
      </div>
    </div>
  </Modal>
}

export function FinishFields({ item, edit, invalid }: {
  item: Item; edit: (next: Item, merge?: boolean) => void; invalid: (message: string) => void
}) {
  const { material, color } = appearance(item)
  const base = preset(item)
  const original = item.kind === 'custom'
  const { material: customMaterial, color: customColor, ...plain } = item
  const [typing, setTyping] = useState<string>()
  const picking = useRef(false)
  function setColor(value: string, merge = false) {
    if ((!original || item.color) && color.toLowerCase() === value.toLowerCase()) return
    const next = { ...item }
    if (!original && base.color === value.toLowerCase()) delete next.color
    else next.color = value
    edit(next, merge)
  }
  return <div className="fp-finish">
    <div role="group" aria-label="家具材质" className="fp-materials">
      <b>材质</b>
      {(Object.keys(materials) as Material[]).map(m =>
        <button key={m} aria-pressed={m === (original ? item.material : material)} onClick={() => {
          if (m === (original ? item.material : material)) return
          const next = { ...item }
          if (!original && m === base.material) delete next.material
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
        <input aria-label="家具色号" autoComplete="off" spellCheck={false} placeholder="原色"
          value={typing ?? (original && !item.color ? '' : color.toUpperCase())}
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
      <RotateCcw />{original ? '恢复模型原貌' : '恢复默认外观'}
    </button>
  </div>
}
