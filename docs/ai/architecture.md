# 项目架构

## 技术栈

smart-home 使用 Monorepo、模块化单体后端和 Docker Compose。Web 使用 React、TypeScript、Vite 和 Lucide 图标，API 使用 Python 3.12、FastAPI 和 SQLite。协作工具使用 Python 3.10+ 和 Git，Rulesync 版本由 `.ai/rulesync.lock.json` 固定。

## 目录与模块

T-FNOS-19 · `fnos_online.py` 并行搜索已验证的站点，`providers.py` 从片源数据提取画质提示。在线接口保留旧的字段，新增可选数字 `quality`。保留相关性靠前的条目后分配备用线路名额。`onlineSources.ts` 匹配同片同集并按偏好排序，`onlineProbe.ts` 在观看设备限时读取视频元数据或 HLS 清单。`FnosOnline.tsx` 处理进度、手动选择、降级确认和故障换源，`Playback.tsx` 在支持 HLS.js 时传递优先起播档位。

T-FNOS-18 · `FnosWall.tsx` 组织焦点推荐和片单。`FnosTrailer.tsx` 按需请求 `POST /api/cinema/trailer`，`fnos_trailers.py` 在现有观众与同源检查后返回精选预告或查询 TMDB 中英文视频，限制并发和缓存数量。浏览器只嵌入 YouTube 或 Vimeo。`FnosOnline.tsx` 根据片名、季集与线路区别播放记录，最多在本机保存 100 条标识和进度，不持久化视频地址。

T-FNOS-17 · `PlayerGuide.tsx` 平铺播放器，找片偏好可以单独保存。`FnosSkills.tsx` 经 `fnos_skills.py` 的管理员接口发起、轮询或取消扫码并确认保存目录。网页版适配器为 `quark_local`、`fnos_baidu_qr` 和 `fnos_115_qr`。手机确认后复用本机加密日志。旧开放平台授权继续使用原适配器。普通影视墙新请求由 `fnos_jobs` 记录接收授权摘要，`fnos_receive` 与搜索和本地整理共用任务锁，复核分享和目录后由 `fnos_drive` 单文件转存。`fn_receive` 保存加密回执，重启后按回执只读复查。家庭端区分网盘文件到达与媒体库收录。

T-FNOS-16 · `fnos_online.py` 用 `fnos_sites` 校验站点和读取 JSON，复用 `providers` 的 MacCMS 搜索与线路提取。管理端保存地址，家庭端通过已认证的同源请求按片名查询。`FnosOnline.tsx` 按需加载播放器。TMDB 测试和保存共用 `setup_checks`。网盘安装由 `fnos_skills` 和 `fnos_skill_worker` 校验内置指令及网盘适配器，授权、目录和执行分别控制。

- T-FNOS-15 的 `FnosSkills.tsx` 通过管理员路由 `/api/admin/fnos/skills` 管理授权、目录票据与调度。`fnos_skill_plan` 按内置 `drive-organize` 要求解析和复核模型结果。`fnos_skill_worker` 分盘串行，使用 `fn_native` 加密保存授权、续期信息、处理标记及摘要。`fnos_skill_open` 负责百度和 115，`fnos_skill_quark` 负责夸克本地登录后的网页接口。

- T-FNOS-14 由 `fnos_sources` 分网盘请求 PanSou，`fnos_discovery` 控制补充来源和其他网盘的搜索时机，`fnos_jobs` 更新未完成的找片任务和家庭摘要。`FnosCloud.tsx` 和 `fnos_cloud` 负责三盘独立配置、匹配和逐项确认，`fnos_cloud_files` 校验并执行同源 WebDAV 复制。内置 `cloud-media-review` 指引仅作用于匿名排序，第三方工具在外部助手中使用。

- T-FNOS-13 在 `PlayerGuide.tsx` 保留未确认的多选草稿，`FnosWallSettings.tsx` 经 `/api/admin/fnos/wall` 与配置版本号一起保存。网盘枚举与观看方式由 `fnos_main.py` 校验并存入加密配置，可单独清空。家庭订阅接口只返回已选播放器标识，不提供网盘列表或观看方式。

