# HA 兼容与米家授权验证

2027-01-02 · T-HOME-02 · [实施计划](home-delivery.md#跨品牌设备接入开发计划) · [家庭管理员操作](../home.md#从添加设备接入) · [安装与恢复](../../deploy/home-offline.md)

## 结论与范围

- **接入成功的依据**是 HA 已加载相应配置、设备注册标识与该集成有明确关联。打开网页、跳回浏览器或全屋数量增加都无法单独证明授权或导入成功。Home 无法从 HA 看到米家账号内全部预期设备。只报告 HA 中实际可见的数量，同一集成下多个账号按来源合并显示。
- **现场设备**由持有人指定。Mac 只连接该实例的 WebSocket，未登录就收到 HA Core 2026.12.3 的认证邀请。持有人在 Android 上确认家庭 Wi-Fi 能打开同一实例的回调主机，初始未装小米官方集成，后续已由持有人确认安装。未独立核实现场作者、版本和是否需要重启。Mac 在此次检查中无法解析该主机名。后端使用可达的局域网根地址，回调可达性由发起授权的手机单独检查。现场测试不记录实例地址、家庭名、真实账号、身份标识、链接参数或凭据。
- **隔离验证**使用真实 Home、HA Core 及官方小米集成的配置向导。厂商令牌交换、网关证书响应、家庭清单、硬件初始化和发现信号使用测试数据。未登录真实小米账号。浏览器覆盖 390 × 844、简体中文 Pixel 7 模拟视口和 320 像素宽度。按持有人要求，现场暂停在已安装这一步。未确认 Android 浏览器授权、选户和真实设备数量。

## 软件兼容表

| 环境 | 访问与来源核对 | 浏览器、安装和配置 |
| --- | --- | --- |
| HA Container 2026.12.4，Linux ARM64 | 实测区域、配置、设备、实体、状态、待配置发现和集成清单。按设备的 `config_entry_id` 关联配置，重复读取标识一致。 | Chrome 实测发现卡片、已安装的 Xiaomi Home 添加确认。另从未安装开始，经 Marketplace 风险提示、项目详情、确认版本和安装，在原页继续模拟授权、选户，回到 Home 完成分房。 |
| HA Core 2026.12.3，前端 20261125.7 | 可读区域、配置、来源和发现列表，检测到 Marketplace，重复检查稳定。 | 实测未装小米时从 Home 直达官方项目，安装后在同一页自动进入配置。另在手动重启后继续配置。手机视口模拟授权、选一户、回到 Home 分配三台模拟设备。 |
| HA Core 2026.10.4，前端 20260930.5 | 兼容原 `primary_config_entry` / `config_entries`。实测区域、来源、设备、实体及发现列表。 | 未加载 Marketplace。已装 Xiaomi Home 可直达配置。旧版使用不同的地区下拉控件，已实测完整手机视口登录、模拟授权、选户、返回及分房。 |
| 旧版、无相关权限或缺少接口 | 可选命令失败时分别显示未知，来源无法核实时只提供实际清单，区域不可用时手选房间。 | 用 WebSocket 测试替身覆盖接口未提供、无权限、返回不完整和连接变化，保留按型号接入和完整清单。 |

两个 Core 对照组使用对应 PyPI Core 和前端，在 2026.12.4 容器提供的 Python 运行环境中独立启动。仅覆盖对应软件行为，未做这两个版本的整镜像验收。2026.10.4 与 2026.12.4 均用 Home 现有开关链路改变并恢复 HA Demo 灯态。

### 可选能力与降级

| 数据 | 已验证的用途 |
| --- | --- |
| `get_states`、`config/device_registry/list`、`config/entity_registry/list` | 复用原快照和房间权限。设备编号用于整机，独立实体与多路通道仍走原绑定流程。 |
| `config_entries/get` | 配置标识对应集成域和加载状态。多个来源无法唯一归因时留空。忽略标为 ignore 的配置，不根据设备厂商名推断。 |
| `config/area_registry/list` | 仅对同名且唯一的房间给出建议。由管理员在已展开列表上逐项核对后提交。 |
| `config_entries/flow/progress` | 识别待确认的发现以及重新授权提示。隔离测试注入 zeroconf 候选，HA 返回确认卡。用户自行打开的登录流程不会出现，不能据此判断授权已完成或已取消。 |
| `get_config` | 检查 `marketplace` 组件和 Core 启停状态。启动中可能已返回 HTTP 401 或空清单，接入检查等待恢复。 |
| `manifest/get` | 用固定集成标识核对域和 `config_flow`。区分未安装、可配置、未知。测试实例不支持 `config_entries/flow/handlers`。 |
| Marketplace | 一次性对照实时目录，四项均属 integration。正式向导只读取组件和四项清单，不拉取全量项目、不代为同意风险或安装。目录、权限、下载和重启由具体 HA 决定。 |

参考 [HA 配置流程](https://github.com/home-assistant/core/blob/2026.12.4/homeassistant/components/config/config_entries.py)、[自动发现](https://contributors.home-assistant.io/core/integrations/discovery/)、[Marketplace 项目链接](https://contributors.home-assistant.io/marketplace/guides/catalog/)和[安装说明](https://www.home-assistant.io/integrations/marketplace/#installing-a-repository)。

## 小米 Xiaomi Home v0.5.0

1. 入口按 `xiaomi_home` 选择 [XiaoMi/ha_xiaomi_home](https://github.com/XiaoMi/ha_xiaomi_home/tree/v0.5.0)。同名的 `xiaomi_miio` 与社区 `xiaomi_miot` 单列。已安装时直接使用 HA 的添加配置入口，已配置时核对现有清单。默认演练预置经校验的源代码。另在隔离的 HA 2026.12.3 和 2026.12.4 都从未安装开始。首次进入 Marketplace 阅读风险提示，继续后直达项目。安装确认对话框显示作者 `XiaoMi` 及 `v0.5.0`。下载后逐一比较集成目录的 70 个文件，与指定归档完全一致。
2. 此次安装后无需强制重启，HA 在原页面自动打开了小米风险提示。此时 `manifest/get` 已能找到集成，但尚无相应配置，Home 无法获知用户流程是否仍在进行。先引导回到原页面，只有未打开向导或已关闭时才重新配置。另在 2026.12.3 主动重启隔离实例，复查集成仍在、没有多余配置，再从 Home 打开配置页并完成选户。
3. 在 [配置向导](https://github.com/XiaoMi/ha_xiaomi_home/blob/v0.5.0/custom_components/xiaomi_home/config_flow.py)中选择地区。此版本实测生成 `http://homeassistant.local:8123` 下的动态 webhook 路径。浏览器要能访问同一台 HA。测试仅把回调路径映射到临时实例的回环地址，不访问厂商登录页。
4. 取消及错误状态参数均可返回 HTTP 200 的失败页，原流程仍停在 `oauth`。关闭未完成流程后可以重新开始。模拟成功后[回调页](https://github.com/XiaoMi/ha_xiaomi_home/blob/v0.5.0/custom_components/xiaomi_home/miot/resource/oauth_redirect_page.html)会尝试自行关闭，HA 原标签页进入 `homes_select`。此时尚未创建配置。首页无需接收 OAuth 参数。
5. 在 2026.12.3 与 2026.12.4 上复测简体中文界面。首次集市风险确认框为英文「I understand the risks and agree」，按钮显示「继续」。小米原页为「风险告知」，选定登录地区后，授权返回的下一页为「选择家庭与设备」。[中国大陆地区](https://github.com/XiaoMi/ha_xiaomi_home/blob/v0.5.0/custom_components/xiaomi_home/miot/const.py)还需请求中枢网关证书。补充该模拟响应后，集市安装和原页选户均通过。只核对请求是否执行，未验证真实证书的签发、续期或网关通信。一次等待原向导时超时，已在相同 Core 的独立实例重测通过。
6. 测试账号有两户，共四台模拟设备。选中包含三台的一户，配置向导保存清单后，替代硬件初始化逻辑读取该清单，由真实 HA 分配设备和实体标识。Home 只发现选中的三台，重复检查标识相同。模拟外部授权无法验证厂商服务器、地区限制、手机深链和实体可控性。

## 安装及设备测试

| 场景 | 隔离结果 |
| --- | --- |
| 签名安装材料 | 使用本机测试版中枢和升级器、已有测试影视墙、LibreTV 及官方 HA 镜像。临时密钥签名，按镜像 ID 导出、校验、重新导入。三次新安装均通过认领、换址、重新登录、重启与房间保留。 |
| 随装 | 首次仅发布回环端口，无所有者时激活被拒。用专用网桥代替家庭 LAN 验证 HA 清单，重建升级器后仍为原实例。停机复制、同卷重建、切换到新卷恢复通过。旧卷保留，恢复前后区域符合预期。 |
| 已有与跳过 | 已有模式连接独立创建的测试 HA，重建升级器后实例标识不变。两种模式都没有创建随装容器。跳过后可正常使用 Home 和房间。 |
| 混合家庭 | 在同一测试清单模拟米家导入、Yeelight 发现、Hue 既有设备同步。确认三台同名建议，成员操作获准的米家灯，管理员在手机视口控制书房台灯。无权成员读取或控制书房、借已授权房间操作另一绑定均被拒绝。 |
| 大清单 | 回环 HA 替身提供三个集成、1,200 台同名设备、6,000 个实体和十个区域。一次 201 台拒绝且无写入，按 200 台分六次成功，重复改派被拒。重开临时 Home 后所有绑定标识和房间保持一致。 |
| 权限与异常 | 覆盖授权取消与续接、重新授权、暂时离线、部分消失后恢复、令牌更新、连接切换、同名设备、多个入口、并发绑定和批次回滚。模拟升级失败与恢复、卷被其他容器占用、端口冲突和切换中断。 |

这些演练限制在本机临时实例。禁用升级器网络、禁止主动拉取镜像，未物理断开主机外网。实际 Linux 主机网络激活、无线发现和 NAS 卷行为待验收。

## 复测

使用本机 Docker、项目 API 虚拟环境、Web 依赖和 Chrome。只在可信的隔离演练主机运行。先缓存 [默认 HA 镜像摘要](../../deploy/updater/bundled_ha.py)，准备 [Xiaomi Home v0.5.0 源码归档](https://codeload.github.com/XiaoMi/ha_xiaomi_home/tar.gz/refs/tags/v0.5.0)。脚本校验 SHA-256 `ec28afff5c6a2c3705ec4efc5a75f758b71bb5721726a2cc2fed1a6230fba9ad`，不接受任意本地组件。浏览器联测使用 POSIX 主机和临时数据库。

默认脚本预装已校验归档并测试拒绝、错误状态参数和模拟成功回调。`--browser` 用 Chrome 测试英文界面和美国地区。`--mainland` 启用简体中文手机视口，使用中国大陆地区并检查证书请求。另选 `--marketplace` 时会联网访问集市，在本次新建的回环实例中确认风险并安装。它核对项目、作者和精确版本，安装后比对实际文件，再启用模拟账号，测试自动打开的原向导。集市版本或提示变化会停止测试，需要重新核对。正式产品不会自动替家庭接受风险或点击安装。

```sh
apps/api/.venv/bin/python -B tests/ha_compatibility.py --xiaomi-archive "$XIAOMI_ARCHIVE"
apps/api/.venv/bin/python -B tests/ha_compatibility.py --xiaomi-archive "$XIAOMI_ARCHIVE" --browser
apps/api/.venv/bin/python -B tests/ha_compatibility.py --xiaomi-archive "$XIAOMI_ARCHIVE" --marketplace
apps/api/.venv/bin/python -B tests/ha_compatibility.py --xiaomi-archive "$XIAOMI_ARCHIVE" --mainland
apps/api/.venv/bin/python -B tests/ha_compatibility.py --xiaomi-archive "$XIAOMI_ARCHIVE" --marketplace --mainland
apps/api/.venv/bin/python -B tests/bundled_ha_smoke.py
apps/api/.venv/bin/python -B tests/offline_smoke.py --with-ha
apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_ha_onboarding.py apps/api/tests/test_bundled_ha.py
npm --prefix apps/web run test:e2e -- onboarding.spec.ts marketplace.spec.ts rooms.spec.ts
```

在本轮约 2.8 GiB 的测试虚拟机里，并行跑两套 HA 和离线合装时，内核曾因内存不足回收临时外部 HA。此环境下各项 Docker 演练应逐一完成，避免把测试容器退出误判为安装器替换实例。

可用 `--ha-digest` 指定本机已缓存的其他官方 HA 镜像。整包演练的镜像环境变量见[脱网演练](../../deploy/home-offline.md#脱网演练)。所有测试均使用单独项目、临时凭据和回环入口，禁止把在用家庭的令牌、卷或设备映射进测试。

## 现场待验收

| 项目 | 检查及记录 |
| --- | --- |
| Android 浏览器与小米账号 | 核对 HA 版本、Marketplace 详情、项目作者与集成版本。备份后由持有人决定安装和重启。若出现小米向导，继续原页面，避免重复添加。保留 Home 与 HA 标签，先取消一次再重试，实测地区选择、授权页关闭、选择家庭、结果数量及返回续接。 |
| 同一家庭的三条路径 | 用测试家庭实际导入米家，发现一台支持 LAN Control 的 [Yeelight](https://www.home-assistant.io/integrations/yeelight/)，同步已有 [Hue](https://www.home-assistant.io/integrations/hue/) 或同类第三品牌。至少一条单手机走完。 |
| 设备能力与房间 | 核对铭牌型号、固件、网关、HA 与集成版本、只读值、两品牌灯具真实开关与状态回报。分房后检查成员权限和恢复后的 3D 关联。在支持本地控制的样机上断外网再测。 |
| 部署与新手试用 | 分别记录盒子和 NAS 的首次安装、激活、升级、故障回退和重建。让未使用过 HA 的管理员独立完成上述任务，记录需要帮助的位置与复测结果。 |

现场记录可直接按下表续填。只记录测试环境和观察结果。厂商账号、密码、令牌、二维码、回调参数、设备标识和住址均不入库。

| 现场项 | 已知情况 | 下一项证据 |
| --- | --- | --- |
| 专用 HA | 2026.12.3，Android，家庭 Wi-Fi，持有人确认回调主机指向同一台 HA，并从未安装推进到已安装 | 手机所见作者与版本，安装后自动弹窗或重启情况 |
| 安装与授权 | 持有人确认已安装，此处按要求暂停实机联测 | 授权窗口关闭后原 HA 是否显示选户，取消后能否继续 |
| 批量导入 | 待真实授权 | 预期可见台数，HA 实际读到的台数，Home 按来源读到的台数，缺项原因，重复检查是否一致 |
| 控制和恢复 | 待真实设备 | 型号与网关、开关状态回报、断网与恢复、房间成员权限、新手在哪一步需要帮助 |

样机只按实际通过的能力更新[型号目录](../../apps/web/src/onboarding.ts)。[TP-Link 支持表](https://www.home-assistant.io/integrations/tplink/#supported-devices)和 [Sonoff LAN 的型号定义](https://github.com/AlexxIT/SonoffLAN/blob/v3.13.3/custom_components/sonoff/core/devices.py)是推荐路径的依据。所有候选型号仍为「Home 待验证」。
