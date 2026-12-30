# Smart Home · 智能家居与家庭影视墙

在一台电脑或 NAS 上同时运行中枢和影视墙。家人从中枢登录，按各自权限管理房间、控制设备或观看影片。

**已经部署过？** 请在原项目里[备份并升级到 v1.3.0](#停机备份与升级)。新版内置自动找片、飞牛授权和视频转换，支持站内播放与 NAS 片库。

## 全新安装

准备一台能运行 Linux 容器的电脑或 NAS，安装 Git 和 Docker Compose v2，并启动 Docker。支持 `linux/amd64` 和 `linux/arm64`。首次启动需要联网，TCP 8443、18621、18622 必须空闲。已有部署请先看[停机备份与升级](#停机备份与升级)，新项目不会自动导入旧数据。

**只在可信家庭网络启动。** 三个端口监听所有 IPv4 网卡，请限制在家庭网络内访问，不要转发到公网。第一位注册成功的人将成为管理员，首次设置期间请只允许自己的设备连接。

在部署机上运行三条命令，中枢和影视墙会一起启动。

```sh
git clone https://github.com/Treasoni/smart-home.git
cd smart-home
docker compose up -d
```

[根目录配置](compose.yaml)会自动从 [Docker Hub](https://hub.docker.com/r/zhqnboutlook/smart-home/tags) 拉取下列公开镜像。无需登录 GitHub 或 Docker Hub，无需构建镜像、创建 `.env`、填写 API 地址或修改 YAML。

| 服务 | 镜像 |
| --- | --- |
| 智能家居中枢 | `docker.io/zhqnboutlook/smart-home:v1.3.0` |
| 家庭影视墙 | `docker.io/zhqnboutlook/smart-home:cinema-v1.3.0` |

首次拉取和生成证书需要一点时间。需要查看进度时，在同一目录执行 `docker compose ps`。等 `hub` 和 `cinema` 都显示 `healthy` 后打开中枢。以后 Docker 启动时会自动恢复服务，手动停止的服务除外。

<a id="选择测试入口"></a>

## 我该打开哪个网址

在路由器的设备列表里找到**部署机**的内网 IPv4。手机或电脑接入同一家庭网络，把下表的 `192.168.1.20` 换成这个地址。先打开第一个网址。即使在部署机上，也使用该地址。

| 页面 | 网址示例 | 如何进入 |
| --- | --- | --- |
| 智能家居中枢 | `https://192.168.1.20:8443/` | 核对证书后立即在网页创建管理员。以后用自己的中枢账号登录 |
| 影视墙管理 | `https://192.168.1.20:18621/setup` | 中枢管理员点头像 →「影视墙设置」，首次设置独立的影视墙管理密码 |
| 家人观影 | `https://192.168.1.20:18622/cinema` | 管理员或已获影视权限的家人，在同一浏览器登录中枢后点「影视」 |

**先核对证书，再输入密码。** 中枢会自动生成自签 HTTPS 证书，三个入口共用。证书含 `smart-home.local` 标识，不含路由器分配的数字 IP。浏览器可能提示证书不受信任、地址不匹配，部分浏览器会阻止访问。请在部署机的项目目录执行下方命令，将输出与浏览器证书详情中的 SHA-256 指纹逐位核对。无法核对、指纹不符或浏览器禁止继续时，请停止操作。

```sh
docker compose exec -T hub cat /tls/tls.sha256
```

换 IP 不会更换证书。证书临近到期时会自动续签，影视墙通常在一分钟内同步。续签后请重新核对指纹。如果三个入口指纹持续不一致，请停止登录并检查两个容器的日志。浏览器会在同一 IP 的 HTTPS 端口间共享 Cookie，请勿与不可信服务共用该 IP。

**首次访问**时填用户名和密码，无需配对码。管理员创建成功后，注册入口关闭。若新装后还没注册就看到登录页，先停止服务，核实项目、数据卷及是否被别人抢先注册。管理员在「成员管理」中为家人创建账号并[开通影视访问](docs/home.md#给家人开通影视)。普通成员默认不能看影视，房间权限另行设置。

**路由器换了 IP** 时，用新地址加相同端口打开，核对证书后重新登录并更新书签。无需改配置或重启容器。支持 `10.0.0.0/8`、`172.16.0.0/12` 和 `192.168.0.0/16` 内的 IPv4，不能改用 `localhost`、域名或 IPv6。

[第一次操作](#第一次操作) · [常见问题](#常见问题) · [备份与升级](#停机备份与升级) · [本机开发](docs/development.md) · [镜像与维护说明](deploy/dockerhub.md)

## 第一次操作

### 智能家居中控

1. 打开中控网址。看到「欢迎回家」就用自己的账号登录。根目录合装和旧版盒子可在手机上完成首次注册。使用 `manage.py` 维护包时，请安装者先在主机上[创建管理员](deploy/release/README.md#第一次打开中控)。
2. 管理员点「去户型设计」。在「2D 平面图」里画楼层外轮廓，或输入面宽和进深，点「按尺寸生成」。点「画隔墙」，在图上划分房间。点选区域，命名为「客厅」等，或关联已有房间。
3. 点共墙设置房门、开放门洞或无墙分区。选中客厅后可以添加沙发和落地灯。点「保存户型」回到「3D 家庭」。**不用先买智能灯。** 已有户型会自动按整层打开，详见[整层设计和旧图恢复](docs/home.md#整层设计和旧图恢复)。

家庭成员看不到客厅时，请管理员[分配房间权限](docs/home.md#分配房间权限)。

[中控操作详解](docs/home.md#第一次使用中控) · [手机登录](docs/home.md#在手机和平板上使用) · [接入真实灯具](docs/home.md#连接-home-assistant)

### 家庭影视墙

从中枢头像进入「影视墙设置」。可直接点「连接飞牛」或「启用自动找片」，两项都按需启用。点「扫描已有影片」选择 SMB 或 WebDAV 共享，也可以单独设置「整理新下载」。支持的在线片源与本地影片都能在影视墙内播放。详见[片源检查与片库设置](deploy/media.md#影视墙设置)。

1. 合装后从中枢点「影视」进入。单装版家人打开观看网址，用户名填 `cinema`，密码用管理员给的**观看密码**。单装盒子首次打开直接设置管理员密码。使用独立源码部署或 `manage.py` 维护包时，管理员先[完成配对](deploy/fnos.md#首次配对)，再点「打开影视墙」。
2. 选「网盘观影」→「电影」，搜索「千与千寻」。点海报看简介，点「收藏」。关闭详情，点顶部的「想看」，在「本机收藏」里找到它。
3. 想看正片时再接入有权使用的片源或自己的影片。**浏览精选片单不用连接网盘，也不用购买飞牛 NAS。**

[影视墙第一次使用](deploy/fnos.md#第一次使用影视墙) · [合装成员授权](docs/home.md#给家人开通影视) · [单装家人入口](deploy/fnos.md#让家人用手机打开影视墙) · [在线观影](deploy/fnos.md#在线观影) · [手机投到电视](deploy/fnos.md#把在线影片投到电视)

---

## 第一次来，从哪里开始

已有安装的家庭请沿用原来的项目与配置。根目录合装用户可以跳过本节和后面的源码部署步骤。

| 你手上有什么 | 下一步 |
| --- | --- |
| 家人或安装人员发来的网址 | 连上家里的 Wi-Fi，打开网址，按[第一次操作](#第一次操作)使用 |
| 旧版 `smart-box` 安装包或其中一份 YAML | 按[无屏盒子步骤](#用手机安装无屏盒子)导入 Docker |
| 带 `manage.py` 的 `.tar.gz` 和校验文件 | 按[随包说明](deploy/release/README.md#首次安装)选择中控或影视墙 |
| 只有私有镜像的测试权限 | 在装有 Docker 的电脑上[临时试玩](deploy/ghcr-actions.md#在电脑上临时试玩)，只用测试数据 |
| 想从源码构建单个应用 | 从[准备新机器](#准备新机器)开始，选[中控](#部署智能家居)或[影视墙](#部署家庭影视墙) |
| 以前装过，想更新 | [盒子更新](deploy/box/README.md#更新已有盒子) · [单装改合装](deploy/box/README.md#从单装改成合装) · [安装包升级](deploy/release/README.md#指定客户升级) · [源码升级](#停机备份与升级) |

## 用手机安装无屏盒子

**本节仅适用于旧版 GHCR 私有盒子安装包。** 由安装人员先让盒子的 Docker 登录 `ghcr.io`。按[盒子安装指南](deploy/box/README.md)解压并只导入一份文件，合装选 `compose.both.yaml`，单装选 `compose.home.yaml` 或 `compose.cinema.yaml`。旧版需要在安装文件中填写盒子的内网 IP。仓库的 `deploy/box/` 目录存放生成用模板。

[旧版图解 PDF](docs/quick-start.pdf) · [手机离线图解 HTML](docs/quick-start.html) · [安装人员生成文件](deploy/ghcr-actions.md#交付盒子安装文件)

## 准备新机器

**以下是源码开发和原有源码部署的说明。** 中控默认仅本机可访问，影视墙使用单独的项目。二者都包含 `api` 和 `web` 服务，请分开启动。维护包用户请看[随包说明](deploy/release/README.md)。

在运行 Docker 的机器上准备完整源码、Docker Engine、BuildKit 和 Compose v2。完整影视墙需支持 `include` 和 Linux AMD64 或 ARM64 容器。启用源码中控的家庭 HTTPS 还需 Python 3.10 或更高版本。首次构建需要联网。下文的示例适用于 Linux 或 macOS 终端，均从含有 `compose.dev.yaml` 的仓库根目录执行。

```sh
docker version
docker compose version
```

确认第一条命令能显示服务端信息，第二条只检查 Compose 版本。已有安装先看[备份与升级](#停机备份与升级)，保留原项目名、目录、端口、配置和卷。只在可信家庭网络使用，禁止向公网转发管理端口或容器内的 API 端口。

## 部署智能家居

仅适用于 [compose.dev.yaml](compose.dev.yaml) 源码中控。根目录合装请按[全新安装](#全新安装)操作。

### 启动并创建第一个账号

```sh
docker compose -f compose.dev.yaml up -d --build --wait
docker compose -f compose.dev.yaml ps
```

看到 `api` 和 `web` 健康后，使用服务器上的浏览器打开 [http://127.0.0.1:8080/](http://127.0.0.1:8080/)，创建管理员。没有默认密码。若端口已占用，可在仓库根目录的 `.env` 中单独设置 `SMART_HOME_PORT=18080`，重新启动并改用相应端口。

**服务器没有桌面时**，在自己的电脑上新开一个终端，使用有 SSH 访问和端口转发权限的账号。将 `nasuser`、服务器 IP 和最后的 `8080` 换成实际值。

```sh
ssh -N -L 127.0.0.1:18080:127.0.0.1:8080 nasuser@192.168.1.20
```

保持终端开启，在这台电脑访问 [http://127.0.0.1:18080/](http://127.0.0.1:18080/)。创建管理员后可按 Ctrl+C 关闭隧道。首次设置不必向局域网开放 `8080`。

### 从空房间到家人控灯

1. 先按[第一次使用中控](docs/home.md#第一次使用中控)建一个客厅，保存示例布局。刷新后还能看到房间，就可以邀请家人了。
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

本节只用于单独从源码运行影视墙。根目录合装已经包含影视墙，无需执行本节命令或进行配对。选一种配置启动即可。两种配置均支持飞牛官方授权和配套 PanSou。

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

以下适用于以前按首页安装的 **v1.1.0 或 v1.2.0 合装版**。新版保留两个服务、五个卷、端口和原有账号。升级期间播放会短暂中断。**在原目录使用原项目，不要重新克隆、新建项目或执行 `docker compose down -v`。**

### 1. 核对原项目，提前拉取

先用 `docker compose ps -a` 确认原来的 `hub` 和 `cinema` 都在。默认项目名为 `smart-home-lan`。原来用过 `-p`、`-f`、`--env-file` 或自定义 Docker 上下文的，请始终沿用。记下旧镜像和实际卷名，保存原 `compose.yaml`、覆盖文件及环境配置。

**按首页克隆且未改配置**的用户在原仓库执行以下命令。若 Git 提示本地改动或冲突，先保留改动，按下方自定义项目方式处理。

```sh
git pull --ff-only
docker compose config --images
docker compose pull
```

**NAS 网页管理或自定义项目**可直接编辑原项目。仅将 `hub` 和 `cinema` 的镜像改为[上表的两个地址](#全新安装)，保留挂载、端口、环境和项目名，选择拉取新镜像。用过本地测试包的，请同时检查覆盖文件，去掉测试镜像及对应的 `pull_policy: never`，保留其他自定义项。不要勾选删除数据卷。

核对生效的标签为 `v1.3.0` 和 `cinema-v1.3.0`。拉取失败可让旧服务继续运行。原中枢已是 v1.2.0 时也可只改影视墙镜像并[单独更新影视墙](deploy/media.md#只更新影视墙)。

### 2. 停机并备份

拉取成功后用 `docker compose stop` 或 NAS 管理页面停止两项服务。在 Docker 或 NAS 中完整备份下列四个卷，连同上一步的原配置加密保管。实际卷名通常带项目名前缀。保留隐藏文件、原权限和符号链接。

| 卷 | 需要保留的内容 |
| --- | --- |
| `hub_data` | 账号、房间、设备绑定及密钥 |
| `hub_tls` | HTTPS 证书与私钥 |
| `cinema_data` | 影视数据库和记录 |
| `cinema_setup` | 影视设置、密钥与授权相关文件 |

第五个卷 `hub_bridge` 只传递通信套接字，沿用原卷即可。自行挂载的影片目录和 NAS 共享另外备份。备份未完成时，可用 `docker compose start` 重新启动原容器。

### 3. 使用原卷启动并核对

```sh
docker compose up -d --pull never --wait
docker compose ps
```

NAS 网页用户在原项目应用更新，保留原卷。两个服务显示 `healthy` 后，核对证书指纹，用原账号检查房间、设备、家人权限及影视设置。原为 v1.1.0 的用户首次进入户型设计时，先核对共墙和门，再保存转换。[恢复原图](docs/home.md#整层设计和旧图恢复)只恢复布局。

**如果出现首次注册、房间或影视设置为空，立即停机。** 先检查项目名、卷和挂载，避免重新注册或写入空库。需要回退时，先保存故障现场，再恢复升级前成套的配置和卷，用原镜像及原项目启动。不要让旧程序直接写入新版数据库。

### 旧版及源码项目

旧版盒子看[盒子更新](deploy/box/README.md#更新已有盒子)，使用 `manage.py` 的用户看[安装包升级](deploy/release/README.md#指定客户升级)。有旧版影院数据时，先读[旧数据说明](docs/legacy-cinema.md)。

**以下命令只适用于源码自建项目。** 电视版须使用 `compose.fnos-tv.yaml` 及原发现网卡变量。先用 `docker compose ls` 核对项目，记录当前 `git rev-parse HEAD`。已有部署要保留原项目名、目录、端口和环境变量。更新前仍使用旧文件布局的中控，先用原版本配置停机，更新后再改用 `-f compose.dev.yaml`。原来用 `-p` 指定项目名的，后续命令请继续指定原名，使用 `deploy/lan.py` 时按[家庭 HTTPS 说明](deploy/lan.md#第一次启用)设置 `COMPOSE_PROJECT_NAME`。

| 应用 | 停机后需要一起备份的内容 |
| --- | --- |
| 智能家居 | 整个 `room_data` 卷、根目录本机 `.env` 和已启用的 `workspace/lan/`，含证书和密钥 |
| 家庭影视墙 | 整个 `fnos_data` 和 `fnos_tls` 卷、完整 `deploy/fnos-setup/`，尤其是 `settings.key`。另存自定义证书和配置。实际目录以原部署为准 |

卷名通常带项目名前缀。请使用 Docker 或 NAS 的备份功能保存完整卷，限制备份访问权限。Git 只同步代码，不会带走数据库、账号、密钥和网盘影片。换机器做空白测试无需复制原数据。

**只停止要维护的那一款。** 中控用下面这条命令。

```sh
docker compose -f compose.dev.yaml stop
```

标准版影视墙用下面这条命令。

```sh
docker compose -p smart-home-fnos -f deploy/compose.fnos-easy.yaml stop
```

完成备份后，使用 Git 安装的用户先检查当前分支和未提交改动。确认在 `main` 且没有需要保留的改动后再更新源码。下载源码压缩包的用户请另行解压新版本，保留原配置、项目名和数据路径。

```sh
git status -sb
git pull --ff-only origin main
```

**中控只选一种恢复方式。** 仅本机使用时重跑 `docker compose -f compose.dev.yaml up -d --build --wait`。已开启家庭 HTTPS 的主机请改用以下命令，单独重建基础配置会关闭家庭网络入口。

```sh
docker compose -f compose.dev.yaml build
python3 deploy/lan.py enable
python3 deploy/lan.py check
```

影视墙按[初次安装](#部署家庭影视墙)重新设置原来的绑定地址，运行同一条 `up -d --build --wait` 命令。确认能用原账号登录，检查房间、户型或想看列表。若意外看到首次设置，先核对挂载路径、项目名和数据库卷，避免创建另一套数据。不要用 `down -v` 排障。

## 常见问题

| 现象 | 先检查什么 |
| --- | --- |
| 首次启动拉取镜像失败 | 用 `docker compose config --images` 核对[安装版本](#全新安装)。确认部署机能访问 Docker Hub，网络恢复后重试 `docker compose up -d` |
| 合装端口已占用 | 检查 8443、18621、18622 是否被原服务占用。核对归属，保留原数据，选择空闲的部署机 |
| 账号能登录，房间却是空的 | 新成员请管理员打开「成员管理 → 房间权限」。管理员已加房间但没有 3D 画面时，进入「户型设计」保存布局 |
| 影视墙要输入配对码 | 合装请确认使用原项目的中枢管理员登录，并检查版本和文件。源码和 `manage.py` 维护包的首次安装者参考[配对步骤](deploy/fnos.md#首次配对)，家人使用 `18622/cinema` |
| 只看到中控，找不到影视墙 | 合装请在「成员管理」开启影视访问。只装中枢时可[改成合装](deploy/box/README.md#从单装改成合装)。源码和 `manage.py` 维护包需分别启动两套服务 |
| 手机打不开中控 | 根目录合装先用 `docker compose ps` 看两个服务是否健康，核对[地址和端口](#我该打开哪个网址)、防火墙和访客网络隔离。旧版盒子用户检查是否用 `https://盒子IP:8443/`、是否连到同一家庭网络，再看[盒子排错](deploy/box/README.md#遇到问题)。旧安装方式检查[家庭 HTTPS](deploy/lan.md#诊断与关闭) |
| 家人入口拒绝访问 | 合装先在同一浏览器登录中枢，请管理员核对该成员的「影视访问」。单装请核对家人入口是否已开放、网址和观看密码是否正确 |
| 搜得到片名却不能播放 | 确认选择在线或网盘模式。TMDB 提供资料，PanSou 查找分享，正片需要可访问的片源或已保存的影片 |
| 手机能看但电视不能播 | [检查投屏方式](deploy/fnos.md#投屏排查)、电视能否直连片源以及编码兼容性。DLNA 地址过期后请重新搜片 |

根目录合装可用 `docker compose logs --tail=60 hub cinema` 查看日志。旧版盒子用户看[盒子排查表](deploy/box/README.md#遇到问题)，使用 `manage.py` 的用户看[随包排查表](deploy/release/README.md#遇到问题怎么办)。源码自建遇到启动问题，可分别执行 `docker compose -f compose.dev.yaml logs --tail=60 web api` 和 `docker compose -p smart-home-fnos -f deploy/compose.fnos-easy.yaml logs --tail=60 init web api`。分享日志前移除账号、地址、配对码和令牌。

[智能家居详细操作](docs/home.md) · [家庭影视墙配置](deploy/fnos.md) · [本机开发与验收](docs/development.md) · [项目架构](docs/ai/architecture.md) · [第三方许可](THIRD_PARTY_NOTICES.md)
