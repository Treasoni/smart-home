# 当前开发进度

## 进行中

T-HOME-02 · Codex，development P4 审查验收。独立分支 `feat/home-device-onboarding` 从 `dd3d2fb` 继承第一阶段文档，完成[跨品牌添加设备](../home.md#从添加设备接入)、HA 可选能力检查、项目直达和授权返回复检、按来源与稳定标识核对、批量分房及[随装、已有、跳过](../../deploy/home-offline.md#选择-ha-安装方式)。现有房间、3D 关联、权限与灯控沿用原链路。未推送、发布、部署或代替持有人操作现场授权。

- 本地合并使用 `git merge --ff-only feat/home-device-onboarding`，包含第一阶段离线安装和认领，未纳入独立的 PWA 分支。合并前在临时副本核实全部 48 个改动文件，核对验证指纹、快进条件和原主分支两份未提交文档的保留方式。实机联测继续暂停。

- `python3.12 -B .ai/agent.py verify --run development T-HOME-02` 最终同轮四项通过。API 2664 项通过，宿主没有 FFmpeg 跳过 1 项，另在禁用外网的隔离影视镜像执行 `python -B -m pytest -p no:cacheprovider -q /tmp/check/test_fnos_playback.py`，两项通过。Web 构建、Chrome 359 项和 Compose 的源码、HTTPS、重建、权限与影视墙演练通过。初次全量检查因 Docker 共享目录限制中断，改用专用的临时挂载目录和独立端口复验。
- `apps/api/.venv/bin/python -B tests/ha_compatibility.py --xiaomi-archive "$XIAOMI_ARCHIVE"` 及 `--browser`、`--marketplace`、`--mainland`、`--marketplace --mainland` 各路径已验证。2026.12.4 使用官方容器，另在同一 Python 环境分别加载 2026.12.3、2026.10.4 对应 Core 和前端。两版 12 月 HA 从未安装走通真实集市、小米 v0.5.0、原页配置、模拟授权与选户、三台模拟设备归属及分房。另以 `apps/api/.venv/bin/python -B workspace/T-HOME-02/large_inventory.py` 复核六批 1,200 台设备的拒绝、重试与重开，脚本仅本机保留。
- `apps/api/.venv/bin/python -B tests/bundled_ha_smoke.py` 与 `apps/api/.venv/bin/python -B tests/offline_smoke.py --with-ha` 使用独立容器、签名、卷和测试镜像。三次新装、首次认领、保留独立实例、换址、重启、备份重建与换卷恢复通过。低内存测试机曾并行启动多套 HA 导致临时实例被内核回收，已串行重测。`git diff --check` 与改动文档的本地链接和锚点检查通过。额外运行 `apps/api/.venv/bin/python -B deploy/check.py`，影视墙的一条旧静态断言在原基线也失败，已登记[遗留问题](issues.md#待验证)。
- [隔离结果与现场记录](ha-compatibility.md)分开登记。现场只进行未登录的版本握手。持有人确认 Android 能访问回调主机和专用 HA 2026.12.3，已自行安装小米集成。按要求暂停现场联测，未核实真实账号回跳、选户、米家设备数量、多品牌实灯、物理断网、NAS 和新手试用。恢复时从原 HA 配置状态继续。

T-DIST-18 · development P5 本地开发交接完成，负责人 Codex。面向首次交付的双产品合装。新增[安装包和升级服务](../../deploy/updates.md)、[签名通道](../../deploy/update-publishing.md)、管理员「系统更新」、维护模式、四卷校验与独立卷恢复。现网根配置、旧安装流程和正式仓库未改。按[18 项验收记录](../../deploy/update-acceptance.md)继续阶段六。

- `python3.12 .ai/agent.py verify --run development T-DIST-18` 最终同轮四项通过。后端和部署 2037 项通过，宿主机没有 FFmpeg 跳过 1 项。使用刚构建的隔离影视镜像运行 `python -m pytest -p no:cacheprovider -q /tmp/check/test_fnos_playback.py`，包含跳过项在内的 2 项通过。前端构建通过，仍有大分块提示。Chrome 280 项通过。源码 Compose、可选 HTTPS、权限及重建持久化均通过。首次完整验证暴露开发构建白名单遗漏，已补齐两份 `.dockerignore`，以独立共享测试目录复验 `python3.12 -B tests/compose_smoke.py` 并重跑全套。
- `apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_update*.py deploy/test_media_guard.py` 155 项通过。`apps/api/.venv/bin/python tests/upgrade_smoke.py` 与 `--browser` 模式分别通过。三个本地 ARM64 镜像、测试签名、回环端口和独立卷，覆盖未设置影院、单独换中枢、故障影院换卷回退、跨版双升、单独换影院、重新导入原配置。Chrome 四次均只提交一次，维护约 18 秒，恢复约 32 秒。`--interrupt` 模式强制重启独立升级容器，原任务恢复正常，重试成功后新增的房间跨重启保留。
- 补验使用本机临时 Registry 3、ORAS 1.3.0 和空白双架构清单，验证签名制品写入与设备读回、摘要拉取和离线镜像 ID。临时测试脚本与脱敏结果保存在本地忽略目录 `workspace/T-DIST-18/`。配置检查、`git diff --check`、88 个本地链接路径和 8 段 Shell 语法检查通过。
- 未正式发版、未迁移旧用户。独立仓库已由 T-DIST-19 验证。下一步使用实际安装文件在拟交付的 NAS、AMD64 和 ARM64 独立设备上分别预装和自装，补测手机、实际断电、家庭外部授权和弱网。没有这些条件前不标记实机交付通过。

T-DIST-19 · 2026-12-30 · Codex 完成 release P3，补充 T-DIST-18 第 6.3 项。仅写入公开测试仓库 [zhqnboutlook/smart-home-test](https://hub.docker.com/r/zhqnboutlook/smart-home-test/tags)。正式仓库的 6 个标签和摘要经前后比对完全相同，未创建正式更新通道，未更新现有安装文件或在用设备。

- 新增测试仓库精确匹配及跨仓库验签拒绝测试。运行 `python3.12 -B .ai/agent.py verify --run release T-DIST-19`，后端 2038 项通过，宿主机缺 FFmpeg 跳过 1 项。测试影视墙容器中用 `python -B -m pytest -p no:cacheprovider -q /tmp/check/test_fnos_playback.py` 补跑 2 项通过。前端构建、Chrome 280 项和 Compose 均通过。
- 演练脚本与报告位于本地忽略目录 `workspace/T-DIST-19/`。用 API 虚拟环境依次运行 `build.py`、`audit.py`、`plan.py`、`upload.py`、`live.py`、`public_download.py`、`snapshot.py after`、`report.py`。通过发布工具和 ORAS 1.3.0 逐版写入并匿名回读，核实 9 个镜像标签和 1 个签名通道。空目录下载了 6 份独立索引及其两种架构的内容，共核对 93 个对象的长度和 SHA-256。Hub 列表的总数曾滞后，逐项核对实际标签和 Registry 摘要。
- Colima Linux ARM64 隔离项目从 v0.0.1 首装，启动自动检查和成员拒绝访问通过。逐版主动检查，Chrome 每次只提交 1 次。v0.0.2 仅更换中枢，维护 19.33 秒。v0.0.3 影视墙健康检查失败，回退到 v0.0.2 并从备份恢复四卷，维护 34.72 秒。v0.0.4 仅更换影视墙，维护 21.09 秒。每次备份 471040 字节。登录、房间、证书、影视墙设置与观影入口均通过，重建升级服务后未降级。临时项目、临时登录已清理。
- 测试通道最终指向 v0.0.4，OCI 清单摘要为 `sha256:d51e714509a9536a8c73bf0da0dfad7e795fa2d9ea54e8f4a05aa19a82f03817`。测试密钥单独保存于项目外。仅测试镜像元数据变化和真实健康检查故障，未涉及数据库格式迁移。AMD64 为模拟运行，移动端为 Chrome 窄窗口。交付环境后续验收由 Codex 跟进 T-DIST-18。

T-DIST-13 · development P5 本地开发交接完成。阶段 1～6 代码由独立工作树 `feat/dockerhub-deploy` 基于 `d84156f` 开发，本次合入 `main`。该阶段仅面向全新合装，验收时使用本地测试镜像。未部署到既有设备或迁移旧数据。阶段 6 实机验收仍需家庭路由器、手机和独立目标机，接入测试环境后从下表对应平台继续。

- 合并前复核通过。开发工作树与完整验证的源码指纹一致，`python3.12 .ai/agent.py check`、`docker compose config --quiet`、`docker compose -f compose.dev.yaml config --quiet` 均通过。原根配置与 `compose.dev.yaml` 逐字节一致。补跑 `apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_auto_lan.py apps/api/tests/test_dockerhub.py apps/api/tests/test_box_home.py apps/api/tests/test_lan.py apps/api/tests/test_release_compose.py apps/api/tests/test_setup.py`，90 项全部通过。

- `python3.12 .ai/agent.py verify --run development T-DIST-13` 最终同一轮四项通过。包含后端及部署测试 1,824 项、网页构建、Chrome 浏览器测试 237 项、源码 Compose 中枢及可选 HTTPS 和独立影视墙回归。新工作树通过离线 preview、sync、check 补齐未跟踪的客户端配置。早期轮次因系统休眠超时及 Colima 无法挂载默认测试目录中断。复验用临时防休眠和 `SMART_HOME_TLS_TEST_ROOT` 指向独立、可挂载的临时目录。该目录与测试容器、网络、卷已清理。
- `git diff --check` 通过，检查 111 个新增文档本地链接目标及 33 段 Shell 示例语法。源码与最终验证记录的指纹一致。开发测试包只保存在本地忽略目录 `workspace/T-DIST-13/`，两个 ZIP 分别含对应架构的镜像归档、测试用 Compose、操作说明及校验值。已核对每个包的两个产品清单与构建摘要、架构、镜像标签、归档内容和 SHA-256。已在独立临时虚拟机中导入验证，未在其他物理机上验证。

- 根目录 `docker compose config --quiet` 与 `config --images` 核对通过，开发期仅使用 `smart-home:smoke` 与 `smart-cinema:smoke`，禁止拉取。原文件与 `compose.dev.yaml` 字节相同。原项目 `smart-home` 的 8080、8443 及 `room_data` 保持不动，旧盒子 `smart-box` 的端口与新装重叠，卷名不同。主机原有 Docker 环境中的自动化测试使用随机项目、回环端口和独立卷。下述独立虚拟机则按原始端口启动。
- `docker buildx build --load` 分架构构建两个产品。分别执行 `tests/auto_lan_smoke.py --rotate`、`--browser` 与 `tests/product_smoke.py`，覆盖首注竞争、未初始化拒绝影视认领、成员授权与撤权、旧会话隔离、重复启动、保留卷重建、房间与设备绑定、加密凭据可用性、旧卷隔离和单装重启。AMD64 使用临时文件和本地 `:tdist13-amd64` 标签，避免覆盖 ARM64 镜像。首次轮换检测暴露指纹格式化错误，修复后两架构的三个入口均已同步，原会话可用且容器 ID 和重启计数不变。
- Chrome 159.0.8154.113 通过回环 CONNECT 隧道分别访问模拟的 `192.168.1.100` 和 `192.168.1.120`。先对照临时卷证书，再操作实际证书警告页，未关闭浏览器证书校验。首次在中枢和影视设置页注册，换址后重新登录并验证两条影视链接、管理页和观看页。每个地址一次警告，容器 ID 与重启次数不变。用时包括页面交互，不能推算实际 DHCP 收敛耗时。
- 补充实验 `apps/api/.venv/bin/python workspace/network_change.py` 仅保留在本地。用两个隔离的 Docker 内网切换临时 TCP 转发器的真实地址，独立 Linux 容器用目标 IP 直接连接三个端口，不改写 HTTP Host。两侧均通过证书指纹、成员登录、影视页面和片单检查。换段后旧会话被拒，两个服务未重启。实验只切换测试网络，不代表路由器已实测。
- `apps/api/.venv/bin/python deploy/check.py` 9 项检查、离线 actionlint、生成示例 Docker Hub 根文件与双标签核对通过。旧版三份模板将镜像替换成本地构建，`tests/box_smoke.py --platform linux/arm64` 的单装、合装与模拟升级通过。未触发远程 Actions。

### T-DIST-13 离线包与 DHCP 补验

另建 Colima 0.10.3 临时 Linux ARM64 虚拟机，禁用主机目录共享和宿主机服务端口转发，使用 Docker 29.5.2 和 Compose v5.1.4。逐一核对两份 ZIP 和包内 SHA-256，确认无对应镜像、旧容器或卷。分别执行 `docker image load --input images.tar` 与 `docker compose up -d`，未改包内配置、API 或端口。ARM64 就绪用时 12 秒，AMD64 经 QEMU 模拟就绪用时 21 秒，后者在测试环境选择 Linux AMD64 平台。两份包均使用 8443、18621、18622。

- 在虚拟机内用独立网络命名空间运行 dnsmasq，通过一对虚拟网卡向部署机实际发放 DHCP 租约。先分配测试地址 `192.168.1.100`，再分配 `192.168.1.120`。服务无须改配置。ARM64 下客户端从隔离网直连三个端口，证书一致，首注互斥、房间、原账号、管理员与成员权限及旧 Cookie 拒绝均通过。换租约与登录检查共 5.23 秒。两个容器 ID、启动时间及重启数不变。保留卷强制重建后复测通过。重启整个虚拟机并确认启动 ID 已变，无须重新执行 Compose 就可用原账号登录，房间和权限保留。
- AMD64 模拟环境下，Chrome 159 通过仅限回环的临时转发通道访问虚拟机实际租约地址。首次补验完成网页断言后，测试通道关闭超时。临时脚本补充连接清理后从空卷重跑，指纹核对、两次证书警告、网页注册、两处影视页面及新地址登录通过，换租约及网页流程共 7.08 秒。两容器 ID、启动时间和重启数不变，脚本正常退出。
- 本地日志为 `workspace/portable-{arm64,amd64}.log`、`workspace/dhcp-arm64.log`、`workspace/clean-restart.log` 和 `workspace/dhcp-browser.log`。测试机、磁盘、临时密钥与网络均已清理，原 Colima 实例和两项既有服务仍健康。这次租约由隔离测试网络发放，仍需验证家庭路由器和真实手机。

### T-DIST-13 本地构建与回环测试

本机为 macOS 15.5 ARM64，Colima 中运行 Ubuntu 24.04.4 LTS、Docker Engine 29.5.2 和 Compose 5.8.1。下表为本地镜像索引摘要，顺序为中枢、影视墙。

| 环境 | 新装与复验 | 本地 SHA-256 |
| --- | --- | --- |
| Linux ARM64 虚拟机 | 原生 ARM64 指令。首次就绪 11.7 秒，模拟换址后网页流程 2.29 秒，触发轮换后 54.1 秒同步 | `5c71ad675cde14de0de929e9b5791910fdf3f6583ac5854ef24dba3fd61a726f`、`834a872b8325eec6e6fe3b497e4bb8cfdba4e6033c1164f91f8b30cea6874976` |
| Linux AMD64 模拟 | 首次就绪 20.9 秒，模拟换址后网页流程 2.93 秒，触发轮换后 45.3 秒同步 | `27d4ef57db7178b5d2906c88069eb482e7d3555d7a8ae4a4da74a67897cb19c6`、`5134d4a2a4db1647c8970778b1b561125c23c4cffa39f4eed0a618356e4af153` |
| Linux AMD64 真机及 ARM64 盒子 | 待验证原生安装、真实换址、重启和存储 | 无目标硬件 |
| 群晖、飞牛及其他 NAS | 待按机型验证 Compose、存储权限和端口占用 | 无目标硬件 |
| Windows Docker Desktop | 待验证 Linux 容器端口转发、防火墙和手机访问 | 无目标环境 |
| macOS Docker Desktop | 待验证端口转发、换网和手机访问 | 本机使用 Colima |

下一步按[家庭网络实测](../../deploy/dockerhub.md#家庭网络实测)在各目标机记录系统与版本、CPU、Compose、镜像摘要、访问终端、换址耗时、容器 ID、重启数及结果。实际手机及路由器 DHCP 未验。Docker Hub 发布与匿名拉取见 T-DIST-14，公开仓库安装见 T-DIST-15。

## 已完成

T-GIT-11 · Codex 完成 HA 接入、PWA 和手机连接的合并与联合内测。保留主线的跨品牌设备接入、授权返回和批量分房。管理员可从轻量应用复制配置链接，在系统浏览器中完成授权后返回 Home 继续分房。详见[手机入口与内测验收说明](../home-mobile-acceptance.md)。

- 核对共同祖先 `dd3d2fb`、HA 主线 `8ba4bfc` 和手机分支 `b916003`。逐处处理 `main.tsx`、决策和进度的冲突。两处工作区原有的文档草稿保留在本地。验证 22 项决策、六阶段任务及新增内部链接，`git diff --check` 通过。
- 首次回归因临时环境磁盘紧张中断，清理后重跑。HA 中文向导先显示地区标签，再显示默认值。联测改为等到可见的地区选择框显示中国大陆，并验证选错地区时测试仍会失败。修改后重跑 `python3.12 -B .ai/agent.py verify --run development T-GIT-11`，API 2680 项通过，因宿主机缺少 FFmpeg 跳过 1 项。隔离影院镜像运行 `python -B -m pytest -p no:cacheprovider -q /tmp/check/test_fnos_playback.py` 补测 2 项通过。网页构建、Chrome 382 项、Compose 部署回归通过。
- `apps/api/.venv/bin/python -B tests/bundled_ha_smoke.py` 在独立 HA 2026.12.4 验证首次配置、备份、原卷重建和换卷恢复。`tests/ha_compatibility.py --xiaomi-archive <已校验归档>` 验证取消授权、拒绝错误回调和模拟授权成功三种情况。另测 `--browser`、`--mainland`、`--marketplace` 和 `--marketplace --mainland`，均能返回 Home 为选中家庭的 3 台模拟设备分房。在 Chrome 中模拟从轻量应用切换到系统浏览器，直接配置及 Marketplace 安装两条路径均通过。
- `tests/phone_link_smoke.py --home <内测镜像>` 在 ARM64 和模拟 AMD64 的隔离网络中验证换址后能拒绝错误中枢并恢复原会话，两份 ZIP 重新导入后通过相同检查。`tests/product_smoke.py` 验证中枢、影视墙和入口隔离。Linux 测试机仅监听回环地址，并隔离发现服务，用 `sh phone-test.sh` 验证首次启动、两张卡的权限及重复安装保护，保留数据卷重建后连接卡一致。
- `python3.12 -B apps/mobile/android/build.py --offline --test` 和 `apksigner verify` 通过。Swift 身份和连接测试在 macOS 通过。未发版、未更新现用家庭服务。缺少 iOS 构建环境与签名，实体 Android、iPhone、真实路由器、厂商登录和断网控制真实灯具按 T-HOME-02、T-HOME-03 继续验收。

T-HOME-03A · Codex 完成 development P5。按 [Q2、Q3、Q8、Q13、Q14](home-delivery.md#产品决策) 实现[连接卡、家庭网发现和手机端](../../apps/mobile/README.md)。内部试用，无须客户安装证书。现有账号权限、PWA 的网址、第二阶段设备接入、在用服务和正式安装包保持原样。

- `python3.12 -B .ai/agent.py verify --run development T-HOME-03A` 最终同轮四项通过。后端 2652 项通过，宿主机缺少 FFmpeg 跳过 1 项。隔离影视镜像运行 `python -B -m pytest -p no:cacheprovider -q /tmp/check/test_fnos_playback.py` 两项通过，含跳过项。网页构建、Chrome 371 项和 Compose 回归通过。首轮为修正离线包的 Docker 镜像标识兼容性手动中止，之后完整重跑。
- `docker buildx build --load --platform linux/arm64` 和 `linux/amd64` 构建中枢。对两种镜像分别运行 `python3.12 -B tests/phone_link_smoke.py --home <中枢镜像>`，独立网络中两台中枢交换 IP，验证原卡与原登录继续使用、拒绝旧地址上的另一台设备。x86 使用模拟环境。另用独立 DNS-SD 客户端确认地址更新并移除过期地址，双网卡验证仅指定接口响应。两份离线包均已复核校验值、内容和镜像导入。在 Linux 虚拟机中将宿主端口限制到回环、发现限制在测试网络，验证 `sh phone-test.sh` 首装、文件权限和再次运行不覆盖。未测试真实主机网络广播。
- `python3.12 -B tests/product_smoke.py --home smart-home:thome03a-check --cinema smart-cinema:thome03a-check --platform linux/arm64` 通过。用 `python3.12 apps/mobile/android/build.py --offline --test` 构建，`apksigner verify --verbose` 通过。Android API 37 模拟器在受限测试网络验证模拟相机读卡、图片认领、一次性建号、冷启动、Wi-Fi 恢复、换址、错误证书、退出重登和草稿保留。模拟 HA 仅收到一次关灯和一次开灯。高负载并行构建期间一次登录超时，手动重试成功，降载后两次独立重新登录均一次成功。
- `plutil -lint`、Swift iOS 目标语法解析、macOS 共享代码编译和 `LinkTest.swift` 通过。macOS WebKit 隔离联调用本地模拟路由，URLSession 与页面均拒绝错误身份，恢复正确中枢后原页面和登录继续使用。未编译 iPhone 安装包。下一步按[真机步骤](../../deploy/phone-test.md#换-ip-实测)验收实体 Android、iPhone、家庭路由器和本地灯具。公网和商店分发不在本轮范围。

T-HOME-04A · Codex 完成 development P5。按 [Q21、Q22](home-delivery.md#手机入口补充决策) 提供[主屏幕安装](../home.md#把-home-添加到主屏幕)、独立启动、断连重试与同域影视往返。临时试用环境仅开放本机，未替换 v1.5.0，未发版，未改第二阶段 HA 接入。

- `python3.12 -B .ai/agent.py verify --run development T-HOME-04A` 最终同轮四项通过。后端 2636 项通过，宿主机缺少 FFmpeg 跳过 1 项。在隔离影视镜像内运行 `python -B -m pytest -p no:cacheprovider -q /tmp/check/test_fnos_playback.py`，含跳过项的 2 项均通过。前端构建、365 项浏览器测试、Compose 重建持久化、局域网 HTTPS 和影视墙验证均通过。此前中止旧轮次后重新全测。
- `npm --prefix apps/web run test:e2e -- home-pwa.spec.ts fnos-companion.spec.ts --reporter=list` 16 项通过，含 13 项 PWA 测试。修正浏览器二次读取安装清单的时机、窄屏返回按钮的触控范围和未保存户型的重复确认。WebKit 与 Chromium 在 20 个宽度检查两个影视页面，共 80 种组合无溢出和按钮遮挡。
- 通过 `docker buildx build --load --platform linux/arm64` 构建两个成品镜像，`python3.12 -B tests/product_smoke.py --home smart-home:thome04a-check --cinema smart-cinema:thome04a-check --platform linux/arm64` 验证入口隔离、安装资源和重启。按[本机预览步骤](../development.md#验证-home-主屏幕入口)用临时数据库实测认领卡图片、建号和登录。Mac Chrome 可请求安装，未在宿主机安装应用。
- 在无外网的隔离 Chromium 中安装并选择独立窗口，用真实中枢和模拟 HA 分别开关一次灯，恢复网络后没有补发。中枢不可达时从图标冷启动仅显示重连页，退出后重连仍须登录。WebKit 恢复后重新请求会话。`git diff --check` 和 `python3.12 -B .ai/agent.py check --offline` 通过。手机真机、实际灯具、地址切换和外网未验，接续 T-HOME-03、T-HOME-04，见[待验证项](issues.md#待验证)。

T-HOME-02P · Codex 完成[跨品牌设备接入开发计划](home-delivery.md#跨品牌设备接入开发计划)。记录四批实施顺序、接入后的归属和恢复规则、自动化及混合品牌真机验收。`git diff --check` 和 17 个新增本地链接及锚点检查通过。本次为规划，业务验证和真机验收留待 T-HOME-02。首步用独立 HA 验证发现、集成来源识别与手机授权回跳。目标 HA 版本、首批型号及非米家试验设备待确定。

T-HOME-01 · Codex 完成 development P5。已整理[20 项决策和六阶段验收](home-delivery.md)，实现托管盒子和 NAS 的[离线首装](../../deploy/home-offline.md)、[本机认领](../../deploy/home-claim.md)和管理员自愿登记。保留原账号、原卷和既有绑定。未发版，未替换在用的 v1.5.0。

- `python3.12 -B .ai/agent.py verify --run development T-HOME-01` 最终同轮通过。后端 2636 项通过，1 项因宿主缺少 FFmpeg 跳过。前端构建、352 项浏览器测试和 Compose 冒烟通过。单独在隔离影视镜像内运行 `test_fnos_playback.py` 两项全过，含宿主跳过项。首次中止浏览器测试后修正深色终端扫码和首次建号提交失败后的重试，第二次因会话中断停止。其后 Compose 因证书临时目录未共享而失败。通过 `SMART_HOME_TLS_TEST_ROOT` 指向 Colima 已共享位置中的独立临时目录后重新全测。
- 后端覆盖错卡、补发、并发首注、限流、重放、首次建号回滚及未获同意时不登记。单独运行 `apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_update*.py` 161 项通过，`deploy/test_media_guard.py` 33 项通过。三种认领状态在 320 至 1240 像素间共 36 个布局组合无横向溢出。
- `apps/api/.venv/bin/python -B tests/offline_smoke.py` 用本地镜像和临时签名打包、导入，禁用升级服务网络并拦截镜像拉取。两套独立数据验证编号不同、浏览器识别卡片、跨机拒绝、手输认领、模拟换址、重启、重新登录及房间数据保留。
- 用临时脚本 `python3.12 -B workspace/T-HOME-01/network-move.py` 将同一个中枢依次接到三个无默认路由的 Docker 内部网络，客户端分别连接三个实际分配的私网 IP。连接二维码只含当前地址，出厂认领卡在第二个网络可建号。第三个网络重启后拒绝已用卡，原账号、房间、本地名称和证书均保留。脚本只用于本次补验，未纳入仓库。
- `apps/api/.venv/bin/python -B tests/upgrade_smoke.py --browser` 从旧版中枢通过临时签名通道验证升级、故障回退和重复安装。`--interrupt` 验证升级服务中断恢复、重试成功和重启后数据保留。复测遇到过空间保护、升级后访问影视页时 TLS 握手超时，以及并行浏览器测试时登录超出 5 秒断言时间。清理本任务中已淘汰的两个测试镜像。在全量验证结束后单独复测，四次操作和重复安装全部通过，故障回退耗时 49.73 秒。演练使用独立项目和临时卷，结束后已清理。
- `python3.12 -B .ai/agent.py check --offline` 和 `git diff --check` 通过。合装演练在本地 ARM64 容器进行，Chrome 固定本次测试的证书公钥。未做真机断网、手机信任、跨架构 NAS 或客户公网验收。下一步 T-HOME-02 验证随装 HA、复用已有实例及跳过三条路径。其余验收见[已知问题](issues.md)。

T-DIST-24 · Codex。用正式 v1.5.0 附件启动本机独立的 `smart-home-managed` 项目及新数据卷。原中枢占用 Wi-Fi 的 8443，测试使用 macOS 仅本机解析的 `.local` 名称和标准端口。保留现用项目及其数据，测试环境持续运行。

- `docker compose config --quiet`、`up -d --wait` 和托管状态检查通过。中枢、影视墙、LibreTV、HTTPS 网关和升级服务均健康，升级服务报告 v1.5.0 和 `idle`。原中枢两个容器仍健康。
- `curl --cacert` 验证四个 HTTPS 入口。Chrome 实测中枢首注、影视墙设置和 LibreTV 首页可打开。匿名直达观影返回预期的 403。首注接口为 `setup_required=true`、`user=null`，由用户创建测试管理员。实体手机、真实家电、网盘和公网接入未实测。
- `git diff --check` 通过。`python3.12 -B .ai/agent.py check --offline` 提示此工作树缺少本地生成的客户端配置，未在部署任务中同步配置。用户可在本机先创建管理员，再从中枢进入影视墙和测系统更新。

T-DIST-23 · Codex · release P3。以 `9f2f6a2` 为基线，已发布 [托管合装 v1.5.0](https://github.com/Treasoni/smart-home/releases/tag/managed-v1.5.0)，源码 `a0436f6`。Docker Hub 仓库 `zhqnboutlook/smart-home` 的 `v1.5.0`、`cinema-v1.5.0`、`updater-v1.5.0` 全部支持 Linux AMD64 和 ARM64。中枢通过构建参数接收公开的 HTTPS 登记地址，不打包设备凭据。保留原公钥及最低托管版本 v1.4.0。稳定通道摘要 `sha256:57817cc2d590085a847910a540bd6ad52c411ac50a6d00f180961e0487a61a5d`。

- `python3.12 -B .ai/agent.py verify --run release T-DIST-23` 四项通过。后端 2617 项、浏览器 347 项、前端构建、隔离 Compose 均通过。`git diff --check` 及配置检查通过。
- 本机忽略目录 `workspace/T-DIST-23` 下的 `upgrade.py` 及 `upgrade.py --old-updater` 使用临时项目和隔离测试签名完成 ARM64 旧版升级。保留原证书、登录、房间与 LibreTV 片源。先更新升级服务时新增影视墙通信卷并显示激活入口，故障回退通过。沿用旧升级服务时保留局域网功能，公网接入未启用。
- AMD64 模拟环境首轮升级检查失败。`amd64-retest.py amd64 --browser-wait 340` 调整模拟环境并发和等待后，原版镜像首装、登录和网页升级通过。后续故障演练前，模拟运行的 Docker CLI 在 volume inspect 时以信号 11 退出。`platform-smoke.py amd64 --native-cli --browser-wait 260` 仅在模拟测试中使用同版原生客户端，升级与回退通过。未确认初次失败根因，未做 AMD64 真机、实体 NAS 或公网跨网验收。
- `anonymous-pull.py` 验证全部六份平台镜像，`deploy/publish_update.py publish` 发布并回读验签。`published-smoke.py --stable` 用公开镜像在临时 ARM64 安装中验证首次登录、连接卡、待激活、独立观看密码和检查更新。`check-release-downloads.py` 公开下载并比对三个附件通过。
- 未修改服务器、在用设备、普通 Compose v1.3.0 或旧标签。公网状态继续按 T-REMOTE-39 跟进。如出现交付故障，由发布维护者暂停分发，保留原卷与备份，通过更高版本修复，勿降级覆盖。

T-GIT-09 · 2027-01-02 · Codex · development P5。将扫码分支 `c582b15` 合入主线 `22e484d`。统一处理连接卡、请求校验、镜像及升级卷冲突。新增旧版同时启用影视墙通信卷与 LibreTV 并回退的测试。主线三处新增的家庭自动化测试改为使用该分支提供的隔离端口。

- 新工作树先用 `python3.12 -B .ai/agent.py sync --offline` 补齐本地配置。修正测试端口后重新运行 `python3.12 -B .ai/agent.py verify --run development T-GIT-09`，四项通过。后端 2616 项通过，1 项因缺少 FFmpeg 跳过。前端构建、347 项浏览器测试、源码 Compose 与影视墙验证通过。
- 使用临时 FFmpeg 补跑 `apps/api/.venv/bin/python -m pytest -q -rs apps/api/tests/test_fnos_playback.py::test_real_conversion_stream_and_release` 通过。`git diff --cached --check` 通过。
- 本轮仅合并代码。未发布镜像、变更线上服务或复测正式公网。公网跨网验收仍按 T-REMOTE-39 跟进。

扫码分支原任务 T-33 至 T-39 在主线记作 T-REMOTE-33 至 T-REMOTE-39。历史命令和本地目录保留运行时的编号。

T-REMOTE-39 · Codex · 2027-01-01 · 实际部署域名已替换，保留原历史。仅更改线上配置、本机安装包和交接记录，未改客户主机、DNS 或安全组。以下结果更新了此前基于旧域名的判断。

- `dig +norecurse` 核实两台权威 DNS 均仅返回目标公网地址。切换前确认无有效设备、激活码、绑定或隧道，备份并校验原服务配置、证书和 SQLite 登记库。`caddy validate`、`frps verify`、`openssl verify` 通过。迁移登记库基域名，更新控制域名、隧道域名及证书，重启登记与隧道服务，重载网关。四张业务表与备份逐项一致，三项服务 active。正式登记域名签发受信任证书，回环 TLS 核验通过。
- `python3.12 -B workspace/T-39/pack.py` 更新双架构离线交付，`check-packages.py` 检查 ZIP、Compose、原镜像一致性及断网容器出厂写入，`shasum -a 256 -c SHA256SUMS` 通过。交付目录为本机 `workspace/T-39/delivery/`，前次 T-REMOTE-35 安装包链接同步更新，旧副本归档。
- 首轮公网 HTTP 跳转 308，登记 HTTPS 未授权 401，FRP 证书匹配。随后 `python3.12 -B workspace/T-39/public.py factory` 在登记前 TLS 断开。两次复核均显示云厂商阻断页，443 和 7000 握手中断。未签发新设备，未执行公网自装、绑定与扫码验证，已清理空白容器并关闭 SSH。详见待验证事项。

T-REMOTE-38 · Codex · 2027-01-01 · 云侧放行后定向复测。运行 `python3.12 -B workspace/T-37/entry.py`，服务器网卡确认 80、443、7000 各收到外部连接。80 正确跳转 308，7000 隧道证书名称及内容一致，443 返回 TLS 告警。`systemctl is-active` 确认三项服务在运行，空激活请求 422。两台权威 DNS 经 `dig +norecurse` 和 `dig +tcp +norecurse` 均只返回旧地址，签发检查 403。未修改云端配置，未向错误地址传送设备凭据，已关闭 SSH 会话。待域名管理者修正后复测正式 HTTPS、设备激活与跨网扫码。

T-REMOTE-37 · Codex · 2027-01-01 · 公网定向复测完成，正式入口仍未通过。未修改服务、DNS 或安全组，未登记测试设备，测试 SSH 会话已关闭。

- `python3.12 -B workspace/T-34/delivery/check-entry.py` 本机解析返回虚拟地址。服务器端 `dig +norecurse` 和 `dig +tcp +norecurse` 向两台权威服务器查询，控制、隧道、通配记录和随机设备名均只返回旧地址，TTL 为 600 秒。签发检查返回 403。
- `python3.12 -B workspace/T-37/entry.py` 直连目标公网 IP，HTTP 未收到响应，HTTPS 与隧道 TLS 握手提前结束。同期服务器网卡收到 1 次 SSH 对照连接请求，三个业务端口均为 0。`systemctl is-active`、`ss -lnt`、`ufw status` 与回环检查确认服务运行、端口监听和系统放行，HTTP 308、空激活请求 422、隧道证书匹配。测试机经过虚拟网卡，尚不能定位上游拦截层。下一步由域名管理者修正记录并复核实例关联的安全组，再从独立网络验收。

T-REMOTE-36 · Codex · 2027-01-01 · 部署与定向验收。T-REMOTE-35 登记服务已部署至正式服务器。切换前核对原代码与配置摘要，备份服务、网关与 SQLite 库，以独立测试库验证迁移、兑换、重试和撤销。新增激活表，原四表逐行比对一致。重启登记服务并重载 Caddy，仅增加激活路径，frps 未重启。未改 DNS、安全组、客户安装或发布镜像。

- `caddy validate`、运行中路由检查、`systemctl is-active` 与 `is-enabled` 均通过。匿名绑定接口 401，激活空请求 422，错误凭据 401。`PRAGMA integrity_check`、外键检查与备份校验通过。切换成功，未触发回退。
- `python3.12 -B workspace/T-36/live.py factory` 和 `self` 均通过。分别用空白 ARM64 中枢，经仅回环可用的临时 HTTPS 和 SSH 测试连接，验证正式登记库与正式 frps。覆盖管理员创建前预装开通、管理员自装激活、命名前无隧道、登录与同域影视、重启重连、更名、解绑、撤销、局域网回退。`workspace/T-33/decode_qr` 核对两套家庭和公网二维码共四张。临时入口、凭据分发副本、证书、容器、卷和转发已清理。两条测试设备及其激活记录已撤销，四条名称历史均已释放，活动设备、名称、可用码和隧道连接均为零。
- `python3.12 -B workspace/T-34/delivery/check-entry.py`、服务端 `dig +norecurse` 和直连 HTTPS 检查表明正式公网仍未通过。两台权威 DNS 返回新旧两台机器地址，签证保护按预期返回 403。由域名管理者核对旧记录后，再验证正式证书、云侧入站和手机跨网。见[待验证事项](issues.md)。

T-REMOTE-35 · Codex · 2027-01-01 · development P5 本地交接完成。预装盒子写入单机出厂文件，联网自动开通。自装设备由家庭网络管理员输入一次性码。首次扫码沿用局域网卡，开通后仍由管理员选名字。保留 SSH 与 frp 手工预配。[发码与运维](../../deploy/remote/frp/README.md)和[用户流程](../../deploy/remote-access.md)已更新。

- `apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_frp_access.py apps/api/tests/test_remote_access.py` 通过 15 项，覆盖并发兑换、原机重试、凭据隔离、撤销、管理员限制和旧配置。`workspace/T-35/recovery.py` 验证重定向、断网、限流及错误回复均未覆盖配置。
- `python3.12 -B .ai/agent.py verify --run development T-35` 四项通过。API 2073 项通过，宿主缺 FFmpeg 跳过 1 项。另用断网影视容器运行 `python -B -m pytest -p no:cacheprovider -q /tmp/check/test_fnos_playback.py` 两项通过。前端构建、浏览器 286 项及源码 Compose 均通过。
- `python3.12 -B workspace/T-35/lab_root.py workspace/T-35/frps arm64` 和 `amd64` 分别用预装与自装流程验证 Caddy、独立登记库、真实 frpc/frps、绑定前无隧道、登录与同域影视、重连、改名、撤销及家庭入口。ARM64 初测重启后测试脚本复用了失效的临时端口，重新读取后通过。AMD64 模拟环境并行运行时一次重启健康检查失败，单独复跑通过，未放宽检查。
- `workspace/T-35/bundle.py` 生成两份本地新装包，`verify_bundle.py` 回读两种架构的镜像、原卷重建、模拟换址和连接卡解码通过。`installer-test.py` 验证出厂标准输入、离线重试、防重复安装和三种卡片显示。`shasum -a 256 -c SHA256SUMS`、`git diff --check` 和 `python3.12 -B .ai/agent.py check` 通过。离线包和交接说明保存在本机 `workspace/T-35/delivery/`，不含已签发凭据。
- 未改正式服务器、DNS、安全组或客户安装，未发布。下一步在正式环境升级登记服务和控制域名路由，核实公网连通后进行实机和手机跨网测试。见[已知问题](issues.md)。

T-REMOTE-34 · Codex · 2027-01-01 · development P5 服务器与设备端交接完成。按手册接续中枢 [frp 接入](../../deploy/remote/frp/README.md)，用户自选前缀直接放在实际基域名下。中枢和影视墙共用一个公网地址，家庭 Wi-Fi 可独立使用。兼容原有 SSH 预配。未发布镜像，未改 DNS、云安全组或既有家庭安装。

- 服务器经授权备份并切换。沿用原设备、名称表，增加设备授权与基域名校验。frps 启用 TLS、设备独立鉴权与命名检查，Caddy 逐请求检查授权，DNS 不唯一时暂缓按需签发。`frps verify`、`caddy validate`、`systemctl is-active` 及 `systemctl is-enabled` 通过。撤销后用 SQLite `.backup` 留存一致性快照，完整性、外键和备份清单检查通过。
- `apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_frp_access.py apps/api/tests/test_remote_access.py` 通过 10 项。`python3.12 workspace/T-34/lab.py` 双架构、`lab_root.py` 一级前缀与 `ssh_regression.py` 原接入回归通过，覆盖绑定、断线重连、改名、会话隔离、停用与撤销。
- `python3.12 workspace/T-34/live_lab.py` 用本地空白中枢连接正式登记库和正式 frps。临时 SSH 转发与隔离测试 HTTPS 入口覆盖扫码网址、登录、同域影视观看与管理、重启重连、改名、解绑、撤销和局域网回退。已销毁测试容器、卷和临时证书，关闭测试转发。登记库的测试设备已撤销，两条历史名称已释放，有效设备、路由及活动隧道均为零。
- `workspace/T-34/bundle.py` 生成两款离线包。`verify_bundle.py` 验证 ARM64 与模拟 AMD64 镜像回读、证书、注册、家庭权限、模拟地址变更、原卷重建与二维码解码。AMD64 并行负载下模拟灯控启动超时，改为单独运行后通过，未放宽断言。`installer-test.py` 本地隔离项目验证启动、重复安装拦截、预配输入、手机和桌面宽度以及单页打印版扫码。`audit-kits.py` 比对包内文件、所有镜像层摘要、原版 frpc、许可与关键模块。
- `python3.12 -B .ai/agent.py verify --run development T-34` 首轮源码 Compose 因测试证书目录未共享而失败。`SMART_HOME_TLS_TEST_ROOT` 指向现有共享目录内新建的独立临时目录，`python3.12 -B tests/lan_smoke.py` 已通过。复跑同一轮四项通过，后端及部署 2,068 项通过，宿主机缺少 FFmpeg 跳过 1 项。新建影视墙镜像内运行 `python -B -m pytest -p no:cacheprovider -q /tmp/check/test_fnos_playback.py`，包括跳过项在内的 2 项通过。前端构建成功，保留大分块提示，Chrome 284 项、源码 Compose 及可选局域网 HTTPS 与影视墙均通过。
- `python3.12 -B .ai/agent.py check`、`git diff --check` 和两份 ZIP 的 `shasum -a 256 -c SHA256SUMS` 通过。安装包、操作说明和无凭据入口检查脚本仅在本地 `workspace/T-34/delivery/` 交接。复核 15 个隔离测试项目无容器、网络或卷残留，已关闭临时 SSH 管理连接。
- 现网边界见[已知问题](issues.md)。两台权威 DNS 均返回新旧两个地址。公网机系统防火墙已允许 80、443、7000，服务正在监听。外部连接测试中网卡只观察到 SSH 对照请求。测试机经代理网络，不能据此推定云侧缺少规则。正式证书、原生外网连接和手机实机扫码尚未通过现场验收。

T-REMOTE-33 · Codex · 2026-12-31 · development P5 本地交接。首次扫码在家庭 Wi-Fi 中创建原有中枢管理员。维护者预配接入后，管理员填写公网域名前缀，家庭端主动连接 OpenSSH 公网机，Caddy 终止 TLS，中枢和影视墙共用域名。[使用与部署说明](../../deploy/remote-access.md)

- `python3.12 .ai/agent.py verify --run development T-33` 最终同轮四项通过。后端和部署 2,060 项通过，本机因缺 FFmpeg 跳过 1 项。前端构建、Chrome 284 项及源码 Compose 均通过。Compose 使用隔离的临时证书目录，覆盖中枢、可选局域网 HTTPS 及独立影视墙。
- `python3.12 workspace/T-33/remote_e2e.py` 在隔离 Compose 项目通过。覆盖 PNG、首注、真实 OpenSSH 和 Caddy、域名绑定、HTTPS 登录、公网与局域网会话隔离、影视观看与设置、断线恢复、更名和撤销。
- 本机用 Core Image 分别解码两张示例 PNG，核对家庭 IPv4 网址和公网 HTTPS 网址与生成时一致。
- `python3.12 tests/auto_lan_smoke.py --compose workspace/T-33/auto-lan.compose.yaml --rotate` 通过。覆盖模拟 DHCP 换址、局域网权限、原卷重建和三个入口证书轮换。
- `python3.12 workspace/T-33/upgrade_lan.py` 在隔离环境由已发布 `v1.3.0` 原卷换成新版镜像，核对账号、原会话、房间、影视权限和证书指纹一致。
- `apps/api/.venv/bin/python workspace/T-33/upgrade_managed.py` 使用真实容器和本地签名测试清单通过。更新器先换版，再单独升级影视墙，之后升级中枢并补齐共享通信卷。账号、影视权限、数据卷及证书保持可用。继续模拟影视墙启动失败，自动恢复到上一版并保留通信卷和证书指纹。
- 隔离影视镜像另跑 `pytest -p no:cacheprovider -q /tmp/playback-tests/test_fnos_playback.py`，两项通过，补测本机因缺 FFmpeg 跳过的实际转码。
- 正式服务器、DNS、受信任公网证书与手机实机待联调。mDNS 实机可用性按目标 NAS 和家庭网络验证。当前使用开发镜像，未发布。

T-GIT-08 · 2027-01-02 · Codex 复核 T-39 交付记录。合并前用 `git ls-remote --heads origin` 核对主分支和交付分支，两者均已包含程序版本 `4dcdcef`。本轮仅同步任务表、进度和变更记录。620 个验收文件的指纹与 T-38 和 T-39 一致。

- `apps/api/.venv/bin/python -B -m pytest -q -p no:cacheprovider apps/api/tests/test_{spatial_channels,mobile_access,mac_lan,lan_cert,floor_plan,temperature_source}.py` 共 112 项通过。首次运行时沙箱阻止临时回环监听，允许本机监听后整组复测通过。
- 只读复查时两个容器均健康，镜像与部署记录一致。连接卡因网关变化暂停展示二维码，符合[换网保护规则](../../deploy/lan.md#mac-动态入口)。已按 T-40 恢复。配置与文档检查使用 `python3.12 -B .ai/agent.py check --offline`、`git diff --check` 和新增链接核对。无合并阻塞。

T-40 · 2027-01-02 · Codex 在用户确认新家庭网络后恢复 Mac 局域网 HTTPS。用本机临时脚本 `python3.12 -B workspace/T-GIT-08/network.py activate` 核对地址、网关和待确认状态，备份原接入配置并通过 `mac_lan.py init --trust-current` 更新信任。仅重启菜单栏连接工具，沿用家庭根证书，两个容器和数据卷均未更换。

- `validate.py` 验证两端登录页、未登录访问限制、7 种 Chrome 视口、连接卡原图及截图解码，连续 36 轮 HTTPS 检查通过。Colima 回环别名与家庭地址重合，未改动既有别名。另用 `probe.py` 从隔离的临时 Linux 客户端直连两次，证书、健康检查、匿名会话和前端页面均匹配。测试客户端已清理。
- 未登录家庭账号、操作真实家电或在实体手机和平板上测试。下一步按[手机和平板指南](../home.md#在手机和平板上使用)核对实机接入。以后切换网关仍需重新确认。

T-39 · 2027-01-01 · Codex 完成 release P3。按授权将工作分支快进合入 `main` 并部署至指定 Mac。以 `git merge --ff-only --no-overwrite-ignore` 合并并执行 `git push --no-follow-tags --recurse-submodules=no origin refs/heads/main:refs/heads/main`。经 `git ls-remote --heads origin` 核对，部署时远端主分支、交付分支和本机主分支均为 `4dcdcef`。未发布标签或公共镜像。

- `python3.12 -B .ai/agent.py verify --run release T-39` 四组通过。API 2,580 项通过，宿主跳过 1 项。前端构建、341 项浏览器测试、家居与隔离 HTTPS 和影视墙 Compose 验证通过。最终镜像中补跑转码与空间通道测试共 12 项通过。
- 已备份数据、证书、旧版配置与连接工具。数据库副本验证升级、重复启动、旧版重开和再次升级，19 张原表逐行比对一致。归档构建曾解析到不同的间接依赖，已从同一提交的工作目录重新构建，API 与 Web 分别 9 层和 13 层匹配正式测试镜像。
- 在本机受限目录运行 `python3.12 -B workspace/T-39/backup.py exercise`、`compare.py`、`dual.py`、`pinned.py`、`touch.py` 和 `tests/mac_lan_smoke.py`。隔离家庭的双通道分房、重启后位置与权限、Firefox 双会话模拟灯控、同网换址与新网确认均通过。
- `python3.12 -B workspace/T-39/deploy.py` 完成停机冷备、原卷升级和连接工具更新。家庭根证书不变，新服务证书仅匹配用户确认的家庭地址。切换后首次探测绑定列表漏传必填版本号，返回 422。核对接口后用有效版本号重测，本机和 HTTPS 均拒绝未登录访问。无须再次切换服务。
- `post.py`、`peer.py`、`live.py`、`steady.py`、`finish.py` 通过。19 张原表内容一致，两个入口各 50 份文件与构建匹配。独立虚拟客户端验证证书链，Chrome 和 WebKit 共 14 个视口用例，Firefox 两个临时触控配置，两份截图解码及 71 轮连接检查通过。仅清理本轮未上线的构建与测试缓存。
- 本次部署无阻塞。保留旧镜像、原配置、签名工具和冷热备份。如新版启动失败，由维护者切回兼容的旧版并保留原卷。换网关后，仅在核实当前网络为可信家庭网络后，由管理员在 Mac 本机确认并恢复手机访问。未登录家庭账号，未用实体手机或平板测试，也未操作真实家电。下一步由管理员在家庭网络中按[中控指南](../home.md#在手机和平板上使用)核对实机接入。

T-GIT-07 · 2027-01-01 · Codex 整理 T-33 至 T-38，基点 `6ddd2f1`，模板提交 `ba9f9a3`，中控代码、测试和手册单独提交。仅推送 `origin/Treasoni/review-smart-home-control`，以 `git ls-remote --heads origin` 核对分支。未合并、打标签、发布镜像或更新 Mac 服务。

- `git diff --cached --check`、`python3.12 -B .ai/agent.py check` 通过。工作区验收指纹与 T-38 一致。`git checkout-index` 导出后逐项核对 620 个验收文件，内容一致。干净副本按开发指南离线执行 `preview`、`sync`、`check`，生成本机配置后检查通过。未提交本机配置、数据库、备份或录屏。
- 从导出的源码复用开发依赖，`npm --prefix apps/web run build` 通过，`python -B -m pytest -p no:cacheprovider -q apps/api/tests/test_spatial_channels.py apps/api/tests/test_temperature_source.py apps/api/tests/test_mobile_access.py` 47 项通过。本次仅交付代码，完整回归与实机待验项见 T-38。

T-38 · 2027-01-01 · Codex 完成 development P5。支持整层起稿、导入底图校准、连续画墙与统一命名。登录显示可旋转演示或自家楼层。管理员在 3D 家庭选择安装面或模型，再确认具体 HA 实体。同一控制器可逐路分房，按房间隔离查看与控制。操作见[中控手册](../home.md#第一次使用中控)。

- `python3.12 -B .ai/agent.py verify --run development T-38` 最终同轮通过 API、Web 构建、浏览器及 Compose。后端 2580 项通过，宿主缺少 FFmpeg 跳过 1 项。Chrome 341 项通过。隔离 Compose 覆盖重建、断线恢复、局域网 HTTPS 与影视入口隔离。先前检查暴露的多层首页预期、墙面默认落点和证书挂载问题已复测。证书测试通过 `SMART_HOME_TLS_TEST_ROOT` 指向容器可访问的父目录，使用临时子目录。
- 无外网测试镜像中用 `python -B -m pytest -q -p no:cacheprovider` 补跑 `test_fnos_playback.py` 和 `test_spatial_channels.py` 共 12 项通过，包括宿主跳过的真实转码。另运行 `python3.12 -B tests/lan_smoke.py --browser`，Firefox 两个 HTTPS 会话登录、模拟控灯、推送与登出通过。`python3.12 -B workspace/T-38/dual_smoke.py` 通过，服务重建保留两路灯的位置、短墙和成员权限，越权操作没有发往 HA。
- Playwright 补测 14 种窗口尺寸。WebKit、Firefox 各 12 项专项通过，触控用例使用各自支持的交互，Chrome 单独覆盖多指和取消。WebGL 不可用时仍可布置和控制获准的单灯。按墙段顺序和方向测试 288 组网格、独立内室，几何校验通过且面积守恒。生产构建基线 `SMART_HOME_BASELINE=1 npm --prefix apps/web run test:e2e -- --grep 'T-24|T-30'` 8 项通过。
- 额外使用隔离的 Home Assistant Core 2026.12.4、虚拟双灯集成和已构建的中控镜像。容器内 `python3 -B lab.py` 通过 WebSocket 同步、同机分路、外部回报、实体改名、撤销权限检查。`python3.12 -B workspace/T-38/ui_capture.py <临时依赖目录>` 驱动 Chrome 画两室、保存、选天花板和床、核对实体编号、独立控灯。布置零指令，点击两次产生两次独立写入，390 × 844 和 1180 × 820 两个新会话均显示正确户型与灯态。脚本、录屏和脱敏结果在本地忽略目录 `workspace/T-38/`。录屏 MP4 已完整解码，WebKit 和 Chrome 播放抽检通过。
- `python3.12 -B .ai/agent.py check` 和 `git diff --check` 通过。开发验收无阻塞。本轮未部署、未连接家庭 HA、未实测手机和平板硬件。当前保存直接更新共享布局，图片仅在编辑页使用。下一步分开处理跨端草稿与发布、场景授权、其他控制面板。明确部署、完成备份后核对实机和家庭网络。

T-37 · 2027-01-01 · Codex 完成 shared-assets P2。按 `.agent-template-kits/install-state.json` 使用模板 41812ec，保留 Rulesync 53.1.0、双客户端、定制的业务验证和本机设置。新增 `atk-frontend-design`，补齐经验文档种子，更新[技能使用说明](../../.ai/guides/common/skill-invocation.md)。

- 从模板库对本项目预览并执行 `python3.12 -B scripts/install.py update --target <项目> --offline --apply --yes`，应用 29 项，二次预览无变化。项目 `python3.12 -B .ai/agent.py` 的 `doctor`、`preview --offline`、`sync --offline`、`check --offline` 和 `git diff --check` 通过。
- 在模板库使用 Python 3.12 执行 `python3 scripts/sync-runtime-skills.py --apply --with-external`，再用 `--check --with-external --offline` 确认一致。完整同步直接指向项目的预览发现同名冲突，项目使用同一引擎单独同步 `external-skills`。本机 `workspace/T-37/project_external.py` 的 `preview`、`apply`、`check` 分别核对锁文件、应用和检查。Codex 与 Claude Code 分别生成 96 和 61 个第三方文件。隔离客户端只读取技能元数据，两端均识别 39 个项目技能，未向模型发送请求。第三方技能需在本机启用，重新打开项目会话后使用。未执行全量业务测试，未改应用或部署。

T-36 · 2027-01-01 · Codex 完成 development P5、release P3。指定 Mac 的登录页和中控工具栏已内置[实时连接卡](../home.md#在手机和平板上使用)。同一家庭网关下 Mac 换址会更新服务证书并验证新入口。换网关时先关闭手机入口，再由本机管理员确认。手机换房间不改变账号、权限或设备绑定。未提交、推送或公开发布。

- `python3.12 -B .ai/agent.py verify --run development T-36` 首轮在长工具栏和平板布局回归后中止，修复并复验。开发和 `python3.12 -B .ai/agent.py verify --run release T-36` 最终在相同输入下各四项通过。API 各 2,570 项通过，宿主缺少 FFmpeg 跳过 1 项，候选镜像内离线补跑该文件 2 项通过。前端构建、326 个浏览器用例及三组隔离 Compose 通过。另以 `tests/mac_lan_smoke.py` 和临时项目验证换址、同 IP 换网、断网、旧授权失效、心跳过期、恢复与回退。
- 以 `python3.12 -Bu workspace/T-36/deploy36.py install` 在指定本机切换家居服务。保留原卷、账号和证书，完成在线和冷备份。首轮验收脚本的指纹格式化错误触发回退，确认双入口已恢复后修正脚本，在两个隔离测试地址复验再切换成功。菜单栏应用由用户启动，保留原手动恢复入口并更新为直达连接卡，撤销 T-35 的专用临时地址和转发。
- 本地验收脚本 `live36.py`、`peer36.py`、`steady36.py`、`final36.py` 全部通过。Chrome 和 WebKit 各七种尺寸，正式页面二维码解码与实际地址一致。Firefox 两种触控尺寸及独立虚拟机验证 HTTPS，无需改系统信任。72 轮连续检查稳定，双入口各 49 个资源匹配，两服务健康无重启。原卷完整性、外键和账号、房间、设备绑定、户型与权限数量一致。没有操作真实家电。后续由家庭管理员按卡片在实机核对证书与漫游。若需回退，先保留新写入，按当前网络确认地址和证书后用原卷及旧版本恢复。

T-35 · 2027-01-01 · Codex 完成 release P3。已在指定 Mac 部署 T-33、T-34 修复版。保留原家居卷、本机入口和家庭根证书，仅对当前 Wi-Fi 地址开放 HTTPS。原库未设置账号、房间或设备，已先备份原卷及证书配置，副本连续升级两次通过。未提交、推送或公开发布。

- `python3.12 -B .ai/agent.py verify --run release T-35` 首轮临时证书目录未共享给 Colima，改用已共享位置的独立子目录后同轮四项通过。后端 2,540 项通过，宿主缺 FFmpeg 跳过 1 项，目标 API 镜像内断网补测 3 项通过。前端构建、Chrome 320 项和三组隔离 Compose 通过。另以两份待部署镜像运行 `tests/lan_smoke.py` 的双触控 Firefox 场景，模拟设备的两端登录、刷新、控制、同步和独立退出均通过。
- 使用 `deploy/lan.py renew` 续签服务器证书，核对原根与密钥未改变。以 `docker compose up -d --no-build --pull never --wait` 启动家居 API 和 Web，固定本机映像并复用原卷。原 Colima 实例仍保留旧地址，对本次虚拟机运行会话补充当前单一地址和家庭 HTTPS 转发，未重启其他项目。地址变动或重启后先用 `python3.12 -B deploy/lan.py check` 复核，必要时按[家庭网络说明](../../deploy/lan.md)恢复。若异常，先保留新写入并恢复本机访问，不覆盖原卷。
- 正式服务两个容器健康、无重启。核对数据库完整性和外键、两个入口的全部 49 个前端文件、匿名访问限制、TLS 证书链及实际监听范围。`deploy/lan.py check` 通过。Chrome 七种尺寸、Firefox 两种触控尺寸加载正常。已提供带指纹的家庭连接卡，验证 QR 码和两种公开证书格式。未安装系统信任或控制真实设备。管理员需在 Mac 首次设置账号、接入 Home Assistant 后再用实机验证。

T-34 · 2027-01-01 · Codex 完成 development P5。全屋按授权房间取设备，未布置和无户型也可控灯。管理员可设置、变更和取消室温来源，同名探头按实体编号区分，离线不切换到其他读数。房间、总览与模型标签统一按灯光实体计数，设备和模型保持按绑定。保留 T-33 修复，已更新界面帮助与使用、开发文档。

- `python3.12 -B .ai/agent.py verify --run development T-34` 最终一轮四项通过。后端 2,540 项通过，宿主缺少 FFmpeg 跳过 1 项。使用当前 API 镜像，在断网只读容器中补测该项和两项播放用例，3 项通过。前端构建、Chrome 320 项及隔离 Compose 通过，含重建保留室温来源、解绑清理、局域网 HTTPS 和影视墙。测试证书仅使用共享临时目录。抽查隔离镜像的 8 个后端模块和前端入口及 30 个 JS/CSS 构建文件，均与本次工作区一致。
- `SMART_HOME_BASELINE=1 npm --prefix apps/web run test:e2e -- home-inventory.spec.ts spatial-home-control.spec.ts -g T-34` 生产预览 12 项通过，覆盖无图、单层、多层、权限、分批失败、室温和双路灯。首次相关回归暴露迟到会话事件覆盖改密提示的问题，已修复。独立构建验证同名探头及窄屏选择器，合回后复验。配置检查和 `git diff --check` 通过。
- 本机忽略目录 `workspace/T-34/` 的 `check_home.py`、`check_widths.py` 和 `check_bulk.py` 使用临时数据与模拟 HA。320、390、1180 像素宽下全屋为 1/3，选一楼为 0/2，未布置灯只发一次开关命令。21°C 探头离线后未误用 CPU 温度。只读双路灯为 2、1、0 盏，原户型不变。18 种尺寸的设置控件均可点击，81 间分批、撤权及 40/41 间切换通过。`check_pair.py` 验证不同房间同名探头同时以 °C 和 °F 上报、独立离线及解绑。`compat.py` 验证旧库往返，`test_move_race.py` 验证 48 轮并发移动绑定和设置室温，无残留与越权。
- 无本地阻塞。未提交、推送、部署，未连接真实家庭设备。首次启动自动新增 `room_temperature_sources` 和清理触发器。后续在目标环境配套更新前后端后，由管理员核对实际探头，实测断线恢复和多路灯。

T-33 · 2027-01-01 · Codex 完成 development P5。手动查询向 HA 核实指定灯，复核权限与绑定后仅更新目标，查询失败保留上次状态、清单同步时间和待确认标记。断开在同一事务核对配置与完整绑定，冲突时保留当前设置，显示变化并要求重新确认。首次读清单期间按灯记录事件，其他灯变化不再中止操作。已同步房间面板、3D 标签和使用说明。

- `python3.12 -B .ai/agent.py verify --run development T-33` 四项通过。API 2,524 项通过，宿主缺少 FFmpeg 跳过 1 项，在隔离容器补跑该项和两项播放测试共 3 项通过。前端构建、Chrome 308 项及隔离 Compose 的家居、局域网 HTTPS 和影视墙验证通过。
- 首轮主动中断浏览器验证，修正手机视图仍显示旧灯态摘要及 3D 标签提示的问题后重跑全套。容器预检遇到默认临时目录未共享和并发构建覆盖测试标签，通过 `SMART_HOME_TLS_TEST_ROOT` 指定已共享的临时目录。核对本轮镜像摘要，两端均使用本轮构建，6 个后端模块和 31 个前端文件与工作区逐个比对一致。运行 `python3.12 -B .ai/agent.py check` 和 `git diff --check` 均通过。
- 隔离补验使用 `workspace/T-33/` 下的临时脚本和模拟 HA。320、390、1180 像素宽下查询均未重发，旧确认被拒后两笔绑定及两处 3D 关联保留。100 轮首次控灯发送次数符合预期，60 轮断开与改绑并发都只有一方成功，10 个查询途中变更用例通过。
- 无阻塞，无数据库迁移。升级和回退需配套更新前后端。未推送或部署，未操作真实设备。下一步在获准的家庭环境下核对 HA 反馈延迟与实际灯态。

T-DIST-22 · 2027-01-01 · Codex 完成 release P3。源码为 `ad3648b`。公开仓库 `docker.io/zhqnboutlook/smart-home` 已发布 `v1.4.0`、`cinema-v1.4.0` 和 `updater-v1.4.0`。三个索引及两个架构的清单和镜像均完成匿名拉取与摘要校验。签名稳定通道 `updates-stable` 指向首个正式托管版，清单摘要为 `sha256:c351bf144fbcf304e9468a22a1670cd2881535cb2c121be80d12e09fba5a229c`。

- `python3.12 -B .ai/agent.py verify --run release T-DIST-22` 四项通过。API 2,515 项通过、1 项跳过，前端构建、Chrome 302 项、隔离 Compose 均通过。
- 用[公开发布附件](https://github.com/Treasoni/smart-home/releases/tag/managed-v1.4.0)中的 `compose.managed.yaml` 在隔离 ARM64 环境安装，验证中枢、影视墙、LibreTV、独立观看密码和稳定通道检查。两个业务镜像及升级服务按摘要安装。GitHub 三个附件已匿名下载并逐字节比对。
- ARM64 在签名测试通道实测一键更新、故障回退、中断恢复和重复导入，保留观看密码及原 HTTPS 地址下的浏览器片源。QEMU AMD64 验证安装和升级，原 AMD64 Docker CLI 首次回退时有一次命令失败，原因未确认。回退复测仅在测试环境改用同版原生 ARM64 Docker CLI，旧密码、片源和恢复卷均通过。未进行 AMD64 真机或实体 NAS 验收。
- v1.4.0 是新装托管版的最低版本。v1.3.0 和在用源码试用仍由原项目管理，数据不会自动迁移。若发现交付问题，由维护者暂停分发该安装文件，保留已有卷，修复后发布更高兼容版本。

T-DIST-21 · Codex，release P3。用户批准后将 T-DIST-20 提交为 `cde0bab`，推送到 `feat/managed-libretv`，发布 [GitHub 源码预览 `libretv-preview-3`](https://github.com/Treasoni/smart-home/releases/tag/libretv-preview-3)。核对远端标签及公开源码压缩包，升级服务、网关和浏览器测试文件均与提交一致。现有正式镜像和稳定更新通道未变更。

- `python3.12 -B .ai/agent.py verify --run release T-DIST-21` 四项通过。后端 2,515 项通过、1 项因宿主缺 FFmpeg 跳过；前端构建、Chrome 302 项、隔离 Compose 均通过。托管更新与回退的 ARM64 实测见 T-DIST-20。
- 已有双服务托管环境按[升级服务过渡说明](../../deploy/updates.md#更新早期托管环境的升级服务)保留控制卷后再升级。正式设备交付仍需目标 NAS 和 AMD64 验收。上一源码预览标签 `libretv-preview-2` 保留，旧源码部署可沿用原配置和升级前备份。

T-DIST-20 · Codex，development P5。托管合装的签名影视墙镜像固定官方 LibreTV 摘要并包含 HTTPS 网关。升级服务调用固定容器布局，18623 入口随事务维护，保护原证书、观看密码专用卷和同一 HTTPS 地址下的浏览器片源。旧四卷备份可恢复。早期托管服务须先按[交付说明](../../deploy/updates.md)更换升级服务镜像并保留控制卷。

- 隔离 ARM64 实测旧升级服务换镜像后业务容器、控制记录和原持久卷保留。全新托管版首次启动、独立观看密码设置和真实 LibreTV 浏览器登录通过。使用官方 ARM64 子清单触发实际 LibreTV 镜像切换，既有密码与浏览器测试源通过复查。
- 独立回归演练确认在网关启动失败及升级途中重启升级服务后恢复原观看密码和原浏览器片源。重复演练发现 Docker 重启期间可能暴露临时网络端点，已调整为先停已核验归属的容器，再检查网络，新增定向回归。最终镜像 `smart-home-updater:tdist20-final` 配合 `apps/api/.venv/bin/python -u tests/upgrade_smoke.py --libretv` 通过跳版、首次加入配套服务失败、网关启动失败、任务中断以及按原配置重建升级服务。两次已配置后的回退均恢复至不同的密码卷，Chrome 用原密码及测试片源验证通过。
- `SMART_HOME_TLS_TEST_ROOT=<Docker 可挂载的独立临时目录> python3.12 -B .ai/agent.py verify --run development T-DIST-20` 同轮通过。API 2,515 项通过，1 项因宿主缺 FFmpeg 跳过。前端编译、Chrome 302 项、隔离 Compose 全部通过。另有托管更新、备份与回退相关测试 176 项和部署检查 13 项通过。
- 现有本机试用影视墙、LibreTV 和 HTTPS 网关保持健康。当前未提交、推送、发布或切换试用。不同浏览器或访问地址通过 LibreTV 导出与导入迁移。目标 NAS、AMD64 和正式发布通道待单独验收。

T-GIT-06 · Codex，development P5。合并主线 `27383cc` 和影视墙分支 `8063fe2`。保留主线的一键升级、维护模式及回退，合入本地与网盘片库、追剧审核和 LibreTV 源码部署。五处冲突涉及 Git 白名单和协作记录，保留双方内容。

- `python3.12 -B .ai/agent.py verify --run development T-GIT-06` 四项通过。API 2,495 项通过、1 项跳过，前端构建、Chrome 302 项和 Compose 回归通过。另验证 13 项部署检查、33 项媒体发布守卫和根 Compose v1.3.0 镜像。
- 用合并后的代码在随机项目实测 LibreTV 源码单装和合装。无环境密码启动、网页设密和改密、自动 HTTPS 地址、旧会话失效、重建后登录及合成样片音画通过。使用合并后的三款 ARM64 镜像运行 `tests/upgrade_smoke.py --browser` 和 `--interrupt`，通过单服务与跳版升级、故障回退、中断恢复和重复安装。现有试用保持健康。未发布镜像，未在实机 NAS 复验。

T-GIT-04（一键升级改动）· Codex 将 T-DIST-18 和 T-DIST-19 的本地改动提交为 `7de2d7a` 并推送至 `origin/main`。提交前工作区指纹 `2ba23b04b0338f473c3b82be0cdd8e5830de2865a31b97851b8b5165618bf63a` 与 T-DIST-19 的 release P2 验证记录一致。仅推送主分支，未发布镜像、未创建正式更新通道或改动在用设备。

- 提交包含全新合装一键升级服务、签名发布工具、维护模式、四卷校验与独立卷恢复、中枢「系统更新」界面、相关测试和交付文档，共 48 个文件。`git diff --check`、`python3.12 .ai/agent.py check` 通过，远端 `main` 与本地提交一致。
- 本次未重跑业务验证；工作区内容未变化，沿用 T-DIST-19 的 `verify --run release` 四项结果。实机验收仍见 T-DIST-18 与[验收记录](../../deploy/update-acceptance.md)。

T-FNOS-46 · Codex，release P3。用户确认本机试用可用后，将随附部署、自动地址和网页改密提交为 `b28a6e7`，推送到 `fix/media-tvbox-pansou`，发布 [GitHub 源码预览 `libretv-preview-2`](https://github.com/Treasoni/smart-home/releases/tag/libretv-preview-2)。远端标签指向该提交，源码压缩包可匿名下载。稳定版镜像仍为 v1.3.0。

- `python3.12 -B .ai/agent.py verify --run release T-FNOS-46` 四项通过。API 2,372 项通过、1 项跳过，前端构建、Chrome 294 项和 Compose 回归通过。另验证 13 项部署检查、根 Compose 镜像、从提交归档解压后四种部署路径，以及证书重载脚本可执行权限。
- 发布内容未包含试用片源、密码、配置或数据卷。需要回退时可使用上一源码预览 `libretv-preview-1`，按原项目名及原挂载配合升级前备份恢复。回退前保留现有数据和 LibreTV 密码卷。

T-FNOS-45 · Codex，本机试用已升级到网页设密版。影视墙沿用原入口、原数据卷和原账号，LibreTV 自动打开配套 HTTPS 入口。已用原查看密码完成网页保存，保留独立 DoH DNS、原片源和样片。旧浏览器站点由同一网关限制为本机 `localhost`，原站点的浏览器记录仍可访问。兼容入口与回退配置只保存在本机。

- `docker buildx build --platform linux/arm64 --target smart-cinema --file deploy/product/Dockerfile --tag smart-home-cinema:media-t45-libretv --load .` 成功。两份试用 Compose 覆盖配置通过 `config --quiet`，原挂载和片源定义核对相同。分服务按依赖顺序重建，旧端口由网关接手，DNS 服务未重建。
- `node workspace/T-FNOS-45/browser.cjs` 通过，验证管理员登录、网页密码字段、自动地址、HTTPS 与旧入口用原密码登录、23 个点播源和 25 个直播源、合成 HLS 音画和原本地片库播放。确认网关配置、密码卷权限、无密码匿名验证状态和测试域名解析。外部影片未播放。本轮仅更新本机试用，未发布。

T-FNOS-44 · Codex，development P5。配套 LibreTV 与影视墙一起启动。管理员在「影视墙设置 → 在线观影」首次设置或修改独立观看密码。自动地址沿用配套 HTTPS 入口。网页保存的密码持久化到专用卷，并优先于现有配套环境密码。

- `python3.12 -B .ai/agent.py verify --run development T-FNOS-44` 四项通过。API 2,372 项通过、1 项跳过，前端构建、Chrome 294 项及 Compose 回归通过。`python3 deploy/check.py` 13 项、`node --check deploy/libretv-password.cjs` 和 `git diff --check` 通过。
- `python3.12 workspace/T-FNOS-44/runtime_check.py both --shared-root <Docker 可挂载目录>` 验证无环境密码启动、网页设密和换密、家人入口、自动地址、旧密码及旧会话失效、仅重建 LibreTV 后密码保留。两种部署均用 Chrome 播放合成 HLS 样片。隔离测试覆盖旧环境密码兼容及密码文件损坏时保持锁定。
- 原试用容器、片源和密码均保留。未在真实局域网的第二台设备或外部片源复测。改动未提交或发布。

T-FNOS-43 · Codex。源码标准单装、电视版和源码合装随影视墙部署 LibreTV。设置页与观影入口按当前主机名和部署端口生成 HTTPS 地址，保留已有地址覆盖，清空后恢复自动地址。LibreTV 由私有环境文件设置独立密码。根目录现行 v1.3.0 镜像的部署文件未变更。

- `python3.12 -B .ai/agent.py verify --run development T-FNOS-43` 四项通过。API 2,371 项通过、1 项跳过，前端构建、Chrome 293 项与 Compose 回归均通过。Colima 验证使用 `SMART_HOME_TLS_TEST_ROOT` 下的共享测试目录。`git diff --check` 通过。
- `python3 deploy/check.py` 12 项通过。`python3.12 workspace/T-FNOS-43/runtime_check.py both --shared-root <Docker 可挂载目录>` 验证单装、合装的服务、原项目卷和挂载定义、真实 LibreTV 独立登录、设置覆盖与恢复、Chrome 合成 HLS 画面与测试音。隔离网关测试核对了凭据过滤、登录与退出的 Cookie、媒体请求头及证书热更新。临时服务、容器网络和卷均清理。文档的 31 段 Shell 示例及 22 个新增本地链接校验通过。
- 本机现有试用容器、原设置和片源保留。实播使用合成样片，未在第二台实际局域网设备或外部片源复测。本次改动未提交、推送或发布。

T-FNOS-42 · Codex，release P3。在线观影设置明确网页地址用于跳转，LibreTV 使用部署者单独设定的观看密码。部署指南补充设置和重建方式。本机已验证现有地址、独立登录、新标签页跳转及本地片库播放。源码预览标签为 `libretv-preview-1`，发布分支为 `fix/media-tvbox-pansou`。

- `python3.12 .ai/agent.py verify --run release T-FNOS-42` 四项通过。API 2,371 项通过、1 项跳过，前端构建、Chrome 292 项和隔离 Compose 通过。`git diff --check`、本机 ARM64 影视镜像构建、`node workspace/T-FNOS-39/browser.cjs` 与本机新版表单检查通过。
- GitHub 发布仅包含源码，片源和试用密码在本机。现有镜像按原版本提供。这轮未发布容器镜像，也未在其他设备实测。回退本机文案可恢复前一影视墙试用镜像并沿用原卷。

T-FNOS-41 · Codex，development P5。项目在线观影改为打开 LibreTV，影片详情和网盘共享片目会传入片名。管理员通过现有设置保存地址，也可用部署默认值。旧在线配置和 API 可用于旧客户端和回退。部署文档新增独立 Compose。正式实现已更新到本机试用，沿用原影视墙五个挂载、原 LibreTV 容器和已载入片源。

- `python3.12 .ai/agent.py verify --run development T-FNOS-41` 四项通过。API 2,371 项通过、1 项跳过，前端构建、Chrome 292 项、隔离 Compose 和两个 HTTPS 入口的地址鉴权通过。`apps/api/.venv/bin/python -B deploy/check.py` 10 项通过，`git diff --check` 通过。
- `docker buildx build --platform linux/arm64 --target smart-cinema --file deploy/product/Dockerfile --tag smart-home-cinema:media-t41-libretv --load .` 构建成功。试用 Compose 只重建影视墙服务，两个试用服务保持健康。`node workspace/T-FNOS-39/browser.cjs` 验证登录、设置和顶部跳转、影片与网盘片名、LibreTV 合成 HLS 样片解码和本地片库播放。`node workspace/T-FNOS-40/verify.cjs` 复测点播搜索、影片详情和五份直播清单。另用随机端口启动项目的独立 LibreTV Compose，核对密码校验已开启，结束后清理临时容器和网络。
- 未提交、推送或发布。其他设备的实际播放与投屏仍取决于 LibreTV 和观看终端，本轮未实测。需要回退本机试用时，用保存的 Compose 副本恢复前一影视墙镜像并沿用原挂载。

T-FNOS-40 · Codex，本机 LibreTV 通过部署配置预置 23 个点播源与 25 个直播源。两份源列表的点播数组相同。独立容器用 DNS-over-HTTPS 获取公网解析，点播和直播接口均继续拒绝回环地址。影视墙容器标识和健康状态复核一致。试用配置保留更新前副本，片源保存在 Git 忽略目录。

- `docker compose -f workspace/T-FNOS-38/compose.yaml config --quiet` 和按服务运行 `up -d --wait --pull never` 通过。独立 DNS 与 LibreTV 健康，DNS 服务无主机端口映射。`node workspace/T-FNOS-40/verify.cjs` 通过，搜索示例片名时 22 个源完成查询，20 个返回匹配结果，1 个超时。抽查的 3 个影片详情均返回播放线路，5 份直播清单均可解析，合成 HLS 样片解码 51 帧及测试音。`node workspace/T-FNOS-39/browser.cjs` 复核影视墙跳转和本地片库播放通过。
- 外部正片与直播频道的画面和音轨待实播。试用回退使用同目录的 `compose.before-sources.yaml` 重建原来的 LibreTV 服务。未提交、推送或发布。

T-FNOS-39 · Codex，本机影视墙试用版已切换到 LibreTV。顶部入口和设置在新标签页打开 LibreTV，影片详情和网盘片目带片名打开搜索。本地入口使用 `localhost`，将 LibreTV 浏览器会话和影视墙会话隔离。试用网页在忽略目录 `workspace/T-FNOS-39/` 构建，仅替换 `workspace/T-FNOS-26/` 的试用镜像标签。后端及五个原挂载相同，试用服务继续仅绑定本机。保留原镜像和 Compose 配置用于回退。

- `npm --prefix workspace/T-FNOS-39/web run build -- --mode cinema`、试用派生镜像构建、`docker compose -f workspace/T-FNOS-26/compose.yaml up -d --wait --no-deps --no-build --pull never cinema` 以及 `node workspace/T-FNOS-39/browser.cjs` 通过。Chrome 核对设置锚点、390 像素宽的顶部入口、影片详情、模拟网盘片目、LibreTV 样片视频和测试音，以及原本地影片解码。即使浏览器保存了旧在线模式也未触发旧在线接口。构建仍提示 HLS 分块超过 500 kB。
- 两个试用容器均健康，重启计数为 0。点播片目可用性仍待添加片源后复测。未提交、推送或发布。回退时还原试用 Compose 的 `smart-home-cinema:media-t37-preview` 镜像标签，再按同样方式重建单个影视墙容器。

T-FNOS-38 · Codex，本机试用已交付。以官方 LibreTV 2.24.6 固定镜像摘要在独立 Compose 项目启动，仅监听回环端口 28622。独立样片卷只读挂载，旧影视墙仍在 28621 健康运行。试用配置和检查脚本位于忽略目录 `workspace/T-FNOS-38/`。

- `docker compose config --quiet`、`docker compose up -d --wait --wait-timeout 45 --pull never` 和 `node workspace/T-FNOS-38/browser.cjs` 通过。Chrome 检查了密码登录、空源搜索提示和 640×360 合成 HLS 播放，确认超过两秒播放进度、51 帧及测试音解码。现有影视墙设置页仍返回 HTTP 200，两容器重启计数均为 0。
- 真实片目的命中和播放尚无点播源可实测。拿到可用的点播接口或订阅后，在试用版源管理导入并选常看片目验证，届时再评估替换入口。结束试用可在独立试用目录执行 `docker compose stop`。

T-FNOS-36 · Claude Code（接手 Codex P0–P2），development P5 完成。修复本机百度网盘网页扫码确认后的登录接口处理：补齐桌面浏览器请求头、PANWEB/BAIDUID 等 Cookie 与网盘专属 STOKEN；兼容网盘主页/首页地址、相对路径与 301、302、303、307、308 回跳；识别 text/html 包裹的 JSON 错误和验证码；长轮询在网关 502/503/504 或超时后继续等待。保留官方开放平台设备码入口，不修改其他网盘、真实账号凭据和用户数据。已提交并推送至 `fix/media-tvbox-pansou`，未合并或发布。

- `git diff --check`、`python3.12 -B .ai/agent.py check` 通过。`python3.12 -B .ai/agent.py verify --run development T-FNOS-36` 在将 `SMART_HOME_TLS_TEST_ROOT` 指向 Colima 共享目录内的临时子目录后同轮通过：后端 2,369 项通过、1 项跳过，网页生产构建，Chrome 浏览器 316 项，隔离 Compose（含可选 HTTPS 与独立影视墙）。临时证书目录、测试容器、网络与卷已清理。
- 专项 pytest 287 项通过：`test_fnos_baidu_qr.py`、`test_fnos_drive.py`、`test_transfer_baidu.py`、`test_fnos_bundles.py`、`test_fnos_skills.py`、`test_cloud_oauth.py`。覆盖浏览器请求头与 Cookie 白名单、五种重定向与相对回跳、text/html 包裹的过期与验证码、长轮询网关重试、阶段诊断不泄露凭据，以及官方设备码授权路径回归。
- P4 审查补充：删除未使用的 `_XHR`，统一 `transfer_baidu.py` 空行，为 HTML 包裹分支补验证码判断与测试，并增加相对回跳、`fnos_drive` 会话浏览器头断言；修改测试后重新运行完整验证并通过。
- 未验证：真实百度账号在目标网络完成手机确认后的完整扫码登录与网盘目录核对，需持有人复测；百度网页接口非官方，风控变化可能再次要求更新。官方开放平台入口仍需自备应用密钥。改动已在 `fix/media-tvbox-pansou` 分支提交并推送，未合并、未发布镜像或更新试用。

T-FNOS-37 · Codex，development P5 完成。修正 IPv4/IPv6 虚拟 DNS 混合返回时未提示备用 DNS 的问题；在线观影默认把 HTTP 地址改试同路径 HTTPS，并将原址 HTTP 和备用 DNS 收进高级网络选项。普通非公网解析仍拒绝。已更新本机隔离试用镜像 `smart-home-cinema:media-t37-preview` 与试用 Compose，保留原配置、证书和片库卷；仅本机回环可访问，未发布。

- `python3 .ai/agent.py verify --run development T-FNOS-37` 最终四项通过：API 2,370 项通过、1 项跳过；Web 构建通过；浏览器 316 项通过；隔离 Compose 通过。验证用 Colima 可挂载的临时 TLS 目录。HLS 构建块仍有超过 500 kB 的提示，未在本任务调整。
- 专项 API 回归 79 项及在线设置浏览器回归 3 项通过。对用户给出的 TVBox 地址只做了未保存的导入预览：普通 DNS 先正确提示代理虚拟地址并展开高级选项；启用备用 DNS 后找到 4 个站点，但跳过 49 个需专用插件的条目，未识别到可直放频道。未保存该源或发起转存。
- `docker buildx build --platform linux/arm64 --target smart-cinema --file deploy/product/Dockerfile --tag smart-home-cinema:media-t37-preview --load .` 成功。试用容器健康、重启次数为 0、端口仍限于 `127.0.0.1:28621`。真实网盘、PanSou 其他来源和最终视频播放仍待持有人验证。

T-FNOS-34 · Codex，development P5 完成。在影视工作树完成模型兼容、网盘多目录与大库续扫、网盘及本机和 NAS 版本对账、长剧分源补集、连续编号、评分、字幕与升级、别名和审核中心。默认智能，存疑手动核对。仅更新本机试用，未提交或发布。

- `git diff --check`、`python3.12 -B .ai/agent.py check` 通过。`python3.12 -B .ai/agent.py verify --run development T-FNOS-34` 首轮发现旧版整包路径限制和离线整理测试配置问题。分开分享读取与整包边界、补充隔离加密配置后，最终同轮后端 2,359 项、生产构建、浏览器 316 项和隔离 Compose 均通过。
- `docker buildx build --platform linux/arm64 --target smart-cinema --file deploy/product/Dockerfile --tag smart-home-cinema:media-t34-preview --load .` 成功。通过本地 Compose 更换单个试用服务，核对原挂载、订阅数量、HTTPS 健康状态与实际浏览器中的管理员入口。隔离试验用合成视频检查抽样、容器解码与单文件确认。三份重叠的模拟分享补齐六个已播集数并回读，重复刷新无额外写入。
- 无开发阻塞。真实账号配额和远程大库仍需持有人试用确认。升级前保存的模型基础地址需核对实际路径并重存才能启用后台模型。未主动使用真实模型计费或对用户网盘执行试验转存。

T-GIT-05 · Codex，已用 `git push origin HEAD:refs/heads/fix/media-tvbox-pansou` 将影视墙提交 `3d91224` 从基点 `cca8e59` 推送到 GitHub。包含 T-FNOS-31 至 33 的程序、测试和使用说明。保留主工作树，未合并或发布镜像。

- `git diff --cached --check`、`python3.12 -B .ai/agent.py check` 通过。业务文件指纹与 T-FNOS-33 四项验收记录一致，本次推送未重复运行全套测试。真实账号、个人模型和网盘远程抽样仍待持有人复测。

T-FNOS-33 · Codex，development P5 完成。合装版家庭订阅增加管理员按文件核对。弱线索单列，AI 按次授权，视频只读抽样。手动转存重新校验来源、文件和目录并核对回执。保留 T-FNOS-31/32 修改和试用数据，未提交或发布。

- `python3.12 -B .ai/agent.py verify --run development T-FNOS-33` 最终同轮四项通过。后端 2,201 项、网页构建、Chrome 302 项、隔离 Compose 通过。首次运行中更新流程备注导致验证记录保存失败，未改业务代码，完整重跑后记录成功。专项 pytest 369 项通过，另用独立测试库确认会话失效、写入前撤权、模拟百度与 115 单文件回执。
- `docker buildx build`、`python3.12 -B workspace/T-FNOS-33/switch.py` 保留挂载与订阅更新本机试用。浏览器验证管理员设置锚点、实际核对列表和手机布局。合成视频实测读取首尾 8 MiB，得到 1280×720、12 秒和三张画面。独立浏览器联调走通本机样本、模型建议和一次模拟转存。没有调用真实模型、读取用户视频或替用户转存。
- 试用容器健康。下一步由持有人试用个人模型与有权读取的夸克视频。远程样本及真实网盘写入未经实测，不阻塞本机试用。

T-FNOS-32 · Codex，development P5 完成。百度移动授权增加一次限定回跳，区分账号、授权、移动授权和网盘主页异常。PanSou 返回清单可用已核对的原片名复筛，核对文件时按同一实际文件去重，拒绝附属内容、冲突编号和季集。沿用 T-FNOS-31 本地修改，未合并、推送或发布。

- `python3.12 -B .ai/agent.py verify --run development T-FNOS-32` 四项通过，后端 2,091 项、网页构建、Chrome 295 项及 Compose。百度及网盘登录专项 110 项、搜索与转存专项 211 项通过。已调整模拟测试中对官方同域辅助字段的预期，保留跨域和存储隔离检查。`git diff --check` 和 `python3.12 -B .ai/agent.py check` 通过。
- 主机及试用容器的匿名请求均确认移动回跳被接受，未登录状态不会被认定为已授权。`docker buildx build` 和 `python3.12 -B workspace/T-FNOS-32/switch.py` 完成试用更新，挂载、订阅数量和健康检查正常。真实百度手机确认后的完整登录仍需账号持有人验证。未发起真实文件转存或播放。

T-FNOS-31 · Codex，development P5 完成。修复百度手机确认后的回调、网盘会话兼容性及换码提示。家庭订阅和详情按需核对分享，识别同一 TMDB 记录的原片名，剔除确认撤销的分享。管理员可给原有订阅逐条确认自动转存，也可从片库复用网盘转存目录做只读扫描，再决定是否共享。未合并、推送或发布。

- `python3.12 -B .ai/agent.py verify --run development T-FNOS-31` 同轮四项通过。后端 2,044 项、网页构建、Chrome 295 项及 Compose，构建保留大包提示。已修正首轮发现的本地整理待核对状态误判，并同步浏览器的授权提示断言。专项回归 130 项和订阅浏览器测试 7 项通过。`git diff --check`、`python3.12 -B .ai/agent.py check` 通过。
- `docker buildx build` 构建本机 ARM64 试用镜像。`python3.12 -B workspace/T-FNOS-31/switch_c.py` 保留原挂载及订阅数量。任务目录下 `node preview.cjs` 验证真实夸克分享清单、失效剔除、旧订阅授权入口和片库设置入口。`python3.12 -B workspace/T-FNOS-31/upgrade.py` 验证临时合装 v1.3.0 升级、旧候选保留、权限收回及重启恢复。未用真实网盘做转存或开启共享。百度匿名二维码、等待和模拟确认已验证，真实手机确认需账号持有人复测。磁力离线任务保留为可选后续方向。

T-GIT-04（影视墙开发版）· Codex，已将影视墙功能提交 `c7927ec` 推送到 GitHub 分支 `fix/media-tvbox-pansou`，基点为 `bd6fcf6`。包含 T-FNOS-24、25、27、30 的产品、测试与使用说明，未带入已撤回的 Cue 二创或本机试用数据。未合入主分支、未发布标签或镜像。

- `git diff --cached --check`、`python3.12 -B .ai/agent.py check` 通过。当前业务文件指纹与 T-FNOS-30 完整验证记录一致，本次推送未另跑全套。已用 `git push --set-upstream origin` 指定影视分支，并核对本地与远端跟踪引用。真实网盘和目标 NAS 的验证范围沿用 T-FNOS-30 交接记录。

T-FNOS-30 · Codex，development P5 完成。内置 PanSou 放宽试搜、主查及其他网盘补查的响应时限，区分慢响应、连接失败与异常应答。订阅详情和家庭订阅列表均可修改最低画质，无结果时也可保留原订阅重找。保留旧候选确认方式、用户暂停状态和写入保护。已更新本机原版试用镜像，未合并或发布。

- `python3.12 -B .ai/agent.py verify --run development T-FNOS-30` 同轮四项通过，后端 2,005 项、网页构建、Chrome 288 项及 Compose。前端保留大包提示。`git diff --check`、`python3.12 -B .ai/agent.py check` 通过。专项测试曾发现暂停时组件键冲突，已修复，画质和配套服务的浏览器专项 6 项复验通过。
- `docker buildx build --platform linux/arm64 --target smart-cinema --file deploy/product/Dockerfile --tag smart-home-cinema:media-t30-local --load .` 通过。使用本地忽略目录中的临时验证脚本，两版 `docker run --network none` 运行 `lag.py` 对比同一 5.6 秒延迟的模拟源，旧版试搜和后台均超时，新版均取得候选。`node live.cjs` 在独立容器中实测内置片单试搜 6.38 秒返回 25 条待核对分享，未新增订阅。另建独立测试订阅验证 4K 改 1080p 和不限，原记录重搜。
- `python3.12 -B workspace/T-FNOS-30/upgrade.py` 通过。临时合装 v1.3.0 旧订阅升级后从家庭端原位改画质，陈旧请求拒绝，重启后保留，权限撤销有效，中枢与五卷不变。`switch.py` 和 `node preview.cjs` 确认原试用卷、订阅数量、菜单及取消编辑，未替用户更改原订阅。未用真实网盘转存，外部来源可用性、目标 NAS 的网络和实际文件分辨率需在有权访问的环境继续核验。

T-FNOS-29 · Codex，已定向撤回 T-FNOS-28 本地试用。通过 `git apply --reverse --unidiff-zero` 还原涉及 Cue 的改动，移出试用构建目录。恢复后的业务源码指纹与 T-FNOS-27 验证记录完全一致。仅停止独立 Cue 试用容器，原版容器健康，保留所有数据卷。未变更主分支或发布。

- `git diff --check`、`python3.12 -B .ai/agent.py check` 和 `npm --prefix apps/web run build` 通过，保留已有大分块提示。用 `docker ps -a` 和 `curl` 确认原影视入口未登录时跳转到设置页并返回 200。未重跑全套回归，真实飞牛授权仍待实测。

T-FNOS-27 · Codex，development P5 完成。官方授权支持可信局域网 HTTP，预检并分类错误，保留原 HTTPS 校验。试用镜像已在本机更新，未发布。

- `apps/api/.venv/bin/python -B -m pytest -q apps/api/tests/test_fnos_official.py` 33 项，Chrome 专项 19 项通过。`python3.12 -B .ai/agent.py verify --run development T-FNOS-27` 同一轮通过后端 1,990 项、前端构建、Chrome 287 项与隔离 Compose，仍有大分块提示。
- `docker buildx build --platform linux/arm64 --target smart-cinema --file deploy/product/Dockerfile --tag smart-home-cinema:media-t27-local --load .` 通过。临时脚本 `workspace/T-FNOS-27/official-test.py` 使用模拟 NAS 和官方 CLI 实测两段式授权与会话恢复。原试用容器保留原卷更换镜像，容器实测明文可达，错填 HTTPS 能在授权前拦截。未读取或提交真实授权码。下一步另行实测真实 NAS 兑换、续签。

T-FNOS-26 · Codex，本机试用已交付。复用 T-FNOS-25 影视镜像，以独立模式在回环地址启动，不接入中枢或原有数据库。隔离的 Compose 配置、验证脚本与 Chrome 试用配置均在本地忽略目录，未改业务代码或发布。

- 在试用目录运行 `docker compose up -d --wait --no-build --pull never`、`python3.12 -B prepare.py`、`node browser.cjs` 和 `docker compose ps`。初次挂载的目录在虚拟机中不可见，改为已共享位置下新建的只读子目录。修正浏览器检查脚本对已登录状态与非空地址的判断后，实测登录、两条纠错来源、22 秒合成样片的站内解码和填写片源地址后显示检查按钮。容器健康，独立 Chrome 窗口已启动，原环境不变。
- 未保存第三方片源或连接真实网盘、NAS。试用期间保持运行，结束后可在专用试用目录执行 `docker compose stop` 保留试用数据。

T-FNOS-25 · Codex，development P5。在 `fix/media-tvbox-pansou` 工作树继续 T-FNOS-24，保留原 HTTP 和 PanSou 改动。网盘、本机和 NAS 使用共同识别与纠错，已有影片和新下载均支持。支持 TVBox 备用 DNS、HTTP 授权、HLS 站内分片和 HTTPS 单文件备用中转。未发布，未修改用户部署。

- 审阅 `.ai/verification.json` 后运行 `python3.12 -B .ai/agent.py verify --run development T-FNOS-25`。首轮发现相对路径解析接受了省略协议的跨站 URL，修复后重新运行。第二轮后端 1,974 项、前端构建、Chrome 285 项通过，Compose 发现开发镜像遗漏新文件。已补齐两份 `.dockerignore` 清单，`apps/api/.venv/bin/python -B deploy/check.py Deploy.test_fnos_wall_build_inputs Deploy.test_fnos_wall_gateway` 两项及前后端镜像缓存构建通过。最终同一轮四项均通过，后端 1,974 项、前端构建、Chrome 285 项、隔离 Compose 访问控制、HTTPS、重建持久化和独立影视墙全部通过。Vite 仍提示有分块超过 500 kB。`git diff --check` 和 `python3.12 -B .ai/agent.py check` 通过。
- `docker buildx build --platform linux/arm64 --target smart-cinema --file deploy/product/Dockerfile --tag smart-home-cinema:media-t25-local --load .` 及 `python3.12 -B deploy/media_smoke.py smart-home-cinema:media-t25-local` 通过。从 v1.3.0 隔离合装环境只换影视镜像，保留中枢、权限、设置、账户、房间与原有五卷，校验 PanSou 启停、重启和撤权。`docker buildx build --platform linux/amd64 --target smart-cinema --file deploy/product/Dockerfile --output=type=cacheonly .` 构建通过，未运行 AMD64 容器。
- 使用临时脚本 `python3.12 -B workspace/T-FNOS-25/folders_smoke.py` 在 ARM64 隔离合装容器验证后台扫描。原电影立即可见，已纠正剧集约 91 秒入库，新加入下一集约 180 秒入库，同名中文字幕复制、保留原件、跳过未完成文件和撤销成员权限后拒绝访问均通过。
- 32 条入口在开发机系统 DNS 下全部得到虚拟地址。启用备用 DNS 并修正一处拼写后，首次批量有 11 条检出站点，去重后 24 站。第二次分组重查又有 4 条检出。抽测 5 个点播站点中 4 个返回 HLS 候选，未请求第三方正片。临时 FFmpeg 无声样片经中转 API 重写清单并读取 4 段后，Chrome 390 像素宽页面验证播放进度与解码帧，未测真实网盘、NAS 或外部播放器。
- 无开发阻塞。网盘使用模拟接口，夸克复制仍为实验功能，网盘共享只提供片目。下一步在已授权的真实网盘、NAS 与目标网络核对同盘复制权限、断线恢复、源站响应与实机解码。

T-FNOS-24 · Codex，development P5。在 fix/media-tvbox-pansou 工作树实现 TVBox 公网 HTTP 原址检查及站点搜索、单仓多仓标题和部分非标准配置解析、合装内置与外接 PanSou 表单区分。保留 HTTPS 视频、原有站点和 DNS 公网校验。未合并或发布，未修改目标机器。恢复旧版之前可移除新增的 HTTP 站点。

- 审阅验证配置后执行 `python3.12 -B .ai/agent.py verify --run development T-FNOS-24`。首轮两项旧 CMS 测试失败，已改为在选定的 HTTP 站点上单独保存许可。再次运行同一命令，后端及部署 1,920 项、Web 构建、Chrome 274 项、隔离 Compose 重建持久化、HTTPS 和影视权限检查全部通过。构建仍有大分块提示。另运行 `apps/api/.venv/bin/python -B -m pytest -q` 指定 tvbox、online、sites、companion、receive 与 providers 共 129 项通过。四组前端专项测试 39 项通过。`git diff --check` 和 `python3.12 -B .ai/agent.py check` 通过。
- 用现有与开发版导入器核对 32 个入口。11 个 HTTP 原址能进入 DNS 检查，20 条 HTTPS 同样进入 DNS，1 条缺斜杠。当前测试网络 DNS 公网校验不通过，实际导入成功 0 条。普通客户端另行读取指定配置，校正拼写并复核部分跳转后，其中 20 份可解析站点列表、3 份可解析子仓。未验证外站可播放数量。下一步在返回真实公网地址的目标环境按预览、选站、搜片、出画面分步验收。
- 对照 Cue 与 MoviePilot，使用虚构文件名验证本地识别和网盘规则，错名纠正及多版本整理仅为建议。FFmpeg 生成的三份无声样片在本机 Chrome 出画面。未测试真实网盘、物理 NAS、外接播放器或电视。

T-DIST-17 · Codex 完成 release P3。在 [Docker Hub](https://hub.docker.com/r/zhqnboutlook/smart-home/tags) 发布中枢 `v1.3.0` 和影视墙 `cinema-v1.3.0`，索引分别为 `sha256:665c5fcfdfebe4e74a6449b264e0bb52fb355a8e80495db56927f2f79507bd03` 和 `sha256:b6a005c0e1e02d3945b60364d004a704ebf9e5796828a60fca77454844288c8d`。主线基点 `9c242d4`。保留 v1.1.0、v1.2.0 标签及现有部署，未修改 latest。更新根 Compose、首页及升级说明，未改用户机器。

- `python3.12 -B .ai/agent.py verify --run release T-DIST-17` 同轮四项通过，含后端及部署 1,916 项、Web 构建、Chrome 272 项和隔离 Compose 持久化、HTTPS 与独立影视墙权限验证。构建仍有大分块提示。另跑 `apps/api/tests/test_dockerhub.py` 与两组部署测试，53 项通过。使用 `deploy/box.py --check-root`、`docker compose config --images`、`git diff --check`，核对两版旧配置除标签外完全一致。
- 从干净源码及本次许可说明执行 `docker buildx build --platform linux/amd64,linux/arm64 --target smart-cinema`，核对两个平台全部镜像层、配置与程序，复用 v1.2.0 中枢的双架构索引。构建时 shell 对本地标签的解析有误，已按摘要更正并删除临时别名。用 `docker image push` 仅发布两个正式标签。空白凭据运行 `docker-buildx imagetools inspect --raw` 与 `docker pull --platform` 检查两份索引、四个架构摘要。拉取复用了本地缓存的层。发布登录已注销。
- `tests/auto_lan_smoke.py` 测试原生 ARM64 及模拟 AMD64。临时验证工具在 `workspace/T-DIST-17/`，使用独立项目与临时卷。v1.2.0 升级合装与仅替换影视服务、v1.1.0 升级合装均保留原卷、证书、账号、影视设置、户型和模拟设备绑定。将四个持久卷的备份恢复到新建空卷后，旧版登录、权限及密钥复核通过。另用公开影视镜像运行 `deploy/media_smoke.py`，默认关闭、启停、重启恢复与撤权复验通过。下一步在实际 NAS 上核对目录和授权。

T-GIT-03 · Codex 将 `research/media-fnos` 的 `ee3e400` 合入 `main`，以 `64bc664` 为主线基点。范围为影视分支的 TVBox、站内播放、NAS 片库与合装内置配套服务。仅推送主分支，不改版本标签和线上部署。暂停的导入草稿与原有本地分支清理记录均未纳入。

- `python3.12 -B .ai/agent.py verify --run development T-GIT-03` 最终同一轮通过。API 及部署 1,916 项、网页构建、Chrome 272 项、隔离 Compose 的持久化、HTTPS、权限与投屏检查。前端构建仍提示部分分块大于 500 kB。首轮 7 项主线测试仍调用旧读取函数，改用实际的 TVBox 搜索入口并保留断言，`test_providers.py`、`test_fnos_tvbox.py`、`test_fnos_online.py` 联测 38 项通过。第二轮 Compose 的证书测试目录不在 Colima 共享范围。使用现有共享范围内的独立临时目录设置 `SMART_HOME_TLS_TEST_ROOT`，单独运行 `tests/lan_smoke.py`、`tests/fnos_smoke.py` 通过后再完整复验。
- `apps/api/.venv/bin/python -B -m pytest -q deploy/test_media_setup.py deploy/test_media_guard.py --tb=short` 通过 29 项，`apps/api/.venv/bin/python -B deploy/check.py` 通过 9 项。原生投屏及首次设置单独回归 9 项通过。根与开发 Compose 配置检查通过。另在只含 Git 索引文件的临时副本上运行影视、片源及部署专项测试，128 项通过，与前述用例有重叠。
- `git checkout-index` 导出干净副本，`docker buildx build --target smart-cinema` 构建双架构。以 `python3.12 -B deploy/media_smoke.py` 验证 v1.2.0 升级 ARM64 及 v1.1.0 升级 AMD64（模拟执行）。两项均只替换影视服务，账号、房间、证书、权限、设置与五个卷保留。找片默认关闭，启停与重启保持设置。补测用自制短片通过家人入口读取已有 MP4、下载自动整理、AVI 转换及撤权阻断。
- 下一步见[已知问题](issues.md)。本次未发布镜像，首页 Compose 仍使用 v1.2.0。

T-GIT-02 · Codex 将 T-32 和 T-DIST-16 的改动直接提交到 `main`。开发时已在主分支上，本地和远端的共同基点为 `83847cb`。功能提交 `b983295` 的验证输入与 T-DIST-16 全套验证一致，根目录 `compose.yaml` 与 v1.2.0 交付包逐字节相同。

- 从 `git archive b983295` 导出干净副本，复用已安装的依赖。`apps/api/.venv/bin/python -m pytest -q apps/api/tests` 通过 1,840 项，`npm --prefix apps/web run build` 成功，`npm --prefix apps/web run test:e2e -- spatial level-snap.spec.ts home-entry.spec.ts --reporter=dot --max-failures=2` 通过 109 项。
- `python3.12 deploy/box.py --repository docker.io/zhqnboutlook/smart-home --tag v1.2.0 --check-root`、`docker compose config --images`、`docker compose -f compose.dev.yaml config --quiet`、`python3.12 .ai/agent.py check` 和 `git diff --check origin/main..HEAD` 均通过。
- 仅向 `origin/main` 推送本次提交，保留其他本地修改。未重发镜像或改动在用设备。原卷升级和回退演练见 T-DIST-16，目标设备上的真实户型及灯具仍待现场复核。

T-DIST-16 · Codex 完成 release P3。在 [Docker Hub](https://hub.docker.com/r/zhqnboutlook/smart-home/tags) 发布中枢 `v1.2.0` 和影视墙 `cinema-v1.2.0`，对应索引为 `sha256:665c5fcfdfebe4e74a6449b264e0bb52fb355a8e80495db56927f2f79507bd03` 和 `sha256:5472c2bb62256cf2dd62cfbbc574cac26d0fc6b42fd119e3c2d85e7a1190ed24`。中枢基于 83847cb 加本地 T-32 改动，影视墙沿用上版镜像。旧版两标签摘要不变，未动 latest。未提交、推送 Git 或升级用户设备。

- `python3.12 .ai/agent.py verify --run release T-DIST-16` 同轮四项通过，含 1,840 项后端及部署测试、前端构建、263 项 Playwright 测试和独立 Compose 回归。另通过 `git diff --check`、`python3.12 .ai/agent.py check`、`docker compose config --images` 和 `python3.12 deploy/box.py --repository docker.io/zhqnboutlook/smart-home --tag v1.2.0 --check-root`。
- `docker buildx build --platform linux/amd64,linux/arm64 --provenance=false --sbom=false --load --file deploy/product/Dockerfile --target smart-home --tag docker.io/zhqnboutlook/smart-home:v1.2.0 .` 构建中枢。检查清单、镜像层、应用文件和许可。两次 `docker manifest inspect` 确认候选标签空闲后分别 `docker image push`。空白配置运行 `docker-buildx imagetools inspect --raw` 与 `docker pull --platform`，两个索引和四份平台摘要均一致，本地已有部分镜像层。已清理临时登录。
- 在推送前及匿名拉取后，分别用 `python3.12 -B tests/auto_lan_smoke.py --compose workspace/T-DIST-16/candidate/compose.yaml --platform linux/arm64` 和 `python3.12 -B workspace/T-DIST-16/upgrade.py --old docker.io/zhqnboutlook/smart-home:v1.1.0 --new docker.io/zhqnboutlook/smart-home:v1.2.0 --platform linux/arm64`，另以 linux/amd64 运行。原生 ARM64 和模拟 AMD64 合装、换址、原卷升级、门与家具、管理员和成员权限、模拟 HA 绑定与密钥、重启、转换和恢复均通过。
- `python3.12 -B workspace/T-DIST-16/test_backup.py` 验证在 ARM64 原卷仅更换中枢后核对数据，再用备份恢复到另一组空卷启动 v1.1.0，原账号、证书、绑定、完整户型及影视访问正常。本地交付 `workspace/T-DIST-16/smart-home-v1.2.0.zip`，含更新指南、备份和比对脚本、默认安装配置、清单及校验值。已检查解压及配置。无发布阻塞。部署者下一步按[原卷更新说明](../../README.md#停机备份与升级)在目标机备份、升级并复核真机和实灯。异常时停止服务，保留现场副本，以原配置和升级前整套卷备份回退。

T-32 · 整层户型设计与旧图自动转换。Codex 完成 development P5 本地交接。先画楼层外框，再用隔墙或虚线划分。点共墙可设置房门、开放门洞或无墙分区。旧图按原坐标打开，保存时一次创建新房间、备份原图和更新布局。详见[操作说明](../home.md#整层设计和旧图恢复)。

- 样例为 7 × 6 米。三室面积 24、9、9 平方米。竖墙左移 30 厘米后，两侧宽 3.70、3.30 米，门随墙移动。墙碰到沙发时标红并复位，家具位置、灯具绑定和撤销记录不变。跨过门位会改变邻房的移墙操作被拒绝。切换虚线保留独立区域和授权。
- `python3.12 .ai/agent.py verify --run development T-32` 最终同轮通过 1,840 项后端及部署测试、前端构建、263 项 Playwright 测试、Compose 中枢与独立影视墙回归。包含旧图转换、保留卷重建、恢复原图、HTTPS 和双会话模拟灯控。此前测试清理被共墙删除保护阻止，改为先移出图纸。并发断言已统一用 v3 比较升级和备份状态。Colima 证书测试使用 `SMART_HOME_TLS_TEST_ROOT` 指向独立的可挂载临时子目录，已清理。
- `git diff --check`、`python3.12 .ai/agent.py check`、在 apps/web 下执行 `./node_modules/.bin/tsc --noEmit` 及 `docker buildx build --file deploy/product/Dockerfile --target smart-home --output=type=cacheonly --progress plain .` 通过。常规构建仍提示部分资源超过 500 kB。
- 本地补测 `apps/web/node_modules/.bin/playwright test --config workspace/T-32/playwright.config.cjs --reporter=line` 使用两次独立临时库，覆盖触控拖门、撤销、换端恢复，以及移墙与关联灯具两种提交顺序。均为先提交成功、后提交返回 409，重载后可继续。编辑发出零条控灯请求，主动开关一次发出一条。`PYTHONPATH=apps/api:apps/api/tests apps/api/.venv/bin/python -B workspace/T-32/rollback.py` 验证备份、布局及贴图引用写入中断时完整回滚，缺失模型或贴图时拒绝恢复。18 条验收记录和截图只存本地 `workspace/T-32/`。
- 本地无阻塞。未发布或部署，未接触家庭在线数据。下一步用隔离副本在目标设备上复核旧图升级、真实手机和平板手势与渲染、家庭网络及真实灯具双端回报。使用限制见[遗留问题](issues.md)。

T-GIT-01 · 分支清理。用 `git rev-list --left-right --count`、`git merge-base --is-ancestor`、`git worktree list` 和 `git status --porcelain` 核对，未发现打开的 PR。删除本地和远端的 `feat/box-compose`、`feat/docker-release`、`feat/phase-2-local-auth`、`release/ghcr-v1.0.0`，另删除仅在本地的 `backup/main-before-t31` 和 `feat/dockerhub-deploy`。所有分支顶端提交均在 main 中，三个干净工作树在原提交分离 HEAD，保留目录和文件。清理前记录保存在本地 `workspace/T-GIT-01/before.json`。

`git ls-remote --symref` 和 `git branch -av` 复查通过。本地与远端均保留 `main`、有独立提交的 `research/ha-cn` 和有未完成工作的 `research/media-fnos`。保留所有标签。六个附加工作树的提交、待提交改动、未跟踪文件及忽略文件列表复核一致。未改业务代码或运行服务，无需业务回归。

T-DIST-15 · release P3。主分支根配置与 v1.1.0 安装包逐字节一致。[首页](../../README.md#全新安装)三条命令供新装使用。GitHub 已公开，匿名 API 和 Git 均确认默认分支为 `main`。审查基点 `0c4bec7` 可达的 78 个提交、2,114 个文件对象及本次差异，未发现明确的真实凭据或家庭数据。检查过远端分支、标签、协作及构建产物元数据，没有逐条审计历史运行日志。仅更新主分支，未重新发布镜像或创建 Git 标签。

- `python3.12 .ai/agent.py verify --run release T-DIST-15` 最终同轮四项通过，含 1,825 项后端和部署测试、网页构建、237 项浏览器测试和独立 Compose 回归。`python3.12 deploy/box.py --repository docker.io/zhqnboutlook/smart-home --tag v1.1.0 --check-root`、`docker compose config --quiet`、`git diff --check` 通过。另检查 135 个本地链接、20 段 Shell 示例、工作流 YAML 及演练镜像映射。
- 在匿名克隆的副本应用候选改动，使用空白 ARM64 Linux Docker 引擎和原端口执行 `docker compose up -d`。两个公开镜像均拉取成功且健康。通过临时机 DHCP 地址直连三个入口，证书指纹、首次注册、未授权拒绝、授权后观看页和片单接口均通过。未修改安装文件或准备环境文件。公开提交复验使用同样的空白条件，验收日志保存在本机 `workspace/T-DIST-15/`。
- 初次临时机分配系统盘时可用空间耗尽，原虚拟机发生读写错误。释放临时盘后，经授权重启原 Colima 和原容器，容器、镜像和挂载标识相同。两个服务健康，首页和 API 返回 200，SQLite 完整性与 Docker 网络检查通过。改用小型隔离测试机，Docker 引擎沿用该机网络代理。各实机覆盖范围见 T-DIST-13。若新装异常，保留已有卷和版本，由维护者核查配置与镜像摘要。

T-DIST-14 · release P3。基于 `main` 的 `0c4bec7`，分别用 `docker image push` 向 [zhqnboutlook/smart-home](https://hub.docker.com/r/zhqnboutlook/smart-home/tags) 发布中枢 `v1.1.0` 和影视墙 `cinema-v1.1.0`，未设 latest。推送前用 `docker manifest inspect` 确认两个标签均未占用。两个索引摘要依次为 `sha256:f8a581e2a1ce8ac5559ea927a313965d55a037de6acf1b358b6d2957dbbf0fb8`、`sha256:5472c2bb62256cf2dd62cfbbc574cac26d0fc6b42fd119e3c2d85e7a1190ed24`。已清除本次临时登录。

- `python3.12 .ai/agent.py verify --run release T-DIST-14` 四项通过，含 1,824 项后端和部署测试、网页构建、237 项 Chrome 测试、独立 Compose 回归。用 T-DIST-13 验收过的平台镜像组装 OCI 索引，校验归档、清单、镜像层、应用文件和许可。未重建或替换镜像层。
- 用空白 Docker 配置执行 `docker-buildx imagetools inspect --raw` 和 `docker pull --platform`。两份索引、四份平台清单与匿名拉取结果一致，本地引擎已有镜像层。Docker Hub 公开列表两项均为 active，初查总数字段显示 1。推送前后分别执行 `python3.12 tests/auto_lan_smoke.py --compose workspace/T-DIST-14/compose.yaml --platform linux/arm64` 及对应的 `linux/amd64`，原生 ARM64 与模拟 AMD64 合装、证书核对、换址、首注、绑定、撤权和保留卷重建通过。临时测试资源已清理。
- 本地 `workspace/T-DIST-14/smart-home-v1.1.0.zip` 包含安装说明、Compose、镜像清单和校验值。解压后 `docker compose config` 与文件校验通过。发布镜像时根配置仍用本地测试标签，后续更新见 T-DIST-15。该阶段未新建 Git 标签、推送 Git 或升级设备。若发现问题，停止分发此安装包，保留旧安装和卷，修复后用新版本发布。实机验收见 T-DIST-13。

T-DIST-12 · [v1.0.0](https://github.com/Treasoni/smart-home/tree/v1.0.0) 对应提交 `1721361`，已快进合入 `main`。保留开发及发布分支。[只读预检](https://github.com/Treasoni/smart-home/actions/runs/52527914988)与[正式发布](https://github.com/Treasoni/smart-home/actions/runs/52528067328)均通过。发布前后两个 GHCR 包均为私有。未升级客户设备。

`python3 .ai/agent.py verify --run release T-DIST-12` 四项通过，含 1,784 项后端及部署测试、网页构建、237 项浏览器测试、隔离 Compose 验收。两份工作流用 actionlint 检查通过。本地临时仓库实测两个双架构样本按摘要添加 latest 后保持一致。三份 YAML 用两组内网 IP 逐一执行 `docker compose config`，核对版本、服务、端口和地址通过。ZIP 六个文件与校验值已检查。

- [云端回归](https://github.com/Treasoni/smart-home/actions/runs/52528067328/job/162514117724)同样通过 1,784 项后端和部署测试、237 项浏览器测试、构建及容器验收。[AMD64](https://github.com/Treasoni/smart-home/actions/runs/52528067328/job/162530091782) 和 [ARM64 模拟运行](https://github.com/Treasoni/smart-home/actions/runs/52528067328/job/162530091834) 均拒绝匿名拉取，使用只读权限下载的版本摘要与发布清单一致。中枢单装、影视墙单装、合装、升级都通过，含首次设置、持久化、授权、免登、撤权、退出及停用旧共用登录。本轮 ARM64 未触发延长健康检查的重试。
- [标签复核](https://github.com/Treasoni/smart-home/actions/runs/52528067328/job/162533311064)确认两个包先前均无 latest。每个包的 `v1.0.0` 和 `latest` 对应同一个双架构镜像索引。中枢为 `sha256:218862259d6d8726504a4c1d3d034494fbad54c761f95ec8eed07080f41eaaf7`，影视墙为 `sha256:d6e1036ca265873add774ae493f8c309c5a8c8f91f0463d8377b6b64900ac87b`。两个 Actions 产物均已上传。用 Actions 内层 ZIP 的 SHA-256 在本地执行 `shasum -a 256 -c` 通过。
- 首次正式发布，无上一稳定版。维护者应在目标 NAS 验证实际下载、手机证书及投屏。已有客户更新前需停机备份原卷、设置和密钥，如登录或数据异常应暂停交付，按原项目、旧版文件和备份成套恢复。保留原测试版 `ghcr-test-853cbf3fe086`，不要删除卷或移动版本标签。

T-DIST-11 · 已用 `git merge --ff-only feat/box-compose` 将五个提交合入 `main`，保留开发分支。主分支另行更新入口、盒子安装、手机登录、影视使用、权限与迁移说明。没有重新发布镜像或改动客户设备。

- [分支回归与演练](https://github.com/Treasoni/smart-home/actions/runs/52520371966)通过，含 1,760 项 API 和部署测试、网页构建、237 项浏览器测试与容器回归。[两平台只读复验](https://github.com/Treasoni/smart-home/actions/runs/52520372163)通过。镜像版本仍为 `ghcr-test-853cbf3fe086`，后续改动只涉及验证、工作流和说明。
- `git diff --check`、8 份文档的 190 处本地链接和 30 个命令示例的 `bash -n` 检查通过。对三份成品文件分别用两个内网地址运行 `docker compose config`，核对镜像与绑定端口。新版安装 ZIP 只变更「先读我.txt」，图解与安装文件均保持原样。
- `python3 .ai/agent.py check` 在开发工作区通过。主工作区的 `check` 与 `preview` 显示 4 份被忽略的本机 Claude 和 Codex Hook 配置待同步。本次没有改动公共源或本机配置。
- ARM64 的模拟合装及升级需要将单次探测限时放宽到 15 秒。原生 ARM64 本地构建按默认值通过。下一步在目标 NAS 实测下载、证书、手机访问和真实投屏。

T-DIST-10 · `feat/box-compose` 已交付无屏首次设置、三份独立 Compose、中枢影视免登和按成员授权，修复强制关机后中枢无法重新启动的问题。此阶段未发正式版、未更新 latest。后续合并见 T-DIST-11。

- [独立回拉复验](https://github.com/Treasoni/smart-home/actions/runs/52520372163)用提交 `afb3ee7` 核对了 `ghcr-test-853cbf3fe086` 的两条发布摘要、平台、匿名拒绝和只读下载。AMD64 和 ARM64 各自通过中枢单装、影视墙单装、合装和升级。QEMU 合装、升级时两容器均无重启或内存耗尽，探测连续超时后只在模拟环境将单次时限由 4 秒改为 15 秒重试通过。原生 ARM64 本地构建按默认时限通过。成品 ZIP 六份文件校验通过，三份 YAML 分别用两组 IP 检查了地址、镜像和端口。[复验脚本提交的附加回归](https://github.com/Treasoni/smart-home/actions/runs/52520371966)独立运行，产品镜像与模板未变。
- [首次分支演练](https://github.com/Treasoni/smart-home/actions/runs/52490859481)通过。[首次标签验证](https://github.com/Treasoni/smart-home/actions/runs/52496863960)有一项设备心跳用例超时，未执行发布。保留失败的旧标签。

- 设备断线会清空旧状态。心跳测试改为等待读取设备的响应完成，再核对开关存在且已关闭，保留重连和防止重复写入的断言。[第二次分支演练](https://github.com/Treasoni/smart-home/actions/runs/52501894894)通过。[第二次标签验证](https://github.com/Treasoni/smart-home/actions/runs/52505073143)因心跳提前超时未发布。对照测试加入 9.5 秒真实延迟，原用例复现提前断开，场景加载后暂停模拟时钟的用例通过。`npm --prefix apps/web run test:e2e -- e2e/device-events.spec.ts --grep 心跳维持 --repeat-each=10 --workers=1` 连续 10 次通过。
- 提交 `853cbf3` [演练](https://github.com/Treasoni/smart-home/actions/runs/52510470560)通过后，[测试发布](https://github.com/Treasoni/smart-home/actions/runs/52513138372)将两个私有镜像推到 `ghcr-test-853cbf3fe086`。AMD64 通过，ARM64 首轮合装未通过健康检查，单独重跑任务显示跳过。增加只读复验工作流，按原标签和两条原始摘要回拉，未重发镜像。
- 补充诊断后重跑 `apps/api/.venv/bin/python3 .ai/agent.py verify --run development T-DIST-10` 四项通过，含 1,760 项 API 和部署测试、Web 构建、237 项浏览器测试和原有 Compose 回归。`git diff --cached --check` 通过。
- 另用 `tests/release_smoke.py` 的安装与恢复流程，在本地用 T-DIST-08 与本次两组不同的 ARM64 镜像执行跨版本升级和回退，验证原账号、房间、管理密码、设置密钥及证书保留，错误镜像启动失败后自动恢复。
- `tests/box_smoke.py --directory <安装文件目录> --platform linux/arm64` 在独立项目验证首次注册、重建、单装升级合装、保留数据、拒绝旧密码、实际片单、成员授权及撤权、退出和停用。隔离容器强制停止中枢，确认拒绝观看。中枢重启后原会话可再次观看。
- Chrome 用本机 ARM64 镜像及模拟手机窗口走通创建管理员、设置影视墙、添加家人、授权、点击「影视」、播放本地测试短片和撤权。未连接真实片源、电视或客户 NAS。旧安装包 `tests/release_smoke.py` 的升级、回退、迁移验证通过。`deploy/check.py` 的 9 项检查、actionlint、离线图解的 6 种屏宽和两页 PDF 检查通过。

T-DIST-09 · 新手文档调整完成。首页按已有网址、安装包、测试镜像和源码分流，安装包内的说明可独立阅读。中控、影视墙和家庭访问手册补齐首次操作、账号权限和常见问题。新增[两页图解](../quick-start.pdf)和[手机离线版](../quick-start.html)，供单独交付。离线版的 6 张内嵌截图和两处页面跳转已核对。未改应用和工作流。

- `git diff --check`、7 份用户文档的 166 处本地链接、45 个 Shell 示例的 `bash -n` 语法检查通过。用 `deploy.build_release.build` 构造本地测试包，运行 `sha256sum -c`、解压、清单校验及 `manage.py --help`，核对 10 条管理命令参数。`apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_release_package.py apps/api/tests/test_release_manage.py` 通过 100 项。
- `apps/api/.venv/bin/python3 -B tests/release_smoke.py --home smart-home-dist-08:latest --cinema smart-cinema-dist-08:latest` 验证独立安装、升级、回退、失败恢复和迁移。Chrome 对本机 ARM64 镜像实测建房、保存示例布局、配对、选片收藏和家人登录。`pdfinfo`、`pdftoppm`、`pdftotext` 核对两页图解，离线网页版检查 320 至 1024 像素视口。测试资源已清理。
- 未重新发布镜像，未验证实体手机、家庭设备、外部片源和真实客户网络。无文档交付阻塞。下一步可让首次使用者独立试读并记录卡住的步骤。

T-DIST-08 · 两款产品各用一个镜像。开发分支 `feat/docker-release` 的 `2cd1d24` 在 [GHCR 实测](https://github.com/Treasoni/smart-home/actions/runs/52445783804) 和 [分支演练](https://github.com/Treasoni/smart-home/actions/runs/52445783747) 通过后，使用 `git merge --ff-only feat/docker-release` 合入 `main`。保留开发分支与独立工作树。P5 交接仅补充验收记录。

- **私有发布**　测试标签 `ghcr-test-2cd1d2496e0d`。两个包均为私有，匿名拉取被拒绝。AMD64 按标签、ARM64 按摘要用只读权限下载，核对平台和摘要后，`python3 tests/product_smoke.py` 分别验证独立启动、页面、接口隔离、首次设置与重启登录。ARM64 使用 QEMU。未上传客户包或发布正式版。
- **本机验证**　`apps/api/.venv/bin/python3 .ai/agent.py verify --run development T-DIST-08` 通过 1,744 项后端和部署测试、前端构建、232 项浏览器测试及 Compose 验收。`actionlint`、14 组工作流条件、`git diff --check` 和开发工作树的配置检查均通过。
- **安装和恢复**　ARM64 本机构建两个产品，用 `tests/product_smoke.py`、`tests/release_smoke.py` 和 Chrome 检查独立安装、首次设置、升级、错误镜像自动恢复及迁移。另用旧版 `40417b1` 的部署工具做两款产品的跨版本升级和回退，运行容器数均为 2 → 1 → 2，账号、房间、影视墙密钥和证书保留。
- **复核**　移除电视发现通信卷的额外可写挂载后重新通过完整验收。实测中控局域网 HTTPS、产品错配拦截、飞牛工具开关和投屏发现服务。影视墙后端可连接套接字且不能写入通信卷。未接触客户主机，真实网络与设备验证见[待验证事项](issues.md)。软件授权暂缓。
- **本地配置**　主工作树的 `.ai/agent.py check` 提示四个未纳入 Git 的 Codex 和 Claude Hook 配置文件待同步。`preview` 确认范围，合并前后 `.ai` 公共源相同，保留本机设置。

T-DIST-07 · 合并交接。整理任务、进度、决策、问题和变更记录。合并前 `main` 为 `ac9d405`，已通过验收的功能提交为 `648adab`。`git merge-base --is-ancestor main HEAD` 确认可以快进合并，`git diff --check` 和 `apps/api/.venv/bin/python3 .ai/agent.py check` 通过。本次仅补齐文档，保留 `feat/docker-release` 和独立工作树，不创建发布标签。后续在目标 NAS 上核对安装和升级。

T-DIST-06 · [GHCR 私有镜像工作流](../../deploy/ghcr-actions.md)通过实际发布和下载测试。源码仓库已恢复私有，匿名访问仓库 API 返回 404。未发布正式版本，未改动客户部署，软件授权暂缓。

- **验收结果**　`648adab` 的[分支演练](https://github.com/Treasoni/smart-home/actions/runs/52437305571)和[测试发布](https://github.com/Treasoni/smart-home/actions/runs/52437305373)均成功。验收标签为 `ghcr-test-648adabd40ad`。三种镜像在推送前后均为私有。六次匿名下载均被拒绝，六次只读下载均通过架构和摘要核对。正式发布任务跳过，制品列表为空。
- **问题处理**　[首次测试](https://github.com/Treasoni/smart-home/actions/runs/52433799101)已推送 `ghcr-test-9eb439524aaa`，同机拉取第二种架构时发生摘要冲突，随后改为分机验证。分支演练的设备心跳测试曾超时，`npm --prefix apps/web run test:e2e -- e2e/device-events.spec.ts:145 --repeat-each=5 --workers=1` 五次通过，[原任务重跑](https://github.com/Treasoni/smart-home/actions/runs/52433799011)也通过。
- **本机验证**　`actionlint`、`git diff --check`、14 组触发条件和权限检查通过。`apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_release_*.py` 通过 118 项。首次验收因修正端口检查主动停止，第二次因证书目录未共享而失败。通过 `SMART_HOME_TLS_TEST_ROOT` 指定可挂载的临时目录后，两版 `apps/api/.venv/bin/python3 .ai/agent.py verify --run development T-DIST-06` 均通过，包含 1728 项 Python 测试、Web 构建、232 项浏览器测试及 Compose 回归。

T-DIST-05 · [GitHub Actions 演练与 Harbor 接入](../../deploy/harbor-actions.md)完成。该阶段只在临时仓库演练，没有向 Harbor 推送。后续交付目标见 T-DIST-06。

- [首次托管运行](https://github.com/Treasoni/smart-home/actions/runs/52286625909)中，5 项配置比对因不同 Compose 版本对空绑定选项的表示差异失败。修正空对象处理，保留其他差异检查，增加正式标签重跑保护。
- `c66d453` 的[托管运行](https://github.com/Treasoni/smart-home/actions/runs/52287686592)通过。临时仓库完成三种镜像的 AMD64、ARM64 清单和部署包校验，正式发布跳过。
- 本机 `actionlint`、`git diff --check`、10 种事件条件、9 组发布参数和干净副本双架构演练通过。首次验收因整理文件末尾空行主动停止，后续两次完整验收通过。`apps/api/.venv/bin/python3 .ai/agent.py verify --run development T-DIST-05` 通过 1713 项 Python 测试、Web 构建、232 项浏览器测试和 Compose 回归。`apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_release_*.py` 通过 103 项。

T-DIST-04 · 新增本地 Word《智能家居软件商业化交付与授权方案》，以自动打包、客户下载、设备激活为主，服务器申请为辅。用 `render_docx.py` 调用 LibreOffice 渲染并检查单页版式，Python 核对文件、表格和链接通过。文档无阻塞。未操作服务器，设备授权尚待开发，后续按模拟订单验证。

T-DIST-03 · 已在本地工作目录生成一页《智能家居项目服务器升级申请》Word 文档，说明客户交付、配置建议、询价和费用审批。用 `render_docx.py` 调用 LibreOffice 渲染，检查中文、表格与单页排版，用 Python 核对文档结构和引用链接。无文档阻塞。现有服务器余量、实际下载耗时和费用待核实，下一步按需向服务商询价。未变更服务或下单。

T-DIST-02 · Codex 在 `feat/docker-release` 新增[腾讯云 TCR 与 GitHub Actions 配置教程](../../deploy/tencent-tcr-actions.md)，从项目和部署说明链接到教程，补充文档路径白名单。按官方文档与当前工作流核对套餐、网络、账号、变量、标签保护和试装步骤。未改工作流及客户包。

- `apps/api/.venv/bin/python3 .ai/agent.py check`、`git diff --check` 通过，`apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_release_*.py` 通过 98 项。用 `pandoc -f gfm -t html5` 核对目录、锚点和表格，11 段命令通过 `bash -n` 和 `zsh -n`。本地用 Python 核对暂存清单与工作流字段，用模拟摘要打包，通过 `sha256sum -c`、`tar -xzf` 和安装、状态命令参数解析。
- 文档无阻塞。未提交或推送，未开通云资源、配置账号、触发 Actions 或在客户机试装。下一步由维护者核对环境权限、费用和出口地址，完成配置后再按审查流程选择新版本联调。

T-DIST-01 · P5 交接。Codex 在 `feat/docker-release` 独立工作树实现[版本标签发布](../../deploy/README.md#发布客户部署包)与[客户安装管理](../../deploy/release/README.md)。保留开发用源码构建。客户项目按版本清单和镜像摘要独立启动，不跟随新版本自动升级。支持标准旧项目停机复制、家庭证书续签、预拉取、密钥与挂载检查、停机快照、故障恢复与手动回退。未提交、推送或更改在用部署。

- 首次配置检查因新工作树 Python 路径不一致失败。改用本工作树虚拟环境，执行 `python3 .ai/agent.py preview --offline`、`sync --offline`、`check` 后通过。`python3 .ai/agent.py verify --run development T-DIST-01` 四项通过，含 1708 项 Python 测试、Web 构建、232 项浏览器测试及中控、HTTPS、模拟设备与影视墙 Compose 回归。`python3 -m pytest -q apps/api/tests/test_release*.py` 98 项通过，包含在上述总数内。
- `python3 -B tests/release_smoke.py` 在本机 ARM64 隔离环境通过。两个中控和一个影视墙验证首次安装、缺镜像不停机、单独升级、保留原账号数据和密钥证书、错误镜像失败自动恢复、手动回退、从已停止项目迁移。两份正常版本包使用相同应用二进制。容器验收均指定 Docker 可挂载的独立临时位置。
- `actionlint` 校验发布工作流通过。用 `docker buildx build --platform linux/amd64,linux/arm64` 构建标准 API、飞牛增强 API 和 Web，本机临时仓库接收三种镜像后通过 `python3 deploy/build_release.py --verify-published` 的摘要与平台核对，成功打包。另用启用认证的临时仓库测试，未登录拒绝安装，登录后按摘要拉取、建管理员和房间成功，无凭据更新被拒时原容器与数据不变。
- 本地验收无阻塞。真实 GitHub Actions 和国内私库、两类实机、真实跨版本迁移、无缓存下载耗时及外部服务未验证。上线前配置仓库和受保护的发布环境，先用测试版本在目标机器及数据副本上复核。首期不含网页升级或集中管理。

T-FNOS-23 · P5 交接。先将主分支文档提交并推送至 `bee7747`。新版在线观影支持 DLNA 和 Safari AirPlay，保留智能选源、网盘找片与独立家人入口。已移除旧影院、电视网页配对、Jellyfin 和 OpenList 的部署与接口。更新[两套应用部署和使用](../../README.md)、[投屏指引](../../deploy/fnos.md#把在线影片投到电视)与[原有数据保留说明](../legacy-cinema.md)。

已核对 `58465af` 在主分支历史中。旧工作树脱离分支并保留原位，另存两份未提交文档及补丁，删除本地和远端 `feat/media-wall`。保留旧记录中的两项决定。T-FNOS-01 从该提交独立开展飞牛调研。T-MEDIA-12 的独立影院 115 直链和 NAS 代理回退在 P0 暂停，未纳入新版投屏。

T-FNOS-22 · [主分支说明](../../README.md)围绕智能家居和家庭影视墙，补充无桌面主机初始化、家人访问、独立项目和升级。保留[中控详解](../home.md)、[旧版影院与投屏](../legacy-cinema.md)及[开发说明](../development.md)。仅更新文档和文档路径白名单。

T-FNOS-21 · 已将 `main` 正常推送至 `origin/main`，远端与本地均为 `f461cb0`。从该提交导出试用快照，分别使用独立的 Compose 项目、镜像、卷和网络启动中控与影视墙。仅发布回环端口，未使用旧环境文件或挂载已有数据。随附本地查看配对码和停止、恢复试用的工具。

T-FNOS-20 · P5 交接。以主分支 `663ff48` 为基础在隔离工作树合并 `research/media-fnos` 的 `ac69f94`，处理 22 个文件冲突，保留两侧已跟踪文件、家居权限、3D 家庭、影院与独立影视墙。仅合入本地主分支，未推送，未改动已运行服务及研究分支上的未提交草稿。

T-01 已安装 Codex 和 Claude Code 共享模板，设置 Git 路径白名单，补充首次使用说明。

T-02 · 已完成工程框架与房间管理。Web 通过同源 API 访问模块化后端，SQLite 存在独立卷。房间使用稳定 ID，改名不改变标识。未接入真实设备。

T-03 · 第二阶段的本地登录与权限已在独立 worktree 完成。首次创建管理员后才能访问原有房间，成员只读，管理员可以管理其他账号和房间。停用、改角色、改密码均撤销目标账号的会话。

T-04 · 2.2 逐房间授权与隐私隔离已完成。管理员在“成员管理”按房间设置无权限、仅查看或允许控制。新成员和从 2.1 升级的成员在授权前看不到房间。已授权成员仍不可增删改房间。详情、搜索、汇总及服务端读取均限制在可见房间内。

T-05 · 2.3 已完成本地 Home Assistant 接入。管理员可测试、保存、更换和断开连接，在设备中心搜索设备或实体并刷新状态。后台每轮间隔 60 秒，失败保留旧清单，认证失败暂停自动重试。

T-06 · 已将 Radix Primitives 和 Radix Colors 接入现有 Web。登录、房间和设备中心采用浅色家居风和本地生成配图，保留深色主题。设备卡片直接显示状态和单位，展开查看实体。

T-07 · 2.4 已实现整台设备和已注册独立实体的绑定、改绑与解除。成员仅能在有权限的房间中查看设备。管理员及获准控制的成员可以开关单盏灯。支持 HA 状态变更订阅，留有定期同步作为兜底。

T-08 · 2.5 设备中心已提供本地品牌目录、接入条件和 15 个 HA 官方集成入口。管理员可直接查看匹配的已有设备，或在 HA 中配置后返回中控同步、核对型号并绑定。未连接仍能查阅说明，离线时标记缓存并提供重试。

T-09 · 2.6 管理员可从设备中心和品牌目录进入 Marketplace 社区集成指南，查阅兼容条件、项目仓库与风险。HA 管理员在 HA 中确认安装后，可回到中控同步、查看新增设备及独立注册实体并绑定房间。中控不安装或更新社区代码。

T-10 · 第三阶段首版提供管理员单层户型设计。可用已有房间绘制矩形或应用示例，拖墙、改尺寸、放置门窗和家具、撤销重做并实时查看 3D。可关联同房间的灯具并通过独立开关控制。显式保存到 SQLite，版本冲突时保留草稿。

T-11 · 第三阶段已补充异形房间逐点绘制、顶点编辑、门窗沿墙拖动与精确定位。2D 和 3D 共用轮廓、开口和家具数据。新家具会尝试寻找空位，越界和重叠时保留原布局。旧图可照常读取并逐项修复已存在的家具重叠。

T-12 · 同一墙段可添加多个门窗，按数组位置独立选择、移动、居中或移除。门可切换铰链侧，2D 和 3D 同步显示开启方向。按门扇向内开启 90° 的扇形检查家具、墙体和其他门扇。旧图无需迁移，可逐项修复冲突。

T-13 · 门窗支持数值输入宽高、拖动调宽、调整窗台和自定义添加。单开与双开门支持向内或向外开启，推拉门可向墙段起点或终点收拢。外开门会检查邻室墙体、家具和其他门扇。旧图沿用原尺寸与铰链。

T-14 · 家具支持绕中心拖动缩放和旋转、调整宽深高与位置、开关吸附及查看对齐参考线。2D 与 3D 共用尺寸及旋转角度，按旋转矩形校验墙、家具与门扇。旧库升级保留户型版本与灯具绑定。

T-15 · 家具模型库提供 5 个类别、16 款本地模型与 6 种材质，支持缩略图、搜索、添加和原位换款。可从 2D、3D 或列表选中单件家具，通过色板、调色盘或色号编辑主体配色。恢复默认外观保留尺寸、位置、角度和灯具绑定。

T-16 · 管理员可导入静态 GLB、内嵌或分离式 GLTF，预览、校准尺寸、检索和管理自定义模型。自定义家具保留源材质，支持重复摆放、换款、外观覆盖与恢复。库数据在本地保存，删除前核对草稿和已保存引用。

T-17 · 空间装修可按房间设置墙面、地板与天花板，单面墙可单独覆盖。支持六种材质、本地静态图片、色板与色号、纹理方向与宽度。提供天花板显隐、共墙预览、贴图复用及删除保护。

T-18 · 空间装修支持按厘米缩放、解锁比例调整单块高度、逐度旋转、重复与三种镜像平铺、拖动样片或输入双轴偏移。每个表面独立保存，可一步撤销拖动，重置时保留图片与颜色。

T-19 · 3D 预览支持清晨、日间、黄昏、夜间，调整光向、高度、直射光、环境光与阴影。近墙剖低仍遮光，窗户透光，家具投影，落地灯提供暖光。预览参数不写入户型或设备。多层方案记录在架构文档，当前仍为单层。

T-20 · 管理员可以新增地上楼层或地下层、调整名称和标高、切换当前层的 2D 和 3D、移动完整房间及删除空层。旧户型自动归入 1F。跨层统一保存、撤销和重做，版本冲突保留草稿。旧接口拒绝覆盖多层户型。

T-21 · 2D 画布可选择相邻楼层作为只读半透明底图，显示墙线、门窗和房间名。矩形、异形和整间移动支持跨层吸附与辅助线。按住 Alt 暂停。按九个锚点对齐支持双轴或单轴、位移预览、同层冲突拦截和一步撤销。切层或邻接关系失效会关闭底图。无需调整数据库和接口。

T-21A · 新增“3D 家庭”。默认按保存的位置显示整层房间、家具和设备摘要。点房间或灯泡只改变详情，整层模型留在画面中，点开关才发送单灯控制命令。多层可切换楼层或在整栋总览中从高到低查看各层。成员只收到有权查看的房间，保留同层相对位置，隐藏私人素材。管理员可一键布置、关联灯具，或从户型设计保存后进入。沿用原有权限与版本校验，无需改表。

T-22 · “3D 家庭”可将不同楼层按楼面标高放进同一场景，支持展开、旋转、缩放、隐藏楼层和设备控制。房间及灯具标记避让上层楼板，点选可在整栋设备列表中定位对应开关。普通成员使用授权投影和示意间距。

T-22A · “3D 家庭”增加可选的沉浸预览。全屋分层显示，点楼面聚焦整层，点房间或灯泡查看设备，点开关才发送指令。点空白可逐级返回，退出恢复原视图。深色场景使用半透明墙、亮边和简化材质，沿用本地设备读数、权限与控制逻辑。保留原有日常视图与编辑器。

T-22B · 沉浸视图根据镜头方向调整近墙透明度，加入房间轮廓内的地面柔影、墙面暖光和家具材质、造型细节。全屋与单层间的切换、复位支持平滑过渡、手势中断和减少动态效果。原设备控制、权限和户型格式不变。

T-23 · 在“户型设计 → 楼梯、开洞与挑空”连接相邻楼层。支持直跑楼梯、矩形楼板开洞和连续多层挑空。两层共享位置和尺寸，2D 画布可从任一端修改，整栋和沉浸预览同步显示。编辑与保存都检查标高、边界、落脚区、门扇、家具和引用。成员须同时获得两个房间的权限。

T-24 · 为当前 3D 家庭建立可复测的启动与灯控基线。保留 T-23 户型能力、现有首页和生产控制逻辑。复测入口见 [开发与验证](../development.md#3d-家庭与单灯基线t-24t-30)。

T-25 · 登录与恢复会话时直达 3D 家庭。可见且已布置的楼层只有一层时显示整层，有多层时分层展开整栋。首页保留灯控和顶部导航，详细视图提供设备关联、楼层显隐与全屏预览。首次保存成功后回到全屋，也可选择继续编辑。

T-26 · 首页和沉浸预览支持点标签开关已关联的单灯。手机底部横滑切换灯具，横屏平板右侧上下滚动。点灯定位开关，设备状态就绪即可操作。房间、普通家具和详细视图的标签沿用选中逻辑。

T-27 · 新增可选的[家庭 HTTPS 入口](../../deploy/lan.md)。本机完成管理员设置后，可按主机内网 IPv4 签发并部署证书。手机、平板使用原来的账号及房间授权，独立登录和退出。已完成开发与隔离测试，P5 交接。未在家庭网络部署。

T-28 · 已完成单灯指令下发优化及 P5 交接。复用按配置版本隔离的 HA 连接，按实体核对操作与回报。授权、控制接口和数据库结构保持兼容。实测设备延迟仍待验证。

T-29 · 已完成房间授权范围内的状态推送和 P5 交接。手机、平板、3D 家庭、房间详情和编辑器共用按权限过滤的设备状态。断线只恢复读取，保留原灯控接口。

T-30 · 已完成 3D 家庭局部光影更新及 P5 交接。开关灯复用整屋模型、材质和未受影响的阴影，保留相机与设备操作。手机和平板模拟各 100 次控灯，整屋重建均为 0。

T-31 · 已完成设备中心接入与断线恢复及 P5 交接。按名称确认房间，断线重试和原实例令牌更新保留设备绑定与 3D 灯具关联。更换实例需要核对清单并确认。

T-27A · 已在主分支的本地 Compose 实例启用家庭 HTTPS，保留本机入口和原数据卷。补充[手机和平板首次连接说明](../../deploy/lan.md#手机和平板首次连接)。带实际地址的指南、证书、备份和恢复工具仅保存在本机。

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

T-MEDIA-11 · T-MEDIA-10 已以 `3b7ab8e` 提交推送。新版本在家庭主机的管理页加入夸克本地扫码，登录验证后自动挂载，选目录后显式共享，支持重新选择、同账号原挂载重连及不同账号隔离。保留私有合作配置和已有挂载。详情见[旧版登录说明](https://github.com/Treasoni/smart-home/blob/bee7747e6930fe07e75882a8cd45e3945b2a112f/deploy/drive-auth.md#夸克本机登录)。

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

T-FNOS-23 · `python3.12 -B .ai/agent.py verify --run development T-FNOS-23` 通过。API 1610 项、Web 生产构建、浏览器 232 项和隔离 Compose 验收通过，包括中控重建、家庭 HTTPS、影视墙首次设置和投屏权限。仅用 Git 暂存文件运行 `apps/api/.venv/bin/python -B deploy/check.py` 9 项通过，三份入口均通过 `docker compose config`。另以隔离容器模拟电视，实测 Unix 套接字、SSDP 发现与 SOAP 播放、暂停、定位、停止和断开。用旧提交生成临时数据库，核验两次启动后可读取房间、旧表记录和加密配置，原影视墙管理员可登录。`git merge-base --is-ancestor`、`git ls-remote --heads`、`cmp` 核对历史、远端和两份文档及补丁。检查本地文档链接、`sh -n` 和 `git diff --cached --check`。

T-FNOS-22 · `git log --first-parent` 与 `git rev-list --left-right --count` 确认家居主线和飞牛影视墙为合并来源，旧影院为飞牛分支祖先。Python 检查 7 份文档中的 115 个本地引用，`sh -n` 检查 29 个命令示例，Ruby YAML 静态核对 6 份部署配置，`git diff --check` 通过。未启动或重建服务。

T-FNOS-21 · `git ls-remote origin refs/heads/main` 核对一致。隔离环境运行 `docker compose config --format json`、`build`、`up -d --no-build --wait`、`ps` 与 `docker inspect`，5 项常驻服务健康，初始化正常退出。核对飞牛 CLI 0.9.0、内置 Skill、PanSou 内网健康接口、站点证书、入口隔离和首次设置。Chrome 独立会话只读打开本机中控、影院、影视墙配对页和窄屏登录跳转，无脚本错误。复核原容器与镜像标识、运行时间和原预览状态均正常。

T-FNOS-20 · `python3.12 -B .ai/agent.py verify --run development T-FNOS-20` 通过，含 API 2287 项、Web 生产构建、浏览器 290 项、Docker Compose 及家庭 HTTPS。另执行 `apps/api/.venv/bin/python -B deploy/check.py` 13 项、`python3.12 -B tests/compose_smoke.py --no-build`、双分支临时数据库迁移及完整性检查、隔离容器预告与四路模拟选源、独立飞牛 Compose 的 HTTPS 配对与家庭访问隔离，均通过。`git diff --cached --check` 和配置检查通过。

T-01 的 `python3.12 .ai/agent.py doctor` 和 `python3.12 .ai/agent.py check` 均已通过。在仅含共享文件的临时目录执行 `python3.12 .ai/agent.py sync --offline` 后，再次检查通过。使用 `git check-ignore --no-index` 验证了 25 个隐私路径样例。

T-02 于 2026-12-26 完成 P5 交接。`python3.12 .ai/agent.py verify --run development T-02` 的四项检查全部通过。包括 15 个 API 测试、TypeScript 与 Vite 生产构建、2 个 Chrome 浏览器测试和 Compose 联调。

浏览器分别使用桌面与手机尺寸，检查了取消删除、独立浏览器读取、保存中断和重试。Compose 测试用单独的项目名和空卷创建两间房、改名并删除其一，重建容器后确认剩余房间和编号不变。仅用 Git 允许的文件再次构建镜像成功。另验证 18 个隐私路径均被忽略。

T-03 于 2026-12-26 进入 P5 交接。`python3.12 .ai/agent.py verify --run development T-03` 四项通过，包括 26 项 API 测试、TypeScript 与 Vite 生产构建、4 项 Chrome 测试和 Compose 联调。覆盖旧房间数据、并发初始化、最后一个管理员保护、禁用和密码重置、成员越权、跨标签页切换账号、容器重建后重新登录与房间持久化。

`npm --prefix apps/web run test:e2e -- --repeat-each=2` 连续两轮共 8 项通过。`git diff --check` 通过，`git check-ignore --no-index` 核实 20 个私密路径均被忽略。所有测试使用独立数据。未连接真实 HA 或访问家庭数据。

T-04 于 2026-12-26 完成 P5 交接。`python3.12 .ai/agent.py verify --run development T-04` 四项通过，含 34 项 API 测试、前端生产构建、6 项 Chrome 测试和 Docker Compose 联调。验证了 2.1 数据升级、改名及同名重建、多人同时编辑、批量更新回滚、授权和撤权、跨标签页详情同步、迟到响应、离线恢复时会话重检和容器重建后的权限保留。

`docker compose config --quiet`、`python3.12 .ai/agent.py check` 和 `git diff --check` 通过。使用 `git check-ignore --no-index` 确认 26 个私密路径被忽略，复核了 Git 和 Docker 允许的源文件。浏览器用桌面与手机尺寸。测试使用隔离的临时数据。

T-05 于 2026-12-26 完成 P5 交接。`python3.12 .ai/agent.py verify --run development T-05` 通过 100 项 API 测试、生产构建、7 项 Chrome 测试和 Compose 验收。覆盖管理员限制、凭据保护、过期表单冲突、断开与同步并发、容器重建后凭据与离线快照恢复。检查了 34 个私密路径及两个 Docker 构建白名单。本地预览匿名访问设备接口返回 401。

独立在无外部网络的容器中启动官方 Home Assistant Core 2026.12.3，使用临时账号和合成设备验证 WebSocket。两次同步均得到 1 个设备和 4 个实体，灯具状态变化、无归属传感器、停用实体、密码状态遮蔽和令牌失效均验证通过。未读取实际家庭配置或连接真实硬件。

T-06 于 2026-12-26 完成 P5 交接。`python3.12 .ai/agent.py verify --run development T-06` 通过 100 项 API 测试、生产构建、8 项 Chrome 测试和 Compose 验收。验证了键盘操作、主题切换和持久化、320 至 1280 像素视口、管理员设备卡片、成员授权以及容器重建。生产容器的 10 张 WebP 配图均能加载。复核 39 个隐私路径、图片元数据和源文件白名单。本机预览已匿名验证新版登录页和未登录拒绝访问。

T-07 于 2026-12-26 完成 P5 交接。`python3.12 .ai/agent.py verify --run development T-07` 通过 164 项 API 测试、生产构建、9 项 Chrome 测试和 Compose 联调。实测两个浏览器会话中的控制授权、转移至只读或隐藏房间、即时撤权、外部关灯、解绑和独立实体展示。容器重建后保留绑定和权限，离线禁止控制，恢复时未重放命令。另检测了 46 个私密路径及 Git 和 Docker 白名单，匿名访问预览的全局绑定和房间设备接口均被拒绝。

官方 Home Assistant Core 2026.12.3 在无外部网络的临时容器中以合成灯具联调。带设备的单灯与独立登记的单灯均验证过开关、状态回读、外部事件、同状态不重复执行、授权拒绝零调用和取消订阅。未使用个人令牌或真实家庭硬件。

T-08 于 2026-12-26 完成 P5 交接。移出本地脚本缓存后，`python3.12 .ai/agent.py verify --run development T-08` 的 164 项 API 测试、生产构建、11 项 Playwright 测试与 Compose 联调均通过。覆盖中英文与协议检索、厂商匹配、未连接引导、链接不带凭据和来源、取消、离线重试、同步新增、房间绑定、成员隔离及跨标签页断开。检查了 320、375、1280 像素视口和深浅主题。通过 `docker compose config --quiet`、`git diff --check` 和 56 项隐私路径检查。预览的 HA 清单及绑定接口匿名访问均返回 401。

另在隔离的官方 Home Assistant Core 2026.12.3、Frontend 20261125.7 和 Chromium 中验证了 15 个配置入口及“设备与服务”回退页。未启用 My 面板时全部可直达对应确认框。逐项取消后没有残留集成或待处理流程。新增设备与绑定使用合成清单验证，未使用真实品牌账号、授权码或硬件。

T-09 于 2026-12-26 完成 P5 交接。`python3.12 .ai/agent.py verify --run development T-09` 四项通过，包括 164 项 API 测试、TypeScript 与 Vite 生产构建、15 项 Playwright 测试和 Compose 容器重建。新增用例覆盖来源与本地查找、复制失败、旧版和未知版本、无凭据跳转、取消、离线、恢复同步、成员隔离、换源重置、独立实体及新增项筛选。检查了 320、375 和 1280 像素视口及深浅主题。

`docker compose config --quiet`、`python3.12 .ai/agent.py check` 与 `git diff --check` 通过。65 个隐私路径样例均被忽略。本地预览已加载社区指南，匿名读取设备和绑定清单均返回 401。

隔离的官方 HA Core 2026.12.3 与 Frontend 20261125.7 实测设置页含 Marketplace，`/marketplace`、`/config/integrations` 返回 200，设备与服务页可打开。精简测试环境缺少服务描述依赖，未能在浏览器中验证 HA 首次风险确认框和实时目录筛选，相关说明依据 [HA 官方文档](https://www.home-assistant.io/integrations/marketplace/)。未安装社区代码，未使用个人账号或真实设备。

T-10 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-10` 四项通过。172 项 API 测试、TypeScript 和 Vite 生产构建、18 项 Playwright 测试、Compose 重建验收均通过。`docker compose config --quiet`、`python3.12 -B .ai/agent.py check`、`git diff --check` 和 73 个隐私路径样例通过。预览服务匿名读取户型返回 401，成员即使有房间控制权也无法读写整图。

在 320 至 1280 像素视口检查了布局，覆盖触控模拟、WebGL 及 SVG 回退。验证从 4 米拖到 4.5 米时 3D 同步变化、双房间、门窗与家具、改绑和重启、保存冲突。移动灯具后重新打开仍可控制对应的模拟灯，仅开关操作向模拟 HA 发出指令。未用真实灯具或触屏设备。Vite 对按需加载的 3D 模块提示体积超过 500 kB，压缩传输约 133 kB。

T-11 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-11` 四项通过，含 178 项 API 测试、TypeScript 与 Vite 生产构建、22 项 Playwright 测试及 Docker Compose 重建。实测斜墙、凹角与共边、闭合草稿、插入和删除顶点、门窗拖动与数值定位、撤销和重开、旋转碰撞、旧图修复。触屏模拟验证斜墙门位限位。容器重建保留轮廓、偏移及灯具关联，家具贴边允许，重叠 1 厘米返回 422 且版本不变。使用合成户型与模拟 HA。

`docker compose config --quiet`、`python3.12 -B .ai/agent.py check` 和 `git diff --check` 通过，78 个私有路径样例均被忽略。本机预览已加载几何模块，健康检查为 200，匿名读取户型为 401。3D 代码按需加载，Vite 仍提示单块超过 500 kB，压缩后约 143 kB。复杂户型低端真机性能尚未验证。

T-12 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-12` 四项通过。185 项 API 测试、TypeScript 与 Vite 生产构建、25 项 Playwright 测试及 Docker Compose 重建均通过。覆盖同墙多门多窗、独立拖动和删除、撤销、铰链翻转、手机操作、斜墙与反向轮廓、两门开启范围重叠、相切、旋转家具和旧图逐项修复。固定种子 120120 的 6,000 组几何样本，前后端对墙体、家具、两扇门的 18,000 次判定一致。

容器重建保留同墙门窗位置、铰链和灯具绑定。间距不足或侵入开门范围 1 厘米均返回 422 并保留原图和版本。成员读写整图返回 403。`docker compose config --quiet`、`python3.12 -B .ai/agent.py check`、`git diff --check` 及 83 个隐私路径样例通过。本机预览健康检查 200，匿名读取户型 401。使用合成户型、模拟 HA、桌面 Chrome 与触屏模拟。按需加载的 3D 模块约 561 kB，gzip 约 144 kB，仍有 Vite 体积提醒。

T-13 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-13` 四项通过，含 193 项 API 测试、TypeScript 与 Vite 构建、29 项 Playwright 测试及 Docker Compose 重建。覆盖齐顶落地窗、外开受阻回退、斜墙自定义放置、单扇与双扇内外开、推拉两向收拢、触控调宽和撤销、跨房间碰撞、重新打开和成员隔离。随机种子 130130 的 6,000 组几何样本共 28,579 次碰撞判定，前后端结果一致。

容器重建后保留门窗尺寸、门型、方向和灯具关联。超高、非法门型组合和外开撞邻室灯具均返回 422，原图和版本保持不变。`docker compose config --quiet`、`python3.12 -B .ai/agent.py check`、`git diff --check` 及 88 个隐私路径样例通过。预览 API 健康检查 200，匿名读取户型 401。使用模拟设备、合成户型、桌面 Chrome 和触控模拟。3D 模块约 562 kB，gzip 约 144 kB，Vite 仍提示体积超过 500 kB。

T-14 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-14` 通过 198 项 API 测试、TypeScript 与 Vite 构建、34 项 Playwright 测试及隔离 Docker Compose 验收。覆盖斜放家具、贴边与凹角、跨房间开门冲突、角点和侧边缩放、旋转与对齐、取消手势、撤销重做、按厘米输入、重开、旧库并发升级、容器重建后灯具绑定和权限。随机种子 140140 的 6,000 组样本覆盖全部整数角度，27,000 次前后端几何判定一致。

已备份本地预览 SQLite 并校验迁移后的原户型、版本、家具与绑定字段不变。本地预览健康检查 200，匿名读取户型 401。`docker compose config --quiet`、`python3.12 -B .ai/agent.py check`、`git diff --check` 及 96 个隐私路径样例通过。测试使用合成户型、模拟灯具和 Chrome 触控模拟。3D 模块约 565 kB，gzip 约 145 kB，Vite 仍提示体积超过 500 kB。

T-15 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-15` 通过 202 项 API 测试、TypeScript 与 Vite 构建、37 项 Playwright 测试及隔离 Docker Compose 验收。覆盖模型和材质组合、换款冲突、3D 点选、同款独立配色、输入校验、触控模拟、SVG 预览、撤销、重开与旧库升级。额外核对 16 款模型默认尺寸与 6 种材质前后端一致。容器重建后保留外观与绑定，解除关联后仍保留外观。

已备份并升级本地预览库，原有三张户型表字段内容未变。预览健康检查 200，匿名读取户型 401。`docker compose config --quiet`、`python3.12 -B .ai/agent.py check`、`git diff --check` 及 110 个隐私路径样例通过。测试使用合成布局和模拟设备。按需加载的 Three.js 与家具模型共享模块约 544 kB，gzip 约 139 kB，仍有构建体积提示。

T-16 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-16` 通过 235 项 API 测试、TypeScript 与 Vite 构建、40 项 Playwright 测试及隔离 Docker Compose 验收。覆盖静态网格和贴图、外链拦截、取消预览、权限、重名与重复内容、删除保护、旧库迁移、保存重开、加载失败重试、触控模拟和 SVG 回退。通过 Nginx 上传超过 1 MiB 的合成模型，容器重建后核对模型内容和户型引用。

已先备份再升级本地预览库，三张户型表的原有字段内容不变，完整性与外键检查通过。页面与健康检查 200，未登录访问模型及户型 401。`docker compose config --quiet`、`python3.12 -B .ai/agent.py check`、`git diff --check` 与 125 个隐私路径样例通过。模型均为合成测试数据。

T-17 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-17` 通过 243 项 API 测试、TypeScript 与 Vite 构建、44 项 Playwright 测试及隔离 Docker Compose 验收。覆盖墙段增删和转换、单面覆盖、旋转、颜色、天花板显隐、三种静态图片、无效输入、去除元数据、删除保护、权限、保存重开、加载失败重试、触屏模拟和 SVG 回退。用超过 2 MiB 的合成 PNG 验证反向代理、缩小与容器重建后的主图和缩略图持久化。

本地预览库升级前已备份。原有户型、房间、家具和模型四张表对比一致，完整性与外键检查通过。页面和健康检查返回 200，匿名读取贴图库、模型库和户型均为 401。`docker compose config --quiet`、`python3.12 -B .ai/agent.py check`、`git diff --check` 及 140 个隐私路径样例通过。仅使用合成素材验收。

T-18 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-18` 最终通过 244 项 API 测试、TypeScript 与 Vite 生产构建、48 项 Playwright 测试及隔离 Docker Compose 联调。使用非方形合成图核对镜像像素、手动尺寸、角度、正负偏移、独立墙面、天花板、拖动与撤销、重置、旧户型、保存重开及容器重建后的参数和贴图。验证了窗洞两侧 UV 连续性和同图不同镜像模式的独立采样。额外在 Node 中对实际 Three.js 投影与预期坐标做 360 × 4 × 4 次比对，5,760 次均通过。

已修复 2D 墙面纹理起点与 3D 不一致、320 像素窄屏负数显示不全、输入偏移后直接拖动丢失新值。覆盖 8 种视口宽度、触控模拟、深色平板布局与无 WebGL 回退。另用生产构建验证输入 X 为 80 后直接纵向拖动，撤销重做及保存仍保留 X 为 80。备份并重启本地预览 API，无改表，6 张户型及资产表内容一致，完整性与外键检查通过。页面和健康检查 200，匿名访问户型与贴图库 401。`docker compose config --quiet`、`python3.12 -B .ai/agent.py check`、`git diff --check` 与 147 个隐私路径样例通过。未在真实手机验证多张大图并用时的显存占用。

T-19 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-19` 通过 244 项 API 测试、TypeScript 与 Vite 生产构建、54 项 Playwright 测试和隔离 Docker Compose 重建。验证昼夜与环境光的亮度差、阴影开关、剖切墙开窗后的地面亮度、模拟灯与绑定灯隔离、灯具优先级、光照调整不写入户型及撤销历史、SVG 回退和 WebGL 恢复。已修复落地灯杆遮挡自身光源、首次启用环境贴图触发开发页重载、恢复 WebGL 后旧阴影和导入模型资源释放报错。

另用 Chrome 和临时库在生产构建中测试两间房、五盏亮灯与导入 GLB，恢复上下文后切换时段与退出无 WebGL 报错。检查 320–1920 像素内 14 种宽度，无控件越界或时段与天花板按钮重叠。本地预览首页和健康接口 200，匿名访问户型与贴图库均为 401。`docker compose config --quiet`、`python3.12 -B .ai/agent.py check`、`git diff --check` 和 157 个隐私路径样例通过。没有数据库变更，回退仅需恢复前端。未实测低端手机性能和真实 HA 灯具，建议在真机评估多灯、多房间与大贴图并用时的显存和帧率。

T-20 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-20` 通过 252 项 API 测试、TypeScript 与 Vite 生产构建、56 项 Playwright 测试和隔离 Docker Compose 联调。新增 8 项后端和 2 项浏览器测试。覆盖并发旧库迁移、权限、楼层元数据、漏交保护、同层与跨层门扇和房间碰撞、版本冲突、切换不丢草稿、地下层、移动带家具的房间、撤销、两次保存后安全删除和 320/390 像素窄屏。容器重建后 B1、1F、2F 及其资产、房间权限和灯具绑定保持一致。

升级前已单独备份本地预览 SQLite，启动迁移后逐列比对 9 张表的原有数据，内容、完整性及外键检查通过。预览根页面和健康接口返回 200，匿名读取新旧户型及贴图库均返回 401。生产构建额外用独立测试库验证 32 层、4 种宽度下 20 次切换、第二位编辑者先保存时返回 409 并保留草稿。临时 Docker 机首次构建因域名解析失败，改用本机现有代理后通过。`docker compose config --quiet`、`python3.12 -B .ai/agent.py check`、`git diff --check` 和 171 个隐私路径样例通过。手机使用浏览器模拟，HA 使用测试服务。回退旧版应恢复升级前的完整卷和密钥。

T-21 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-21` 通过 252 项 API 测试、TypeScript 与 Vite 生产构建、68 项 Playwright 测试和隔离 Docker Compose 联调。新增 8 项几何测试及 4 项浏览器测试。覆盖相邻层选择、底图只读、标高重排、非整网格、斜墙、凹角、异形闭合、反向绘制、取消拖动、暂停吸附、单轴对齐、同层冲突、撤销重做与保存隔离。回归测试复现了仅起点吸附时矩形远端跟着偏移 3 厘米的问题，改为两角独立计算后，保存尺寸由错误的 250 × 210 厘米修正为 247 × 213 厘米。

生产构建在独立临时库验证 320、390、768、1320 像素宽度、深色模式、地下层按远坐标底图触屏绘制、带家具和门窗的房间对齐。32 层、40 间上限下参考 39 间，只有当前房间可编辑，对齐至最后一间后撤销、重做并保存，另 31 层未变。预览页面和健康接口返回 200，匿名访问新旧户型及贴图库均返回 401。`docker compose config --quiet`、`python3.12 -B .ai/agent.py check`、`git diff --check` 与 185 个隐私路径样例通过。触屏使用 Chrome 模拟，HA 使用测试服务。回退本次功能可恢复 T-20 前端。

T-21A 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-21A` 通过 257 项 API 测试、TypeScript 与 Vite 生产构建、76 项 Playwright 测试和隔离 Docker Compose 联调。新增 5 项 API 和 8 项浏览器测试。覆盖整层取景、整栋切换、房间与灯具点选、撤权、只读、隐藏素材、自动放灯、保存冲突、设备列表变化、无 WebGL 和首次布置。只在确认开关时控制灯具，灯具选择失效时不自动改绑。

生产构建在独立测试库中验证了客厅亮灯、书房温湿度、玄关插座离线、主卧暂无设备同屏显示。外部关灯后模型与开关同步，浏览时未发送控制命令。320 至 1440 像素宽度无横向溢出。在 390 和 1280 像素下测试 32 层共 40 间房，整栋每轮批量读取 40 间，抽查滚动位置同时渲染 2 至 4 层，点一层灯具后恢复同层 4 间房，户型未被改写。预览与健康接口返回 200，匿名请求户型与房间设备返回 401。205 个隐私路径样例、Git 与 Docker 文件范围检查、`python3.12 -B .ai/agent.py check` 和 `git diff --check` 通过。使用测试 HA 和 Chrome 模拟触屏，未控制真实家庭设备。回退可同时恢复 T-21 前后端。

T-22 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-22` 通过 257 项 API 测试、TypeScript 与 Vite 生产构建、82 项 Playwright 测试和隔离 Docker Compose 联调。新增 2 项几何测试和 4 项浏览器测试，覆盖负标高、非等距、展开、旋转、SVG、撤权、遮挡和灯控。八房间生产测试发现下层灯泡标记会覆盖上层床铺，改用楼板相交检测，展开后恢复。隐藏层筛选绑定房间归属，切换可见层重新取景。独立库实测 32 层、40 间、−300 至 +300 米和最大展开间距，390 与 1280 像素下均为一个画布，收起 31 层后仍可选灯，未改写户型或误控设备。229 个隐私路径样例和 Git 与 Docker 文件范围检查通过。使用 Chrome 模拟触屏及测试 HA。无需改表，前端可回退 T-21A。

T-22A 于 2026-12-26 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-22A` 通过 257 项 API 测试、TypeScript 与 Vite 生产构建、84 项 Playwright 测试和隔离 Docker Compose 联调。新增桌面和手机两项沉浸预览测试。生产构建另测两层八间房、320 至 1280 像素的十档宽度和外部关灯同步，未发现横向溢出或浏览误控。修正了浅色主题下开关卡片的对比度。关闭 WebGL 后用窄屏 SVG 场景测试成员只读、授权控制和撤权，未改写户型。229 个隐私路径样例、变更内容和 Docker 文件范围检查通过。使用测试 HA 和 Chrome 模拟触屏，未接真实家庭设备。不改数据库，回退前端可恢复 T-22。

T-22B 于 2026-12-27 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-22B` 通过 257 项 API 测试、TypeScript 与 Vite 生产构建、88 项 Playwright 测试和隔离 Docker Compose 联调。新增测试覆盖近墙透明、灯光作用域、16 款家具尺寸、镜头切换与复位、减少动态效果和 SVG。初测发现阴影分带、桌腿之间阴影过实、床品高光过亮和极端高差下手势接管移出视野，均已修正。开发服务器热更新时出现过相机方法不匹配，补充页面异常断言，重启专项测试和完整回归均正常。

生产构建独立测试两层八间房，320 至 1280 像素十档宽度无横向溢出。外部关灯后墙地暖光消失，邻室与玄关采样亮度无变化。测试服务仅在两次主动按下开关时收到相应指令。另测 32 层、40 间房、148 件家具，390 与 1280 像素下在极端标高、首层和全屋间切换后可选灯。模拟 WebGL 丢失与恢复、从画布拖动中断过渡、窄屏 SVG 授权与撤权通过。标签是选择按钮，拖动旋转从画布开始。247 个隐私路径样例、变更文件与 Docker 范围检查通过。使用 Chrome 模拟触屏、测试 HA，未接入真实家庭设备。无需改表，前端可回退 T-22A。

T-23 于 2026-12-27 完成 P5 交接。`python3.12 -B .ai/agent.py verify --run development T-23` 通过 268 项 API 测试、TypeScript 与 Vite 构建、101 项 Playwright 测试和隔离 Docker Compose 联调。实测新增、修改、移除、撤销重做与重开，验证房间引用、标高调整和旧客户端误删保护。射线测试覆盖楼板、地面与天花板开洞。容器重建后 3 类结构和原有灯具绑定不变。SQLite 自动建表，升级前应备份完整数据卷与密钥，回退需恢复旧版和相应备份。

已修复成员楼层独立原点引起的错位、宽深奇偶不同时方向往返偏移、尺寸单位折行、自动选址重设方向以及容量上限误提示为间距不足。独立生产构建用 2 层 4 间房、10 种视口（320 至 1280 像素）、模拟触屏与测试 HA 检查拖动、取消、预览和授权变化。无 WebGL 时成员撤权后跨层连接从 2 处变为 0。满 64 处时第 65 处被拦截，主动开关各触发 1 条设备命令。另用 1200 组随机布局比较前后端校验，171 组允许、1029 组拒绝，结论一致，1076 个自动候选点均通过后端检查。280 个隐私路径样例与 34 个变更文件通过检查。

### T-24 · 2026-12-27

以 `2fadb3ce1173` 和 T-23 未提交的 25 份修改、9 份新增文件为起点。用本地增量重建并校验 228 个文件，另存本次测试增量。仅测试进程记录分段计时与指令数。原始数据和备份保留在 Git 忽略目录。生产前后端、数据库及部署配置保持原样。

`python3.12 -B .ai/agent.py verify --run development T-24` 首次因临时环境找不到已安装的 Rulesync 而未启动测试。恢复本机工具缓存后，四项检查全部通过，包括 270 项 API 测试、TypeScript 与 Vite 构建、104 项 Playwright 测试和隔离 Docker Compose 联调。验证无图、旧图升级、保存重开、两层按标高叠加与展开、只读、控制和撤权。楼梯、楼板洞口、挑空和灯具绑定的数量与归属保持不变。容器重建后数据仍可读取。

`SMART_HOME_BASELINE=1 npm --prefix apps/web run test:e2e -- --grep T-24` 三项通过。下表仅统计最终生产构建长测，使用 Chrome 159 触屏模拟与本机模拟 HA。各端分别采集 20 组冷、热启动，开灯和关灯各 50 次，模拟外部变化 5 次。耗时单位为毫秒，各格依次为 P50 / P95 / 最大值。

| 区间 | 手机 390 × 844 | 横屏平板 1180 × 820 |
| --- | ---: | ---: |
| 冷启动到开关可用 | 435.7 / 484.9 / 552.3 | 471.7 / 485.4 / 486.6 |
| 热启动到开关可用 | 393.3 / 408.9 / 427.0 | 389.4 / 403.3 / 410.3 |
| 点击到忙碌标志 | 0.7 / 1.0 / 1.3 | 0.8 / 1.1 / 1.4 |
| API 收到请求到下发 | 3.84 / 5.10 / 9.20 | 3.71 / 5.66 / 24.43 |
| API 收到请求到 HA 受理 | 4.04 / 5.36 / 9.44 | 3.94 / 5.90 / 26.23 |
| 当次回读确认后返回（99 / 100 个样本） | 6.32 / 8.03 / 12.53 | 6.11 / 8.04 / 39.08 |
| 点击到画面更新近似值 | 49.0 / 50.0 / 2048.9 | 49.1 / 49.4 / 81.0 |
| 模拟外部变化到画面更新近似值 | 1996.9 / 2032.1 / 2032.1 | 1992.0 / 2014.1 / 2014.1 |

启动包含从房间页点击进入 3D 家庭的自动化等待，原始数据中单列。画面时间取开关与标记一致后两次动画帧回调，另比较开关前后的场景图。两端各下发 100 条指令、读取 200 次全量状态。手机第 76 次操作在接口返回时未确认，后续同步成功，计入画面统计。早期中止及前次完整采样独立记录在[已知问题](issues.md)。没有测量真机触摸、实际亮灯或跨端传播耗时。

### T-25 · 2026-12-27

`python3.12 -B .ai/agent.py verify --run development T-25` 四项通过。270 项 API 测试、TypeScript 和 Vite 构建、112 项 Playwright 测试和隔离 Docker Compose 联调均通过。验证管理员和成员登录、重开、授权范围、无图与无权限、读取失败重试、首次保存失败保留草稿、成功返回、楼层切换、撤权及原有灯控。没有数据库、部署或设备接口变更。

`SMART_HOME_BASELINE=1 npm --prefix apps/web run test:e2e -- --grep 'T-24|T-25|成员立体分层'` 通过 13 项。用同版 Chrome 与模拟 HA，每端 20 组冷、热启动，100 次开关和 5 次外部变化。从已登录页面开始导航到首个开关可用的毫秒中位数如下。T-24 含额外点击进入 3D 家庭的等待，T-25 直接进入。该计时不含完整模型就绪或真实设备响应。

| 模拟视口 | T-24 冷启动 | T-25 冷启动 | T-24 热启动 | T-25 热启动 |
| --- | ---: | ---: | ---: | ---: |
| 手机 390 × 844 | 435.7 | 73.6 | 393.3 | 48.1 |
| 平板 1180 × 820 | 471.7 | 75.6 | 389.4 | 42.4 |

两端共下发 200 条指令，没有重复写入。199 次在当次请求中确认，手机第 99 次约 2.03 秒后更新，外部变化约 2 秒后显示。详见[已知问题](issues.md)。

修复 390 × 844 首轮测试中开关被面板裁切的问题。额外用生产构建模拟四房单层、八房双层，320 至 1280 像素共 20 组视口均未横向溢出，首个开关可见。WebGL 与 SVG 均通过设备读取失败重试、默认整栋、直接触摸模型选层、返回和旋转测试，未发出写请求。原始计时和合成家庭截图留在本机。

### T-26 · 2026-12-27

`python3.12 -B .ai/agent.py verify --run development T-26` 四项通过。270 项 API 测试、TypeScript 和 Vite 构建、126 项 Playwright 测试、隔离 Docker Compose 冒烟测试通过。

改绑边界修复前，`SMART_HOME_BASELINE=1 npm --prefix apps/web run test:e2e -- --grep 'T-26|T-24'` 通过 18 项。修复后用相同操作确认改绑时旧手势零请求，新点击正常，并将新增回归用例计入上面的完整验证。以下为 Chrome 159 本机生产构建、模拟 HA 与临时数据库的中位数，单位为毫秒。每种视口重复 20 轮冷、热启动，100 次面板开关和 5 次外部变化。画面以标记与开关一致后的帧回调估计，不代表物理灯响应时间。

| 模拟视口 | 冷启动至可操作 | 热启动至可操作 | 点击至等待提示 | 点击至画面回报 | 外部变化至画面回报 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 390 × 844 | 72.4 | 52.8 | 1.0 | 49.1 | 2009.8 |
| 1180 × 820 | 71.8 | 45.2 | 0.9 | 49.3 | 1998.1 |

共 200 次面板切换、200 次服务写入、400 次全量读取。另测模型标签触摸关灯、鼠标开灯、键盘请求时外部已关灯，每种视口 3 次授权请求恰好 2 次服务写入。选房、拖回、触摸取消、双指缩放和只读点击未写入。请求超时、未确认、拒绝、离线、单绑定多灯、不同灯并发和延迟模型加载由浏览器拦截请求模拟。

额外检查单层四房与双层八房两套示例，320 至 1280 像素宽度共 20 组布局。第一盏灯的开关均完整可见，设备面板与模型区域未重叠，无页面横向溢出。双层手机和平板验证了长按取消、等待期间重复点击拦截和跨层点灯自动定位。合成家庭截图、原始样本仅存本机。

### T-27 · 2026-12-27

`python3.12 -B .ai/agent.py verify --run development T-27` 四项通过。315 项后端与部署工具测试、前端 TypeScript 和 Vite 构建、126 项 Chrome Playwright 测试、隔离 Docker Compose 验收通过。基础部署和停用后均只在宿主回环地址发布 Web，API 未发布宿主端口。隔离项目保留账号、授权和房间，测试后清理临时卷。

`python3.12 -B tests/lan_smoke.py --browser` 通过。检查实际合并配置后，仅将测试 TCP 连接导向回环端口，按指定私网 IP 验证证书、Host 和 Origin。未信任或地址不匹配时 TLS 连接失败。匿名、错误 Host、跨来源、缺失来源和退出后旧会话均未触发模拟灯控。测试了同根续签、标准 443 主机格式及在线证书自检。

两套 Firefox 独立临时信任库加载当次生成的根证书，未修改系统信任库。390 × 844 轻点模型标签关灯，1180 × 820 收到回报，手机退出后平板刷新、开灯并独立退出。模拟 HA 的浏览器阶段只有上述两次授权写入。末轮同一盏模拟灯的控制 POST 往返分别约 33.5 和 24.0 毫秒，各一个样本，仅用于诊断，不能代表实物响应。另以离线模拟数据核对 320、390、1180 像素宽度的未初始化引导和重新检查流程，无横向溢出或写操作。

临时副本实跑 `deploy/lan.py init` 和 `renew`，确认无效地址不签发、已有密钥不覆盖、私钥权限为 0600、换 IP 时保留根证书和自定义端口。部署目录和临时证书目录均不进入 Git。

### T-28 · 2026-12-27

`python3.12 -B .ai/agent.py verify --run development T-28` 四项通过。335 项后端测试、前端 TypeScript 与 Vite 构建、126 项 Chrome Playwright 测试和隔离 Docker Compose 联调。覆盖本机及 HTTPS 部署、登录和授权、灯控、断线恢复与持久化。无数据库迁移，回退可恢复原 API 镜像。

`apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_light_channel.py` 的 20 项测试通过。使用真实房间接口与本机模拟 HA，覆盖 100 次交替开关、双灯乱序、同灯冲突、同名替换、设备禁用、改绑、注销、超时、旧回包、仅受理、订阅中断与安全降级。原有撤权与后台快照竞争用例继续通过。另做 50 组双灯同时开关，100 条命令全部确认，逐组核对状态无覆盖，认证与三类全量读取各 1 次。

以下为隔离对照。使用 T-27 提交 `afadedf` 与本次代码，使用相同模拟器。模拟器在收到每条客户端 WebSocket 消息后等待 2 毫秒处理，关闭独立监听和周期同步，排除配置与绑定。每版从冷连接连续交替点灯 100 次，均写入并确认 100 次。下发指收到 API 请求至模拟器收到服务命令，响应含回报核对，用时单位为毫秒。

| 版本 | 认证 | 全量状态 / 设备表 / 实体表 | 单实体查表 | 首次下发 | 下发 P50 / P95 | 响应 P50 / P95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| T-27 | 100 | 200 / 200 / 200 | 0 | 12.704 | 12.249 / 13.863 | 23.278 / 26.422 |
| T-28 | 1 | 1 / 1 / 1 | 100 | 22.102 | 3.659 / 4.512 | 6.823 / 8.627 |

另将模拟清单扩展至 1,000 个实体，仍采用每条消息延迟 2 毫秒的设置。两版各交替控制 30 次并全部确认，认证从 30 次降至 1 次，三类全量读取各从 60 次降至 1 次。下发中位耗时从 20.33 降至 5.91 毫秒，响应中位耗时从 41.42 降至 11.14 毫秒。首次下发单个样本分别为 17.17 和 39.29 毫秒，受宿主负载影响。

另保留事件监听，合并间隔设为 100 毫秒，等订阅和首次补同步完成，交替控制 10 次，每次响应后等 250 毫秒。两版均确认 10 次，包含事件触发的认证从 20 次降至 1 次，三类全量读取合计从 90 次降至 3 次。周期同步、手动同步和首次配置另计。

`SMART_HOME_BASELINE=1 npm --prefix apps/web run test:e2e -- --grep T-24` 三项通过。生产前端与本机模拟 HA 未添加人为延迟。每端 20 组冷、热启动，面板开关 100 次及模拟外部操作 5 次。下表为中位数，单位为毫秒。API 下发计时止于调用写入，画面时间止于开关与标记一致后两帧。两端共 200 次服务写入，200 次响应时已确认，控制请求内全量状态读取共 2 次。原始数据仅留在本地忽略目录。

| 模拟视口 | API 下发 | API 确认 | 点击至画面更新 | 外部变化至画面更新 |
| --- | ---: | ---: | ---: | ---: |
| 手机 390 × 844 | 1.99 | 3.16 | 49.3 | 1995.2 |
| 横屏平板 1180 × 820 | 2.37 | 4.22 | 49.0 | 1997.6 |

`python3.12 -B tests/lan_smoke.py --browser` 通过。使用两套临时 Firefox 信任库核对手机与平板模拟视口下 HTTPS 登录、刷新、模型标签控灯、跨端状态及独立退出。没有在家庭网络开放端口或连接真实设备。

### T-29 · 2026-12-27

`python3.12 -B .ai/agent.py verify --run development T-29` 四项通过。348 项后端测试、前端 TypeScript 与 Vite 构建、133 项 Chrome Playwright 测试和隔离 Docker Compose 联调。接口与数据库向后兼容，回退可恢复原 Web 与 API 镜像。

`SMART_HOME_BASELINE=1 npm --prefix apps/web run test:e2e -- --grep 'T-24|T-29|房间装修、贴图导入'` 通过 11 项。使用生产构建和本机模拟 HA，与 T-28 相同的两室户型和视口。每端采集 20 组冷、热启动，交替控灯 100 次，另模拟 5 次外部变化。时间从触发操作算到开关和 3D 标记一致后的两次动画帧回调，单位为毫秒。下表保留中位数和 P95，外部样本量小，不能代表家庭网络的尾部延迟。

| 模拟视口 | T-28 外部变化 P50 / P95 | T-29 外部变化 P50 / P95 | T-29 本端点击 P50 / P95 |
| --- | ---: | ---: | ---: |
| 手机 390 × 844 | 1995.2 / 2044.0 | 65.4 / 67.1 | 49.2 / 50.2 |
| 横屏平板 1180 × 820 | 1997.6 / 2007.8 | 64.8 / 65.0 | 49.2 / 50.2 |

两端合计 200 次控制对应 200 次 HA 服务写入，响应时全部确认。控制请求内共 2 次全量状态读取，不含外部事件及后台同步。199 次点击在 100 毫秒内完成画面更新，手机端另一次为 162.3 毫秒，其中 API 响应用时 50.85 毫秒，单次波动原因未定。原始报告保存在本地忽略目录。三账号用例中，手机控灯、平板控灯、模拟实体按键到两端同步分别为 68、68、57 毫秒，视角未重置。无权成员即使提供已知房间编号，也只收到一次空数据快照。降权隐藏开关，撤权清除详情与设备。

首轮全量验证发现贴图删除用例在确认表单隐藏贴图时过早查询清单。现等待删除完成并回到贴图库后再核对数据库，保留原功能和断言。另验证其他房间的更新不会提前解除当前灯具的查询锁，补读期间多次推送只需一次查询，浏览器报告离线时仍可手动重试可达的局域网服务。

覆盖并发写入冲突、重复与乱序、跳号、断网与恢复、静默超时、只读降级和禁止自动重复写入。单独运行 `apps/api/.venv/bin/python -m pytest -q --tb=short apps/api/tests/test_device_events.py apps/api/tests/test_ha_events.py` 通过 13 项。另在临时库用进程内请求做 25 轮延迟发送测试，读完设备后阻塞返回，在此期间撤权，恢复后 25 次都只收到移除通知。

`python3.12 -B tests/lan_smoke.py --browser` 通过。首次使用已有镜像时首页检查失败，重建后通过 Firefox 双触控视口和 HTTPS 证书、登录、同步、独立退出及恢复本机检查。Nginx 下同一事件流空闲 21 秒后，手机发起关灯到平板收到事件用时 33.9 毫秒，未计入渲染时间。全量验证中的同一检查为 30.0 毫秒。所有测试仅使用回环地址、临时证书、模拟设备与隔离数据卷。

### T-30 · 2026-12-27

`python3.12 -B .ai/agent.py verify --run development T-30` 四项通过。348 项后端测试、前端 TypeScript 与 Vite 构建、138 项 Chrome Playwright 测试、隔离 Docker Compose 联调。首次联调获取 Docker Hub 基础镜像信息超时。按原配置重试构建成功，下一轮首页检查有一次未找到应用挂载点。核对镜像中的 HTML 确有该节点，使用同一镜像单独运行 `python tests/compose_smoke.py --no-build` 通过，HTTPS 事件流空闲 21 秒后跨端推送为 25.6 毫秒。重新运行完整验证通过，同一项推送为 13.7 毫秒，仅统计消息送达。无需调整用户配置或迁移数据，回退可恢复原 Web 镜像。

`SMART_HOME_BASELINE=1 npm --prefix apps/web run test:e2e -- --grep 'T-24|T-30|光照跟随|近墙随相机|3D 昼夜|WebGL 上下文恢复后保留夜间|触屏光照|T-29 家庭实时同步|T-26 .*点灯一次'` 通过 16 项。核对昼夜和开关画面、同色灯材质互不影响、上下层同位置光照、限速拖动中操作、关闭动画、连续切层、SVG 控灯、WebGL 恢复后的缩放与最新状态，无重复控制。另检查多层结构、楼板开洞和手机标记截图。

同一台主机、生产构建与模拟 HA，T-29（`d660bbd` 加计数）和 T-30 各跑两种视口，每端连续开关单灯 100 次，全部确认。下表排除首次渲染和另测的 5 次外部按键。点击反馈为开关和 3D 标记一致后再等两次动画帧回调，单位为毫秒。

| 模拟视口 | 整屋重建 | WebGL 创建缓冲区 | T-30 局部更新 | 点击反馈 P50 / P95 |
| --- | --- | --- | --- | --- |
| 390 × 844 | 100 → 0 | 7900 → 0 | 100 | 49.0 / 49.7 → 49.2 / 49.6 |
| 1180 × 820 | 100 → 0 | 7900 → 0 | 100 | 49.2 / 49.8 → 49.2 / 49.7 |

平板第 81 次反馈为 131.4 毫秒，其中后端响应耗时 82.9 毫秒。`SMART_HOME_BASELINE=1 npm --prefix apps/web run test:e2e -- --grep 'T-24 1180'` 单独复测 100 次，P50 / P95 / 最大值为 49.0 / 50.0 / 88.0 毫秒。仍是 0 次重建、0 次创建缓冲区。未定位偶发延迟的唯一原因。

另用 Chrome 159 WebGL 2 在 390 × 844 视口、DPR 1、CPU 四倍降速下模拟一层八室，每室沙发、木桌和落地灯。固定相机，模拟单灯交替上报，两个版本按旧、新、新、旧顺序运行，每轮预热 6 次、采样 20 次。每版 40 次，`PlanPreview.render` 主线程耗时按最近秩法取分位数，P50 / P95 从 15.8 / 19.9 降至 4.4 / 5.2 毫秒，整屋重建从 40 降至 0。此项不含 React 更新、网络和 GPU 完成显示的时间。未测实际手机、平板的帧率、显存和耗电。

### T-31 · 2026-12-27

`python3.12 -B .ai/agent.py verify --run development T-31` 四项通过。356 项后端测试、TypeScript 与 Vite 构建、141 项 Chrome Playwright 测试和 Docker Compose 联调。没有新增依赖、数据库迁移或容器，升级及回退时一起切换 Web 与 API 镜像。恢复旧版本后，重新保存令牌会再次清除绑定，需避免在旧版执行此操作。

`apps/api/.venv/bin/python -m pytest -q --tb=short apps/api/tests/test_ha.py apps/api/tests/test_devices.py apps/api/tests/test_floor_plan.py apps/api/tests/test_ha_events.py apps/api/tests/test_ha_client.py apps/api/tests/test_light_channel.py apps/api/tests/test_device_events.py` 通过 210 项。覆盖拒绝无权限访问、异常脱敏、空快照后恢复、同址令牌更新与旧通道关闭、并发改绑、未确认更换和凭据加密失败时事务回滚。

`SMART_HOME_BASELINE=1 npm --prefix apps/web run test:e2e -- --grep 'T-31|房间绑定随改绑|品牌目录引导官方|Marketplace 社区集成只引导'` 生产构建通过 7 项。检查首次测试后编辑失效、令牌错误、地址不可达、空清单、375 像素手机创建首个房间和保存绑定、断网恢复、令牌续期、更换取消与提交、1180 像素平板处理过期确认、品牌和社区入口。测试未在 URL、控制台或已保存配置的界面看到测试令牌。

`python tests/compose_smoke.py` 通过。容器重建并恢复连接后，原始绑定、户型和版本不变。未列全绑定的更换请求返回 409，随后同址续期仍保留全部关联。原成员通过原绑定控制灯具成功，仅下发一次指令，断线期间的操作未重放。模拟设备和临时凭据仅用于隔离环境，未联通真实家庭。

### T-27A · 2026-12-27

启用前已停止容器并核对私有备份。通过 Colima 的指定地址转发发布 HTTPS，修正该虚拟机复制网卡时产生的家庭网段回环路由，并限制虚拟机 DNS 监听。停止虚拟机后用本地恢复工具重新启动，`python3.12 -B deploy/lan.py check`、`docker compose ps`、`curl --cacert` 均通过。两入口首页、健康及匿名会话读取均返回 200，未创建账号。家庭地址未发布本机 HTTP、API 或 DNS 端口。

Chrome 只读检查覆盖桌面开户页、390 × 844 手机与 1180 × 820 横屏平板的初始化提示和重新检查按钮。移动视口的请求由独立信任家庭根证书的 HTTPS 客户端读取。已核对本地 PDF 的三页排版、扫码网址和证书副本。尚未验证实体终端的网络、系统信任、登录和控灯。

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

T-FNOS-23 · 无开发阻塞。真实电视、Safari、NAS 多播和外部片源未实测。生产构建保留大分块提示。未操作家中服务、真实网盘或媒体。旧独立影院的管理配置与观看进度不自动导入新版。

T-FNOS-22 · 旧影院工作树有两份未提交记录。影视墙仍复用旧版部分管理、网盘和播放依赖，删除分支引用不会移除已合并的代码。未执行删除操作。DLNA 和 AirPlay 已有模拟验证，尚待实际终端确认。

T-FNOS-21 · 已用 `git ls-remote --heads`、`git merge-base --is-ancestor` 与 `git rev-list --count` 核对远端家居、家庭影院和飞牛影视墙分支，各有 0 个提交未进入远端主分支。已用 `docker stop` 仅停止本次试用的 5 个常驻容器，复核退出成功，原服务健康，原卷与独立测试卷均保留。未验证其他机器环境与真实账号播放。

T-FNOS-20 · 合并验收使用独立测试数据、端口和卷。生产构建仍有较大分块提示。未更新原有部署，未在真实 NAS、在线源、网盘或家庭设备上复测。

自动化回归无阻塞。容器验收使用临时 Linux ARM64 环境，未覆盖真实家庭 Wi-Fi、路由器和防火墙、iOS 或 Android 证书安装、实体灯、x86 主机或生产部署。重新验收需准备 Docker Compose、可共享的测试目录、Chrome 和本地依赖。双端 HTTPS 浏览器专项另需 Playwright Firefox 和 NSS certutil。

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

T-FNOS-23 · 在目标设备按[主分支指南](../../README.md#准备新机器)选择安装入口，用自有测试内容核对电视直连播放、切集与断开，再按需开放家人入口。

T-FNOS-22 · 由用户评估是否保留电视网页、DLNA 和 AirPlay。任何旧影院功能移除均需先核对影视墙共享依赖和原部署数据。

T-FNOS-21 · 在其他机器使用远端主分支开展实测。按[中控及影院说明](../../README.md#选择测试入口)或[影视墙使用说明](../../deploy/fnos.md)选择部署入口。等待实测反馈。

T-FNOS-20 · 用户实测后再决定后续开发。在线智能选源与网盘找片使用[影视墙部署](../../deploy/fnos.md)，本机中控与家庭影院使用[根目录 Compose](../../README.md#选择测试入口)。已有部署先核对项目和数据卷，备份后再更新。

T-27 真机补验 · 由家庭管理员在本机创建账号，在手机和平板分别核对证书、登录并测试同一盏已授权的灯。按[记录模板](../../deploy/lan.md)注明实际测试版本，当前版本的实测值不能作为优化前的基线。

T-32 · 统一灯光、开关、插座、窗帘和空调的可用操作。根据设备能力、可用状态与房间权限显示动作，保留单灯控制接口。

实机验证多层户型的拖动、遮挡和设备控制。当前仅支持直跑楼梯与矩形洞口，房间外轮廓仍为单一多边形。后续按实际户型需求评估转角楼梯、休息平台和非矩形洞口。模型约束仅用于可视化，不提供施工验算。

在平板和低性能手机上评估多房间、多张大贴图和复杂网格的加载、拖动与旋转流畅度。无 WebGL 时装修贴图在 3D 中仅显示底色，平面图仍可查看图案。自定义家具仅支持静态网格，渲染预算不足时使用等尺寸占位。在获授权的家庭环境验证灯具双向同步与成员隔离。当前家具只支持水平旋转，按矩形占地检查。无 WebGL 时，SVG 用明暗近似材质，对复杂遮挡采用近似排序。双开门等宽，推拉门为洞口内双轨叠放，平面碰撞不计五金和门板厚度。升级前备份完整数据卷与连接密钥，回退时隔离恢复旧版本备份。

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
