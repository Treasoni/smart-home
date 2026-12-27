import { ChevronDown, ExternalLink, KeyRound } from 'lucide-react'
import './fnos-tmdb.css'

export function TmdbHelp() {
  return <div className="tmdb-help">
    <a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noreferrer">
      <KeyRound size={16} />打开 TMDB 的 API 设置页<ExternalLink size={14} />
    </a>
    <details>
      <summary>第一次申请，在哪里找密钥？<ChevronDown size={16} /></summary>
      <ol>
        <li><strong>登录 TMDB</strong>
          <p>建议用电脑打开上面的链接。还没有账号就先<a href="https://www.themoviedb.org/signup" target="_blank" rel="noreferrer">注册</a>，按邮件提示激活后登录。</p></li>
        <li><strong>找到 API 页面</strong>
          <p>登录后若回到首页，点右上角头像 → 设置（Settings）→ 左侧 API。已有密钥可直接跳到第 4 步。</p></li>
        <li><strong>申请密钥</strong>
          <p>在 Request an API Key 下点申请链接。个人非商业用途可选 Developer。阅读条款后按实际情况填写应用名称、用途、网址和联系信息，提交申请。</p></li>
        <li><strong>复制其中一个值</strong>
          <p>获批后回到 API 页面，复制 <b>API Key</b> 下的 32 位密钥，或 <b>API Read Access Token</b> 下的整段长令牌。不要复制账号密码或整条网址。</p></li>
      </ol>
      <p>回到影视墙粘贴，先测试连接，再保存。请勿把密钥发给他人。</p>
    </details>
  </div>
}