- T-FNOS-12 的家庭入口由 `FnosWall.tsx` 展示横向片单和预告片入口，`FnosWallSettings.tsx` 与 `PlayerGuide.tsx` 按管理员保存的播放器显示教程。无片库的订阅使用独立的 `wall` 范围。固定片单与 TMDB 热榜、片名搜索都通过服务端登记影片信息。旧模拟与兼容片库仍按原范围隔离。
- `fnos_proxy.py` 只为 TMDB 与公开补充网站设置出站代理，海报转发限服务端已经返回的图片。主源未满足画质要求时分批并行补搜，家庭接口仅返回分辨率和任务进度。管理员查看具体候选。
- `compose.fnos-easy.yaml` 合并基础配置、飞牛 CLI 与同版本 Skill、私有 PanSou。只需网盘播放器时可省去 CLI。可选的 `compose.fnos-organize.yaml` 挂载独立的只读收件目录和可写片库。`fnos_organize.py` 核对任务、片名、年份、季集和画质，复制后排他发布，电影生成 movie.nfo，剧集生成剧和集的 NFO，保留原文件。

- T-FNOS-10 的 `compose.fnos-cli.yaml` 为飞牛 API 单独选择 Docker 构建阶段，按架构下载和核验官方 CLI，在容器内提供仅 API 用户可用的内存工作区。`fnos_cli.py` 只允许登录、百度授权状态、容量与目录查询。不会传入宿主机登录态、代理或跳过 TLS 的选项。
- `fnos_official.py` 挂在管理路由 `/api/admin/fnos/official`。一次性请求绑定管理会话与连接版本，内存保留五分钟。连接成功后在 `fn_official` 表中加密保存独立配置，查询完成后记录 CLI 更新的会话。连接更改不会重置媒体订阅或转存任务。管理页 `FnosOfficial.tsx` 独立于 TMDB 和片库向导，不向家庭端返回网盘数据。

- T-FNOS-09 在 `fnos_main.py` 首次配置中复用 `fnos_requests.py` 的登录票据和连接核对，TMDB、可选 PanSou 与片库全部通过后一次保存。配套 PanSou 只与 API 共享专用网络。管理页另有外接模式，切换服务时清除旧凭据并停用原插件。
- `FNOS_MOUNTS` 只登记当前共享库已有的网盘种类。`fn_watches` 按订阅保存跟踪状态，管理端确认已保存后收回该任务其他候选，重启后继续只读查库，不进入网盘写入队列。`fnos_live.py` 仅给已确认可读的电影、剧集和单集拼接受限相对路径，家庭端再以所配 HTTPS 站点为准核对。
- `deploy/fnos_cli_check.py` 是可选的管理员本地工具，不运行在 Web 或 API 进程内。只检查授权用户的飞牛百度应用状态，影视墙不保管 CLI 配置，也不提供通用命令入口。

- T-FNOS-08 的 `FnosSources.tsx` 通过管理员接口试搜、确认和停用来源。`fnos_sites.py` 仅查询受限的公开 HTTPS 端点，绑定检查过的 IP 并用原域名校验证书。`fnos_advisor.py` 管理目录、表单选择和匿名特征推荐。授权与来源规则使用现有加密设置，试搜票据只保存在服务端内存。
- `fnos_discovery.py` 在确认缺片后协调合并检索和补搜。`fn_search_log` 保存加密的最近搜索经过与候选次序，`fn_search_exclusions` 按任务暂记已失效或单文件检查不符的分享。旧的手动来源、订阅、转存回执和管理员确认流程继续有效。
- T-FNOS-07 的 `fnos_extract.py` 从相对路径和文件名核对目标，`fnos_bundles.py` 用独立的短时票据授权合集，复用 `fn_saves` 保证同一集只存在一个转存计划。`fn_bundles` 记录加密清单、任务目录标识、当前步骤和复查时间。每步在发出请求前持久化预期变化，重启后只依据清单推进，独立核对飞牛收录。
- `fnos_bundle_drive.py` 负责 115、夸克与百度的盘点、建目录、整包转存、整理文件名、移动和受限清理。`fnos_bundle_demo.py` 使用 SQLite 中的模拟目录，不接触真实网盘。管理员通过 `FnosTransfer.tsx`、`FnosSearch.tsx` 核对范围和进度。家庭端不接收内部路径或清理权限。

