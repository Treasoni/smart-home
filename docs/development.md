# 开发与验证

全新安装中枢和影视墙请看[仓库首页](../README.md)。根目录的 `compose.yaml` 使用两个成品镜像。本文介绍源码开发和本地验证，命令默认在仓库根目录执行。

## 验证 Home 主屏幕入口

普通 Vite 开发服务器不注册工作线程，以免干扰同端口的其他项目。按下方方式启用本机 API 后，用构建预览或源码容器检查桌面图标。命令行预览仅绑定本机，打开 [本机预览](http://127.0.0.1:4173/) 后登录，在「我的账号」中点「添加到主屏幕」。测试完关闭预览，必要时在浏览器站点设置中移除该测试入口。

```bash
npm --prefix apps/web run build
cd apps/web
npm exec -- vite preview --host 127.0.0.1 --port 4173 --strictPort
```

在仓库根目录运行 `npm --prefix apps/web run test:e2e -- home-pwa.spec.ts` 可验证清单、图标、安装事件、重连和影视往返。手机请使用浏览器信任的 HTTPS 地址。桌面模拟只覆盖软件行为。实机还需分别关闭蜂窝数据和家庭外网、保持 Wi-Fi，完全退出后重新点原图标，检查本地灯具动作和状态回报，再测试更换地址。详见[阶段验收](ai/home-delivery.md#阶段验收)。

## 前端设计

Web 接入 [Radix UI](https://www.radix-ui.com/primitives/docs/overview/introduction) 与 [Radix Colors](https://www.radix-ui.com/colors/docs/overview/installation)。登录后可用右上角的月亮或太阳切换深浅色。房间网格、列表和设备、实体视图可以用方向键移动焦点，按空格选中。点击设备卡片可查看完整实体和设备 ID。

- [主题](../apps/web/src/theme.css) 管理暖白、木色、焦糖色、文字和边框。新增页面优先使用现有的主题变量。[共用组件](../apps/web/src/Design.tsx) 提供标识、提示和房间视图切换。
- 登录和房间横幅使用 `public/interior.webp`，房间封面按类型加载 `public/spaces/<类型>.webp`。图像均为随 Web 打包的生成配图，无需外部图片服务。图像不代表真实户型、房间状态或用户照片。
- [设备卡片](../apps/web/src/Inventory.tsx) 展示同步结果。颜色之外还用文字标明可用性或缓存状态。接入新的实体类型时保留单位、缺失值和离线状态。
- [品牌目录](../apps/web/src/BrandCatalog.tsx) 复用本地图片、图标和弹窗。更新目录时核对 HA 官方文档、集成标识、网关要求和配置入口，运行 `npm --prefix apps/web run test:e2e -- -g 品牌`。
- [社区集成指南](../apps/web/src/MarketplaceGuide.tsx) 与官方集成分开展示。维护[本地搜索示例](../apps/web/src/marketplace.ts)时，复查 [Marketplace 默认集成目录源](https://github.com/hacs/default/blob/master/integration) 和上游仓库，运行 `npm --prefix apps/web run test:e2e -- -g Marketplace`。

## 本机开发

只开发中枢时，用 [compose.dev.yaml](../compose.dev.yaml) 构建 API 和网页，默认只在部署机的 [127.0.0.1:8080](http://127.0.0.1:8080/) 提供入口。已有源码安装请先按[停机备份与升级](../README.md#停机备份与升级)核对原项目名、数据卷和家庭 HTTPS 配置。

```sh
docker compose -f compose.dev.yaml up -d --build --wait
docker compose -f compose.dev.yaml ps
```

查看日志、停止或重建时也要带上 `-f compose.dev.yaml`。开发模式的[家庭 HTTPS](../deploy/lan.md)使用单独的证书目录。独立开发影视墙可按[影视墙源码部署步骤](../README.md#部署家庭影视墙)操作。

可以独立运行前端和后端。以下命令适用于 macOS 和 Linux，建议使用 Python 3.12（SQLite 3.35 或以上）、Node.js 24 和 npm。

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

安装上述本机开发依赖后，从仓库根目录执行。前端测试默认使用本机 Google Chrome，通过回环端口 18731 和 18732 访问临时服务，18733 运行合成的 Home Assistant WebSocket 服务。测试无需家庭设备或个人令牌。

```sh
apps/api/.venv/bin/python -m pytest -q apps/api/tests
npm --prefix apps/web run build
npm --prefix apps/web run test:e2e
docker compose config --quiet
docker compose -f compose.dev.yaml config --quiet
python3.12 tests/compose_smoke.py
```

两条 `config` 命令分别检查根目录合装配置和源码开发配置。成品镜像的本地构建与验证见[不发布的本机验收](../deploy/README.md#不发布的本机验收)。

[源码容器测试](../tests/compose_smoke.py) 使用 `compose.dev.yaml`、随机项目名、回环端口和独立卷启动服务，检查家居入口隔离、空库、健康状态、管理员设置、登录退出、默认隐藏、即时授权与撤权、成员越权拒绝、房间增删改查、设备同步、绑定、按房间控灯、断开清理，以及容器重建后账号、房间、权限、绑定、离线清单与连接恢复，再清理该测试项目。默认构建独立的 `smart-home-api:smoke` 和 `smart-home-web:smoke` 镜像，已有这两个测试镜像时可传 `--no-build`。

户型验收覆盖拖墙时的 3D 同步、移动端触控模拟、无 WebGL 的预览、保存冲突和灯具关联。容器测试还会验证重建后的户型与灯具位置、成员隔离和断开 HA 时的关联清理。

容器测试还运行 [HTTPS 验收](../tests/lan_smoke.py)与[独立影视墙验收](../tests/fnos_smoke.py)，需要 Docker 可以挂载 `workspace/tls-tests/`。也可设置 `SMART_HOME_TLS_TEST_ROOT` 指向允许挂载的测试目录，脚本在其中创建并清理临时证书子目录。若要额外验证两个独立浏览器的触摸灯控，安装 Playwright Firefox 和 NSS 的 `certutil` 后运行 `python3.12 tests/lan_smoke.py --browser`。测试在独立卷内运行，端口只发布到回环地址，临时根证书仅导入测试浏览器配置。

### 影视墙投屏验证

后端使用模拟的设备描述、控制响应和在线片源。浏览器测试替换系统选屏接口和电视控制请求，避免操作真实家庭设备。

```sh
apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_native.py apps/api/tests/test_dlna.py apps/api/tests/test_fnos_online.py
npm --prefix apps/web run test:e2e -- native-cast.spec.ts
apps/api/.venv/bin/python -B deploy/check.py
```

手动验收请在[目标家庭网络](../deploy/fnos.md#把在线影片投到电视)使用可供测试的影片。确认电视接收、进度定位、暂停和继续、切集、断开后继续播放、停止后停播。Safari 另验系统选屏和切回。自动化不覆盖电视的实际解码与家庭 Wi-Fi 多播能力。

### 接入、断开与灯态核实（T-31、T-33）

以下命令使用临时数据库和模拟 HA。测试会检查首次添加房间、离线恢复、令牌更新、绑定变更、取消与确认更换、两位管理员并发修改、首次灯控收到其他灯的事件、查询失败和乱序回报。容器测试会在重建后比对绑定 ID、3D 户型和成员灯控。

```sh
npm --prefix apps/web run test:e2e -- --grep 'T-31|T-33'
apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_ha.py apps/api/tests/test_devices.py apps/api/tests/test_floor_plan.py apps/api/tests/test_light_channel.py
```

手动核实用 `POST /api/rooms/{room_id}/devices/{binding_id}/query`，请求体只含 `entity_id`。服务端检查控制权限，向 HA 读取状态及注册表，复核绑定后只返回并合并该灯的 `state`，不会调用开关服务或延长整份清单的有效期。普通房间读取仍只访问本地快照。控灯失败时只有确定未调用服务才会返回 `X-Error-Code: light_not_sent`。超时或结果不明时不要自动重发。

断开使用 `POST /api/ha/disconnect?config_version=当前版本`，请求体中的 `binding_ids` 必须是确认界面所列的完整绑定 ID 数组，无绑定时传空数组。遇到 409 重新加载连接及绑定，等管理员再次确认。旧版 `DELETE /api/ha` 仅可断开没有绑定的连接。升级或回退时请配套更新前后端。

### 整层绘制与实体布置（T-38）

- 首页用授权楼层渲染。无图管理员用本地演示数据。常用层按账号在浏览器保存可见房间 ID，权限变更后在已授权楼层中重新查找。编辑页的图片对象 URL 仅在当前页面有效。
- 户型 v3 在房间中增加可选的 `partitions` 与 `points`，坐标相对房间外接框，单位厘米。闭合折墙沿线切分，孤立封闭区用虚拟延长线连接到外框。清除已存标记需核对版本并明确传 `removed_point_ids`。保存户型即更新共享布局，尚未拆开草稿与发布。
- `PUT /api/bindings` 支持实体定位。按 HA 父设备和实体注册记录生成稳定通道标识，提交 `expected_entity_id` 复核选择，再将绑定与带户型版本号的 `placement` 同事务保存。旧整机和通道互斥。`POST /api/bindings/split` 需要管理员核对完整通道和原灯具去向，保留原房间及可匹配的室温来源。房间清单、事件和命令按绑定与授权过滤，成员不接收 HA 注册表。
- 验收用[模拟控制器 API](../apps/api/tests/test_spatial_channels.py)、[整层绘图](../apps/web/e2e/spatial-whole-floor.spec.ts)和[两路灯分房](../apps/web/e2e/spatial-placement.spec.ts)。使用本地临时数据库和模拟 HA，不接入在用家庭。

### 首页设备与房间室温（T-34）

“全屋”从已授权房间列表取设备，楼层和标记从可见布局取位置。超过 40 间时，客户端分批读取 `/api/room-devices` 并合并整轮结果，任一批失败就提示重试。房间清单和事件订阅仍使用相同授权过滤。房间摘要按 `light.*` 实体计数，模型照明沿用绑定 ID。

管理员调用 `PUT /api/rooms/{room_id}/temperature-source`，提交 `previous_id` 和 `target`。第一次设置传空的 `previous_id`，后续传房间设备响应中的 `temperature_source.id`。`target` 包含 `binding_id` 和 `entity_id`，清除时传 `null`。写入冲突返回 409。未指定时 `temperature_source` 为 `null`。指定的传感器已离开原绑定时保留选择编号，响应中的 `target` 为 `null`，不暴露移出后的实体编号。

首次启动自动创建空的 `room_temperature_sources` 表和绑定移动清理触发器。旧版可以忽略这张表。升级或回退前备份本机数据卷，前后端同步更新。可用以下命令复验无图、分批读取、双路灯、来源变更、授权过滤及事件推送。

```sh
npm --prefix apps/web run test:e2e -- home-inventory.spec.ts spatial-home-control.spec.ts -g T-34
apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_temperature_source.py apps/api/tests/test_device_events.py
```

### 跨端实时同步（T-29）

运行以下测试可检查权限变化、事件乱序、心跳、断线恢复和指令防重发。浏览器测试会同时启动手机和平板视口，并让无权限成员尝试订阅已知的房间编号。容器测试另外通过 HTTPS 代理保持连接空闲 21 秒，再从另一会话关灯。

```sh
apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_device_events.py apps/api/tests/test_ha_events.py
npm --prefix apps/web run test:e2e -- --grep T-29
```

### 3D 家庭与单灯基线（T-24、T-30）

T-28 的[指令通道测试](../apps/api/tests/test_light_channel.py)可独立运行。它使用临时数据库和本机模拟 HA，排除首次配置、绑定及后台同步。连续交替开关 100 次，核对实际写入顺序、认证、各类完整清单和单实体查询次数。另测并发、改绑、同名替换、断线和迟到回报。

```sh
apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_light_channel.py
```

在仓库根目录运行下面的命令。第一条在开发服务器上快速检查，第二条构建生产前端并运行较长的模拟采样。两者都使用 Playwright 的临时数据库、隔离账号和本机测试 HA，不连接真实家庭。

```sh
npm --prefix apps/web run test:e2e -- --grep 'T-24|T-30'
SMART_HOME_BASELINE=1 npm --prefix apps/web run test:e2e -- --grep 'T-24|T-30'
```

[局部光影测试](../apps/web/e2e/local-lighting.spec.ts)还会检查上下层同坐标灯具、CPU 限速下的旋转操作、WebGL 中断与恢复，以及 SVG 模式连续切层后标签与设备的对应关系。

每个视口（390 × 844、1180 × 820）使用同一套虚构的单层两室、一盏已绑定落地灯。长测每端采集 20 组冷、热启动，交替关灯、开灯共 100 次，再由测试 HA 模拟 5 次外部变化。冷启动指全新浏览器上下文，热启动复用该上下文，均已登录。它们不涉及重启服务器或清除操作系统缓存。另测带楼梯、楼板开洞、挑空和原有灯具绑定的两层户型。无图、只读、可控和撤权场景由完整回归覆盖。

每端在 Playwright 的 `test-results` 子目录生成 `home-baseline.json`，保留原始样本及中位数、P95 和最大值。下次运行会清理该目录，请先将需要对比的报告复制到仓库内被忽略的 `workspace/previews/`。报告不含令牌、账号、请求正文或真实户型。

| 字段 | 毫秒计时的起止点或计数范围 |
| --- | --- |
| `rooms`、`navigationToSwitch` | 从浏览器导航开始到房间列表就绪、到首个开关可用。T-25 起首页无需额外点击，`navigationWait` 为 0。跨版本比较使用 `navigationToSwitch` |
| `homeToSwitch` | T-25 起从房间列表就绪到开关可用。旧版从点击「3D 家庭」算起，两者起点不同 |
| `feedback`、`marker`、`frame` | 浏览器收到开关点击到出现忙碌标志、到开关和灯光标记一致、到随后两次动画帧回调。后者仅为画面更新的近似值 |
| `dispatch`、`accepted`、`response` | 从 API 收到控制请求到调用 HA 写入、收到服务受理、完成状态核对并返回。三项为同一起点的累计耗时 |
| `confirmed`、`pendingAtResponse` | 每次请求单独记录是否确认。汇总的确认耗时仅含当次已确认的样本，未确认次数单列。全部样本都必须等到实际页面状态一致，不重发指令，超过 12 秒未收敛则测试失败 |
| `writes`、`reads` | 每次控制内的 HA 服务调用和全量状态读取次数，不含独立订阅与后台同步。另核对模拟器收到的完整指令顺序 |
| `externalFrame` | 从浏览器触发模拟实体按键到标记与开关同步后的帧回调，含本机请求、HA 同步和页面更新等待 |
| `rendering` | 仅统计连续控灯期间的整屋构建次数 `builds`、局部灯态更新批次 `lightUpdates` 和 WebGL 2 的 `createBuffer` 调用次数 `buffers`。排除首次绘制和外部按键，缓冲区计数不代表显存总量 |

浏览器和后端各用自己的计时器，不跨时钟相减。计时结束后另对比开灯与关灯的 3D 画面。报告中的 `phase` 为 `complete` 且测试通过后才可用于对比，中途失败时仅保留故障阶段与已采集的样本。

测试入口 `tests/timing_api.py` 仅由 Playwright 加载，不随 API 镜像部署。模拟值不代表真实手机、家庭 Wi-Fi 或实体灯具的动作速度。比较版本时保持场景、浏览器、构建方式和宿主机一致。

## 协作与隐私

[项目架构](../docs/ai/architecture.md) · [开发任务](../docs/ai/tasks.md) · [开发进度](../docs/ai/progress.md) · [第三方许可](../THIRD_PARTY_NOTICES.md)

[.gitignore](../.gitignore) 按路径放行共享文件。新增源码时一并检查 Git 白名单和对应应用的 `.dockerignore`。提交前用 `git diff --cached` 复核已跟踪内容。真实配置、令牌、家庭数据、数据库、备份和测试截图留在本机。

在可信的仓库中使用 Codex 或 Claude Code 时，可按[同步指南](../.ai/guides/sync.md)生成本机配置。首次同步会按版本锁获取并校验 Rulesync。完整验证需要本机开发依赖、Chrome 和 Docker Compose。

```sh
python3.12 .ai/agent.py sync
python3.12 .ai/agent.py doctor
python3.12 .ai/agent.py check
python3.12 .ai/agent.py verify
```
