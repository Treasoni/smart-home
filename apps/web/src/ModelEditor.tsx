import { useRef, useState, type FormEvent } from 'react'
import { Box, Check, FileBox, FolderOpen, HardDrive, Trash2, Upload } from 'lucide-react'
import { Modal } from './Dialogs'
import { ApiError, request } from './http'
import {
  createModel, groups, storageSize, type CustomModel, type ImportSource, type ModelFields,
} from './customModels'

export type Editor = { action: 'import' } | { action: 'edit' | 'delete'; model: CustomModel }
type Draft = ModelFields & { source?: ImportSource; image?: string; limited?: boolean }
const dimensions = { width: '宽度', depth: '进深', height: '高度' }
const clamp = (value: number, max: number) => Math.min(max, Math.max(10, value))

async function prepare(files: File[]): Promise<Draft> {
  const { importModel } = await import('./gltfImport')
  const { data, format, name } = await importModel(files)
  const { decodeModel } = await import('./externalModels')
  const model = await decodeModel(data)
  try {
    const { modelThumbnail } = await import('./modelThumbnails')
    const width = clamp(model.width, 2000), depth = clamp(model.depth, 2000), height = clamp(model.height, 450)
    return {
      name, category: '其他', width, depth, height, source: { data, format }, image: modelThumbnail(model),
      limited: width !== model.width || depth !== model.depth || height !== model.height,
    }
  } finally { model.dispose() }
}

export function ModelEditor({ editor, image, back, close, saved, removed, refresh }: {
  editor: Editor; image?: string; back: () => void; close: () => void
  saved: (model: CustomModel, image?: string) => void; removed: (id: string) => void; refresh: () => void
}) {
  const existing = editor.action === 'import' ? undefined : editor.model
  const [draft, setDraft] = useState<Draft | undefined>(existing)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [over, setOver] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const deleting = editor.action === 'delete'
  const title = deleting ? '删除模型' : existing ? '编辑模型' : '导入模型'
  const src = draft?.image ?? image
  async function select(files: FileList) {
    if (!files.length || busy) return
    setDraft(undefined)
    setError('')
    setBusy('正在本地解析…')
    try { setDraft(await prepare(Array.from(files))) }
    catch (e) {
      setError(e instanceof Error && /[\u4e00-\u9fff]/.test(e.message) ? e.message : '无法解析模型，请检查文件是否完整')
    } finally { setBusy('') }
  }
  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!draft || busy) return
    setError('')
    setBusy(deleting ? '正在删除…' : '正在保存…')
    try {
      if (deleting) {
        await request('models/' + editor.model.id, 'DELETE')
        removed(editor.model.id)
        return
      }
      const { name, category, width, depth, height, source } = draft
      const fields = { name: name.trim(), category, width, depth, height }
      if (!fields.name) return setError('请填写模型名称')
      const row = source ? await createModel(fields, source)
        : await request<CustomModel>('models/' + existing!.id, 'PATCH', fields)
      saved(row, draft.image)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '操作未完成，请重新打开模型库核对')
      refresh()
    } finally { setBusy('') }
  }
  return <Modal title={title} close={close} busy={!!busy}>
    <form className="fp-editor" onSubmit={submit}>
      {!existing && <input hidden type="file" multiple aria-label="选择模型文件" ref={input}
        accept=".glb,.gltf,.bin,.png,.jpg,.jpeg" onChange={e => {
          if (e.target.files) void select(e.target.files)
          e.target.value = ''
        }} />}
      {!draft ? <>
        <button type="button" className="fp-drop" data-over={over} disabled={!!busy}
          onDragOver={e => { e.preventDefault(); setOver(true) }}
          onDragLeave={() => setOver(false)} onDrop={e => {
            e.preventDefault()
            setOver(false)
            void select(e.dataTransfer.files)
          }} onClick={() => input.current?.click()}>
          <span><FileBox size={36} /></span>
          <strong>拖放 GLB 或 GLTF 文件到这里</strong>
          <small>静态家具 · glTF 2.0 · 合计不超过 20 MiB</small>
          <span className="secondary"><FolderOpen size={17} />选择本地文件</span>
        </button>
        <p>分离式 GLTF 请同时选择所需的 BIN、PNG 和 JPEG 文件。仅从所选文件读取资源，不访问网络地址。</p>
      </> : <div className="fp-editor-body">
        <div>
          <div className="fp-model-image">
            {src ? <img src={src} alt="模型预览" /> : <Box size={44} />}
          </div>
          <div className="fp-file-info">
            <span>{(draft.source?.format ?? existing!.format).toUpperCase()} · {storageSize(draft.source?.data.byteLength ?? existing!.size)}</span>
            {!existing && <button type="button" disabled={!!busy} onClick={() => input.current?.click()}>重新选择</button>}
          </div>
        </div>
        {deleting ? <div className="fp-delete-text">
          <h3>删除「{draft.name}」？</h3>
          <p>此操作将从本地模型库移除模型和贴图，同时清理引用它的撤销记录。删除后需要重新导入。</p>
        </div> : <div className="fp-model-fields">
          <label>模型名称<input value={draft.name} required maxLength={40} placeholder="为家具命名"
            onChange={e => setDraft({ ...draft, name: e.target.value })} /></label>
          <label>模型分类<select value={draft.category}
            onChange={e => setDraft({ ...draft, category: e.target.value as ModelFields['category'] })}>
            {groups.map(group => <option key={group}>{group}</option>)}
          </select></label>
          <div className="fp-model-dims">
            {(Object.keys(dimensions) as (keyof typeof dimensions)[]).map(key =>
              <label key={key}>{dimensions[key]} (cm)
                <input type="number" required inputMode="numeric" min={10} max={key === 'height' ? 450 : 2000}
                  value={draft[key] || ''} onChange={e => setDraft({ ...draft, [key]: Number(e.target.value) })} />
              </label>)}
          </div>
          <p>{existing ? '默认尺寸仅用于新放置或恢复默认尺寸的家具。'
            : draft.limited ? '模型原尺寸超出范围，已调整到允许的边界。请核对实际尺寸。'
              : '按模型的实际外框换算为厘米，可按实物尺寸校准。'}</p>
        </div>}
      </div>}
      {error && <div role="alert" className="fp-error">{error}</div>}
      <div className="fp-editor-actions">
        <span role="status"><HardDrive size={16} />{busy || '本地模型库'}</span>
        <button type="button" className="secondary" onClick={back} disabled={!!busy}>{draft ? '取消' : '返回模型库'}</button>
        {draft && <button className={deleting ? 'danger' : 'primary'} disabled={!!busy}>
          {deleting ? <><Trash2 size={16} />确认删除</> : existing ? <><Check />保存修改</> : <><Upload />保存到模型库</>}
        </button>}
      </div>
    </form>
  </Modal>
}
