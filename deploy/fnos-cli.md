# 可选检查 · 飞牛的百度网盘应用是否已授权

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
