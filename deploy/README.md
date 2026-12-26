# 家庭影院离线安装

适用于支持 Compose v2 的 Linux 容器主机和 NAS。管理入口默认走 HTTPS 8443，登录后的管理员还可通过 HTTPS 8444 打开 OpenList。家庭影院默认走 HTTP 8090。**只在可信家庭网络使用，禁止公网映射**。只有 Web 服务发布端口。API、随附的 Jellyfin 和 OpenList 只接入该项目的 Docker 网络。未设置家庭密码时，家人入口拒绝访问。

## 从离线包安装

为主机选择匹配的 `linux/amd64` 或 `linux/arm64` 包。先核实包的来源及校验清单，再把整个目录复制到专用的可写位置。不要使用共享相册或公共下载目录。保留足够空间同时存放四个 tar 文件、解压后的镜像及媒体缓存。

**使用 NAS 图形界面**

1. 核对 `SHA256SUMS`，在镜像管理中分别导入 `api.tar`、`web.tar`、`jellyfin.tar`、`openlist.tar`，保留镜像名称和版本。不要开启自动更新或重新拉取。
2. 在安装目录内新建 `movies`、`certs`、`setup-data` 三个目录。将获授权的本地电影放入 `movies`。已有影片目录可用下表的目录参数代替，或在管理器中将 Jellyfin 的 `/media/local` 映射到该目录，务必保持只读。
3. 在容器管理器中新建 Compose 项目，工作目录选安装目录，导入同目录的 `compose.yaml` 并部署。模板还依赖同目录的 `init.py` 和 `nginx.setup.conf`，单独粘贴 YAML 时也要保留这些文件。确认安装目录没有与其他项目共用，端口可用。
4. 等待 `init` 以退出码 0 结束，API 和 Web 就绪。若管理器不支持相对路径、只读绑定、`pull_policy: never` 或依赖完成条件，请使用下方 Compose 命令。不同 NAS 图形界面的兼容性仍需在实机确认。

**使用 Docker 命令**

在离线包目录执行以下命令。安装器校验文件与主机架构，导入本地镜像，创建缺少的目录并启动。无需联网、源码、Python 或本地构建。

```sh
sh install.sh
```

若已通过管理器导入镜像并创建目录，可在同一目录直接运行 `docker compose -f compose.yaml up -d --pull never --no-build --wait`。

## 首次打开

1. 在同一局域网的手机或电脑打开 `https://主机地址:8443/setup`。例如主机地址是 `192.168.1.20` 时，打开 `https://192.168.1.20:8443/setup`。登录后访问根地址可返回中控。
2. 默认使用本机首次启动生成的自签证书。**输入配对码前**，从可信 NAS 文件管理器打开安装目录里的 `setup-data/tls.sha256`，逐字核对浏览器所示证书的 SHA-256 指纹。指纹不匹配时停止操作。设备无法查看证书时请先使用能核对指纹的电脑，或采用下方自备证书方式。
3. 用部署管理员权限打开 `setup-data/pairing.txt`，在网页输入一次性配对码并设置管理员密码。配对码有效期 15 分钟。过期时刷新设置页并重新打开文件，认领后该文件会消失。日常使用管理员密码登录。
4. 在向导中选择内置 Jellyfin 创建本地片库，或连接已有 Jellyfin。内部目录 `/media/local` 和 `/media/cloud` 对 Jellyfin 只读。OpenList 随项目启动，不自动授权网盘。
5. 单独启用家庭访问并设置与管理密码不同的密码后，家人可打开 `http://主机地址:8090/cinema` 或电视页 `/cinema/tv`，用户名为 `cinema`。此入口不提供管理和网盘转存，HTTP Basic 不加密，仅限可信局域网使用。

**需要网盘时**，在登录向导后用同一个浏览器、同一个主机名打开 `https://主机地址:8444/`，核对同一张证书。首次使用按 OpenList 官方页面提示创建独立的管理密码，添加并授权所需的存储。建议为影院设置只读 WebDAV 账号，回到向导填写内网地址 `http://openlist:5244/dav` 和账号获准读取的目录。请勿对外映射 5244。8444 会逐次校验向导的管理会话，未登录返回 401。网关不会把浏览器 Cookie 交给 OpenList，也不接受其设置 Cookie。会话失效时先回向导重新登录。

