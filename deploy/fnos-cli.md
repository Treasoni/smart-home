# 连接飞牛与网盘

只浏览影视墙、使用 PanSou 或整理本地文件，可以跳过官方授权。需要连接 NAS 时，请先查看[飞牛授权说明](https://help.fnnas.com/articles/v1/settings/authorize)。官方 CLI 涉及文件写入、下载、Docker 管理等权限，请在飞牛授权页逐项核对，确认愿意授权后再继续。

## 安装和使用

1. 新用户在完整项目根目录运行下列命令。[一键部署](fnos.md#在-nas-或电脑上安装)会在构建时下载并校验[官方 CLI v0.9.0](https://github.com/fnnas-labs/fnos-cli-skill/releases/tag/v0.9.0) 和同版本 Skill，预装在 API 镜像里。授权时无需再下载，也无需在 NAS 上另装 Skills。

   ```sh
   docker compose -f deploy/compose.fnos-easy.yaml up -d --build --wait
   ```

2. 打开 `https://主机地址:18621/setup`，首次先[配对](fnos.md#首次配对)。在「飞牛官方授权」填平时打开飞牛桌面的地址，保留协议和端口，例如 `https://nas.example.com:5667`。浏览器和影视墙容器都要能访问，HTTPS 证书须受信任。
   开发版在可信局域网还支持 `http://192.168.1.20:5666` 这样的私网 IPv4 地址。确认风险后才启用。HTTP 会明文传输登录和授权信息，请勿在公共网络使用。影视墙会先检查登录页，再生成授权链接，始终使用选定的协议。已发布的 v1.3.0 仍需 HTTPS。
3. 勾选权限提示，点「开始授权 → 打开飞牛授权页」。确认新页面属于自己的 NAS，设备名为 `smart-home-cinema`。只在飞牛页面输入账号密码，核对权限后复制一次性授权码。
4. 在 5 分钟内回到原管理员页，粘贴授权码并点「确认授权」。看到「已连接飞牛」即可。请勿分享授权码、页面截图和完整授权链接。授权完成后，影视墙不会自动查询百度网盘容量或文件夹。

## 在飞牛里连接百度或夸克

1. 打开飞牛桌面的「文件管理 → 远程挂载 → 挂载网盘」，选择百度网盘或夸克网盘，按服务商提示登录或扫码。在文件管理里打开挂载目录确认内容可见。
2. 在「系统设置 → 应用 → 影视」为影视应用[授权访问目标目录](https://help.fnnas.com/articles/v1/media/filepath)。回到飞牛影视，把目录加入对应的电影库或剧集库，开启[实时监控与优先读取本地 NFO](https://help.fnnas.com/articles/v1/media/media_install)。远程目录无法及时感知变化时，可在飞牛里安排定时扫描。

网盘账号留在飞牛管理。直接挂载的影片由飞牛扫描。要让影视墙整理已下载的本地视频，请另外配置[专用收件目录](fnos.md#自动整理和本地-nfo)。

## 断开与排查

- 「解除本地连接」会移除影视墙保存的会话。要撤销 NAS 上的权限，请在飞牛授权管理中撤销对应设备。现有网盘登录和片库保持原状。
- 提示协议与端口不匹配时，核对平时访问飞牛桌面的网址。把 HTTP 端口前缀改成 HTTPS 无法启用加密。检查失败不会签发授权链接。更改协议、退出账号、服务重启或授权码失效后，请重新发起授权并使用新码。
- 旧部署提示缺少 CLI 时，沿用原项目名、目录、数据卷和端口配置，参考[高级安装选项](fnos.md#高级选项与旧版兼容)添加 CLI。支持 Linux AMD64 和 ARM64。无需挂载宿主机的 CLI 配置或 Docker 套接字。

---

## 高级选项与旧版兼容

以下为运维和已有 CLI 用户保留。一般家庭只需完成上面的连接步骤。

### 凭据保存方式

每次运行在 API 容器私有的内存文件系统创建独立工作目录。CLI 使用文件模式在该目录中完成操作，结束时清理临时文件。待授权状态只保存在内存，已连接的配置由服务端用现有设置密钥加密后保存到独立数据表。官方 CLI 可能在查询时自动续签。数据库和密钥应分开保护，切勿公开备份。

官方两步登录命令短暂把一次性码作为 CLI 参数传递，拥有宿主机或容器进程检查权限的人可能看到该参数。请在可信设备上使用，避免启用命令跟踪或请求正文日志。管理接口不返回原始 CLI 响应、网盘账号、文件内容或令牌。

### 备选方式 · 在已有 CLI 的管理员电脑上检查

当你已经在飞牛里登录百度网盘，却不确定当前账号能否通过官方接口访问应用时，可在管理员电脑上运行一次检查。日常使用[影视墙](fnos.md)无需安装 CLI。检查不会改变影视墙配置，也不会自动登记挂载。

#### 准备

- 使用已通过 [fnOS CLI OAuth](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/reference/oauth.md) 主动授权的配置名称（profile），保持原电脑、系统用户、配置目录和 HTTPS 地址一致。浏览器登录飞牛与 CLI 授权彼此独立。工具不会读取浏览器或会话文件，也不会替你登录。若还没有配置，可跳过此项。官方 CLI 的授权范围较广，授权前请审阅实际权限。
- 飞牛上需已运行百度网盘应用。按[官方百度网盘说明](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/reference/baidu-netdisk.md)，需要 `trim.baidu_netdisk.all` 权限，飞牛 OAuth 网关还要为它开放 `/app-baidu-netdisk` 代理路由。授权页能勾选该权限不代表路由可用。百度账号由用户在 NAS 的百度网盘应用内授权。
- 准备 Python 3 和已安装、可信的 `fnos-cli` 原生可执行文件。macOS 和 Linux 的 [Skill 启动器](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/scripts/fnos-cli) 以及 [npm 启动器](https://github.com/fnnas-labs/fnos-cli-skill#首次运行与共享缓存) 首次调用可能下载程序。为避免触发安装，检查只接受原生文件的绝对路径，无需全局 npm 包。

#### 运行

1. 如果此前通过官方 Skill 或 npm 使用 CLI，可用以下命令列出本机已有的原生文件。请选择自己授权时使用、来源可信且与本机平台匹配的版本。若缓存为空，请先在官方工具中确认安装情况。

   ```sh
   # macOS
   find "$HOME/Library/Caches/fnos-cli" -type f -name fnos-cli
   # Linux
   find "${XDG_CACHE_HOME:-$HOME/.cache}/fnos-cli" -type f -name fnos-cli
   ```

2. 在项目根目录运行。将示例路径、`home` 和示例域名换成自己的配置。使用原授权的 NAS 地址和端口，省略端口表示 443。请勿附加页面路径、查询参数、账号密码或令牌。

   ```sh
   python3 -B deploy/fnos_cli_check.py \
     --cli /path/to/fnos-cli \
     --profile home \
     --origin https://nas.example:443
   ```

脚本只调用一次 `baidu-netdisk status`，强制 HTTPS，15 秒超时。它不尝试降级、跳过证书校验、登录、下载文件、写入网盘或扫描片库。按[官方连接约定](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/entries/trim-shared.md)，CLI 自身可能续签 OAuth 并更新本地会话。若不希望发生续签，请跳过此项。

#### 怎样看结果

终端只输出状态和固定建议，不输出账号、设备标识、地址或 CLI 原文。工具只接受成功响应中的布尔字段 `authorized`，遇到[错误标记](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/reference/_conventions.md)、超时、非零退出码或无法识别的数据，均保留未知状态。

| 状态 | 退出码 | 含义与下一步 |
| --- | --- | --- |
| `authorized` | 0 | 百度应用报告已授权。还要在飞牛影视里确认该目录受片库监控。 |
| `unavailable` | 1 | 应用明确报告授权不可用。回到 NAS 的百度网盘应用检查账号。 |
| `unknown` | 2 | 无法判断。检查路径、地址、证书、权限和应用状态。网关拒绝访问（403）时应先核对权限和代理路由，不能据此推断账号已退出。 |

[官方 Skill 的范围](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/SKILL.md)不含 Media API。检查结果无法证明飞牛影视已经挂载、入库或可以播放，也不能从挂载登记推断百度授权。官方的 `share-save` 会把分享内容保存到 NAS 本地目录，和保存到百度云盘是两种操作。此检查不执行任何转存，也不检查 115 或夸克。
