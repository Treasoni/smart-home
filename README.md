# Smart Home · 智能家居与家庭影视墙

在一台电脑或 NAS 上管理家庭设备、绘制 3D 户型，也可以给家人搭一个选片和找片的网站。智能家居和家庭影视墙分别启动，有各自的管理员、入口和数据。只用其中一项，跳过另一项即可。

**客户现场免编译安装**　智能家居中控用 `smart-home`，家庭影视墙用 `smart-cinema`。每个镜像都带自己的网页和后端，按需安装即可。已有版本包时请直接看[客户安装、升级和回退](deploy/release/README.md)。维护者可先[用 GitHub Actions 构建和验证 GHCR 私有镜像](deploy/ghcr-actions.md)，其他镜像仓库见[通用发布说明](deploy/README.md#发布客户部署包)。以下源码流程仍适用于开发和本地自建。两种方式的维护命令不同，请勿在已安装的客户实例上混用。

[准备新机器](#准备新机器) · [部署智能家居](#部署智能家居) · [部署家庭影视墙](#部署家庭影视墙) · [电视投屏](#手机投到电视) · [停机备份与升级](#停机备份与升级) · [常见问题](#常见问题)

## 选择测试入口

以下假设运行 Docker 的机器在家庭网络中的地址是 `192.168.1.20`。请替换成你自己的地址。**在另一台电脑上打开 `127.0.0.1`，访问的是那台电脑自己。**

| 想做什么 | 在哪里打开 | 登录方式 |
| --- | --- | --- |
| 创建中控管理员、画户型 | 服务器上的浏览器打开 [中控首页](http://127.0.0.1:8080/)，无桌面时用下方 SSH 方法 | 首次创建本地账号 |
| 在手机或平板上控制家居 | 启用家庭 HTTPS 后打开 `https://192.168.1.20:8443/` | 每人一个中控账号，按房间授权 |
| 配置影视墙、片源、网盘和播放器 | `https://192.168.1.20:18621/setup` | 首次用一次性配对码创建影视墙管理员 |
| 管理员选片 | `https://192.168.1.20:18621/cinema` | 使用已登录的影视墙管理会话 |
| 给家人选片、追剧 | 开放家人入口后打开 `https://192.168.1.20:18622/cinema` | 用户名 `cinema`，使用独立观看密码 |

中控只提供智能家居功能。在线观影、投屏和网盘找片请使用影视墙网址。旧版用户升级前请阅读[原有影院与数据处理说明](docs/legacy-cinema.md)。

## 准备新机器

1. 安装 Git、Docker Engine 和带 BuildKit 的 Docker Compose v2。完整影视墙使用支持 `include` 的 Compose 和 Linux AMD64 或 ARM64 容器。启用家居的家庭 HTTPS 还需要 Python 3.10 或更高版本。
2. 在**运行 Docker 的机器**上执行下方命令。首次构建需要联网。也可以下载 `main` 的完整源码并解压，保留目录结构。只有 YAML 文件无法构建镜像。
3. 仅在可信家庭网络里使用，按需放行对应端口。不要向公网转发管理端口或容器内的 API 端口。

```sh
git clone --branch main --single-branch https://github.com/Treasoni/smart-home.git
cd smart-home
git log -1 --oneline
docker version
docker compose version
```

后续命令都从仓库根目录执行，示例使用 Linux 或 macOS 终端。已有安装先看[升级与备份](#停机备份与升级)，保留原项目名、配置和卷。两套应用都包含名为 `api` 和 `web` 的服务，请分两次启动，不要把两套 YAML 叠到同一个 Compose 项目里。

## 部署智能家居

### 启动并创建第一个账号

```sh
docker compose up -d --build --wait
docker compose ps
```

看到 `api` 和 `web` 健康后，使用服务器上的浏览器打开 [http://127.0.0.1:8080/](http://127.0.0.1:8080/)，创建管理员。没有默认密码。若端口已占用，可在仓库根目录的 `.env` 中单独设置 `SMART_HOME_PORT=18080`，重新启动并改用相应端口。

**服务器没有桌面时**，在自己的电脑上新开一个终端，使用有 SSH 访问和端口转发权限的账号。将 `nasuser`、服务器 IP 和最后的 `8080` 换成实际值。

```sh
ssh -N -L 127.0.0.1:18080:127.0.0.1:8080 nasuser@192.168.1.20
```

保持终端开启，在这台电脑访问 [http://127.0.0.1:18080/](http://127.0.0.1:18080/)。创建管理员后可按 Ctrl+C 关闭隧道。首次设置不必向局域网开放 `8080`。

### 从空房间到家人控灯

1. 登录后点「去户型设计」，新建一个房间或手动选择示例布局，点「保存户型」。回到「3D 家庭」后刷新，应能看到刚才保存的房间。此步可以不接 Home Assistant。
2. 在「成员管理」添加家人，打开「房间权限」。新成员默认看不到房间。先给客厅「仅查看」，确认效果后再按需改为「允许控制」。
3. 有 Home Assistant 时，在「设备中心」填入 API 容器能访问的 HA 根地址和专用长期访问令牌。先「测试连接」，再「连接并同步」。容器里的 `localhost` 指向容器自身。
4. 把灯绑定到房间。在「3D 家庭 → 详细视图」中选房间，点虚线灯泡，选择真实灯具并「关联并保存」。回首页点金色灯泡会操作真实设备，首次验证建议选一盏方便观察的灯。

[房间、权限、户型、多楼层、装修和设备操作详解](docs/home.md) · [连接和更换 Home Assistant](docs/home.md#连接-home-assistant)

### 开放家庭 Wi-Fi 访问

先创建好管理员，再在服务器首次执行以下命令。将示例 IP 换成服务器的家庭网卡地址。Docker 需要能挂载 `workspace/lan/`。

```sh
python3 deploy/lan.py init 192.168.1.20
python3 deploy/lan.py enable
python3 deploy/lan.py check
```

核对命令输出的根证书指纹。只把 `workspace/lan/ca.crt` 传给自己的手机或平板，按[设备信任指南](deploy/lan.md#手机和平板首次连接)安装，再用家人的中控账号打开命令显示的 HTTPS 地址。不要传送任何私钥。

## 部署家庭影视墙

### 启动影视墙和配套搜索

选一种配置启动即可。两种配置均支持飞牛官方授权和配套 PanSou。

| 你想怎样使用 | 启动配置 |
| --- | --- |
| 浏览器观影、网盘找片、AirPlay，或手动指定 DLNA 电视 | 使用下方标准版 `compose.fnos-easy.yaml` |
| Linux 或支持主机网络的 NAS 自动搜索 DLNA 电视 | 跳至[电视版启动命令](#手机投到电视)，随后回到[首次配对](#首次配对与选片) |

在**服务器**终端指定本机实际拥有的内网 IP。示例使用独立项目名 `smart-home-fnos`。新开终端后需要重新设置 `FNOS_BIND_IP`，也可以把同名变量保存在仓库根目录的本机 `.env` 中。未指定时模板默认监听所有网卡。

```sh
export FNOS_BIND_IP=192.168.1.20
docker compose -p smart-home-fnos -f deploy/compose.fnos-easy.yaml up -d --build --wait
docker compose -p smart-home-fnos -f deploy/compose.fnos-easy.yaml ps -a
```

`init` 成功退出一次、`api`、`web` 和 `pansou` 健康即为正常。完整配置带飞牛官方 CLI、Skill 和内部 PanSou。**浏览精选片单无需飞牛 NAS、网盘或 AI 密钥。** 已有 PanSou、无需飞牛组件或管理器不支持 `include` 时，见[其他部署选项](deploy/fnos.md#在-nas-或电脑上安装)。

### 首次配对与选片

1. 在服务器上打开 `deploy/fnos-setup/tls.sha256` 和 `deploy/fnos-setup/pairing.txt`。文件管理器看不到时可用下方命令。只在自己的终端查看配对码。
2. 在浏览器打开 `https://192.168.1.20:18621/setup`。使用默认自签证书时，先核对浏览器显示的 SHA-256 指纹。指纹不符就停止。影视墙与家居中控使用不同证书。
3. 输入一次性配对码，设置独立管理员密码。配对码有效期 15 分钟，过期时刷新设置页后重新读取。认领成功后配对码文件会消失。
4. 点「打开影视墙」，进入精选片单，选一部电影查看详情。片单包含 25 部精选作品，海报和预告需要联网。看到影片资料不代表已经有可播放的正片。

```sh
docker compose -p smart-home-fnos -f deploy/compose.fnos-easy.yaml exec -T api cat /setup-data/tls.sha256
docker compose -p smart-home-fnos -f deploy/compose.fnos-easy.yaml exec -T api cat /setup-data/pairing.txt
```

### 在线观影

在「影视墙设置 → 在线观影」填写自己有权使用的 HTTPS MacCMS JSON 接口，或含兼容类型 1 站点的 TVBox 订阅，最多四行。点「验证并保存片源」。项目不附带正片源。无需配置网盘或 PanSou。

家人选择「在线观影」，点海报或搜片名，选择优先画质和集数。系统并发搜索并检测候选线路，播放中断时尝试在同一集换线续播。仅剩较低或未知画质时，由观众决定是否使用。浏览器需要能直接访问兼容的 HTTPS 视频。[片源要求与播放排障](deploy/fnos.md#在线观影)

### 手机投到电视

在「在线观影」里选片并播放正片或剧集。手机和电视接入同一家庭网络，电视开启对应接收功能。无需在电视上打开浏览器。

- **AirPlay**　标准版即可。用支持 AirPlay 的 Safari 播放视频，在播放器下方点「AirPlay」，从系统列表中选择电视。切回本机时再次打开选屏器。
- **DLNA 自动发现**　Linux 主机或支持主机网络的 NAS 运行下方电视版命令。示例 IP 是服务器连接电视所在网络的网卡地址。只有发现组件使用主机网络。已有标准版可沿用同一项目名、卷、设置路径和端口切换。
- **DLNA 固定地址**　不方便使用主机网络时，可在标准版中[指定电视的 UPnP 设备描述地址](deploy/fnos.md#固定-dlna-地址)。

```sh
export FNOS_BIND_IP=192.168.1.20
export CINEMA_DLNA_INTERFACE=192.168.1.20
docker compose -p smart-home-fnos -f deploy/compose.fnos-tv.yaml up -d --build --wait
docker compose -p smart-home-fnos -f deploy/compose.fnos-tv.yaml ps -a
```

使用电视版时，下文和[首次配对](#首次配对与选片)中的 `compose.fnos-easy.yaml` 都换成 `compose.fnos-tv.yaml`，在新终端中重新设置上述变量。

点「DLNA 投屏」并选择电视。电视接受地址后本机暂停，可从手机暂停、继续、调整进度或切换剧集。「停止播放」会让电视停播，「断开连接」让电视继续播放。电视直接读取在线片源，需要支持对应网络和视频格式。网盘影片请使用下方的播放器方案。[连接与排障](deploy/fnos.md#把在线影片投到电视)

### 网盘找片、转存和播放

1. **选择搜索服务。** 在「自动找片」中启用配套 PanSou，或接入现有服务的根地址与可选令牌。配套容器启动后仍需在网页确认启用。按需试搜并启用[其他来源](deploy/fnos-pansou.md)。搜索会把片名发送给所选来源。
2. **选择网盘。** 在「优先搜索的网盘」勾选已有的 115、夸克或百度网盘，保存偏好。只想搜索时可以先不授权。偏好设置本身不会转存文件。
3. **按需开启真实写入。** 在网盘里新建专用空目录。进入「连接网盘」，用对应 App 扫码确认，选中该目录后点「确认并开启自动转存」。115 网页登录可能让其他网页会话下线。[扫码和暂停教程](deploy/fnos-skills.md)
4. **验证一次新任务。** 选择「网盘观影」，对有权使用且带年份的电影或某一集点「想看」。普通模式只处理开启后的新任务，明确匹配单个视频后才在同一网盘转存。在「连接网盘 → 管理」核对结果，再到网盘确认文件。测试时先别用已有片库作为目标目录。
5. **在播放器中看。** 用播放器连接同一保存目录并刷新。飞牛影视可扫描已挂载的网盘，Infuse 可连接 SMB 或 WebDAV 共享，网易爆米花和夸克 App 按各自支持的网盘使用。[播放器选择与连接](deploy/players.md)

普通找片、追剧和新片转存不需要 AI。整理已有网盘影片时再配置 [AI 模型与整理目录](deploy/fnos-skills.md#用-ai-整理已有影片)。直接网盘转存保留原文件名，不生成本地 NFO。安装到本地专用目录并生成 NFO 的条件见[本地整理](deploy/fnos.md#自动整理和本地-nfo)。

### 给家人使用

管理员在「家人入口」勾选「开放给家人」，设置 12 到 128 位独立观看密码，点「保存家人入口」。用另一浏览器打开 `https://192.168.1.20:18622/cinema`，使用账号 `cinema` 和观看密码。家人无法打开管理页，但提交「想看」可能触发管理员已开启的自动转存。

想更新榜单和搜索更多片目，可按 [TMDB 设置](deploy/fnos.md#第一次配置-tmdb)操作。已有飞牛 NAS 时可按[官方授权教程](deploy/fnos-cli.md)连接。请只在自己的飞牛页面输入 NAS 密码。影视墙的网盘授权和飞牛系统中的网盘挂载分别管理。

## 停机备份与升级

以下命令适用于按本文新装的两个项目。电视版须使用 `compose.fnos-tv.yaml` 及原发现网卡变量。已有部署沿用原项目名、目录、端口、环境变量及全部 Compose 文件。先用 `docker compose ls` 核对项目，记录当前 `git rev-parse HEAD`。保留原部署和备份，直到新版本验证完毕。

| 应用 | 停机后需要一起备份的内容 |
| --- | --- |
| 智能家居 | 整个 `room_data` 卷、根目录本机 `.env` 和已启用的 `workspace/lan/`，含证书和密钥 |
| 家庭影视墙 | 整个 `fnos_data` 和 `fnos_tls` 卷、完整 `deploy/fnos-setup/`，尤其是 `settings.key`。另存自定义证书和配置。实际目录以原部署为准 |

卷名通常带项目名前缀。请使用 Docker 或 NAS 的备份功能保存完整卷，限制备份访问权限。Git 只同步代码，不会带走数据库、账号、密钥和网盘影片。换机器做空白测试无需复制原数据。

```sh
# 只停止需要维护的应用，完成备份后再更新
docker compose stop
docker compose -p smart-home-fnos -f deploy/compose.fnos-easy.yaml stop

# 确认当前是 main 且没有需要保留的未提交改动
git status -sb
git pull --ff-only origin main
```

**中控只选一种恢复方式。** 仅本机使用时重跑 `docker compose up -d --build --wait`。已开启家庭 HTTPS 的主机请改用以下命令，单独重建基础配置会关闭家庭网络入口。

```sh
docker compose build
python3 deploy/lan.py enable
python3 deploy/lan.py check
```

影视墙按[初次安装](#部署家庭影视墙)重新设置原来的绑定地址，运行同一条 `up -d --build --wait` 命令。确认能用原账号登录，检查房间、户型或想看列表。若意外看到首次设置，先核对挂载路径、项目名和数据库卷，避免创建另一套数据。不要用 `down -v` 排障。

## 常见问题

| 现象 | 先检查什么 |
| --- | --- |
| 只看到中控，找不到新版影视墙 | 两套服务要分别启动。检查影视墙项目状态，使用 `18621/setup` 或 `18622/cinema` |
| 手机打不开中控 | `8080` 仅监听本机。检查 [家庭 HTTPS、证书和防火墙](deploy/lan.md#诊断与关闭)，确认连接同一可信网络 |
| 家人入口拒绝访问 | 确认已保存开放设置、端口正确、使用的是观看密码。管理员登录不会自动登录家人入口 |
| 搜得到片名却不能播放 | 确认选择在线或网盘模式。TMDB 提供资料，PanSou 查找分享，正片需要可访问的片源或已保存的影片 |
| 手机能看但电视不能播 | [检查投屏方式](deploy/fnos.md#投屏排查)、电视能否直连片源以及编码兼容性。DLNA 地址过期后请重新搜片 |

遇到启动问题，可分别执行 `docker compose logs --tail=60 web api` 和 `docker compose -p smart-home-fnos -f deploy/compose.fnos-easy.yaml logs --tail=60 init web api`。分享日志前移除账号、地址、配对码和令牌。

[智能家居详细操作](docs/home.md) · [家庭影视墙配置](deploy/fnos.md) · [本机开发与验收](docs/development.md) · [项目架构](docs/ai/architecture.md) · [第三方许可](THIRD_PARTY_NOTICES.md)