若文件管理器无法读取私有目录，部署管理员可在 API 容器的交互终端中用 `cat /setup-data/tls.sha256` 和 `cat /setup-data/pairing.txt` 分别核对。避免共享屏幕，不要截图或将配对码写入日志。**不要公开或放宽整个目录的权限**。里面另有设置加密密钥。

## 安装时可选参数

在管理器中传入环境变量，或在首次运行安装脚本时提供。后续维护时保留相同的参数。无需把服务密钥放在模板中。

| 参数 | 默认值 | 用途 |
| --- | --- | --- |
| `CINEMA_BIND_IP` | `0.0.0.0` | 三个端口使用的主机 IPv4。多网卡主机建议指定家庭网卡地址。 |
| `CINEMA_SETUP_PORT` | `8443` | HTTPS 管理端口 |
| `CINEMA_OPENLIST_PORT` | `8444` | 登录向导后才能使用的 HTTPS OpenList 端口 |
| `CINEMA_LAN_PORT` | `8090` | 家庭入口端口，避免与管理端口重复 |
| `CINEMA_TLS_HOST` | 绑定地址 | 自签证书额外包含的主机名或地址，不含端口。默认包含 localhost 和 127.0.0.1。 |
| `CINEMA_MOVIES_DIR` | `./movies` | 授权给内置 Jellyfin 的专用本地影片目录，指定已有目录时建议使用绝对路径。 |

```sh
CINEMA_BIND_IP=192.168.1.20 CINEMA_MOVIES_DIR=/volume1/Movies sh install.sh
```

**使用已有证书**。部署前放入 `certs/server.crt` 和 `certs/server.key`。使用匹配访问主机名的 PEM 证书链及未设口令的配套 PEM 私钥，仅允许部署管理员读取，不能用软链接。证书缺失、失效或私钥不匹配会中止初始化。自签证书保存在独立的 `tls` 卷内，有效期一年，初始化任务再次运行时若剩余不足 14 天会更新。更换证书后执行 `docker compose -f compose.yaml up -d --force-recreate --pull never --wait` 并重新核对指纹。

## 从工程生成离线包

仅制包机需要源码、网络和支持目标平台构建及 `docker image save --platform` 的 Docker。按目标机架构分别构建，跨架构需要主机预先支持该目标。输出目录必须尚不存在。打包会跳过本机设置、证书、数据卷、影片和源码。

```sh
sh deploy/package.sh linux/arm64 ./cinema-arm64
sh deploy/package.sh linux/amd64 ./cinema-amd64
```

开发者也可在工程根目录运行 `sh deploy/install.sh --build` 直接构建并部署，数据目录位于 `deploy/`。这是独立项目 `smart-home-cinema`，原工程的根 Compose、账号和数据卷不会自动迁移。部署模板固定使用 Smart Home Setup API 和 Web 0.7.0、Jellyfin 12.4.0 与 OpenList v4.2.10。离线包由本机生成，不依赖已发布的项目镜像。

模板检查可运行 `docker compose -f deploy/compose.yaml config --quiet`。安装项目 API 依赖后，在根目录运行 `apps/api/.venv/bin/python -B deploy/check.py`，本地检查端口及挂载、证书生成与复用、制包文件范围和损坏包拒绝。检查使用模拟 Docker 构建和导入，实际镜像验收需另行启动。

## 维护

- 启动失败时先核对三个端口、磁盘空间、证书和安装目录写权限。初始化只调整 `setup-data` 目录自身及专用卷根目录的权限，API 以 UID 10001 运行。不要将影片、共享根目录或系统目录映射到 `setup-data`。
- 使用同一项目名和安装目录重新部署。避免用不完整的新包覆盖旧文件。更新前停止服务并备份数据库卷、片库及 OpenList 数据卷、`tls` 卷和配套的 `setup-data/settings.key`，单独保护密钥。缺少原密钥时需恢复配套备份。
- 若停止服务，请保留持久卷和安装目录。不要使用 `down -v`。恢复或回退时一并恢复同版本模板、镜像及配套数据。打包校验清单可检测复制损坏，不能替代对发包来源的确认。
