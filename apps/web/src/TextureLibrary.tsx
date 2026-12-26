import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Check, ImagePlus, Pencil, Plus, Search, Trash2, Upload } from 'lucide-react'
import { Modal } from './Dialogs'
import { ApiError, request } from './http'
import { storageSize } from './customModels'
import { prepareTexture, thumbnail, uploadTexture, type LocalTexture } from './textures'

type Draft = { action: 'import'; source: Awaited<ReturnType<typeof prepareTexture>> }
  | { action: 'edit' | 'delete'; row: LocalTexture }

export function TextureLibrary({ selected, used, apply, forget, close }: {
  selected?: string; used: Set<string>; apply: (id: string) => void; forget: (id: string) => void; close: () => void
}) {
  const input = useRef<HTMLInputElement>(null)
  const [rows, setRows] = useState<LocalTexture[]>([])
  const [filter, setFilter] = useState('')
  const [draft, setDraft] = useState<Draft>()
  const [name, setName] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [over, setOver] = useState(false)
  const [loading, setLoading] = useState(true)
  const [refresh, setRefresh] = useState(0)
  const local = draft?.action === 'import' ? draft.source : undefined
  const row = draft && draft.action !== 'import' ? draft.row : undefined
  const deleting = draft?.action === 'delete'
  useEffect(() => () => { if (local) URL.revokeObjectURL(local.image.src) }, [local])
  useEffect(() => {
    let open = true
    setLoading(true)
    request<LocalTexture[]>('textures').then(list => {
      if (!Array.isArray(list)) throw new Error()
      if (open) setRows(list)
    }).catch(() => { if (open) setError('读取贴图库失败，请稍后重试') })
      .finally(() => { if (open) setLoading(false) })
    return () => { open = false }
  }, [refresh])
  async function select(files: FileList) {
    if (busy || !files.length) return
    if (files.length !== 1) return setError('每次请选择一张贴图')
    setBusy('正在读取图片…')
    setDraft(undefined)
    setError('')
    try {
      const source = await prepareTexture(files[0])
      setName(source.name)
      setDraft({ action: 'import', source })
    } catch (e) { setError(e instanceof Error ? e.message : '图片读取失败') }
    finally { setBusy('') }
  }
  function cancel() {
    setError('')
    setDraft(undefined)
  }
  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!draft || busy) return
    if (!deleting && !name.trim()) return setError('请填写贴图名称')
    setError('')
    setBusy('正在保存…')
    try {
      if (draft.action === 'import') {
        const saved = await uploadTexture(draft.source.data, name.trim())
        apply(saved.id)
        return
      }
      const id = draft.row.id
      if (deleting) {
        await request('textures/' + id, 'DELETE')
        setRows(current => current.filter(t => t.id !== id))
        forget(id)
      } else {
        const saved = await request<LocalTexture>('textures/' + id, 'PATCH', { name: name.trim() })
        setRows(current => current.map(t => t.id === id ? saved : t))
        setFilter('')
      }
      cancel()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '操作未完成，请重试')
      setRefresh(n => n + 1)
    } finally { setBusy('') }
  }
  const matches = rows.filter(t => t.name.toLowerCase().includes(filter.trim().toLowerCase()))
  const size = rows.reduce((n, t) => n + t.size, 0)
  const title = !draft ? '本地贴图库' : local ? '导入纹理贴图' : deleting ? '删除贴图' : '重命名贴图'
  return <Modal title={title} close={close} busy={!!busy}>
    <div className="fp-textures">
      <input hidden ref={input} type="file" accept="image/png,image/jpeg,image/webp" aria-label="选择贴图文件"
        onChange={event => {
          if (event.target.files) void select(event.target.files)
          event.target.value = ''
        }} />
      {busy && <p role="status">{busy}</p>}
      {error && <div role="alert" className="fp-error">{error}
        {!draft && <button onClick={() => { setError(''); setRefresh(n => n + 1) }}>重试</button>}
      </div>}
      {draft ? <form onSubmit={submit}>
        <div className="fp-texture-preview">
          <img src={local?.image.src ?? thumbnail(row!.id)} alt="贴图预览" />
          <div>
            {deleting ? <>
              <h3>删除「{row!.name}」？</h3>
              <p>删除后无法撤销，引用这张贴图的户型历史记录也会清理。</p>
            </> : <>
              <label>贴图名称<input value={name} onChange={e => setName(e.target.value)} maxLength={40} required /></label>
              {local ? <>
                <p>{local.image.naturalWidth} × {local.image.naturalHeight} px · {storageSize(local.data.size)}</p>
                <p>确认后保存到本地贴图库，自动移除图片元数据，最长边缩至 2048 像素以内。</p>
                <button type="button" disabled={!!busy} onClick={() => input.current?.click()}>重新选择图片</button>
              </> : <p>重命名不会更改已使用这张贴图的表面。</p>}
            </>}
          </div>
        </div>
        <footer>
          <button className="secondary" type="button" onClick={cancel} disabled={!!busy}>取消</button>
          <button className={deleting ? 'danger' : 'primary'} disabled={!!busy}>
            {deleting ? '确认删除' : local ? '导入并使用' : '保存名称'}
          </button>
        </footer>
      </form> : <>
        <button className="fp-texture-drop" disabled={!!busy} data-over={over}
          onClick={() => input.current?.click()} onDragOver={e => { e.preventDefault(); setOver(true) }}
          onDragLeave={() => setOver(false)} onDrop={e => {
            e.preventDefault()
            setOver(false)
            void select(e.dataTransfer.files)
          }}>
          <ImagePlus size={29} />
          <span><strong>选择或拖入纹理图片</strong><small>PNG、JPEG、WebP · ≤ 8 MiB · 单边 ≤ 4096px</small></span>
          <span className="secondary"><Upload />导入贴图</span>
        </button>
        <div className="fp-texture-tools">
          <label className="fp-model-search"><Search size={16} /><input placeholder="搜索贴图名称" aria-label="搜索贴图"
            value={filter} onChange={e => setFilter(e.target.value)} /></label>
          <small>{rows.length} / 64 张 · {storageSize(size)} / 100 MiB</small>
        </div>
        {loading ? <p>正在读取贴图库…</p> : !matches.length
          ? <p>{rows.length ? '没有匹配的贴图' : '尚无贴图，导入后可以在多个房间重复使用。'}</p>
          : <div className="fp-texture-grid">
            {matches.map(t => {
              const linked = !!t.uses || used.has(t.id)
              return <div key={t.id} className="fp-texture-card">
                <button disabled={!!busy} aria-label={'使用贴图' + t.name} aria-pressed={t.id === selected}
                  onClick={() => apply(t.id)}>
                  <img loading="lazy" src={thumbnail(t.id)} alt="" />
                  <span><strong title={t.name}>{t.name}</strong>{t.id === selected ? <Check /> : <Plus />}</span>
                </button>
                <div className="fp-card-actions">
                  <small>{t.uses ? '已用 ' + t.uses + ' 处' : linked ? '草稿使用中' : storageSize(t.size)}</small>
                  <button aria-label={'重命名' + t.name} title="重命名" disabled={!!busy}
                    onClick={() => { setName(t.name); setDraft({ action: 'edit', row: t }); setError('') }}><Pencil /></button>
                  <button aria-label={'删除' + t.name} title={linked ? '请先替换贴图并保存户型' : '删除贴图'}
                    disabled={linked || !!busy} onClick={() => { setDraft({ action: 'delete', row: t }); setError('') }}><Trash2 /></button>
                </div>
              </div>
            })}
          </div>}
        <p>点选贴图即可应用。删除使用中的贴图前，请先替换它并保存户型。</p>
      </>}
    </div>
  </Modal>
}
