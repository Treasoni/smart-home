import { useState } from 'react'
import { Button, Spinner } from '@radix-ui/themes'
import { admin, RequestError } from './setup-client'

const labels: Record<string, string> = { '115': '115 网盘', quark: '夸克网盘', baidu: '百度网盘' }

type Props = { job: string; receive: { revision: number; generation: number; drives: string[] } }

// This component is only offered to the administrator on an existing, unarmed subscription.
export function ReceiveExisting({ job, receive }: Props) {
  const [drive, choose] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [enabled, setEnabled] = useState(false)
  const options = receive.drives.filter(key => Object.hasOwn(labels, key))
  if (document.documentElement.hasAttribute('data-cinema-lan') || !options.length) return null
  if (enabled) return <span role="status">已为这条订阅开启{labels[drive]}自动转存。保存成功后会更新进度。</span>
  async function enable() {
    if (saving || !options.includes(drive)) return
    setSaving(true)
    setError('')
    try {
      const result = await admin<{ ok: boolean }>('fnos/requests/' + encodeURIComponent(job) + '/receive',
        { revision: receive.revision, generation: receive.generation, drive, confirmed: true })
      if (!result.ok) throw new Error()
      setEnabled(true)
    } catch (e) {
      setError(e instanceof RequestError ? e.message : '请刷新订阅，核对自动转存状态。')
    } finally { setSaving(false) }
  }
  return <div className="fn-quality-result">
    {drive ? <>
      <small>仅为这条订阅开启。系统会持续核对分享，找到唯一匹配的视频后自动转存到{labels[drive]}已设置的保存目录。请确认有权保存。</small>
      <Button radius="full" disabled={saving} onClick={enable}>{saving && <Spinner />}确认开启自动转存</Button>
      <Button radius="full" variant="soft" color="gray" disabled={saving}
        onClick={() => { choose(''); setError('') }}>取消</Button>
    </> : <>
      <small>这条订阅尚未开启自动转存。查看资源不会保存文件。</small>
      {options.map(key => <Button key={key} radius="full" variant="soft"
        onClick={() => choose(key)}>用{labels[key]}自动转存</Button>)}
    </>}
    {error && <span role="alert">{error}</span>}
  </div>
}
