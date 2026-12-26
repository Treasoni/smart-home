import { LampFloor, Moon, RotateCcw, Sun, Sunrise, Sunset } from 'lucide-react'
import './lighting.css'

const times = {
  morning: { label: '清晨', icon: Sunrise, azimuth: 70, altitude: 29, direct: 86, ambient: 53, softness: 55 },
  day: { label: '日间', icon: Sun, azimuth: 340, altitude: 61, direct: 76, ambient: 71, softness: 38 },
  evening: { label: '黄昏', icon: Sunset, azimuth: 276, altitude: 22, direct: 91, ambient: 42, softness: 65 },
  night: { label: '夜间', icon: Moon, azimuth: 30, altitude: 42, direct: 18, ambient: 26, softness: 78 },
}
type Time = keyof typeof times
const sliders = {
  azimuth: { label: '太阳方位', min: 0, max: 359, unit: '°' },
  altitude: { label: '太阳高度', min: 5, max: 90, unit: '°' },
  direct: { label: '直射光强度', min: 0, max: 100, unit: '%' },
  ambient: { label: '环境光强度', min: 0, max: 100, unit: '%' },
  softness: { label: '阴影柔和度', min: 0, max: 100, unit: '%' },
}
export type Lighting = Record<keyof typeof sliders, number> & { time: Time; shadows: boolean; simulate: boolean }
type Props = { value: Lighting; change: (next: Lighting) => void }

export function presetLighting(time: Time): Lighting {
  const { azimuth, altitude, direct, ambient, softness } = times[time]
  return { time, azimuth, altitude, direct, ambient, softness, shadows: true, simulate: time === 'night' || time === 'evening' }
}

export function LightingPresets({ value, change }: Props) {
  return <div className="fp-times" role="group" aria-label="光照时段">
    {(Object.keys(times) as Time[]).map(time => {
      const { icon: Icon, label } = times[time]
      return <button key={time} aria-label={label} title={label} aria-pressed={value.time === time}
        onClick={() => change(presetLighting(time))}>
        <Icon size={16} /><span>{label}</span>
      </button>
    })}
  </div>
}

export function LightingControls({ value, change, webgl }: Props & { webgl: boolean }) {
  const shadows = webgl && value.shadows
  return <section id="fp-lighting" className="fp-panel fp-lighting" aria-label="预览光照">
    <div className="fp-lighting-head">
      <h2><Sun size={17} />预览光照</h2>
      <span>仅影响当前预览，已绑定灯具跟随设备状态</span>
      <button className="fp-light-reset" onClick={() => change(presetLighting('day'))}>
        <RotateCcw />恢复日间光照
      </button>
    </div>
    <div className="fp-lighting-switches">
      <button aria-label="模拟未绑定灯具" aria-pressed={value.simulate}
        onClick={() => change({ ...value, simulate: !value.simulate })}>
        <LampFloor />模拟未绑定灯具<i />
      </button>
      <button aria-label="实时阴影" aria-pressed={shadows} disabled={!webgl}
        onClick={() => change({ ...value, shadows: !value.shadows })}>
        实时阴影<i />
      </button>
      {!webgl && <span>当前为简化预览，实时阴影需要 WebGL 2。</span>}
    </div>
    <div className="fp-lighting-sliders">
      {(Object.keys(sliders) as (keyof typeof sliders)[]).map(key => {
        const { label, min, max, unit } = sliders[key]
        const display = value.time === 'night' ? label.replace('太阳', '月光') : label
        return <label key={key}>
          <span>{display}<b>{value[key]}{unit}</b></span>
          <input type="range" aria-label={display} min={min} max={max} value={value[key]}
            aria-valuetext={value[key] + unit} disabled={key === 'softness' && !shadows}
            onChange={e => change({ ...value, [key]: +e.target.value })} />
        </label>
      })}
    </div>
  </section>
}
