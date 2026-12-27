import { ExternalLink } from 'lucide-react'

export const players = { none: '暂不选择', fnos: '飞牛影视', infuse: 'Infuse', filmly: '网易爆米花' }
export type Player = keyof typeof players

export function PlayerGuide({ player }: { player: Player }) {
  if (player === 'none') return <p>现在就能挑片。选好播放器后，再来查看网盘连接方法。</p>
  if (player === 'fnos') return <p>在飞牛里连接网盘、扫描目录和播放。需要授权时，在下方填写飞牛地址。</p>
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