- T-FNOS-06 的 `FnosFollows.tsx` 提供追剧范围、季集选择与进度。家庭端通过 `/api/cinema/requests/episodes` 预览，使用 `/api/cinema/requests/follows` 创建、复查和停止。管理员在 `FnosSearch.tsx` 中查看同剧规则并推进示例剧集。
- `fnos_schedule.py` 从本机示例或 TMDB 获取正片目录。单个 `fnos_jobs.py` 后台工作进程调用 `fnos_follows.py`，每部剧共用一次目录读取和一次已播集查库。SQLite 的 `fn_follows` 保存范围、快照、版本与复查时间，`fn_managed` 标识仅由追剧维持的单集任务，`fn_releases` 记录示例进度。沿用 `fn_jobs` 的片库、影片、季、集唯一约束和原转存回执。

- T-FNOS-05 的 `fnos_live.py` 通过 HTTPS 访问已授权的飞牛 Emby 兼容用户接口，按指定库完整分页，针对需要的剧集读取季集。查询目标可读且已匹配时才返回同源 `/v/` 首页。网盘挂载和扫描由飞牛维护。
- `FnosTransfer.tsx` 提供片库选择、网盘设置和单文件确认。`fnos_acquire.py` 管理设置和短时选择，`fnos_drive.py` 复用三家网盘网页协议，读取有界清单，提交一个文件。数据库 `fn_saves` 记录待提交、已发出或结果不明、已到达三种阶段。写前事务核对租约、设置版本与授权期限，移除保存计划内的分享凭据。重启只对尚未发出的有效计划允许提交。结果不明时复查原网盘目录和片库。

- T-FNOS-04 的 `fnos_requests.py` 提供家庭订阅和管理员找片接口。家庭端以影视墙已见的标题和编号点片，写操作校验当前入口与请求频率。只有管理端能读候选、配置 PanSou、提供手动来源或确认模拟提交。
- `fnos_jobs.py` 在飞牛 API 生命周期内运行单进程调度器。`fn_jobs` 按片库、媒体编号和季集去重，使用短事务、代次与限时领取处理恢复。`fn_candidates` 保存加密候选及有效期。`fn_operations` 每个任务最多一张模拟回执，模拟收录有独立可见时间，等待查库确认后才完成。独立模式无这些任务。
- `fnos_sources.py` 向管理员配置的 PanSou 搜索接口发送片名，解析合并结果并按分享、年份和文件清单筛选，不访问结果链接。`FnosRequests.tsx` 展示家庭进度，`FnosSearch.tsx` 提供管理操作。网关只向家人增加列表、创建、查询和取消路径。

- T-FNOS-03 的 `deploy/compose.fnos.yaml` 仅部署初始化、API 和 Web。网关为管理与家庭入口分别加载 `data-fnos` 和 `data-fnos data-cinema-lan`，后者过滤管理 Cookie，限用影视墙、资料、订阅及查库接口。`app.fnos_main:app` 复用管理员配对、加密设置与 TMDB 查询，独立注册允许的路由。
- `FnosWizard.tsx` 保存共享范围、资料源和家人访问权限。`FnosWall.tsx` 把当前卡片或单集提交给 `POST /api/cinema/fnos/availability`。`fnos_catalog.py` 根据服务端已选片库生成快照，区分本地样片与 TMDB 编号，按输入顺序返回状态和确认过的季集，不发送内部标识或 URL。

- T-FNOS-02 的 `fnos.py` 在单一片库快照中按媒体类型、TMDB 编号、年份与季集核对条目。`setup_fnos.py` 复用管理鉴权，只生成内存示例。`FnosProbe.tsx` 展示状态和本地弹窗，不访问返回的示例路径。演示 Compose 仅启动 Web 和 API。

