# 当前开发进度

## 已完成

T-01 已安装 Codex 和 Claude Code 共享模板，设置 Git 路径白名单，补充首次使用说明。

T-02 · 已完成工程框架与房间管理。Web 通过同源 API 访问模块化后端，SQLite 存在独立卷。房间使用稳定 ID，改名不改变标识。未接入真实设备。

T-MEDIA-01 · 在独立工作树中接入 Radix Themes，新增家庭影院入口、影视墙、影片详情、筛选、当前列表搜索、浏览器想看列表和可选 TMDB 周榜。示例片源只展示布局。

T-MEDIA-02 · 影视墙支持 TMDB 搜片，详情优先匹配 Jellyfin 并提供原文件播放和选集。缺片时并行检索已配置的 CMS 在线源和 PanSou 网盘分享。保留独立示例。

T-MEDIA-03 · 影视详情支持将选中的整份分享转存到已配置的 115、夸克或百度网盘。服务端处理提取码、转存和回执去重。所有分享保留原链接。

T-MEDIA-04 · 115、夸克与百度转存可接入只读 WebDAV 虚拟挂载，自动刷新 Jellyfin 并在详情播放电影或选集。可选 Compose 服务支持新装 OpenList 和 Jellyfin，保留既有服务接入方式。

T-MEDIA-05 · 新增电视浏览器页面和方向键操作。手机可配对投送、接续进度和控制播放。两端都可独立浏览 Jellyfin。Compose 可按需启用带密码的影院入口。

T-MEDIA-06 · 手机可选择影院服务器发现的 DLNA 设备或使用 Safari 系统 AirPlay 选屏。电视无需打开浏览器。保留网页配对。

