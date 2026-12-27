# Smart Home

飞牛用户可以[通过官方 OAuth 连接百度网盘应用](deploy/fnos-cli.md)。用管理员网页查看授权状态、容量和文件夹，无需填写网盘 Cookie。当前为可选的只读功能，安装时需叠加 `deploy/compose.fnos-cli.yaml`。

> **飞牛模式研究分支**　已有飞牛影视的家庭可[一键部署影视墙和 PanSou](deploy/fnos-pansou.md)，也可[只安装影视墙](deploy/fnos.md#在-nas-或电脑上安装)。打开 `https://主机地址:18621/setup`，跟随向导连接 TMDB 和家庭片库。家人可以点「想看」、[按季或集数追剧](deploy/fnos.md#智能追剧)，已入库的影片可尝试[直达飞牛播放](deploy/fnos.md#从影视墙打开飞牛播放)。管理员可[登记飞牛已挂载的网盘](deploy/fnos.md#复用飞牛已挂载网盘)，在 115、夸克或百度客户端保存后跟踪收录，也可[单独授权转存](deploy/fnos.md#独立转存)。下文为原有独立模式说明。

本地智能家居中控提供房间管理和家庭影院。可以在浏览器中管理房间、记录类型与面积，也可以挑选影片、建立想看列表。新数据库没有预置房间，默认运行无需 Home Assistant 或云端账号。

## 首次安装家庭影院

新装建议选择[家庭影院安装包和网页向导](deploy/README.md)。NAS 可以导入离线镜像和 Compose 项目。已有源码和 Docker Compose v2 的主机可在项目根目录运行以下命令，首次构建需要联网。

```sh
sh deploy/install.sh --build
```

1. 只在可信家庭网络安装。打开 `https://主机地址:8443/setup`，按[首次打开说明](deploy/README.md#首次打开)核对证书指纹。用安装目录里 `setup-data/pairing.txt` 的一次性配对码创建管理员。源码安装时该目录位于 `deploy/` 下。
2. 选择「使用内置片库」，把自己的电影放进安装目录的 `movies`，设置内置 Jellyfin 管理员 `cinema-admin` 的专用密码并妥善保存。也可选择「连接已有 Jellyfin」，按网页提示填写地址及专用密钥。打开片库验证真实影片可以播放。无需先注册 TMDB。
3. 在「影院设置」中按需连接 TMDB、获授权的在线源、PanSou 和只读 WebDAV。已保存的服务可单独检查、更新或停用。转存会话仅在高级选项配置，格式检查不能证明网盘已授权。手动转存仍可使用原分享。
4. 已有网盘影片时，打开「影院设置 → 网盘直放」。选择已启用快捷连接的网盘，扫码确认后打开影片文件夹，点「共享此文件夹 → 确认共享 → 立即观看」。新安装自动设置内置 OpenList。安装包可预置 [115 应用 ID](deploy/drive-auth.md) 和[百度授权服务](deploy/baidu-broker.md)。获准的自管 NAS 支持[夸克本机扫码](deploy/drive-auth.md#夸克本机登录)，用夸克 App 确认即可，无需申请 App ID 或手动复制 Cookie。私有合作授权配置优先。没有快捷入口时，115 和百度仍可使用自有应用，三家均可[连接已有 OpenList 或 WebDAV](deploy/README.md#播放网盘已有影片)。观看不需要 Jellyfin、TMDB、搜索服务或转存权限。
5. 在「家人观看」中单独设置观看密码。家庭入口仅供可信家庭网络，无法管理设置或写网盘。手机和电脑打开 `/cinema?section=cloud`，电视打开 `/cinema/tv?section=cloud`，也可以从影院顶部选择「网盘」。

此安装方式采用独立的 Compose 项目和数据卷。不会自动迁移旧中控账号、房间或片库。**已有部署请保留原项目和卷**，可在新向导中连接现有 Jellyfin。下方本机开发版沿用环境变量和原有接口，默认关闭网页设置。

## 用 Docker Compose 运行

在已启动 Docker Engine、安装 Compose v2 的机器上，从仓库根目录运行以下命令。首次构建需要联网下载公开依赖。

```sh
docker compose up -d --build --wait
docker compose ps
```

打开 [本地中控](http://127.0.0.1:8080)。首页会显示服务连接状态。若端口已占用，可将 [端口配置示例](deploy/compose.env.example) 的内容写入根目录的本地 `.env` 文件，调整 `SMART_HOME_PORT` 后重新启动。

- 默认只发布 Web 端口，绑定在 `127.0.0.1`，通过 Nginx 转发 `/api`。中控没有登录认证，仅供本机使用。可选 Jellyfin 和 OpenList 的管理页面也只绑定本机。手机和电视可使用单独的[局域网影院入口](#手机和电视一起看)。
- API 使用 SQLite，数据存储在 Compose 管理的 `room_data` 卷内。重建时沿用同一 Compose 项目名和数据卷。
- 用 `docker compose logs --tail=60 web api` 排查错误。检查 [API 健康状态](http://127.0.0.1:8080/api/health) 时，正常结果为 `{"status":"ok"}`。
- 用 `docker compose down` 停止并移除容器，保留数据卷。添加 `--volumes` 会删除中控数据、转存记录、挂载目录和已启用的附加服务数据。

## 试用家庭影院

从中控右上角选择“影视”，或打开[影视墙](http://127.0.0.1:8080/cinema)。启用 TMDB 后，在“发现”“电影”“剧集”输入片名，稍停即可搜索周榜以外的作品。点击海报查看简介和观看方式，点书签加入想看。“想看”在本机过滤，按示例和 TMDB 分开保存在当前浏览器，清除站点数据会移除记录。

默认使用原创示例，片名、评分和片源均为虚构。要显示 TMDB 的电影和剧集周榜，可按以下步骤启用。

1. 在 [TMDB 账户设置](https://www.themoviedb.org/settings/api)获取 API Read Access Token。
2. 参考 [Compose 示例](deploy/compose.env.example)，在仓库根目录本机 `.env` 中填写 `TMDB_READ_TOKEN`，不带 `Bearer` 前缀。保留已有设置，不要提交令牌。单独运行后端时，在启动 Uvicorn 前给 API 进程设置同名环境变量。
3. 再运行 `docker compose up -d --build --wait`，刷新影视墙。标题旁标有 TMDB 时，页面使用两类周榜的首页，优先展示中文资料。API 缓存 15 分钟，图片由浏览器从 TMDB 加载。上游出错时页面显示示例和重试提示。

### 手机和电视一起看

在电脑上可以直接试用[电视端](http://127.0.0.1:8080/cinema/tv)。用方向键移动焦点，按确定键打开详情、选集和播放。播放时按确定键暂停或继续，左右键快退或快进 10 秒，返回键或 Esc 逐层退出。进入“家庭片库”可以直接浏览和搜索 Jellyfin，手机端的入口叫“片库”。这里无需 TMDB，搜索词只发往自己的 Jellyfin。片库链接过期时点击“刷新片库”。

**跨设备使用**需要让手机和电视访问同一个影院。独立入口默认关闭，启用后只提供影院页面和影院 API。所有登录者共用片库和已配置的网盘权限，包括转存。请只向可信家人提供密码。HTTP Basic 本身不加密，建议在可信网络中通过 HTTPS 反向代理使用，保留原始 Host 和 Authorization，禁止向公网映射。请勿直接开放中控、API 或 Vite 开发端口。

1. 参考 [Compose 配置](deploy/compose.env.example)，在项目根目录的本地 `.env` 中填写 `CINEMA_LAN_IP`、`CINEMA_LAN_PORT` 和 `CINEMA_LAN_PASSWORD`。IP 填部署机器的家庭网络地址，默认值 `127.0.0.1` 仅本机可用。用户名固定为 `cinema`，密码使用至少 12 位可打印 ASCII 字符，建议随机生成并用单引号包裹。未配置有效密码时拒绝访问。
2. 在 Linux 家庭服务器上使用 `docker compose --profile dlna up -d --build --wait` 同时启动局域网入口和 DLNA 自动发现。仅用 AirPlay、固定 DLNA 地址或网页配对时运行 `docker compose --profile cinema-lan up -d --build --wait`。保留原来启用的其他 profile，例如增加 `--profile jellyfin`。
3. 假设部署机器为 `192.168.1.20`、端口为默认的 `8090`，手机打开 `http://192.168.1.20:8090/cinema` 并登录。使用 HTTPS 代理时改用代理地址。原生投屏时电视只需开启相应的接收功能，无需打开网页。

#### 选择投屏方式

| 方式 | 在手机上的操作 | 电视端要求 |
| --- | --- | --- |
| DLNA | 点“连接电视”，在 DLNA 设备列表中选电视，关闭面板后选片或选集。已在播放时可直接点“投屏”选电视。 | 电视开启 DLNA 或 UPnP 媒体渲染器（MediaRenderer），与影院服务器在同一家庭网络。 |
| AirPlay | iPhone 或 iPad 用 Safari 打开影片并播放，点播放器的 AirPlay 按钮，在系统列表中选电视。可通过系统控件切换设备。 | Apple TV 或已开启 AirPlay 的兼容电视，与手机在同一网络。 |
| 网页配对 | 手机点“连接电视”并输入六位配对码。 | 电视浏览器打开 `/cinema/tv`，选择“手机投屏”，保持页面打开。 |

**DLNA** 支持暂停、继续、跳转、停止和断开。开始投送时会尝试接续手机进度，设备不支持定位时提示从头播放。关闭手机页面或断开连接时电视可继续取流。“停止播放”会停止本次播放并撤销相应的片库链接。电视报告片源已被其他控制器替换时，需要重新选择设备。

**AirPlay** 使用 [Safari 的系统选屏器](https://developer.apple.com/documentation/webkitjs/adding_an_airplay_button_to_your_safari_media_controls)。设备名称由系统显示。保留手机播放页，实际可用性取决于设备、系统和视频编码。当前不包含整屏镜像或 Chromecast。

**网页配对**的配对码 5 分钟内可用一次，连接最多维持 6 小时。若浏览器限制自动播放，在电视上按确定键。手机断开后电视网页会继续播放。

#### 投屏排查

- 搜不到 DLNA 设备时，确认 `CINEMA_LAN_IP` 是部署机器与电视同网的内网 IPv4、家庭网络未启用客户端隔离，并允许 SSDP 组播。查看 `docker compose --profile dlna logs --tail=50 dlna`。仅发现进程使用 [Docker 主机网络](https://docs.docker.com/engine/network/drivers/host/)，它通过内部 Unix 套接字通信，不对外开放控制端口。
- macOS、Windows 或有虚拟网络隔离时，组播可能无法到达电视。可仅启用 `cinema-lan`，在 `CINEMA_DLNA_LOCATIONS` 填电视提供的 UPnP 设备描述 XML 地址后重建。最多 12 个，使用逗号分隔。仅接受以家庭私有 IPv4 为主机的 HTTP 地址，控制端点必须来自同一 IP。直接运行 API 时也可用 `CINEMA_DLNA_INTERFACE` 显式指定本机发现网卡 IPv4。
- 找到设备但无法播放时，先试手机和电视均可解码的 MP4。当前直放原文件，不自动转码。网盘分享需先转存并完成入库。来自已配置在线源的 MP4、WebM 和 HLS 由接收端直接读取，需在搜索后 15 分钟内发起 DLNA 投送。播放器还受跨域、HTTPS 和设备自身协议支持限制。
- Jellyfin 投屏使用单片随机链接，最长有效 6 小时，原始票据失效或服务重启后需重新选片。持有链接的人可读取该视频，请勿分享链接或在外层代理记录完整播放路径。DLNA 默认用配置的局域网地址和端口，必要时可用 `CINEMA_DLNA_ORIGIN` 指定电视能访问的源地址。AirPlay 使用手机打开的同源地址。外层代理应保留 `/api/cinema/receiver/` 的 GET、HEAD 和 Range 请求及应用自身的票据校验，接收器无需家庭密码。
- 要停用自动发现，运行 `docker compose --profile dlna stop dlna` 并在后续启动时仅启用所需的 profile。若要一起关闭局域网入口，运行 `docker compose --profile dlna stop dlna cinema-lan`。

### 连接已有 Jellyfin 与搜索服务

在上述本机 `.env` 中填写要启用的服务，保存后重新执行 `docker compose up -d --build --wait`，带上已启用的 profile。配置由 API 容器读取。地址必须能从该容器访问，容器内的 `127.0.0.1` 指向容器自身。请保留 Web 的本机绑定，当前没有分家庭成员的权限控制。不要公开包含配置或播放地址的日志。

| 配置 | 用途 |
| --- | --- |
| `JELLYFIN_URL` | 已有 Jellyfin 的服务根地址，可含反向代理前缀，例如 `http://media-server:8096`。不要填 Web 客户端页面地址。 |
| `JELLYFIN_API_KEY` | 在 Jellyfin 管理后台为中控创建的独立 API 密钥。与服务地址一起填写。 |
| `JELLYFIN_USER_ID` | 可选。指定用于查询片库的用户 ID，留空按服务器密钥可见范围查找。所有使用本机页面的人共用这份配置。 |
| `TVBOX_API_URL` | 可选。自有或获授权的 TVBox type 1 苹果 CMS JSON 采集接口，例如 `https://media.example.org/api.php/provide/vod/`。可用逗号分隔，最多四个。不接收订阅配置、脚本、解析器或插件。 |
| `PANSOU_URL` | 可选。[PanSou](https://github.com/fish2018/pansou) 服务根地址，可带路径前缀。应用自动追加 `/api/search`。 |
| `PANSOU_TOKEN` | PanSou 需要鉴权时填写访问令牌，省略 Bearer 前缀。 |

打开一部真实影片，按以下顺序查找。

1. 优先用电影或剧集类型和 TMDB ID 在 Jellyfin 匹配。命中时点击“播放”，剧集可以选季和集。片库索引缓存 60 秒。无匹配时先核对 Jellyfin 的外部 ID，缺少该 ID 或仅有同名作品都不会自动播放。
2. 缺片、没有可播放集数或未启用 Jellyfin 时，自动把片名发给已配置的在线源和网盘索引，两个查询同时进行。片库连接失败或配置不完整时，先提示重试，只有点击“搜索在线与网盘”才会对外查询。打开示例片目不会触发这些请求。
3. 在线候选支持 MP4、WebM 和 HLS 直链。点击后浏览器才会连接视频服务，需支持跨域访问及当前页面的协议。网盘结果支持 115、夸克、百度和阿里云盘，可打开原分享手动保存。启用下方配置后，前三种网盘还可以一键转存。

Jellyfin 通过同源接口发送原视频，支持拖动进度。浏览器需能解码原文件，暂不转码或同步播放记录。播放地址默认有效 6 小时，服务重启或地址失效时重新打开详情。默认 Compose 仅启动 Web 和 API，可选配 Jellyfin 和 OpenList。TMDB、在线源和 PanSou 由用户接入。数据来源见页面底部“关于与数据来源”和[第三方声明](THIRD_PARTY_NOTICES.md)。

### 启用网盘自动转存

先在对应网盘创建专用接收目录。参考 [Compose 环境变量示例](deploy/compose.env.example)，把自己已授权账号的网页会话 Cookie 和目标目录填写到工作树根目录的本机 `.env`。只填要启用的平台。Cookie 取请求头值，不含 `Cookie:` 前缀，保留示例的单引号。重新执行 `docker compose up -d --build --wait`。非容器部署时给 API 进程设置同名环境变量并重启。

| 网盘 | 登录配置 | 已存在的目标目录 | 切换账号时更改 |
| --- | --- | --- | --- |
| 115 | `PAN115_COOKIE` | `PAN115_FOLDER_ID` 为数字 cid，根目录填 `0` | `PAN115_PROFILE` |
| 夸克 | `QUARK_COOKIE` | `QUARK_FOLDER_ID` 为 32 位十六进制 fid，根目录填 `0` | `QUARK_PROFILE` |
| 百度 | `BAIDU_COOKIE`，需包含 BDUSS | `BAIDU_FOLDER_PATH` 为绝对路径，如 `/家庭影院`，根目录填 `/` | `BAIDU_PROFILE` |

**仅在可信的本机使用。** 当前没有分用户授权，能操作页面的人都能向已配置账号转存。Cookie 等同于登录凭据，请妥善保护本机环境文件和 Docker 管理权限，不要提交凭据、贴到聊天里或公开 Compose 展开结果。若要停用，清空对应的登录配置并重建 API 容器。更换同一账号的 Cookie 时保持 PROFILE 不变，换账号时为该盘设置另一个非敏感标识，避免沿用原账号的转存记录。

1. 打开真实影视详情，在 PanSou 返回的结果中核对分享和目标目录。浏览、搜索和刷新不会写入网盘。仅选择自己有权保存的内容。
2. 点击一条结果的“一键转存”。服务自动读取提取码、检查清单并将**该条分享的全部顶层文件和文件夹**提交到对应网盘。不会将其他搜索结果一起保存。要挑选部分文件，可点击分享标题到原网盘操作。没有配置或不支持的分享保留手动入口。
3. 关闭弹窗后，任务仍在服务端执行。重新打开同一分享的搜索结果可查看状态。只有网盘确认或目标目录复核通过才显示“已转存”。“已受理”和“结果未确认”时先到网盘核对，服务不会盲目重发。明确失败可按提示重试，遇到验证码、同名冲突或接口变动请改用原分享。

实现使用三家网盘的网页会话接口，可能随服务调整而变化。115 和夸克每份分享最多处理 500 个顶层条目，百度最多 1000 个，仍受账号容量和服务限制。115 和夸克先检查目标目录同名内容，百度提交时指定重名失败。成功状态是历史回执，后续在网盘删改文件不会自动同步到中控。

### 转存后自动挂载并播放

启用后，选中一条分享并点击“一键转存”，详情依次显示挂载和 Jellyfin 扫描进度。入库后，电影直接点“播放 正片”，剧集可以选集。再次打开同一影片时优先使用家庭片库。视频保留在网盘，中控通过 WebDAV 按需读取，自动在共享目录生成 Jellyfin 的 `.strm` 播放入口和 [NFO 元数据](https://jellyfin.org/docs/general/server/metadata/nfo/)。这种虚拟挂载不需要 FUSE 或系统挂载权限。

#### 新装 Jellyfin 和 OpenList

1. 按前文配置 TMDB、PanSou 和至少一家网盘的转存账号与接收目录。将以下配置合并到本机 `.env`，避免重复设置同一个变量。只保留需要的网盘路径。初次启动前密钥和 WebDAV 登录信息可先留空。

   ```dotenv
   COMPOSE_PROFILES=jellyfin,openlist
   JELLYFIN_URL=http://jellyfin:8096
   JELLYFIN_CREATE_LIBRARIES=true
   CINEMA_DAV_URL=http://openlist:5244/dav
   PAN115_DAV_PATH=/115
   QUARK_DAV_PATH=/夸克
   BAIDU_DAV_PATH=/百度
   ```

2. 运行 `docker compose up -d --build --wait`。在 [Jellyfin](http://127.0.0.1:8096) 完成首次设置，创建中控专用 API 密钥并填写 `JELLYFIN_API_KEY`。启用自动建库后，首次导入对应类型时创建“网盘电影”或“网盘剧集”。配置了 `JELLYFIN_USER_ID` 时，确认该用户能访问新片库。
3. 在 [OpenList](http://127.0.0.1:5244) 完成首次设置，按需授权 [115](https://doc.oplist.org/guide/drivers/115_open)、[夸克](https://doc.oplist.org/guide/drivers/quark) 或 [百度](https://doc.oplist.org/guide/drivers/baidu)。每家分别将**同一账号的转存接收目录**映射到上面填的路径。如挂载了整盘，路径还需包含接收子目录。每个路径必须唯一。网盘转存 Cookie 和 OpenList 的读取授权各自配置。
4. 新建仅具有 [WebDAV 读取权限](https://doc.oplist.org/guide/advanced/webdav)的账号，限定到这些接收目录。将用户名和密码填入 `CINEMA_DAV_USER` 与 `CINEMA_DAV_PASSWORD`。使用本机代理模式，确保 WebDAV 直接响应视频和 Range 请求，禁止跳转到其他站点。接收目录缓存建议设为 0 至 1 分钟。
5. 再次运行 `docker compose up -d --build --wait`。先用一份自己有权保存的小视频核对目录与播放。可以关闭详情，任务会继续执行，重新打开后可查询进度。

#### 沿用已有服务

- 已有 WebDAV 时，去掉 `COMPOSE_PROFILES` 中的 `openlist`，将 `CINEMA_DAV_URL` 指向服务的 WebDAV 根地址。跨主机连接建议用 HTTPS。每个 `*_DAV_PATH` 相对于该账号可见的根目录。
- 已有 Jellyfin 时，去掉 `jellyfin`，按前文配置地址和密钥。两项都已有时无需设置 `COMPOSE_PROFILES`。将 `CINEMA_CATALOG_VOLUME` 改为宿主机专用空目录的绝对路径，确保 API 容器内的 UID 10001 可写。把同一目录只读挂载给 Jellyfin，例如挂到 `/media/cloud`，并将 `JELLYFIN_MOUNT_ROOT` 设成 Jellyfin 看到的绝对路径。手动建库时预先建好 `Movies` 和 `Shows` 两个子目录，分别作为电影和剧集库。自动建库默认关闭，开启时遇到同名但路径不同的片库会停止。
- Jellyfin 必须能访问 `CINEMA_STREAM_ORIGIN`。同一 Compose 网络使用 `http://api:8000`。既有 Jellyfin 可加入中控的 Docker 网络，或通过受限的私网反向代理仅转发 `/internal/cinema/` 给 Jellyfin。外部服务也要能读取共享目录。Web 入口不会代理此路径。不要将 API、播放地址或管理服务暴露到公网。
- 直接启动 Python 后端时还需设置 `CINEMA_MOUNT_ROOT` 为 API 可写的专用本机目录和 `CINEMA_STREAM_ORIGIN` 为 Jellyfin 可达的地址。使用单进程运行。

#### 文件识别与恢复

- 仅处理启用配置后的新转存。需要可靠的顶层文件名和匹配的中文或原文片名。电影应只有一个明确的正片版本，剧集建议使用 `片名/Season 01/片名 S01E02.mp4` 或 `片名/第1季/第02集.mp4`。多个版本、同一集重复、仅有预告或无法确认到达时不会猜测播放源。
- 系统触发 Jellyfin 的全库刷新，绕过旧缓存，按类型、TMDB 编号和本次生成的路径核对，再试读正片或首集。若显示“挂载失败”或“暂未确认入库”，核对共享路径、缓存、WebDAV 权限、Jellyfin 的刷新权限和网络，点击“重试入库”。该操作不会再次提交网盘转存。未确认的写入、信息不完整的回执、旧记录以及手动转存不会自动补录。
- 备份时一同保留数据库、共享目录和服务配置。启用挂载后 SQLite 会额外保存片目信息、相对路径和文件标识。共享目录内的播放地址可读取对应文件，须仅限授权服务访问。更换网盘账号时同步更换对应 `*_PROFILE`。清空 `*_DAV_PATH` 并重建 API 可停用该盘读取，原有播放入口会随之失效。

## 试用房间管理

1. 在“快速添加”中选择“客厅”，填写面积并确认。再点“添加房间”创建“书房”。
2. 点击“客厅”打开详情，记录房间编号。改名为“起居室”并刷新，确认编号不变。
3. 尝试删除“书房”，先取消，再确认。删除操作只影响选中的房间。
4. 执行 `docker compose up -d --force-recreate --wait`，再打开页面。已有“起居室”应保留，“书房”不会恢复。

房间名称会去掉首尾空白，长度为 1 至 40 个字符，同一个数据库内不可重名。面积选填，单位为平方米，须大于 0 且不超过 9999，最多一位小数。首页面积只累计已填写的值。

## 本机开发

可以独立运行前端和后端。以下命令适用于 macOS 和 Linux，建议使用 Python 3.12、Node.js 24 和 npm。

终端一启动 API，开发数据位于 `apps/api/data/smart-home.sqlite3`，与 Compose 数据卷相互独立。

```sh
cd apps/api
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

终端二启动 Web。打开 [开发页面](http://127.0.0.1:5173)，Vite 将 API 请求转发到本机 8000 端口。

```sh
cd apps/web
npm ci
npm run dev
```

## 测试与验收

安装上述本机开发依赖后，从仓库根目录执行。前端测试默认使用本机 Google Chrome，通过独立的 18731 和 18732 端口访问临时测试数据库。

```sh
apps/api/.venv/bin/python -m pytest -q apps/api/tests
npm --prefix apps/web run build
npm --prefix apps/web run test:e2e
docker compose config --quiet
python3.12 tests/compose_smoke.py
```

[容器测试](tests/compose_smoke.py) 用随机项目名、回环端口和独立卷启动服务，检查影视墙直达、未配置 TMDB 时的响应、空库、健康状态、增删改查及容器重建后的数据，再清理该测试项目。默认重新构建镜像，已有本地测试镜像时可传 `--no-build`。

## 协作与隐私

[项目架构](docs/ai/architecture.md) · [开发任务](docs/ai/tasks.md) · [开发进度](docs/ai/progress.md) · [第三方许可](THIRD_PARTY_NOTICES.md)

[.gitignore](.gitignore) 按路径放行共享文件。新增源码时一并检查 Git 白名单和对应应用的 `.dockerignore`。提交前用 `git diff --cached` 复核已跟踪内容。真实配置、令牌、家庭数据、数据库、备份和测试截图留在本机。

在可信的仓库中使用 Codex 或 Claude Code 时，可按[同步指南](.ai/guides/sync.md)生成本机配置。首次同步会按版本锁获取并校验 Rulesync。完整验证需要本机开发依赖、Chrome 和 Docker Compose。

```sh
python3.12 .ai/agent.py sync
python3.12 .ai/agent.py doctor
python3.12 .ai/agent.py check
python3.12 .ai/agent.py verify
```