- `SetupCloud.tsx` 负责网盘连接和选目录。`setup_cloud.py` 把授权草稿绑定管理会话、网盘和配置版本。`cloud_oauth.py` 本地生成设备授权二维码，`setup_openlist.py` 仅管理固定内网地址的随附 OpenList。影院加密保存独立观看配置。已有 WebDAV 账号与转存目录可分开配置。
- `baidu_broker.py` 是独立的发行方 ASGI 服务。仅加载百度应用与授权封装密钥，不挂载家庭数据库。家庭 API 中的 `baidu_connect.py` 使用发行方指定地址。连接凭证及加密授权按来源保存到 `cinema_baidu`，按同一记录轮换。私网 GET `/internal/baidu/refresh` 只接收本机随机引用，所有网页入口都拦截该路径。
- `managed_openlist.py` 在影院认领后为全新 OpenList 生成独立管理员，凭据加密保存到 `cinema_openlist`。已初始化实例仍需原管理员验证。创建挂载前保存路径和授权，重试时核对驱动、路径和本机引用。统一授权隐藏挂载前缀，确认共享才创建以选中目录为根的 WebDAV 只读账号。
- `drive_connect.py` 在随附部署中读取 115 应用 ID 或私有合作配置。按驱动和授权来源区分 `cinema_drive_grants` 的加密记录。确认挂载后 115 仅保留定位信息，令牌续期交给 115 Open。合作模式的夸克由 `quark_oauth.py` 对接配置的设备授权服务，私网 `/internal/quark/refresh` 以本机随机引用续期。QuarkOpen 的应用签名密钥由运营方在受控设备上提供，保存在 OpenList，不能随包分发。恢复时不重建已确认但被删除的挂载。
- `quark_local.py` 负责自管 NAS 的本人扫码与目录读取验证。设置 `CINEMA_QUARK_LOCAL=1` 且未配置私有合作服务时，管理员可在页面显式确认后使用。浏览器只收到二维码和状态。影院按账号加密保存挂载定位信息，OpenList 的 Quark 驱动持有登录状态。只读目录通过 WebDAV 本机代理分段传输，挂载、读者及续期与 QuarkOpen 独立。
- `Cloud.tsx` 供电脑、手机和电视共用。`cloud.py` 只开放显式共享的目录，按层返回子目录和视频的临时标识。文件按需从 WebDAV 取流，支持 HEAD 和单段 Range。停止共享或变更目录按盘撤销标识，后续请求不能继续使用，已开始传输的响应可完成。
- `apps/web` 包含页面、房间表单和同源 HTTP 客户端。开发使用 Vite 代理，容器使用 Nginx。根 Compose 的中控只绑定本机。可选 `cinema-lan` 服务复用前端镜像，另设影院专用端口，由 `lan.py` 验证 Nginx 内部认证请求。未设置有效密码则拒绝访问。
- `Setup.tsx` 负责配对、登录、逐项检查、应用和停用。`setup.py` 校验管理会话、同源请求和配置版本。`setup_store.py` 保存管理员口令验证值及加密后的服务配置。会话在单个 API 进程内，重启后需登录。加密密钥与数据库分开保管。
- `settings.py` 为请求及其后台任务提供配置快照。网页未接管的字段沿用环境变量，停用写入显式空值。`setup_checks.py` 只检测草稿，应用时重新检查。更新片库、挂载和转存客户端前检查活动任务。`setup_jellyfin.py` 仅对随附 Jellyfin 执行初始化和本地建库。
- `apps/web/src/entry.ts` 按路径分别加载房间与影院模块。`/cinema` 使用 Radix Themes，示例和真实想看列表分开写入当前浏览器的 localStorage。收藏保存片目快照，以便下榜后仍能查看。
- `apps/api/app/cinema.py` 在服务端读取可选配置 `TMDB_READ_TOKEN`。配置后并行请求 TMDB 电影和剧集周榜，交错返回简中资料。成功缓存 15 分钟，失败在 20 秒内返回带 Retry-After 的 503。浏览器直接从 TMDB 图片域名加载海报和背景。
- `resolver.py` 处理详情选片，`jellyfin.py` 用媒体类型和 TMDB ID 建立 60 秒内存索引并发放临时播放地址。片库命中或出错均不自动外搜。缺片、未配置片库或主动查找其他来源时，`providers.py` 并发查询已配置的 CMS 与 PanSou，逐组报告状态。
- `apps/web/src/Playback.tsx` 在用户选定来源后才加载媒体。家庭视频由 API 中转，外部视频由浏览器请求，按需加载 hls.js。网盘分享在新窗口打开。
- `shelf.tsx` 共享片库与搜索逻辑。`library.py` 通过 Jellyfin 查询电影和剧集，每页最多 24 个条目，凭半小时有效的随机票据加载海报或选择影片，选片时重新检查条目。片库搜索不调用 TMDB。
- `TV.tsx` 提供方向键导航，`receiver.ts` 持有电视播放器，`Cast.tsx` 提供手机遥控。`cast.py` 在单个 API 进程内管理一次性配对码、控制令牌、待确认指令和播放状态。电视轮询时上报状态并确认序号。服务重启需重新配对。
- `discovery.py` 在可选的主机网络容器中通过指定网卡发送 SSDP 请求，只监听共享卷中的 Unix 套接字。`dlna.py` 限定设备描述和控制地址属于同一内网 IP，使用 AVTransport 执行播放、暂停、定位、停止与状态查询。`native.py` 管理设备、控制令牌和单片链接。DLNA 和网页配对共用手机遥控界面。
- `Playback.tsx` 在支持 WebKit 选屏的设备上为片库视频申请独立链接，只有点击按钮才调用系统选择器。局域网 Nginx 仅对指定格式的接收端链接免除 Basic 登录，后端仍校验入口配置、链接有效期和原始播放票据。控制接口与普通片库播放均需通过局域网登录。
- `DriveTransfer.tsx` 在支持的分享下显示目标目录和转存进度。`transfers.py` 为已配置网盘的分享签发 15 分钟有效的操作票据，点击后调用 `transfer_115.py`、`transfer_quark.py` 或 `transfer_baidu.py`。API 单进程运行，每家网盘同时只执行一个任务。SQLite 的 `cinema_transfers` 只保存去重摘要、状态、原因和更新时间，不保存分享或会话。
- `ingest.py` 管理入库任务。转存回执和待挂载记录一同提交。服务重启时仅恢复挂载和扫描。启用挂载后，`cinema_mounts`、`cinema_media` 另存片目信息、顶层名称、相对路径、账号与挂载位置摘要、任务状态和文件标识。
- `webdav.py` 只读列举本次转存的文件和子目录，按需转发 GET、HEAD 和 Range。`catalog.py` 将可识别的正片或剧集生成为共享目录中的 STRM 和 NFO。Jellyfin 刷新后，按媒体类型、TMDB ID 和具体文件路径检查入库结果，再试读首个视频。浏览器仅接收短期同源播放地址。
- `apps/api/app/main.py` 负责应用生命周期、错误处理和数据库健康检查。`database.py` 负责建表、事务和连接释放。`rooms.py` 管理房间输入、名称唯一性与 CRUD。
- `compose.yaml` 编排 Web 和 API。`SMART_HOME_PORT` 选择宿主机端口。`SMART_HOME_DB` 指定数据库文件，容器挂载整个 `/data` 目录，以保留 SQLite 的事务文件。
- 根 Compose 的 `openlist` 和 `jellyfin` 可选。另有[独立安装模板](../../deploy/README.md)，预置两者及只读电影目录。初始化容器在隔离网络中准备卷和证书。Nginx 分别提供管理 HTTPS、受管理员会话保护的 OpenList HTTPS、只读家庭观影入口。两个自建镜像分别使用应用子目录和文件白名单构建。
- `.ai/` 保存共享规则，`docs/ai/` 保存任务进度。本机学习记录和工作流运行状态不参与共享。