T-MEDIA-07P · 完成[新手配置实施计划](tasks.md#t-media-07p-家庭影院新手配置实施计划)，确定首发 NAS 与通用 Docker 一键部署、后续 Windows 与 macOS 图形安装。四个入口共用网页向导，覆盖安装后配置、片库、找片、网盘、家人使用与恢复。仅规划，未改变运行行为。

T-MEDIA-07 · 在影视工作树完成独立安装模板、离线制包与网页设置首期。支持一次性认领、管理员登录、加密配置、检测和停用、家庭入口、Jellyfin 初始化与已有片库接入。内置 OpenList 授权页复用管理会话。旧部署和原环境变量路径保留。

T-MEDIA-08 · 网盘直放首期。支持 115、百度自有应用的扫码授权和三家已授权的 OpenList 或 WebDAV。管理员逐层选择、检查并确认共享一个观看目录，家人直接播放网盘原文件。旧转存目录保持原权限。

T-MEDIA-09 · 完成百度统一授权服务、随附 OpenList 托管初始化和自动挂载。安装包可预设服务域名。家庭用户扫码或在同一部手机打开百度授权页，选择文件夹、确认共享后可立即观看。保留旧账号、自有应用和已有连接。详见[授权服务部署说明](../../deploy/baidu-broker.md)。

T-MEDIA-10 · 影视分支已按要求先提交并推送 T-MEDIA-09 的 `abb8820`。随后接入 115 公开应用 ID 预设和夸克私有设备授权适配器。向导按部署能力展示扫码、选目录与立即观看，支持恢复、切换、整盘确认和旧连接回退。见[部署说明](../../deploy/drive-auth.md)。

T-MEDIA-11 · T-MEDIA-10 已以 `3b7ab8e` 提交推送。新版本在家庭主机的管理页加入夸克本地扫码，登录验证后自动挂载，选目录后显式共享，支持重新选择、同账号原挂载重连及不同账号隔离。保留私有合作配置和已有挂载。详情见[本机登录](../../deploy/drive-auth.md#夸克本机登录)。

T-FNOS-02 · 第一阶段的[模拟片库验证](../../deploy/fnos.md)已完成，进入 P5 交接。管理员可检查同名电影、跨季重号、指定集收录及详情失效时的首页回退。查库失败、权限不足或条目冲突时保留待核实。独立模式停留在原分支。

T-FNOS-03 · 第一阶段已提交并推送 `469d176`。第二阶段在飞牛研究分支完成[专属部署和网页向导](../../deploy/fnos.md)，支持示例、TMDB 周榜与搜索、模拟片库范围、逐集查询、详情与故障回退。模拟范围已验收，P5 交接。

T-FNOS-04 · 第二阶段已提交推送 `1fe08ea`。第三阶段已完成[服务器订阅和自动找片](../../deploy/fnos.md#订阅一部影片)，P5 交接。家庭点片按片库和电影或季集去重，关掉页面仍能查找。管理员可选择来源、检查分享并模拟确认。保留本机收藏。

T-FNOS-05 · P5 交接。第三阶段已提交推送 `eb544ed`。第四阶段完成[三家网盘单文件转存、飞牛兼容接口、收录复查和家人提醒](../../deploy/fnos.md#接入家里的飞牛影视)。仅在隔离模拟环境验证。

T-FNOS-06 · P5 交接。第四阶段已推送 `42c4223`。第五阶段完成[智能追剧](../../deploy/fnos.md#智能追剧)。同一片库的按季、全集、跨季指定集数与独立单集订阅共用任务。服务器自动复查、补齐已播缺集、恢复任务并提醒。两次隔离演练均通过，真实服务待验。

T-FNOS-07 · P5 交接。第五阶段已推送 `2a34a3b`。第六阶段完成[合集提取和自动清理](../../deploy/fnos.md#合集提取和自动清理)。单文件仍是首选。管理员另行确认整包后，后台隔离暂存，按目标整理文件名并移出，逐层清理已验证的临时内容。原网盘和实际飞牛未参与测试。

T-FNOS-08 · P5 交接。第七阶段完成[多来源找片](../../deploy/fnos.md#补充来源和个人-ai)。支持先查 PanSou 再补搜，或只用已启用的网站。共享目录、个人 AI 和自动试搜均可选，启用和真实转存需管理员确认。第六、七阶段均保留在飞牛工作树，未提交或推送。

T-FNOS-09 · P5 交接。第六、七阶段已合并提交并推送至飞牛研究分支 `2975060`。第八阶段在同一工作树实现[配套部署](../../deploy/fnos-pansou.md)、首次连接真实片库、挂载登记与自动跟踪、播放直达和[可选的官方 CLI 本地诊断](../../deploy/fnos-cli.md)。第八阶段保留在工作树，未提交或推送。

T-FNOS-10 · P5 交接。第八阶段已提交并推送至飞牛研究分支 `e24f7ad`。本轮新增飞牛官方 OAuth、百度网盘应用授权检查、容量及文件夹浏览，修正剩余空间计算，实机读取与回归通过。本轮改动尚未提交。

T-FNOS-12 · P5 交接。家庭入口直接选片，保留想看与追剧。可选飞牛影视、Infuse 或网易爆米花，网盘播放器仅提供[连接教程](../../deploy/players.md)。支持配套或外接 PanSou、试搜补充来源、较低画质确认、可选代理和飞牛目录整理。已在本机更新隔离部署并保留原授权记录。未提交、推送或部署到真实 NAS。

T-FNOS-13 · P5 交接。已将 T-FNOS-12 提交并推送至飞牛分支 `83e2a6f`，核对远端一致。管理员可先选 115、夸克、百度网盘，按直接使用、已有飞牛 NAS 或苹果设备共享目录查看推荐，单独保留偏好或确认切换。家人直接选片，在「想看」查看播放器提示。更新本机隔离部署并排除 T-FNOS-11 暂停草稿，本轮推荐功能尚未提交。

T-FNOS-14 · P5 交接。先将 T-FNOS-13 提交并推送至飞牛分支 `09db74c`，核对远端一致。影视墙按家庭已有网盘优先找片，缺少合适候选时提示其他网盘，可保留自有网盘较低画质的选择。管理员可测试并保存个人模型，按家庭想看预览网盘整理计划，逐条确认同盘复制。提供三家网盘的外部 Skill 指引。本机试用已更新，排除了 T-FNOS-11 暂停草稿。本轮未提交。

T-FNOS-15 · P5 交接。先将 T-FNOS-14 提交并推送至飞牛分支 `85df4f3`，已核对远端。新增原生网盘 Skill 管理中心，支持三盘扫码、本机加密保存、目录选择、个人模型识别、单次和半小时自动整理。复制保留原件，独立于想看和播放器。暂停中的 T-FNOS-11 草稿未提交、未部署。

T-FNOS-16 · P5 交接。T-FNOS-15 已提交并推送至飞牛分支 `cb01648`。新增 TMDB 申请指引、独立测试及分项诊断。夸克、百度、115 可各自安装内置整理 Skill，WebDAV 收入高级设置。影视墙支持在线搜索、切换线路与集数、浏览器播放及网盘观影。新用户不显示兼容片库，已有配置仍可管理。预览镜像排除 T-FNOS-11 草稿，未改动 NAS 或网盘。

T-FNOS-17 · P5 交接。上版 T-FNOS-16 已提交推送到飞牛分支 `23ea19f`。管理员直接选常用播放器，扫码连接三盘并确认一个专用目录。优先用已启用自动转存的网盘找片，手动偏好优先。新想看按实际视频严格核对并转存，按电影或单集归档。已提交只读复查，旧授权和可选的个人 AI 双目录整理保留。本机预览已更新，未提交本轮变更。

T-FNOS-18 · P5 交接。已重做家庭影视墙发现页，加入站内官方预告、在线选集、同集换线和本机续播，说明模型可选范围。本机空闲预览已更新，保留管理员与授权，保留 T-FNOS-17 工作，预览排除 T-FNOS-11 暂停草稿。本次未提交、推送或操作实际网盘与 NAS。

T-FNOS-19 · P5 交接。已提交 T-FNOS-17、18 并推送至飞牛分支 `267a5be`，核对远端一致。本次新增在线多源限时并发、影片与季集匹配、浏览器预检、画质偏好、失败换源及进度恢复，更新本机预览。按用户要求单独提交智能选源及相关测试和说明，保留 T-FNOS-11 暂停草稿。

## 正在进行

公开分发和独立模式真实账号验收由 T-MEDIA-08Q 跟踪。

## 验证记录

T-FNOS-19 · `python3.12 -B .ai/agent.py verify --run development T-FNOS-19` 通过，含 API 1987 项、前端生产构建、浏览器 149 项和 Compose。专项 `apps/api/.venv/bin/python -B -m pytest -q apps/api/tests/test_{fnos_online,providers}.py` 通过 32 项。浏览器专项 `npm --prefix apps/web run test:e2e -- fnos-online.spec.ts` 曾发现关闭详情后动画期间迟到的响应启动播放，修正后重复通过 4 次。新增 HLS 测试发现原生首次请求低档，改用支持选档的播放引擎后重复通过 2 次。排除暂停草稿的临时预览另通过 148 项相关 API 测试。用断网容器的四个模拟站点和短片验证一站超时、三站共 24 条结果、第三集 31 秒从 4K 标记线路切换到 1080p 标记线路续播。核对预览 `nginx -t`、匿名访问限制、授权记录数和管理员版本，更新前后任务数均为零。

T-FNOS-18 · `python3.12 -B .ai/agent.py verify --run development T-FNOS-18` 通过，含 1983 项 API、网页构建、139 项浏览器与 Compose 验收。`apps/api/.venv/bin/python -B deploy/check.py` 通过 13 项。排除暂停草稿的预览副本另跑 144 项相关 API 测试通过。预告模拟请求匹配修正后复测通过。隔离 Chrome 检查 320 至 1440 像素的十种宽度，实播一段内置官方预告并确认关闭后卸载。测试短片在 32 秒换线、36 秒重开恢复成功。断网容器验证 25 部精选、21 部预设预告和权限。预览 `nginx -t` 通过，未登录管理员与未开放家庭入口的预告请求分别返回 401 和 403，更新前后无归档任务，管理员版本及授权记录数不变。

T-FNOS-17 · `python3.12 -B .ai/agent.py verify --run development T-FNOS-17` 首次因轮询取消优化导致输入变化，复跑最终版通过。API 1967 项、网页生产构建、浏览器 135 项及 Compose 通过。`apps/api/.venv/bin/python -B deploy/check.py` 13 项、`git diff --check` 和 `python3.12 -B .ai/agent.py check` 通过。排除 T-FNOS-11 后独立副本 `python -B -m pytest -q -p no:cacheprovider` 选取转存、三盘适配器、管理、整理及入口测试，356 项通过。隔离容器逐盘验证匿名取码与待扫码状态，断网容器模拟扫码、目录、后台单次写入及回执核对，另验旧授权、AI 复制和在线找片。预览只更新空闲的 API 和网页，管理员版本和已有飞牛授权记录数保持一致。管理端未登录写请求返回 401，家庭入口返回 404。

T-FNOS-16 · `python3.12 -B .ai/agent.py verify --run development T-FNOS-16` 通过，API 1851 项、前端生产构建、浏览器 128 项及 Compose。`apps/api/.venv/bin/python -B deploy/check.py` 13 项通过。另在排除暂停草稿的快照执行 `python -B -m pytest -p no:cacheprovider -q tests/test_fnos_{online,tmdb,main,skills,skill_plan}.py tests/test_providers.py`，123 项通过。禁网容器用内存中的三盘与模型替身核对安装、扫码、目录、复制、保留原件及在线查找。Playwright 离线使用自制静音 WebM，手机尺寸实测播放进度和关闭。更新空闲本机预览，管理配置版本和关联数量未变，确认两端访问限制。仅为预览 API 指定虚拟机提供的 DNS，未改宿主网络。未带凭据的 TMDB 请求复测连续三次返回 401。

T-FNOS-15 · `python3.12 -B .ai/agent.py verify --run development T-FNOS-15` 通过，API 1802 项、生产构建、浏览器 121 项及 Compose。另运行 `apps/api/.venv/bin/python -B -m pytest -q -p no:cacheprovider apps/api/tests/test_fnos_skill*.py` 通过 109 项，排除暂停草稿后副本通过 157 项针对性测试。`apps/api/.venv/bin/python -B deploy/check.py` 13 项、`git diff --check` 和 `python3.12 -B .ai/agent.py check` 通过。在 `docker run --rm -i --network none --read-only` 内用模拟授权、模型和 HTTP 网盘响应逐盘验证选目录、自动整理、复制复查及断开。核对模拟页面桌面和手机截图。确认任务为空后以 `docker compose up -d --no-build --pull never --wait --no-deps api web` 更新本机试用，原配置版本与已有授权记录数未变。管理入口 200，未登录管理接口 401，家人端管理入口与接口 404。

T-FNOS-14 · `python3.12 -B .ai/agent.py verify --run development T-FNOS-14` 全部通过，API 1693 项、前端构建、浏览器 118 项及 Compose。另运行 `apps/api/.venv/bin/python -B deploy/check.py`、`git diff --check` 和 `python3.12 -B .ai/agent.py check` 通过。工作树及排除暂停草稿后的构建副本各通过 163 项针对性测试。用生产镜像执行 `docker run --rm -i --network none --read-only`，模拟模型、PanSou 与三盘，验证换盘重搜、备选提示、预览不写和确认复制。空闲时用 `docker compose up -d --no-build --pull never --wait --no-deps api web` 更新本机试用，配置版本及授权记录数未变。服务健康，管理入口和未登录配置接口分别返回 200、401，家人端两个入口均为 404。

T-FNOS-13 · `python3.12 -B .ai/agent.py verify --run development T-FNOS-13` 通过，API 1612 项、前端构建、浏览器 111 项、Compose 全部通过。覆盖七种网盘组合、三种观看方式、多选清空、窄屏、旧版限制、冲突与家庭提示。修正首次家庭提示测试中英文间距差异后全量通过。另运行 `apps/api/.venv/bin/python -B deploy/check.py` 通过 13 项，剔除暂停草稿后执行 `python -B -m pytest -q -p no:cacheprovider tests/test_fnos_main.py tests/test_fnos_organize.py tests/test_fnos_official.py --tb=short` 通过 73 项。无网络无宿主挂载的 Docker 镜像通过 21 种偏好读写与重启恢复检查。本机隔离实例更新前后无任务、配置版本与授权记录数一致，网页、API 和 PanSou 健康。管理页返回 200，未登录请求配置返回 401，家人端管理路径返回 404。`git diff --check` 与 `python3.12 -B .ai/agent.py check` 均通过。

T-FNOS-12 · `python3.12 -B .ai/agent.py verify --run development T-FNOS-12` 最终通过，API 1610 项，前端构建完成，浏览器 108 项，Compose 冒烟通过。首轮初始化次序错误已修正，开发热更新期间的投屏用例在稳定源码下复测通过。另运行 `apps/api/.venv/bin/python -B deploy/check.py` 通过 13 项，`git diff --check`、`python3.12 -B .ai/agent.py check` 通过。已核对电脑和窄屏实际海报与画质选择。在无网络、无宿主挂载的一次性容器用固定响应验证主源未命中后补搜、确认降级、切换播放器、仅飞牛模式写副本及 movie.nfo。配套 PanSou 容器健康，官方 CLI 和同版本 Skill 文件存在，家庭入口隔离正常。未用私有片名外搜，未触发真实转存、扫描或播放。

T-FNOS-10 · P4 实机只读检查。先在飞牛自带百度应用核对容量和文件列表。用户完成管理配对及官方授权后，使用影视墙「重新检查」读取百度授权和容量，查看根目录，进入一个目录再返回，确认列表一致。发现网页把免费额度当成剩余空间，已按原始字节计算差值。隔离测试机执行 `docker compose up --wait -d --build --pull never --no-deps web` 仅重建网页，核对 API 容器不变。重新打开管理页后仍可查到授权，复测容量差值与列表一致。`docker compose exec -T api` 只读核对已配对、已保存连接和 CLI 临时目录清空。未读取文件内容，未写入网盘或改变 NAS 配置。

T-FNOS-10 · 修正容量展示后再次执行 `CINEMA_TEST_PORT=29571 python3.12 -B .ai/agent.py verify --run development T-FNOS-10` 四项通过，包括 1504 项 API、生产构建、100 项浏览器和 Compose 冒烟。覆盖免费额度与剩余量不同、满额、缺值及超额。原有 HLS 包有体积提示。`git diff --check` 和 `python3.12 -B .ai/agent.py check` 通过。临时管理入口仅监听测试机回环地址。

T-FNOS-10 · `apps/api/.venv/bin/python -B -m pytest -p no:cacheprovider -q apps/api/tests/test_fnos_{official,main}.py --tb=short` 共 24 项通过。`CINEMA_TEST_PORT=29589 npm --prefix apps/web run test:e2e -- fnos-official.spec.ts fnos-integration.spec.ts fnos-search.spec.ts --reporter=list --timeout=12000` 共 14 项通过。`apps/api/.venv/bin/python -B deploy/check.py` 12 项通过。覆盖取消、过期、重启、授权失败、续签、独立设置版本、隐藏敏感数据、手机浏览及部署隔离。

T-FNOS-10 · 隔离 Docker 使用基础、PanSou、CLI 及本地已校验发行包的临时构建配置执行 `docker compose up -d --build --pull never --wait`。Linux ARM64 容器中运行官方 v0.9.0，CLI 只在飞牛 API 中启用。实测官方 CLI 生成指定实机的同源授权链接、验证参数和取消待授权，访问实机公开登录页返回 HTTPS 200。隔离容器自定义网络 DNS 异常，临时使用正常网络解析且通过 TLS 校验的主机映射，不改变 NAS 配置。未把链接、地址、用户身份或凭据写进仓库。

T-FNOS-09 · `CINEMA_TEST_PORT=29561 python3.12 -B .ai/agent.py verify --run development T-FNOS-09` 四项通过，包含 1487 项 API 测试、前端生产构建、94 项浏览器回归和 Docker Compose 冒烟。原有 HLS 包仍有体积提示。`apps/api/.venv/bin/python -B deploy/check.py` 11 项通过，`python3.12 -B -m unittest deploy.test_fnos_cli_check` 4 项通过。`git diff --check` 和 `python3.12 -B .ai/agent.py check` 通过。

T-FNOS-09 · 在本机隔离 Docker 环境导入已校验摘要的 PanSou 官方镜像，执行 `docker compose -f deploy/compose.fnos.yaml -f deploy/compose.fnos-pansou.yaml up -d --build --pull never --wait`。Web、API 和 PanSou 均健康。API 向配套服务发起健康检查成功。使用本地独立浏览器核对证书指纹、配对和手机首次设置，确认配套搜索默认关闭、家庭入口拒绝管理请求。未提交真实凭据或搜索片名。临时项目、卷及配对密钥已清理，测试虚拟机已关闭。

T-FNOS-09 · 在授权的实机浏览器会话中核对远程挂载、百度应用的文件及传输入口、飞牛影视网页版 V0.9.9 和服务 V0.8.46。核对电影和单集详情与播放地址的条目标识一致。进入播放器时触发自动播放，退出后可能保留短暂观看记录。未安装软件、改动配置、发起转存或全库扫描。

T-FNOS-08 · `CINEMA_TEST_PORT=29561 python3.12 -B .ai/agent.py verify --run development T-FNOS-08` 四项通过，包括 1469 项 API 测试、前端生产构建、89 项浏览器测试和 Compose 冒烟。原有 HLS 包仍有体积提示。使用隔离 Docker 工具环境重新运行 `apps/api/.venv/bin/python -B deploy/check.py` 10 项通过，`python3.12 -B .ai/agent.py check` 和 `git diff --check` 通过，临时虚拟机已关闭。

T-FNOS-08 · `apps/api/.venv/bin/python -B -m pytest -q apps/api/tests/test_fnos_{advisor,sites,sources,discovery,jobs,pipeline}.py --tb=short` 145 项通过。覆盖管理员会话与设置版本、试搜与启用、公开站点限制、AI 失败回退、过期与跨来源去重。115、夸克和百度分别用模拟 HTTP 响应验证由备用来源找到分享、管理员核对、单次写入、目标目录确认和片库确认。

T-FNOS-08 · 用 `SAMPLE_TITLES` 七个虚构条目分别构造正常、错季、预告、失效、年份冲突、无结果与无清单输入，直接比较 `fnos_discovery.find` 在仅模拟主源和另有匹配备用源时的前三条候选。按完整目标文件名核对，单源命中 1 项，补搜后命中 7 项，额外 6 项，补搜后误匹配 0 项。样片由测试指定返回，不能推算实际覆盖率。

T-FNOS-08 · 两次隔离运行 `docker compose -f deploy/compose.fnos.yaml up -d --build --wait`。Chrome 中管理员试搜并启用模拟插件，手机端订阅《第七个秋天》，主源仅返回预告，备用源找到一条模拟夸克分享。确认转存、关闭页面并运行 `docker compose -f deploy/compose.fnos.yaml restart api` 后，家庭端收到入库提醒，两次各只有一张回执。管理接口在家庭端不可见。已清理本任务临时容器、卷与密钥。

T-FNOS-07 · `CINEMA_TEST_PORT=29561 python3.12 -B .ai/agent.py verify --run development T-FNOS-07` 四项通过，包括 1373 项 API 测试、前端生产构建、85 项浏览器测试和 Compose 冒烟。原有 HLS 仍有包体积提示。`apps/api/.venv/bin/python -B deploy/check.py` 10 项、`python3.12 -B .ai/agent.py check` 与 `git diff --check` 均通过。

T-FNOS-07 · `apps/api/.venv/bin/python -B -m pytest -q apps/api/tests/test_fnos_{bundles,bundle_drive,bundle_pipeline,extract}.py --tb=short` 145 项通过。三家网盘协议均使用模拟 HTTP 响应，覆盖失去确认、异步清理、跨会话、原有文件、外来文件、同名替换、停止后重新订阅、进程重建及飞牛只读核对。

T-FNOS-07 · 在隔离空卷两次运行 `docker compose -f deploy/compose.fnos.yaml up -d --build --wait`。Chrome 手机界面追剧及点选两部电影，管理员对三个模拟网盘分别确认一份 4 文件合集。整包转存和移动期间关闭页面，执行 `docker compose -f deploy/compose.fnos.yaml restart api`。每轮均保留 3 个目标、清理 9 个临时文件，数据库 3 张独立回执，家庭界面收到 3 项入库提醒。第 2 季第 14 集仍待播。测试容器、卷和临时密钥均已清理，已关闭隔离虚拟机。

T-FNOS-06 · `CINEMA_TEST_PORT=29561 python3.12 -B .ai/agent.py verify --run development T-FNOS-06` 四项通过，包括 1228 项 API 测试、前端生产构建、81 项浏览器测试与 Compose 冒烟。原有 HLS 仍有包体积提示。另运行 `python3.12 -B .ai/agent.py check` 和 `git diff --check` 通过。

T-FNOS-06 · `apps/api/.venv/bin/python -B -m pytest -q apps/api/tests/test_fnos_{schedule,follows,tracking,jobs,sources}.py` 107 项通过，覆盖选集、跨季、延期和撤集、去重、容量、断网、同时订阅、取消、身份隔离、PanSou 结果复用与逐集筛选。另运行 `apps/api/.venv/bin/python -B deploy/check.py` 10 项通过。

T-FNOS-06 · 两次使用隔离空卷运行 `docker compose -f deploy/compose.fnos.yaml up -d --build --wait`，Chrome 从家庭入口对《回声航线》订阅第 2 季、跨季指定 2 集及全集，先跳过已有 25 集，只补第 2 季第 13 集。管理员模拟更新第 14 集及第 3 季第 1 集，仅全集包含新季。关闭所有页面后执行 `docker compose -f deploy/compose.fnos.yaml restart api`，手机与电脑均可见 3 项入库和 14/14、2/2、28/28 进度，打开新季模拟详情，数据库每集只有一张回执。停止全集后另两条保留。已清理临时容器、测试卷和临时凭据。

T-FNOS-05 · `CINEMA_TEST_PORT=29561 python3.12 -B .ai/agent.py verify --run development T-FNOS-05` 四项通过，含 1164 项 API 测试、前端生产构建、77 项浏览器测试及 Compose 冒烟。原有 HLS 仍有包体积提示。验证后的外层日志汇总命令使用了 zsh 只读变量，已直接核对验证日志和工作流记录。`apps/api/.venv/bin/python -B deploy/check.py` 10 项通过。`python3.12 -B .ai/agent.py check` 和 `git diff --check` 通过。

T-FNOS-05 · `apps/api/.venv/bin/python -B -m pytest -q apps/api/tests/test_fnos_acquire.py apps/api/tests/test_fnos_pipeline.py` 26 项通过。通过模拟 HTTP 服务验证 TMDB、PanSou、三家网盘和飞牛兼容接口。正常响应与丢失写入响应均只发起一次保存，跨进程状态按 SQLite 记录恢复。覆盖过期、换库、取消、目标冲突和权限隔离。

另在隔离 Docker 环境运行 `docker compose -f deploy/compose.fnos.yaml up -d --build --wait`，用 Chrome 手机尺寸订阅《回声航线》第 2 季第 13 集。管理员核对 115 模拟合集，5 项中只提供 2 个符合季集的版本，确认 4K 后关闭所有页面，执行 `docker compose -f deploy/compose.fnos.yaml restart api`。独立家庭会话看到收录提醒和对应详情，数据库仅 1 张回执。已清理临时容器、测试卷和密钥。

T-FNOS-04 · `CINEMA_TEST_PORT=29561 python3.12 -B .ai/agent.py verify --run development T-FNOS-04` 四项通过。1029 项 API 测试、生产构建、73 项浏览器测试、Compose 冒烟全部通过。原 HLS 包仍有体积提示。`apps/api/.venv/bin/python -B deploy/check.py` 十项通过。`python3.12 -B .ai/agent.py check` 与 `git diff --check` 通过。

隔离执行 `docker compose -f deploy/compose.fnos.yaml up -d --build --wait`，两台 Chrome 会话同时点同一部影片得到 202 和 200，共用一个目标。关闭页面执行 `docker compose -f deploy/compose.fnos.yaml restart api` 后自动恢复。用本地 HTTP 模拟 PanSou 排除过期和错误年份的分享，核对管理员确认、家庭权限、取消订阅和手机预览。另在手动候选模拟提交后再次重启，收录前后同一回执仅一份。临时服务、测试卷与专用凭据已清理。

T-FNOS-03 · `CINEMA_TEST_PORT=29561 python3.12 -B .ai/agent.py verify --run development T-FNOS-03` 四项通过，含 986 项 API 测试、Web 生产构建、68 项浏览器测试和 Compose 冒烟。原 HLS 包仍有体积提示。`apps/api/.venv/bin/python -B deploy/check.py` 十项通过。`git diff --check` 和 `python3.12 -B .ai/agent.py check` 通过。

使用 `docker compose -f deploy/compose.fnos.yaml up -d --build --wait` 在隔离引擎上完成全新部署和保留配置重建，数据库与密钥副本恢复另由 API 测试覆盖。Chrome 实测双端 HTTPS 指纹、配对、管理隔离、切库、家人访问撤销、模拟补集、失效回退。另在本机以生产前端和真实 API 配合 TMDB 上游测试数据验证错误令牌纠正、周榜、搜索及逐集详情。测试容器、专用卷和临时密钥已清理。

T-FNOS-02 · `CINEMA_TEST_PORT=29561 python3.12 -B .ai/agent.py verify --run development T-FNOS-02` 四项通过，含 981 项 API 测试、Web 生产构建、65 项浏览器测试与 Compose 冒烟。原 HLS 包仍有体积提示。`apps/api/.venv/bin/python -B deploy/check.py` 八项通过。`python3.12 -B .ai/agent.py check`、`git diff --check` 通过。

另用 `docker compose -f deploy/compose.fnos-demo.yaml up --build --wait -d` 在两个临时项目验证全新空卷。Chrome 通过 Web 代理完成首次配对、拒绝匿名查询、七种场景的查库和回退。390 像素触摸、1280 像素鼠标及 1920 像素键盘模拟均可打开指定剧集预览并返回。测试后已移除临时容器及测试卷。

T-MEDIA-11 于 2026-12-26 进入 P5。`CINEMA_TEST_PORT=28531 python3.12 -B .ai/agent.py verify --run development T-MEDIA-11` 通过，含 966 项 API 测试、生产构建、62 项 Chrome 测试及 Compose 冒烟。仍有 hls 包体积提示。`apps/api/.venv/bin/python -B deploy/check.py` 七项通过。`python3.12 -B .ai/agent.py check` 与 `git diff --check` 通过。使用 `sh deploy/package.sh linux/arm64` 指定新目录制包，文件清单和压缩包校验通过。

隔离的 Linux ARM64 Compose 使用真实 OpenList v4.2.10 与模拟夸克服务及合成视频。首次构建遗漏新模块，补入 Docker 构建白名单。首次快捷播放曾停在列表，调整浏览器历史更新时机，专项测试连跑三次通过。复验全新安装、网页本机登录、打开中文目录和播放成功。重启恢复及同账号再次扫码只有一个 Quark 挂载。独立家庭账号不能进管理接口，只列出已选目录的视频。关闭自动跳转后整片返回 200、三种 Range 请求返回 206，逐字节匹配，未返回 Location 或登录凭据。

T-01 的 `python3.12 .ai/agent.py doctor` 和 `python3.12 .ai/agent.py check` 均已通过。在仅含共享文件的临时目录执行 `python3.12 .ai/agent.py sync --offline` 后，再次检查通过。使用 `git check-ignore --no-index` 验证了 25 个隐私路径样例。

T-02 于 2026-12-26 完成 P5 交接。`python3.12 .ai/agent.py verify --run development T-02` 的四项检查全部通过。包括 15 个 API 测试、TypeScript 与 Vite 生产构建、2 个 Chrome 浏览器测试和 Compose 联调。

浏览器分别使用桌面与手机尺寸，检查了取消删除、独立浏览器读取、保存中断和重试。Compose 测试用单独的项目名和空卷创建两间房、改名并删除其一，重建容器后确认剩余房间和编号不变。仅用 Git 允许的文件再次构建镜像成功。另验证 18 个隐私路径均被忽略。

T-MEDIA-01 于 2026-12-26 在 P5 交接。`python3.12 .ai/agent.py verify --run development T-MEDIA-01` 通过 25 项 API 测试、TypeScript 与 Vite 构建、6 项 Chrome 场景和 Compose 联调。测试使用模拟上游，覆盖周榜转换、缓存、异常回退、重试、示例隔离、想看保存与标签页同步、窄屏搜索、键盘操作和房间管理。`git diff --check` 与 `docker compose config --quiet` 通过。容器重建前后均验证入口与无配置响应。另用 Chrome 打开生产镜像的影视墙，在 320 至 1920 像素的五种宽度操作筛选，图片正常解码，未出现页面错误。

T-MEDIA-02 于 2026-12-26 完成 P5 交接。`python3.12 .ai/agent.py verify --run development T-MEDIA-02` 通过 67 项 API 测试、TypeScript 与 Vite 构建、10 项 Chrome 用例和 Compose 重建。`git diff --check` 通过。使用隔离的 Jellyfin 12.4.0 服务、合成视频和测试元数据，分别在指定及省略用户 ID 时验证电影与两集电视剧、HEAD 与 GET 字节范围请求。另通过容器版 Web 实播电影和第 2 集并跳播。库内命中未调用搜索服务，缺片时模拟 CMS 和 PanSou 各收到一次请求，浏览器可播放合成 HLS，并显示 115 测试分享和提取码。已清理隔离实例与临时密钥。

T-MEDIA-03 于 2026-12-26 完成 P5 交接。`python3.12 .ai/agent.py verify --run development T-MEDIA-03` 通过 180 项 API 测试、TypeScript 和 Vite 构建、15 项 Chrome 场景以及 Compose 构建与重建。修复前端镜像漏打包和开发代理改写 Host 的问题，增加开发与生产入口的同源校验回归测试。另用 TestClient 和 MockTransport 从模拟 PanSou 结果走完三家适配器、查询回执与重启后重复点击，每家只有一次模拟保存请求。`git diff --check` 通过。

T-MEDIA-04 于 2026-12-26 在 P5 交接。`python3.12 .ai/agent.py verify --run development T-MEDIA-04` 通过 313 项 API 测试、TypeScript 与 Vite 生产构建、20 项 Chrome 测试、Compose 构建及重建。`git diff --check` 通过。使用独立项目、随机端口和空卷，设置 `COMPOSE_PROFILES=jellyfin,openlist`，执行 `docker compose config --quiet` 及 `docker compose up -d --wait --no-build`，确认四个服务可用、初始化容器成功退出、API 可写且 Jellyfin 可读共享目录。

使用模拟的 PanSou 与转存响应联调隔离的 Jellyfin 12.4.0。电影与两集剧集均完成挂载、自动建库、刷新和播放检查。HEAD 返回 200，非零起点 Range 返回 206 且内容与合成样片一致。Chrome 在桌面及手机尺寸实播正片和第二集并跳播，API 重启后重新打开仍可直放。另用 OpenList 4.2.10 本机存储模拟百度文件延迟出现，核对挂载、扫描、入库和分段播放。已清理测试容器、临时卷与测试凭据。

T-MEDIA-05 于 2026-12-26 在 P5 交接。`python3.12 .ai/agent.py verify --run development T-MEDIA-05` 通过 376 项 API 测试、TypeScript 与 Vite 构建、24 项 Chrome 用例和 Compose 构建与重建。覆盖配对隔离与失效、拒绝未授权访问、遥控器选集、浏览器自动播放受限、手机投送、停止与断开。`git diff --check` 通过。

另用 `docker compose --profile cinema-lan up -d --build --wait` 对应的隔离部署验证两个独立浏览器会话。Jellyfin 12.4.0 合成视频在约 23 秒交接，跳播返回 206，手机断开退出后电视继续播放。模拟 CMS 返回 HLS 地址，电视独立请求并播放测试分段。检查了 320 至 1440 像素下的导航布局。临时服务和凭据已清理。

T-MEDIA-06 于 2026-12-26 完成 P5 交接。移走本机验证脚本产生的 Python 缓存后，`python3.12 .ai/agent.py verify --run development T-MEDIA-06` 通过 471 项 API 测试、TypeScript 与 Vite 构建、31 项 Chrome 场景及 Compose 构建与重建。`git diff --check` 通过。

使用 `COMPOSE_PROFILES=dlna` 和独立网桥执行 `docker compose up -d --build --wait`。模拟电视经 SSDP 发现并接收 SOAP 指令，验证从第 2 秒接续、暂停、跳至 12 秒、继续、停止与断开。修复连续操作时状态查询占用指令额度的问题。未登录的接收器可用临时单片地址请求 HEAD 和 Range，分段返回 206，登录页外的影院请求返回 401，停止后的原地址返回 404。Chrome 模拟 WebKit 选屏手势、无线状态与失败回退。已清理模拟设备、临时服务、卷与测试密码。

T-MEDIA-07P 仅更新任务、决策和进度文档。`git diff --check`、`python3.12 -B .ai/agent.py check` 及本地文档链接、阶段编号和表格结构检查通过。未运行应用测试、部署服务或使用真实账号。

T-MEDIA-07 于 2026-12-26 在 P5 交接。首次浏览器验证遇到其他工作树占用端口，切换独立端口后发现窄屏搜索框和一次手机投送检查失败。修正布局并在源码稳定后运行 `CINEMA_TEST_PORT=28531 python3.12 -B .ai/agent.py verify --run development T-MEDIA-07`，524 项 API 测试、生产构建、36 项 Chrome 测试及 Compose 重建通过。既有播放器分包体积提示仍在。另通过 `git diff --check`、两个安装脚本的 `sh -n` 及 `apps/api/.venv/bin/python -B deploy/check.py` 的 4 项检查。

使用 `sh deploy/package.sh linux/arm64 workspace/cinema-linux-arm64` 制包，核对文件校验和和 ZIP 完整性。用隔离环境实际执行 `sh install.sh`，通过 HTTPS 核对证书、首次配对、内置 Jellyfin 建库、Chrome 播放合成影片、Range 206、家庭页面隔离和重建后重新登录。更新为最终包后复测通过。已验证随附 OpenList 首次设置页、临时本地存储的 WebDAV 测试与保存、退出后管理入口拒绝访问。已停止临时服务并清理测试卷与临时密码。

T-MEDIA-08 于 2026-12-26 进入 P5。运行 `CINEMA_TEST_PORT=28531 python3.12 -B .ai/agent.py verify --run development T-MEDIA-08`，671 项 API 测试、前端构建、46 项浏览器测试和 Compose 冒烟检查通过。构建仍提示 hls 分包体积。默认命令路径缺少 Docker，切换至隔离 Docker 环境后 `apps/api/.venv/bin/python -B deploy/check.py` 4 项通过。`git diff --check` 通过。

另用 `sh deploy/package.sh --build` 和 `docker compose up -d --wait --pull never` 检查 Linux ARM64 隔离部署。OpenList 4.2.10 使用本地合成视频和只读账号，验证三家入口映射、HEAD 和 Range 206。Chrome 通过 HTTPS 登录和选择中文目录，确认家庭入口看不到同级目录，手机电脑共用页面与电视页均能播放。重建 API 和网页容器后复测通过。另用 `sh deploy/package.sh linux/arm64` 加独立输出目录制包，SHA256SUMS 和 ZIP 完整性校验通过。已清理隔离测试服务、卷与临时账号。未将测试包提交到 Git。

T-MEDIA-09 于 2026-12-26 进入 P5。首轮验证期间调整了整盘共享提示，原验证记录失效。最终运行 `CINEMA_TEST_PORT=28531 python3.12 -B .ai/agent.py verify --run development T-MEDIA-09`，757 项 API 测试、前端构建、53 项浏览器测试和 Compose 冒烟检查通过。构建仍有 hls 分包体积提示。`apps/api/.venv/bin/python -B deploy/check.py` 5 项、`git diff --check` 和 `python3.12 -B .ai/agent.py check` 通过。

使用 `sh deploy/package.sh --build` 与 `docker compose up -d --wait --pull never`，在 Linux ARM64 隔离网络以本地模拟百度接口配合真实 OpenList 4.2.10、独立授权服务和 Chrome 验证。全新安装自动初始化。已有实例要求原账号，未覆盖原存储。模拟首个令牌失效触发真实驱动续期。选中文子目录后，管理页与手机宽度家庭页播放合成 MP4，返回 206，同级目录不可见。三个网页入口访问内部续期均返回 404。重启服务后恢复连接和播放。

使用 `sh deploy/package.sh linux/arm64 <临时输出目录>` 制包，核对校验和、ZIP 完整性，并用 `sh install.sh` 实际安装。测试探针额外构造存储对象导致配对码变更，按正常启动流程复测认领和无域名时的原连接入口通过。独立服务使用测试配置启动，健康检查通过。测试项目和临时卷已清理。离线包在本机工作目录，未发布，不含服务域名和运营方凭据。

T-MEDIA-10 于 2026-12-26 进入 P5。`CINEMA_TEST_PORT=28531 python3.12 -B .ai/agent.py verify --run development T-MEDIA-10` 通过。899 项 API 测试、前端构建、59 项浏览器测试、Compose 冒烟均通过。仍有 hls 分包体积提示。`apps/api/.venv/bin/python -B deploy/check.py` 六项、`python3.12 -B .ai/agent.py check`、`git diff --check` 通过。

使用 `sh deploy/package.sh --build` 和 `docker compose up -d --wait --pull never` 验证 Linux ARM64 隔离部署。调整测试容器的证书路径和模拟服务的 HTTP 错误状态后，以全新项目复验。真实 OpenList 4.2.10 与模拟 115、夸克合作端点完成设备码、过期续期、两个独立挂载、中文目录读取和受限账号共享。Chrome 桌面与手机宽度播放合成 MP4 返回 206，未展示同级目录。三个网页端口的内部夸克续期路径均为 404。重启 API 和 OpenList 后恢复两个挂载和播放，没有重复创建。使用 `sh deploy/package.sh linux/arm64 <临时输出目录>` 制作无预设离线包，`shasum -a 256 -c SHA256SUMS`、`unzip -tq` 均通过，未发布。隔离测试容器和卷已清理。

## 当前问题

T-FNOS-19 · 无交付阻塞。保留已有前端分块体积提示。未接入真实第三方在线片源，未在手机和电视实机上验证。未操作实际 NAS、网盘或家庭影片。

T-FNOS-18 · 无交付阻塞。本机预览需要管理员登录。本次未使用真实 TMDB 密钥或家庭片源，预告受观看设备网络与平台嵌入限制，生产构建仍提示部分分块超过 500 kB。

T-FNOS-17 · 手机确认之后仍需实机验证。网页接口有会话失效、账号风控和版本兼容风险。未对真实网盘或 NAS 写入。保留已有构建分块体积提示。

T-FNOS-16 · 预览曾出现容器 DNS 失效及上游间歇超时，未用个人密钥验证周榜。未测试真实网盘、付费模型或公网 HLS。既有构建分块体积提示仍存在。

T-FNOS-15 · 未使用真实账号、付费模型或 NAS 文件。夸克使用实验性网页接口，百度和 115 需要有效开放平台应用。保留构建时既有的 HLS 分块体积提示。

T-FNOS-14 · 未向真实模型、网盘或 NAS 发送请求，未实测三家网关的条件复制能力。第三方 Skill 依赖外部助手及单独授权。前端构建仍提示原有分块体积偏大。

T-FNOS-13 · 客户端授权、网盘挂载、设备实际播放仍取决于安装版本和账号权限。本轮未连接真实 NAS 或网盘，生产构建保留原有 HLS 分块体积提示。

T-FNOS-12 · 公开来源需要管理员启用。本轮未转存或下载真实分享，不会将候选或本地整理完成视为飞牛已入库。Infuse 和网易爆米花只提供配置教程，实际能否直连取决于当前应用支持的网盘。

T-FNOS-10 · 实机只验收一个已授权环境的百度账号状态、容量、目录读取及返回。未实测跨页、授权到期、续签或撤销。未进行转存、下载、挂载、扫描或播放。

T-FNOS-09 · 尚未在实机核对兼容接口条目编号、实际分享保存、自动收录延迟和全链路跳转。挂载复用限于飞牛读取与播放，独立写入仍需授权。官方 CLI 本机未安装和授权，诊断仅通过合约测试。配套搜索只验证运行和健康状态，未验证外网检索。隔离虚拟机直拉镜像遇到 DNS 问题，实际安装还需 Docker 主机可访问上游仓库。

T-FNOS-08 · 未调用真实外站、个人 AI、网盘或飞牛实机。静态模板的识别范围和实际命中率有待用获准的样片验证。PanSou 仍由管理员自管，个人 AI 可选，使用前需自行提供兼容服务和密钥。

T-FNOS-07 · 三家网页接口、网盘额度、移出后的标识稳定性、回收站以及实际飞牛收录延迟待验。百度按路径提交。核对目录与写入之间仍有并发窗口，临时目录必须独占。仅在完整清单中选择一个视频，授权过期或清单变动可能需人工核对。

T-FNOS-06 · [智能追剧](../../deploy/fnos.md#智能追剧)验证限定模拟环境。没有连接真实 TMDB、PanSou、飞牛 NAS 或网盘，未验证真实收录或播放。按北京时间的播出日期判断，暂不订阅特别篇。真实转存仍需管理员逐项确认。

T-FNOS-05 · 未接入实际飞牛 NAS、实际 PanSou 或三家真实网盘。飞牛需挂载网盘目录并自行扫描。单文件获取使用另行授权的网页会话，需管理员逐项确认。未验证真实转存或播放，不能单选的合集继续寻找其他来源。

T-FNOS-04 · 未连接实际 PanSou、真实网盘或飞牛影视。外部分享只筛选并交给管理员核对，入库结果均为模拟。没有自动整季追剧、真实写入或真实播放。

T-FNOS-03 · 未使用真实 TMDB 凭据，未接入真实飞牛影视。NAS 文件管理器、电视客户端、实机查库、实际播放及自动入库尚未验证。请勿把固定模拟命中视为真实收藏。

T-FNOS-02 · 暂按模拟环境验收。没有连接真实飞牛、TMDB 或网盘，未验证真实账号可见性、客户端跳转、播放、实际收录耗时或自动写入。大屏使用浏览器模拟。

T-MEDIA-11 未接触真实夸克账号、真实扫码设备、会员限速与大文件，也未确认公开分发许可。网页接口和会话可能变化，本机代理占用 NAS 网络带宽。只读共享限制家庭入口，保存会话的 OpenList 可能访问整个账号。

T-MEDIA-10 尚未使用真实 115 应用、夸克合作授权服务、用户网盘或实体 NAS。令牌续期、下载限制、会员与大文件播放需实号确认。夸克的私有协议适配不代表已获得公共接入资格。没有许可及可用端点时保持关闭。

T-MEDIA-09 代码验证无阻塞。正式服务域名、百度获批应用、实号扫码与续期、真实文件播放和限额尚未验证。单进程授权服务上线前需核对代理信任范围和平台要求。

T-MEDIA-08 三家真实网盘、应用申请、真实设备扫码与续期、家庭网络速度、实体电视和 NAS 尚未验证。夸克直接扫码另记 T-MEDIA-08Q。播放按浏览器支持的原编码进行，未新增转码或跨设备投送。

没有阻塞。容器验收使用临时 Linux ARM64 环境，未覆盖 x86 主机、真实手机或生产部署。重新运行验收前需准备 Docker Compose、Chrome 和本地开发依赖。

T-MEDIA-02 已验证隔离实例直放。尚未连接实际家庭服务，TMDB、CMS 和 PanSou 使用测试响应。浏览器解码能力和在线源跨域配置会影响播放。转码和跨会话观看进度同步尚未接入。

T-MEDIA-03、T-MEDIA-04 未接入真实网盘账号。自动挂载仅对配置完成后、回执有可靠文件名且可识别的新转存生效。网盘权限、目录缓存和原文件编码需在家庭环境核对。

T-MEDIA-07 实体 NAS、amd64、真实手机和新手试用尚未验证。自动转存仍依赖已授权会话，网页只做格式检查。首次设置需能读取安装目录内的证书指纹和配对码。未接入真实第三方账号。

## 下一步

T-FNOS-19 · 可在[在线观影设置](../../deploy/fnos.md#在线观影)使用已获授权的兼容片源，实测移动端和电视端的多档 HLS、跨域播放与续播。

T-FNOS-18 · 试用时可从[首页](../../deploy/fnos.md#第一次打开影视墙)确认海报与预告体验，用有权使用的兼容在线片源验证手机、电视端的实际编码和换线效果。

T-FNOS-17 · 可按[连接说明](../../deploy/fnos-skills.md)逐盘核对真实手机确认、选择独立测试目录、用有权保存的单文件样本验证转存到达和播放器刷新。避免其他应用同时移动或写入该目录。

T-FNOS-16 · 可在管理页测试自己的 TMDB 凭据，再验证有权使用的 TVBox JSON 订阅与跨域播放，留意网络超时。网盘实测先选独立测试目录。T-FNOS-11 仍暂停。

T-FNOS-15 · 优先在单独的测试目录以自有小样本核对实际授权、目录结构、真实副本与播放器识别，随后评估定时运行。T-FNOS-11 继续暂停。

T-FNOS-14 · 试用优先找片和个人模型设置。接入实际网盘时先用专用目录和自有小样本，验证同盘复制、同名拒绝和播放器刷新。T-FNOS-11 维持暂停。

T-FNOS-13 · 收集新手对推荐理由和教程的反馈。后续可用自有测试片逐端确认播放器能看到共享目录并成功试播。T-FNOS-11 继续暂停。

T-FNOS-12 · 先收集家庭对首页、画质和播放器教程的试用反馈。仅在明确指定独立目录和有权使用的测试视频后，验证真实播放器的目录刷新与飞牛对 NFO 的识别。保留 T-FNOS-11 草稿暂停状态。

T-FNOS-10 · 保留本机隔离测试环境和加密授权。后续可用专门的测试账号验证多页目录、续签与撤销。停用时由设备持有人在飞牛撤销授权，再从本机管理页解除连接。

T-FNOS-09 · 优先由管理员用独立授权验证官方 CLI 的百度应用状态，明确保存到 NAS 与云内转存的区别，再以仅有目标片库访问权限的影视账号核对条目编号。任何实机下载或写入前确认专用目录、可用空间和授权。停用时先恢复原找片来源，再停止配套服务，保留持久卷和密钥。

T-FNOS-08 · 第八阶段优先验证真实飞牛版本、挂载与授权边界、家人从影视墙进入播放的路径和扫描延迟，继续简化 Docker 安装和网页向导。回退前停用联网找片、核对未完成的转存，保留数据库卷和独立密钥。

T-FNOS-07 后续用专用测试账号和可丢弃的授权样片复核三家网盘，确认各操作的返回字段和清理范围，再核验飞牛扫描与播放。回退前停止服务并核对各任务的临时目录，保留专用数据库卷和配套密钥。

T-FNOS-06 后续用已授权的真实样片核验播出日、分季编号、缺集筛选、网盘转存和飞牛扫描至入库的耗时。回退前保留飞牛专用数据库与配套设置密钥，核对未完成的转存。

T-FNOS-05 后续使用本人有权保存的测试影片，分别验收三家网盘的真实授权、目录变化、飞牛扫描耗时、手机与电视播放。切回模拟前核对未完成的真实保存，回退或停机时保留专属数据库卷及配套设置密钥。

T-MEDIA-11 在获准的环境中用本人账号和自有影片核验登录、过期重连、大文件与电视播放。关闭本机扫码可设置 `CINEMA_QUARK_LOCAL=0` 后按原项目重建 API，保留数据卷。撤销旧登录及停止共享需分别操作。

T-MEDIA-10 优先用已获准的 115 应用验证真实扫码、读取及续期。T-MEDIA-08Q 由运营方确认书面许可、安全评估、签名密钥保管及合作协议后，核对设备授权返回值和真正的 QuarkOpen 播放。需回退时移除安装预设和夸克私有模板，保留数据卷与密钥，原私有夸克续期依赖配套配置。

T-MEDIA-09 由发布者按部署说明核准百度应用、配置密钥和 HTTPS 代理，实号验证后预置域名制包。回退可移除预设服务地址并保留原账号、数据卷和加密密钥，旧授权续期需恢复原服务。

T-MEDIA-08 优先用自有应用和专用测试目录逐盘检查扫码、过期、重授权与大文件跳播。T-MEDIA-08Q 核实夸克可用的授权途径。回退时在设置中逐盘停止共享，保留原数据卷，按需在 OpenList 和网盘端撤销授权。

下一阶段先设计本地登录和用户权限，再接入 Home Assistant 验证一盏灯。回退应用时保留数据库卷，使用兼容版本恢复服务。

影视模块下一步按 README 配置本机服务，核实家庭片库外部编号、授权在线源和网盘结果，再评估原文件不兼容时的转码需求。

T-MEDIA-03 后续在本机使用授权的小型测试分享和空目标目录逐盘检查，核对实际文件、目录、重复点击和登录失效提示。停用时清空对应网盘的登录配置并重建 API。

T-MEDIA-04 后续按 README 配置只读 WebDAV 和 Jellyfin，逐盘验证同一接收目录的可见性、片库权限、实际视频兼容性和入库速度。

T-MEDIA-05 后续使用实体手机和电视复测局域网登录、遥控器按键与目标片源编码。网页投送要求电视浏览器保持打开。

T-MEDIA-06 后续在真实家庭网络验证 SSDP 组播、目标电视支持的编码与跳播行为，再用 iPhone Safari 和兼容接收端核对 AirPlay 系统选屏及播放。

T-MEDIA-07 后续在实体 NAS 和 amd64 上验证安装、首次访问与资源占用。下一阶段覆盖独立片名搜索、网盘已有文件浏览、逐盘授权与恢复，再补齐桌面安装程序。回退时保留配套的数据库卷、独立密钥和证书，原根 Compose 可继续独立运行。
