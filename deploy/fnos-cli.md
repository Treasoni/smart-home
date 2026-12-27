# 飞牛官方 OAuth 与百度网盘

已在飞牛的**百度网盘应用**登录的用户，可在管理页核对百度授权、查看容量、按需浏览文件夹。网页不要求百度密码或 Cookie。仅登记远程挂载的用户，请先确认飞牛的百度网盘应用也已登录。此功能不下载、转存、移动或删除文件，不创建挂载，不改变飞牛影视的扫描设置。

## 先确认权限

飞牛的[官方 CLI v0.9.0](https://github.com/fnnas-labs/fnos-cli-skill/releases/tag/v0.9.0) 申请的权限较广，涉及文件写入、下载、应用、照片、百度网盘、系统、日志、存储和 Docker 管理。**此版本没有提供只申请百度只读权限的参数。** 只有愿意让这台服务器保管上述权限的会话时再授权。可以随时跳过，继续用飞牛影视和手动保存后的收录跟踪。

网页只向管理员提供授权与本地解除连接、查看授权状态、查询容量和列出目录的固定操作。家庭入口没有这些接口。该授权不代替飞牛影视账号，不能用于 115 或夸克。

## 安装和使用

1. 在项目根目录执行以下命令。已有安装请沿用原项目名、原目录和端口设置，保留原有数据卷。使用带 BuildKit 的 Docker Compose v2，支持 Linux AMD64 与 ARM64。构建时从上游下载二进制文件，按[固定版本的清单](https://github.com/fnnas-labs/fnos-cli-skill/blob/v0.9.0/release.json)核对长度和 SHA-256。默认安装不包含此组件。

   ```sh
   docker compose -f deploy/compose.fnos.yaml -f deploy/compose.fnos-cli.yaml up -d --build --wait
   ```

   同时使用配套 PanSou 时改用以下命令。

   ```sh
   docker compose -f deploy/compose.fnos.yaml -f deploy/compose.fnos-pansou.yaml -f deploy/compose.fnos-cli.yaml up -d --build --wait
   ```

2. 在可信网络打开 `https://主机地址:18621/setup#fnos-official`。首次使用先[核对证书并创建管理员](fnos.md#首次配对)。已登录的管理员也可以在设置页直接点「飞牛官方授权」。无需先配置 TMDB。
3. 填写浏览器和 API 容器都能访问、证书受信的飞牛系统 HTTPS 根地址，保留实际端口。核对权限后点「开始授权」，再点「打开飞牛授权页」。务必确认新标签页属于自己的 NAS，授权设备名为 `smart-home-cinema`。账号和密码只在飞牛自己的页面填写。
4. 按[官方的两步授权说明](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/reference/oauth.md)完成授权，将一次性码粘回原来的本地管理员页，点「确认授权并检查」。请在发起后 5 分钟内完成，不将任何码、令牌、授权页面截图或完整链接发给他人。授权过期、网页刷新、退出管理账号或服务重启后，需重新开始。
5. 已授权时可查看容量，点「查看文件夹」逐级浏览。每页读取最多 80 项，只显示当前层级的目录。文件多时这一页可能没有文件夹，可继续翻页。显示未知时点「重新检查」，不会自动循环请求。已有文件和目录不会发生变化。

## 断开与排查

- **未启用**　核对 Compose 叠加文件、容器构建和私有内存目录 `/run/fnos-cli`。不挂载宿主机的 CLI 配置。只有 API 容器需要 CLI，无需开放新端口或挂载 Docker 套接字。
- **授权失败**　核对 HTTPS 地址与端口、证书、系统时间和网络。不要在不同浏览器、管理账号或设备之间交换一次性码。票据只能兑换一次。重试前在飞牛上检查已授权的设备，避免留下不用的授权。
- **百度未授权或状态未知**　请检查飞牛的百度网盘应用是否已登录、授权范围是否包含 `trim.baidu_netdisk.all`、飞牛 OAuth 网关是否开放应用代理。网关拒绝访问与百度账号退出是两种情况。详见[官方模块参考](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/reference/baidu-netdisk.md)。
- **本地断开和远端撤销**　管理页解除连接会移除当前服务的已保存会话及待授权请求，不会退出飞牛上的百度账号。彻底撤销时还需在飞牛授权管理中撤销对应设备。提前撤销后请同步移除本地连接。若不再使用此功能，断开后以原命令去掉 CLI 叠加文件再重建，保留原卷和密钥。

## 凭据保存方式

每次运行在 API 容器私有的内存文件系统创建独立工作目录。CLI 使用文件模式在该目录中完成操作，结束时清理临时文件。待授权状态只保存在内存，已连接的配置由服务端用现有设置密钥加密后保存到独立数据表。官方 CLI 可能在查询时自动续签。数据库和密钥应分开保护，切勿公开备份。

官方两步登录命令短暂把一次性码作为 CLI 参数传递，拥有宿主机或容器进程检查权限的人可能看到该参数。请在可信设备上使用，避免启用命令跟踪或请求正文日志。管理接口不返回原始 CLI 响应、网盘账号、文件内容或令牌。

## 备选方式 · 在已有 CLI 的管理员电脑上检查

当你已经在飞牛里登录百度网盘，却不确定当前账号能否通过官方接口访问应用时，可在管理员电脑上运行一次检查。日常使用[影视墙](fnos.md)无需安装 CLI。检查不会改变影视墙配置，也不会自动登记挂载。

## 准备

- 使用已通过 [fnOS CLI OAuth](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/reference/oauth.md) 主动授权的配置名称（profile），保持原电脑、系统用户、配置目录和 HTTPS 地址一致。浏览器登录飞牛与 CLI 授权彼此独立。工具不会读取浏览器或会话文件，也不会替你登录。若还没有配置，可跳过此项。官方 CLI 的授权范围较广，授权前请审阅实际权限。
- 飞牛上需已运行百度网盘应用。按[官方百度网盘说明](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/reference/baidu-netdisk.md)，需要 `trim.baidu_netdisk.all` 权限，飞牛 OAuth 网关还要为它开放 `/app-baidu-netdisk` 代理路由。授权页能勾选该权限不代表路由可用。百度账号由用户在 NAS 的百度网盘应用内授权。
- 准备 Python 3 和已安装、可信的 `fnos-cli` 原生可执行文件。macOS 和 Linux 的 [Skill 启动器](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/scripts/fnos-cli) 以及 [npm 启动器](https://github.com/fnnas-labs/fnos-cli-skill#首次运行与共享缓存) 首次调用可能下载程序。为避免触发安装，检查只接受原生文件的绝对路径，无需全局 npm 包。

## 运行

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

## 怎样看结果

终端只输出状态和固定建议，不输出账号、设备标识、地址或 CLI 原文。工具只接受成功响应中的布尔字段 `authorized`，遇到[错误标记](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/reference/_conventions.md)、超时、非零退出码或无法识别的数据，均保留未知状态。

| 状态 | 退出码 | 含义与下一步 |
| --- | --- | --- |
| `authorized` | 0 | 百度应用报告已授权。还要在飞牛影视里确认该目录受片库监控。 |
| `unavailable` | 1 | 应用明确报告授权不可用。回到 NAS 的百度网盘应用检查账号。 |
| `unknown` | 2 | 无法判断。检查路径、地址、证书、权限和应用状态。网关拒绝访问（403）时应先核对权限和代理路由，不能据此推断账号已退出。 |

[官方 Skill 的范围](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/SKILL.md)不含 Media API。检查结果无法证明飞牛影视已经挂载、入库或可以播放，也不能从挂载登记推断百度授权。官方的 `share-save` 会把分享内容保存到 NAS 本地目录，和保存到百度云盘是两种操作。此检查不执行任何转存，也不检查 115 或夸克。
