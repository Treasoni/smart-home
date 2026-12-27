import { useState } from 'react'
import { Button } from '@radix-ui/themes'
import type { Requests, Subscription } from './FnosRequests'
import './fnos-quality.css'

const options = ['4k', '1080p', '720p'] as const
export type Quality = typeof options[number]
export const isQuality = (value: Quality) => options.includes(value)
export const qualityName = (grade?: Quality) => grade === '4k' ? '4K' : grade ?? '不限'

export function QualityPicker({ value, set, disabled }: {
  value?: Quality; set: (grade?: Quality) => void; disabled: boolean
}) {
  return <label className="fn-quality-picker">最低画质
    <select value={value ?? ''} disabled={disabled} onChange={event => set(
      options.find(option => option === event.target.value))}>
      <option value="">不限</option>
      {options.map(q => <option key={q} value={q}>{qualityName(q)}</option>)}
    </select>
  </label>
}

export function QualityResult({ item, requests }: { item: Subscription; requests: Requests }) {
  const [waiting, setWaiting] = useState('')
  const minimum = item.target.quality
  const desired = qualityName(minimum)
  const found = item.qualities ?? []
  const summary = found.map(qualityName).join('、')
  const choice = minimum && found.length && found.every(q => options.indexOf(q) > options.indexOf(minimum))
  const scope = item.quality_scope === 'preferred' ? '所选网盘' : item.quality_scope === 'alternative' ? '其他网盘' : ''
  const others = item.other_providers?.join('、')
  const state = item.id + desired + summary + scope
  if (item.status !== 'review') {
    return minimum && item.status !== 'ready' ? <small className="fn-quality-note">最低画质 {desired}</small> : null
  }
  return <div className="fn-quality-result" aria-live="polite">
    {others && <strong>{others}有备选，可请管理员核对。</strong>}
    {choice ? <>
      <strong>{scope}暂时没找到 {desired}，只找到标注为 {summary} 的资源。</strong>
      {waiting === state ? <>
        <span>仍在等 {desired}，不会自动降低画质。</span>
        <Button variant="soft" radius="full" onClick={() => setWaiting('')}>重新选择</Button>
      </> : <>
        {found.map(q => <Button key={q} variant="soft" radius="full" disabled={requests.busy}
          onClick={() => requests.lower(item, q)}>接受 {qualityName(q)}</Button>)}
        <Button variant="outline" radius="full" disabled={requests.busy}
          onClick={() => setWaiting(state)}>继续等 {desired}</Button>
      </>}
    </> : found.length ? <span>{scope}找到标注为 {summary} 的资源{minimum && ' · 最低画质 ' + desired}</span>
      : <span>{scope}资源未标明画质{minimum && '，继续找 ' + desired}</span>}
  </div>
}
