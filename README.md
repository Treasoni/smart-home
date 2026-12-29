# Smart Home · 智能家居与家庭影视墙

用智能家居中枢管理房间、户型和设备，用家庭影视墙选片、播放和投屏。两款可以单独安装，也可以装在同一台盒子上。合装后，已获授权的家人登录中枢，点「影视」就能直接看片单。

## 用手机安装无屏盒子

**正式版 v1.0.0**　安装人员可登录有仓库权限的 GitHub 账号，[下载盒子安装包](https://github.com/Treasoni/smart-home/actions/runs/52528067328/artifacts/18149227802)。解开下载的外层归档后，按[版本说明](docs/ai/changelog.md)核对内层 ZIP，再交给用户。

请安装人员先让盒子的 Docker 登录 `ghcr.io`，确认有权下载所选镜像。盒子不用接显示器，无需配对码。

如果拿到 `smart-box-v1.0.0.zip`，先解压，打开 `先读我.txt` 或 `手机图解.html`，再按下表**只选一份**文件。已经拿到单个 YAML 文件的家庭可直接使用。文件里已写好镜像版本，保留原样即可。以后发布新版本或更新 `latest` 时，盒子不会自动升级。

| 我想安装 | 在 Docker 里导入 | 连上家庭 Wi-Fi 后打开 |
| --- | --- | --- |
| 智能家居和影视墙 | `compose.both.yaml` | `https://192.168.1.20:8443/` |
| 只装智能家居 | `compose.home.yaml` | `https://192.168.1.20:8443/` |
| 只装影视墙 | `compose.cinema.yaml` | `https://192.168.1.20:18621/setup` |

1. 在路由器上找到盒子的内网 IP。把 YAML 顶部和上表网址里的 `192.168.1.20` 换成这个 IP。
2. 在盒子的 Docker 管理页新建项目 `smart-box`，导入选好的文件并启动。按[盒子安装指南](deploy/box/README.md)核对证书指纹。
3. **只在可信内网启动，立即创建管理员。** 第一个完成设置的人会获得管理权。合装时再点头像 →「影视墙设置」，设置影视管理密码，然后[给家人开通影视](docs/home.md#给家人开通影视)。

[盒子安装与排错](deploy/box/README.md) · [两页图解 PDF](docs/quick-start.pdf) · [手机离线图解 HTML](docs/quick-start.html) · [安装人员生成文件](deploy/ghcr-actions.md#交付盒子安装文件)

手机图解请下载后用浏览器打开。仓库内 `deploy/box/` 的同名 YAML 是模板，含 `SMART_BOX_TAG` 的文件需先生成对应版本。

## 第一次来，从哪里开始

| 你手上有什么 | 下一步 |
| --- | --- |
| 家人或安装人员发来的网址 | 连上家里的 Wi-Fi，打开网址。直接看[第一次操作](#第一次操作)，不用安装软件。 |
| `smart-box` 开头的 ZIP 或一份盒子 YAML | 按[无屏盒子步骤](#用手机安装无屏盒子)导入 Docker。两款一起装只需 `compose.both.yaml`。 |
| `smart-home` 开头的 `.tar.gz` 和校验文件 | 这是带 `manage.py` 的维护包。按[随包安装说明](deploy/release/README.md#首次安装)选择中控或影视墙。 |
| 只有私有镜像的测试权限 | 在装有 Docker 的电脑上[临时试玩](deploy/ghcr-actions.md#在电脑上临时试玩)。只用测试数据。 |
| 项目源码，想自己搭建 | 从[准备新机器](#准备新机器)开始，选[中控](#部署智能家居)或[影视墙](#部署家庭影视墙)。 |
| 以前装过，想更新 | [盒子更新](deploy/box/README.md#更新已有盒子) · [单装改合装](deploy/box/README.md#从单装改成合装) · [安装包升级](deploy/release/README.md#指定客户升级) · [源码升级](#停机备份与升级) |

如果只有网址和密码，跳过所有安装命令。安装人员可查看[两种安装包的区别](deploy/README.md#选择交付文件)。

## 第一次操作

### 智能家居中控

1. 打开中控网址。看到「欢迎回家」就用自己的账号登录。新盒子版直接在手机上注册，首位注册成功的人是管理员。使用 `manage.py` 维护包时，请安装者先在主机上[创建管理员](deploy/release/README.md#第一次打开中控)。
2. 管理员点「房间」，在「快速添加」里点「客厅」→「确认添加」。看到「1 个房间」就成功了。
3. 点「户型设计」，选「客厅」→「使用示例布局」→「保存户型」。回到「3D 家庭」就能看到沙发和落地灯。**不用先买智能灯。**

家庭成员看不到客厅时，请管理员[分配房间权限](docs/home.md#分配房间权限)。

[中控操作详解](docs/home.md#第一次使用中控) · [手机登录](docs/home.md#在手机和平板上使用) · [接入真实灯具](docs/home.md#连接-home-assistant)

### 家庭影视墙

1. 盒子合装版从中枢点「影视」进入。单装版家人打开观看网址，用户名填 `cinema`，密码用管理员给的**观看密码**。单装盒子首次打开直接设置管理员密码。使用源码或 `manage.py` 维护包时，管理员先[完成配对](deploy/fnos.md#首次配对)，再点「打开影视墙」。
2. 选「网盘观影」→「电影」，搜索「千与千寻」。点海报看简介，点「收藏」。关闭详情，点顶部的「想看」，在「本机收藏」里找到它。
3. 想看正片时再接入有权使用的片源或自己的影片。**浏览精选片单不用连接网盘，也不用购买飞牛 NAS。**

[影视墙第一次使用](deploy/fnos.md#第一次使用影视墙) · [给家人开通观看](deploy/fnos.md#让家人用手机打开影视墙) · [在线观影](deploy/fnos.md#在线观影) · [手机投到电视](deploy/fnos.md#把在线影片投到电视)

<a id="选择测试入口"></a>

## 我该打开哪个网址

优先用安装人员发来的完整网址。下表的 `192.168.1.20` 代表安装服务的电脑或 NAS，实际地址可在路由器的设备列表中查看。**手机上的 `127.0.0.1` 指的是手机自己。**

| 用途 | 默认地址示例 | 使用条件 |
| --- | --- | --- |
| 盒子中枢首次设置 | `https://192.168.1.20:8443/` | 只在可信网络启动，立即注册。首次设置完成后关闭注册入口。 |
| `manage.py` 维护包或源码中控首次设置 | [http://127.0.0.1:8080/](http://127.0.0.1:8080/) | 在安装中控的电脑上打开，无桌面可用 [SSH 转发](#启动并创建第一个账号) |
| 手机、平板用中控 | `https://192.168.1.20:8443/` | 盒子版直接用自己的中枢账号。源码和带 `manage.py` 的安装包需要先开通家庭访问 |
| 影视墙管理员设置 | `https://192.168.1.20:18621/setup` | 盒子单装直接设置管理员密码。合装从中枢头像进入。源码和 `manage.py` 维护包需要配对 |
| 影视墙管理员选片 | `https://192.168.1.20:18621/cinema` | 已在同一个浏览器登录管理页 |
| 家人选片 | `https://192.168.1.20:18622/cinema` | 合装从中枢点「影视」，单装需管理员开放入口，使用 `cinema` 和观看密码 |

打不开时先核对 `http` 或 `https`、冒号后的数字以及最后的路径。再看[常见问题](#常见问题)。已有旧版影院的用户先读[旧数据说明](docs/legacy-cinema.md)。

---

**下面是源码自建步骤。** 盒子用户到这里就可以停止，日常操作看[中枢手册](docs/home.md)或[影视墙手册](deploy/fnos.md)。带 `manage.py` 的安装包看[随包说明](deploy/release/README.md)。维护者可查看[镜像发布和交付流程](deploy/README.md#发布客户部署包)。

## 准备新机器

1. 确认你已有私有仓库的源码读取权限。安装 Git、Docker Engine 和带 BuildKit 的 Docker Compose v2。完整影视墙使用支持 `include` 的 Compose 和 Linux AMD64 或 ARM64 容器。启用家居的家庭 HTTPS 还需要 Python 3.10 或更高版本。
2. 在**运行 Docker 的机器**上执行下方命令。首次构建需要联网。也可以下载 `main` 的完整源码并解压，保留目录结构。只有 YAML 文件无法构建镜像。
3. 仅在可信家庭网络里使用，按需放行对应端口。不要向公网转发管理端口或容器内的 API 端口。

```sh
git clone --branch main --single-branch https://github.com/Treasoni/smart-home.git
cd smart-home
git log -1 --oneline
docker version
docker compose version
```

下载源码压缩包的用户请先解压，进入能看到 `compose.yaml` 的文件夹，只运行上面最后两条 Docker 检查命令。`docker version` 需要能显示服务端（Server）信息。

后续命令都在这个文件夹执行，示例使用 Linux 或 macOS 终端。已有安装先看[升级与备份](#停机备份与升级)，保留原项目名、配置和卷。两套应用都包含名为 `api` 和 `web` 的服务，请分两次启动，不要把两套 YAML 叠到同一个 Compose 项目里。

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

使用 `manage.py` 的用户请看[安装包升级](deploy/release/README.md#指定客户升级)。以下命令适用于本文的源码自建项目。电视版须使用 `compose.fnos-tv.yaml` 及原发现网卡变量。已有部署沿用原项目名、目录、端口、环境变量及全部 Compose 文件。先用 `docker compose ls` 核对项目，记录当前 `git rev-parse HEAD`。保留原部署和备份，直到新版本验证完毕。

| 应用 | 停机后需要一起备份的内容 |
| --- | --- |
| 智能家居 | 整个 `room_data` 卷、根目录本机 `.env` 和已启用的 `workspace/lan/`，含证书和密钥 |
| 家庭影视墙 | 整个 `fnos_data` 和 `fnos_tls` 卷、完整 `deploy/fnos-setup/`，尤其是 `settings.key`。另存自定义证书和配置。实际目录以原部署为准 |

卷名通常带项目名前缀。请使用 Docker 或 NAS 的备份功能保存完整卷，限制备份访问权限。Git 只同步代码，不会带走数据库、账号、密钥和网盘影片。换机器做空白测试无需复制原数据。

**只停止要维护的那一款。** 中控用下面这条命令。

```sh
docker compose stop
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
| 账号能登录，房间却是空的 | 新成员请管理员打开「成员管理 → 房间权限」。管理员已加房间但没有 3D 画面时，进入「户型设计」保存布局 |
| 影视墙要输入配对码 | 盒子版请确认版本和文件。源码和 `manage.py` 维护包的首次安装者参考[配对步骤](deploy/fnos.md#首次配对)，家人使用 `18622/cinema` |
| 只看到中控，找不到影视墙 | 盒子合装版请在「成员管理」开启影视访问。只装中枢时可[改成合装](deploy/box/README.md#从单装改成合装)。源码和 `manage.py` 维护包需分别启动两套服务 |
| 手机打不开中控 | 盒子用户检查是否用 `https://盒子IP:8443/`、是否连到同一家庭网络，再看[盒子排错](deploy/box/README.md#遇到问题)。旧安装方式检查[家庭 HTTPS](deploy/lan.md#诊断与关闭) |
| 家人入口拒绝访问 | 合装先在同一浏览器登录中枢，请管理员核对该成员的「影视访问」。单装请核对家人入口是否已开放、网址和观看密码是否正确 |
| 搜得到片名却不能播放 | 确认选择在线或网盘模式。TMDB 提供资料，PanSou 查找分享，正片需要可访问的片源或已保存的影片 |
| 手机能看但电视不能播 | [检查投屏方式](deploy/fnos.md#投屏排查)、电视能否直连片源以及编码兼容性。DLNA 地址过期后请重新搜片 |

盒子用户看[盒子排查表](deploy/box/README.md#遇到问题)，使用 `manage.py` 的用户看[随包排查表](deploy/release/README.md#遇到问题怎么办)。源码自建遇到启动问题，可分别执行 `docker compose logs --tail=60 web api` 和 `docker compose -p smart-home-fnos -f deploy/compose.fnos-easy.yaml logs --tail=60 init web api`。分享日志前移除账号、地址、配对码和令牌。

[智能家居详细操作](docs/home.md) · [家庭影视墙配置](deploy/fnos.md) · [本机开发与验收](docs/development.md) · [项目架构](docs/ai/architecture.md) · [第三方许可](THIRD_PARTY_NOTICES.md)
