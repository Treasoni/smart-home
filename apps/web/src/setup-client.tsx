import { useState } from 'react'
import { CircleAlert, Eye, EyeOff } from 'lucide-react'

export type Values = Record<string, string>
export type Drive = '115' | 'quark' | 'baidu'
export type DriveConnection = {
  available: boolean; host: string; service_host?: string; resumable: boolean; managed: boolean; local?: boolean
}
export type Settings = {
  cloud?: Record<string, string>; revision: number; values: Values; secrets: string[]; bundled: boolean
  lan_port?: string; openlist_port?: string; inherited?: string[]
  baidu_connect?: DriveConnection
  drive_connect?: Partial<Record<'115' | 'quark', DriveConnection>>
}
export type Field = {
  key: string; label: string; hint?: string; example?: string; secret?: boolean; optional?: boolean
  min?: number; max?: number
}
export type Notice = { success: boolean; message: string; drive?: Drive }

export class RequestError extends Error {
  constructor(readonly status: number, message: string) { super(message) }
}

export async function admin<T>(path: string, body?: object): Promise<T> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), 75000)
  try {
    const response = await fetch('/api/admin/' + path, {
      signal: controller.signal, credentials: 'same-origin', redirect: 'error', cache: 'no-store',
      ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Smart-Home': '1' },
        body: JSON.stringify(body) } : {}),
    })
    const data = await response.json()
    if (!response.ok) {
      throw new RequestError(response.status, typeof data?.detail === 'string' ? data.detail : '请求未完成，请稍后重试。')
    }
    return data
  } catch (error) {
    if (error instanceof RequestError) throw error
    throw new RequestError(0, '暂时无法确认结果，请检查网络后刷新设置。')
  } finally { clearTimeout(timer) }
}

export function Input({ field, saved = false, value, change }: {
  field: Field; saved?: boolean; value: string; change: (next: string) => void
}) {
  const [visible, setVisible] = useState(false)
  const hint = field.key + '-hint'
  return <div className="input-group">
    <label htmlFor={field.key}>{field.label}
      {saved ? <small>已设置，留空保留</small> : field.optional && <small>可选</small>}
    </label>
    <div className="input-shell">
      <input id={field.key} aria-label={field.label} aria-describedby={field.hint ? hint : undefined}
        placeholder={saved ? '如需更新，请输入新值' : field.example} value={value}
        type={field.secret && !visible ? 'password' : 'text'} autoCapitalize="none" spellCheck={false}
        autoComplete={field.key === 'admin-password' ? 'current-password' : 'off'}
        required={!saved && !field.optional} minLength={field.min} maxLength={field.max}
        onChange={e => change(e.target.value)} />
      {field.secret && <button type="button" onClick={() => setVisible(!visible)}
        aria-label={(visible ? '隐藏' : '显示') + field.label}>
        {visible ? <EyeOff size={18} /> : <Eye size={18} />}
      </button>}
    </div>
    {field.hint && <p id={hint}>{field.hint}</p>}
  </div>
}

export function Alert({ message }: { message: string }) {
  return <div className="setup-alert" role="alert"><CircleAlert size={17} />{message}</div>
}
