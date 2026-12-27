import { useState, type FormEvent } from 'react'
import { Button } from '@radix-ui/themes'
import { ChevronDown, ExternalLink, MonitorPlay } from 'lucide-react'
import type { Drive } from './setup-client'

const players = { filmly: '网易爆米花', quark: '夸克网盘 App', fnos: '飞牛影视', infuse: 'Infuse', none: '暂不选择' }
export type Player = keyof typeof players

const drives: Record<Drive, string> = { '115': '115 网盘', quark: '夸克网盘', baidu: '百度网盘' }
type Environment = 'direct' | 'fnos' | 'apple_share'
export type PlayerPreferences = { player_drives: Drive[]; player_environment: Environment }

function recommend(selected: Drive[], environment: Environment): { player: Player; reason: string } | undefined {
  if (!selected.length) return
  if (environment === 'fnos') return {
    player: 'fnos', reason: '先在飞牛上挂载网盘，再把影片目录加入媒体库。家人可以在同一个片库里挑片。',
  }
  if (environment === 'apple_share') return {
    player: 'infuse', reason: '用苹果设备添加已有的 WebDAV 或 SMB 共享。先确认共享里能看到所选网盘的影片。',
  }
  const direct = selected.filter(key => key !== 'quark').map(key => drives[key])
  if (!direct.length) return {
    player: 'quark', reason: '直接打开夸克网盘里的影片就能看，不用搭建 NAS 或共享服务。',
  }
  return {
    player: 'filmly', reason: '可以直接添加 ' + direct.join('和') + '。' +
      (selected.includes('quark') ? '夸克里的影片请用夸克网盘 App 播放。' : '在播放器里授权并选好影片文件夹即可。'),
  }
}

type PickerProps = {
  player: Player; preferences: Partial<PlayerPreferences>; legacy: boolean; disabled: boolean
  save: (event: FormEvent, changes: Partial<PlayerPreferences> & { player?: Player }) => void
}

export function PlayerPicker({ player, preferences, legacy, disabled, save }: PickerProps) {
  const { player_drives: stored = [], player_environment: mode = 'direct' } = preferences
  const [selected, setSelected] = useState(stored)
  const [environment, setEnvironment] = useState(mode)
  const dirty = environment !== mode || selected.length !== stored.length || selected.some(key => !stored.includes(key))
  const changes = dirty ? { player_drives: selected, player_environment: environment } : {}
  const suggestion = recommend(selected, legacy ? 'fnos' : environment)
  const switchable = suggestion && suggestion.player !== player

  function toggle(key: Drive) {
    const next = selected.includes(key) ? selected.filter(item => item !== key) : [...selected, key]
    setSelected(next)
    if (!next.length) setEnvironment('direct')
  }

  return <fieldset disabled={disabled}>
    <p>可多选，无需登录网盘。保存后优先在所选网盘找片，不选则不限网盘。</p>
    <div className="fw-options fw-drives" role="group" aria-label="已有网盘">
      {(Object.keys(drives) as Drive[]).map(key =>
        <label key={key} data-selected={selected.includes(key)}>
          <input type="checkbox" checked={selected.includes(key)} onChange={() => toggle(key)} />
          {drives[key]}
        </label>)}
    </div>
    {suggestion && <div className="fw-recommend">
      {!legacy && <label>观看方式
        <select value={environment} onChange={event => setEnvironment(event.target.value as Environment)}>
          <option value="direct">直接用网盘</option>
          <option value="fnos">家里有飞牛 NAS</option>
          <option value="apple_share">苹果设备已有共享目录</option>
        </select>
      </label>}
      <div aria-live="polite" aria-atomic="true">
        <h3><MonitorPlay size={18} />推荐 {players[suggestion.player]}{!switchable && <small>已选用</small>}</h3>
        <p>{suggestion.reason}</p>
      </div>
      {(switchable || dirty) && <div className="fs-row">
        {switchable && <Button type="button" className="commit" radius="full"
          onClick={event => save(event, { ...changes, player: suggestion.player })}>使用推荐</Button>}
        {dirty && <Button type="button" radius="full" onClick={event => save(event, changes)}>
          {switchable ? '仅保存偏好' : '保存偏好'}
        </Button>}
      </div>}
    </div>}
    {!suggestion && dirty && <Button type="button" radius="full"
      onClick={event => save(event, changes)}>清除网盘偏好</Button>}
    <details className="fw-help fw-manual">
      <summary>手动选择播放器<span>{players[player]}</span><ChevronDown size={16} /></summary>
      <div className="fw-player" role="group" aria-label="常用播放器">
        {(Object.keys(players) as Player[]).map(key =>
          <button type="button" key={key} aria-pressed={player === key} disabled={legacy && key !== 'fnos'}
            onClick={event => { if (player !== key) save(event, { ...changes, player: key }) }}>
            {players[key]}
          </button>)}
      </div>
    </details>
  </fieldset>
}

export function PlayerGuide({ player }: { player: Player }) {
  if (player === 'none') return <p>可以先挑片，选好播放器后再看连接教程。</p>
  if (player === 'fnos') return <p>在飞牛上连接网盘，下方「飞牛官方授权」里有挂载教程。</p>
  if (player === 'quark') return <div className="fw-guide">
    <h3>用夸克网盘 App 观看</h3>
    <ol>
      <li>在手机上打开夸克网盘 App，登录保存影片的账号。</li>
      <li>把影片保存到自己的网盘，打开对应文件夹，点视频试播。已有影片可以直接打开。</li>
    </ol>
    <a href="https://pan.quark.cn/" target="_blank" rel="noreferrer">夸克网盘官网<ExternalLink size={14} /></a>
    <p>影视墙只记录想看和找片进度，不会代你登录或转存。</p>
  </div>
  return <div className="fw-guide">
    <h3>用{players[player]}连接网盘</h3>
    {player === 'infuse' ? <>
      <ol>
        <li>在 iPhone、iPad 或 Mac 打开 Infuse，进入「文件」里的「添加文件来源」。</li>
        <li>有阿里云盘等受支持的账号，就在云服务列表里选中并授权。百度、115 或夸克未出现在列表时，需要先有可访问的 WebDAV 或 SMB 共享。</li>
        <li>使用共享时，在 Infuse 选对应协议，填写共享服务器的地址和账号。选中电影文件夹，点星标收藏。</li>
        <li>在 Apple TV 上用同一 iCloud 账号同步，再从收藏夹打开一部影片试播。</li>
      </ol>
      <a href="https://support.firecore.com/hc/zh-cn/articles/360058061093" target="_blank" rel="noreferrer">
        Infuse 云服务说明<ExternalLink size={14} /></a>
      <a href="https://support.firecore.com/hc/zh-cn/articles/215090977" target="_blank" rel="noreferrer">
        共享连接教程<ExternalLink size={14} /></a>
    </> : <>
      <ol>
        <li>打开网易爆米花，进入添加资源的页面，选择百度网盘或 115 网盘，按提示在网盘官方页面授权。</li>
        <li>选择存放影片的文件夹，等待应用扫描。若列表里没有夸克，可使用已有的 WebDAV 或 SMB 共享，也可以直接用夸克 App 播放。</li>
        <li>把一部有权使用的影片保存到这个文件夹，刷新媒体库。先在手机试播，再在电视端核对同一片库。</li>
      </ol>
      <a href="https://bmh.163.com/" target="_blank" rel="noreferrer">网易爆米花官网<ExternalLink size={14} /></a>
    </>}
    <p>只在播放器或网盘官方页面登录。影视墙保留想看和找片记录，不会替你登录、转存或启动播放器。</p>
  </div>
}
