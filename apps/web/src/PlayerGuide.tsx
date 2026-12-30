import { useState, type FormEvent } from 'react'
import { Button } from '@radix-ui/themes'
import { ExternalLink } from 'lucide-react'
import type { Drive } from './setup-client'

const players = { filmly: '网易爆米花', quark: '夸克网盘 App', fnos: '飞牛影视', infuse: 'Infuse', none: '暂不选择' }
export type Player = keyof typeof players

const drives: Record<Drive, string> = { '115': '115 网盘', quark: '夸克网盘', baidu: '百度网盘' }
type Environment = 'direct' | 'fnos' | 'apple_share'
export type PlayerPreferences = { player_drives: Drive[]; player_environment: Environment }

function recommend(selected: Drive[], environment: Environment): Player | undefined {
  if (!selected.length) return
  if (environment === 'fnos') return 'fnos'
  if (environment === 'apple_share') return 'infuse'
  return selected.every(key => key === 'quark') ? 'quark' : 'filmly'
}

type PickerProps = {
  player: Player; preferences: Partial<PlayerPreferences>; receiving: Drive[]; legacy: boolean; disabled: boolean
  save: (event: FormEvent, changes: Partial<PlayerPreferences> & { player?: Player }) => void
}

export function PlayerPicker({ player, preferences, receiving, legacy, disabled, save }: PickerProps) {
  const { player_drives: stored = [], player_environment: mode = 'direct' } = preferences
  const [selected, setSelected] = useState(stored)
  const dirty = selected.length !== stored.length || selected.some(key => !stored.includes(key))
  const suggestion = recommend(selected.length ? selected : receiving, legacy ? 'fnos' : mode)

  return <fieldset disabled={disabled}>
    <div>
      <strong>优先搜索的网盘</strong>
      <p>可多选。{receiving.length
        ? '不选时优先搜索已开启自动转存的网盘。'
        : '不选则不限网盘。开启自动转存后，会优先搜索接收影片的网盘。'}</p>
    </div>
    <div className="fw-options fw-drives" role="group" aria-label="已有网盘">
      {(Object.keys(drives) as Drive[]).map(key =>
        <label key={key} data-selected={selected.includes(key)}>
          <input type="checkbox" checked={selected.includes(key)} onChange={() =>
            setSelected(selected.includes(key) ? selected.filter(item => item !== key) : [...selected, key])} />
          {drives[key]}
        </label>)}
    </div>
    {dirty && <Button type="button" radius="full" onClick={event => save(event, { player_drives: selected })}>
      {selected.length ? '保存偏好' : '清除网盘偏好'}
    </Button>}
    <details className="fw-help">
      <summary>其他播放器设置（可选）</summary>
      <p>在线观影和本地片库直接在影视墙播放，无需另外安装播放器。</p>
      <div className="fw-player" role="group" aria-label="常用播放器">
        {(Object.keys(players) as Player[]).map(key =>
          <button type="button" key={key} aria-label={players[key]} aria-pressed={player === key}
            disabled={legacy && key !== 'fnos'} onClick={event => { if (player !== key) save(event, { player: key }) }}>
            {players[key]}
            {suggestion === key && <small>推荐</small>}
          </button>)}
      </div>
      <PlayerGuide player={player} />
    </details>
  </fieldset>
}

export function PlayerGuide({ player }: { player: Player }) {
  if (player === 'none') return <p>不选播放器也可以在线观影或将影片保存到网盘。</p>
  if (player === 'fnos') return <p>在飞牛上连接网盘时，可查看「飞牛官方授权」里的挂载教程。</p>
  if (player === 'quark') return <div className="fw-guide">
    <h3>用夸克网盘 App 观看</h3>
    <ol>
      <li>在手机上打开夸克网盘 App，登录保存影片的账号。</li>
      <li>把影片保存到自己的网盘，打开对应文件夹，点视频试播。已有影片可以直接打开。</li>
    </ol>
    <a href="https://pan.quark.cn/" target="_blank" rel="noreferrer">夸克网盘官网<ExternalLink size={14} /></a>
    <p>在「连接网盘」开启自动转存后，可在夸克里直接打开所选目录。</p>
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
    <p>在播放器里单独登录账号。已开启自动转存时，把同一影片目录添加到播放器即可。</p>
  </div>
}