用户操作从浏览器经 Web 入口到达 API，数据库提交成功后界面重新读取列表。房间 UUID 在改名和重启时保持稳定。列表按创建顺序返回。类型与面积是本地元数据，本阶段没有绑定真实设备。

| 路径 | 方法 | 结果 |
| --- | --- | --- |
| `/api/admin/session` | GET | 返回向导开关、是否已认领、当前登录状态和随附服务标识 |
| `/api/admin/claim`、`login`、`logout` | POST | 一次性认领、管理员登录及退出 |
| `/api/admin/settings` | GET | 返回当前版本、非敏感设置与已保存的凭据字段名 |
| `/api/admin/cloud/connect`、`poll`、`cancel` | POST | 创建或恢复连接，查询和取消扫码。夸克本机登录仅在配对管理会话内明确确认后启动，已配置私有合作服务时使用合作模式 |
| `/api/admin/cloud/folders`、`publish`、`disable` | POST | 列出目录、确认共享、停止共享。发布前再次校验管理会话和已选目录 |
| `/api/admin/test`、`/api/admin/apply` | POST | 检测单项草稿、保存生效或停用。转存授权和家庭密码仅做格式检查 |
| `/api/health` | GET | 检查数据库可读，正常时返回 `status=ok` |
| `/api/cinema/trending` | GET | 返回来源和本周热门片目，未配置时返回 unconfigured 及空列表，由前端展示示例 |
| `/api/cinema/search` | POST | 按片名查询 TMDB 首页，保留电影和剧集，排除人物与成人标记条目 |
| `/api/cinema/resolve` | POST | 返回家庭片库、在线和网盘三组状态与可选结果。主动切换来源时使用 external_only |
| `/api/cinema/play/{ticket}` | GET、HEAD | 凭进程内有效票据中转匹配条目的原视频，支持单段 Range |
| `/api/cinema/library`、`/api/cinema/library/select` | POST | 按关键字分页浏览 Jellyfin，选片后返回正片或分集播放项 |
| `/api/cinema/library/art/{ticket}/{kind}` | GET | 按票据中转海报或背景图 |
| `/api/cinema/cast/{action}` | POST | 网页配对使用 open、sync、join，原生投屏使用 devices、connect、airplay，DLNA 和网页配对共用 command、state、close |
| `/api/cinema/receiver/{key}` | GET、HEAD | 凭限时单片链接中转视频，支持单段 Range。DLNA 停止播放后撤销对应链接 |
| `/internal/cinema-access` | GET | 仅内部认证子请求，拒绝 Web 端直接访问 |
| `/api/cinema/transfers/start` | POST | 凭票据提交整份分享或返回已有状态，只有明确失败后才允许主动重试 |
| `/api/cinema/transfers/status` | POST | 查询转存及入库状态，确认入库后返回当前可播放条目 |
| `/api/cinema/transfers/rescan` | POST | 只重试挂载与刷新，不重新提交网盘转存 |
| `/internal/cinema/{resource}` | GET、HEAD | 供 Jellyfin 内网读取对应挂载文件，Web 入口拒绝转发 |
| `/api/rooms` | GET、POST | 列出房间或创建并返回新房间 |
| `/api/rooms/{id}` | GET、PUT、DELETE | 查询、替换房间属性或删除，删除成功返回 204 |

房间写入使用 `name`、`kind`、`area`。错误响应以 `detail` 提示用户，区分不存在、名称冲突、参数无效及存储不可用。未接入认证前限本机访问。

## 扩展与验证

后续接入 HA 时将实体映射与本地房间分开保存，新增模块无需逐个拆分成容器。当前不依赖 HA、消息队列或独立数据库服务。

按 [README](../../README.md) 安装依赖。运行 `python3.12 .ai/agent.py check` 校验协作配置，运行 `python3.12 .ai/agent.py verify` 验证 API、Web 构建、浏览器交互和 Compose 重建。公共配置维护见[同步指南](../../.ai/guides/sync.md)。
