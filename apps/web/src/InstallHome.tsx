import { useState, useSyncExternalStore } from 'react'
import { ArrowLeft, CheckCircle2, Download, Share } from 'lucide-react'
import { claimPrompt, currentInstall, inHomeWindow, subscribe } from './homeInstall'

function Instructions() {
  const apple = /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
  if (apple) return <ol>
    <li>在 Safari 中打开此页面，轻点「分享」<Share size={16} aria-hidden="true" />。</li>
    <li>选择「添加到主屏幕」。</li>
    <li>如有「作为网页 App 打开」，请开启，再轻点「添加」。</li>
  </ol>
  if (/Android/.test(navigator.userAgent)) return <ol>
    <li>在 Chrome 中打开此页面，轻点右上角的「更多」。</li>
    <li>选择「安装应用」或「添加到主屏幕」，按提示确认。</li>
  </ol>
  return <p>在 Chrome 或 Edge 的地址栏或菜单中选择「安装 Smart Home」。如果没有安装选项，可以继续用浏览器访问。</p>
}

export function InstallHome({ back, remote }: { back: () => void; remote: boolean }) {
  const { worker, prompt, installed } = useSyncExternalStore(subscribe, currentInstall)
  const [message, setMessage] = useState('')
  const [asking, setAsking] = useState(false)

  async function install() {
    if (asking || !prompt || !claimPrompt(prompt)) return
    setAsking(true)
    setMessage('')
    try {
      await prompt.prompt()
      const choice = await prompt.userChoice
      setMessage(choice.outcome === 'accepted' ? '已提交安装请求，请按系统提示完成。' : '已取消安装。你可以稍后从浏览器菜单添加。')
    } catch {
      setMessage('未能打开安装窗口，请从浏览器菜单添加。')
    } finally {
      setAsking(false)
    }
  }

  return <>
    <div className="install-home">
      <div className="install-identity">
        <img src="/home-180.png" width="54" height="54" alt="" />
        <div><strong>Smart Home</strong>
          <p>{remote ? '公网入口，需要联网' : '本地入口，请连接家庭 Wi-Fi'}</p>
        </div>
      </div>
      {installed || inHomeWindow() ? <p role="status"><CheckCircle2 size={18} />已安装，点 Home 图标即可打开。</p>
        : worker === 'checking' ? <p role="status">正在检查能否安装…</p>
        : worker === 'unavailable' ? <p role="status">当前浏览器无法安装。请在系统浏览器中打开受信任的 HTTPS 地址。如果看到证书警告，请停止操作并联系管理员。</p>
        : <>
          <p>点桌面图标就能在独立窗口打开家庭首页。{remote
            ? '家里断网时，这个图标可能无法连接中枢。'
            : '中枢地址变更后，请从新地址重新添加。'}</p>
          {message && <p role="status">{message}</p>}
          {!prompt && !asking && <Instructions />}
        </>}
    </div>
    <div className="actions">
      <button type="button" className="secondary" onClick={back}><ArrowLeft />返回</button>
      {worker === 'ready' && (prompt || asking) && !installed &&
        <button type="button" className="primary" disabled={asking} onClick={() => void install()}>
          <Download />{asking ? '等待确认…' : '安装 Home'}
        </button>}
    </div>
  </>
}
