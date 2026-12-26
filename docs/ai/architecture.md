# 项目架构

## 技术栈

smart-home 使用 Monorepo、模块化单体后端和 Docker Compose。Web 使用 React、TypeScript、Vite、Radix UI、Radix Colors 和 Lucide 图标，API 使用 Python 3.12、FastAPI 和 SQLite。协作工具使用 Python 3.10+ 和 Git，Rulesync 版本由 `.ai/rulesync.lock.json` 固定。

## 目录与模块

- `apps/web` 包含页面、房间表单和同源 HTTP 客户端。开发使用 Vite 代理，容器使用 Nginx。只有本机回环地址发布 Web 端口。
- `theme.css` 集中管理 Radix 色阶与亮暗主题。共用提示与房间视图切换位于 `Design.tsx`，设备和实体使用相同的单选组件。空间配图随前端本地分发，按房间类型选择，无外部 CDN 依赖。生产构建生成 `licenses.md`。
- `apps/api/app/main.py` 负责应用生命周期、错误处理和数据库健康检查。`database.py` 负责建表、事务和连接释放。`rooms.py` 管理房间输入、名称唯一性与 CRUD。
- `auth.py` 处理首次设置、登录、退出和密码变更。`users.py` 管理角色和账号状态。`security.py` 处理来源、口令哈希和会话验证。房间和成员业务在同一事务中核对登录状态与权限再访问数据。
- `permissions.py` 管理逐房间授权与冲突校验。`RoomPermissions.tsx` 为管理员提供三档授权与批量保存。
- `floor_plan.py` 维护本机单层户型。管理员读写使用同一个事务核对身份、版本、房间和灯具绑定。`floor_plan` 保存版本，`floor_rooms` 按房间保存几何与门窗，`floor_items` 保存家具和可空的绑定引用。删除房间会级联删除图中房间，解除或替换设备绑定只会清空引用，涉及户型的操作同步更新版本。
- `FloorPlan.tsx` 负责草稿、撤销重做和保存。`plan.ts` 用整数厘米表达左上角坐标、宽度、进深、墙高、各面墙的门窗以及相对房间左上角的家具中心点。`PlanBoard.tsx` 用 SVG 和指针事件编辑，`PlanPreview.tsx` 按需加载 Three.js，从相同数据生成可旋转的模型。无 WebGL 2 时使用 SVG 渲染同一场景。家具模型和地板纹理均在浏览器本地生成。
- `PlanLights.tsx` 复用 `RoomDevices.tsx` 的房间设备读取、控制与确认逻辑。编辑只保存绑定 ID，画布事件和保存不会调用设备控制接口。选中灯具时约每 2 秒刷新相应房间，其他有关联灯具的房间约每 10 秒刷新，隐藏时暂停。
- `ha.py` 管理管理员接口和后台同步，`ha_client.py` 负责本地 WebSocket 通信与字段筛选，`ha_store.py` 负责凭据和快照。`DeviceCenter.tsx` 与 `Inventory.tsx` 展示连接和清单。
- `devices.py` 管理设备绑定、按房间读取及单灯控制，`ha_events.py` 处理状态订阅。`BindingEditor.tsx` 负责绑定操作，`RoomDevices.tsx` 在房间详情中展示实体状态与可用开关。
- `compose.yaml` 编排 Web 和 API。`SMART_HOME_PORT` 选择宿主机端口。`SMART_HOME_DB` 指定数据库文件，容器挂载整个 `/data` 目录，以保留 SQLite 的事务文件和连接密钥。
- `deploy` 只包含脱敏配置示例。两个镜像分别使用应用子目录和文件白名单构建。
- `.ai/` 保存共享规则，`docs/ai/` 保存任务进度。本机学习记录和工作流运行状态不参与共享。

用户操作从浏览器经 Web 入口到达 API，数据库提交成功后界面重新读取列表。房间 UUID 在改名和重启时保持稳定。列表按创建顺序返回。类型与面积是本地元数据。设备绑定单独持久化到 SQLite。

| 路径 | 方法 | 结果 |
| --- | --- | --- |
| `/api/health` | GET | 检查数据库可读，正常时返回 `status=ok` |
| `/api/auth/session` | GET | 返回首次设置标记与当前用户，匿名时用户为空 |
| `/api/auth/setup`、`/api/auth/login` | POST | 首次原子创建管理员或验证账号，成功后发放会话 Cookie |
| `/api/auth/logout`、`/api/auth/password` | POST | 退出当前会话，或验证旧密码后修改并撤销所有会话 |
| `/api/users` | GET、POST | 管理员列出或新增账号 |
| `/api/users/{id}` | PATCH | 管理员调整其他账号的角色、启用状态或密码 |
| `/api/users/{id}/room-permissions` | GET、PATCH | 管理员查询或按差异批量修改指定成员的房间权限 |
| `/api/floor-plan` | GET、PUT | 管理员读取或整份保存 `{revision, rooms}`，初始版本为 0。携带旧版本或失效引用返回 409，几何错误返回 422 |
| `/api/ha` | GET | 管理员读取连接状态、配置版本、上次尝试与成功时间及本地清单 |
| `/api/ha/test` | POST | 以 `url`、`token` 只读试连，返回版本和设备、实体数量 |
| `/api/ha` | PUT、DELETE | 管理员提交配置或断开，查询参数 `config_version` 使用 GET 返回的配置版本，首次配置为 0 |
| `/api/ha/sync` | POST | 手动刷新，返回最新状态，失败时附上上次成功的清单及错误提示 |
| `/api/bindings` | GET、PUT | 管理员按 `config_version` 读取或修改设备与独立实体的房间绑定 |
| `/api/rooms/{room_id}/devices` | GET | 读取具备权限的房间内的设备、状态和各实体可控标志 |
| `/api/rooms/{room_id}/devices/{binding_id}/control` | POST | 校验控制权、实体归属和 HA 状态后开关单灯，返回 `confirmed` |
| `/api/rooms` | GET、POST | 列出可见房间或由管理员创建新房间 |
| `/api/rooms/{id}` | GET、PUT、DELETE | 查询、替换房间属性或删除，删除成功返回 204 |

### 户型几何

`GET /api/floor-plan` 和 `PUT /api/floor-plan` 沿用同一份房间布局。坐标原点是房间外接框左上角，向右和向下为正。省略 `vertices` 表示矩形，墙面从左上角开始，依次为 `north`、`east`、`south`、`west`。异形房间的 `vertices` 是 3 至 32 个局部坐标点，顺逆时针都可，末尾不重复起点。墙号从 0 开始，指向该段的起点，下一个顶点为终点，最后一段回到首点。界面墙号从 1 开始。门窗 `offset` 表示沿该段从起点到中心的厘米数，省略则自动居中。旧版布局无需改表或批量重写。

`geometry.ts` 和 `geometry.py` 分别用于编辑器预检和 API 最终校验。先检查边界自交、折返、尺寸及门窗余量，再判断实际房间占地。接触边界可以共存。家具按旋转后的矩形底面检查，凹角穿过家具中部也会被拒绝。旧图中已有的重叠仍可读取，编辑器允许逐个处理，全部修复后才能保存。几何校验失败不会覆盖原数据或递增版本。

### 房间与授权

房间写入使用 `name`、`kind`、`area`。错误响应以 `detail` 提示用户，区分不存在、名称冲突、参数无效及存储不可用。房间读操作要求登录和房间可见，写操作要求管理员权限。未登录返回 401，越权管理返回 403。隐藏房间和不存在的房间详情均返回相同的 404。

同源前端写请求须携带 `X-Smart-Home: 1`，并保留原始 Host（含端口）以校验浏览器来源。会话 Cookie 设为 HttpOnly、SameSite=Strict，路径为 `/api`。数据库仅存本地会话令牌的 SHA-256 摘要。密码按账号使用独立随机盐和 scrypt。对同一用户名 60 秒内累计 5 次验证失败或全局达到 30 次时，暂时返回 429。

## 房间权限

SQLite 的 `room_permissions` 用用户与房间编号作为联合主键。仅保存 `view` 和 `control`，没有记录表示 `none`。用户或房间删除时级联清理。切换账号角色时清除旧权限，仅停用账号时保留。升级时只增加表、索引和触发器，原账号、房间和编号保持不变。

管理员读取的权限列表包含每个房间的 `room_id`、`name`、`kind` 和 `access`。提交时只发送修改过的项，例如下列请求体。

```json
{"changes":[{"room_id":"<房间编号>","previous":"view","access":"control"}]}
```

后端在同一写事务中验证目标角色和旧权限。若被修改的房间不存在或原权限已变，整批返回 409，不覆盖其他管理员的操作。普通成员的列表及详情由 SQL 过滤，只返回已授权的房间并附加 `access`。授权调整不更换会话。

前端以可见列表更新搜索、汇总和已打开的详情。成员前台约每 2 秒刷新，页面恢复时再次请求。切到后台或刷新失败时清空成员的房间数据，忽略迟到的旧响应。开关灯时在已认证的事务中，从服务端绑定关系取得房间编号并调用 `require_room_access(db, actor.id, room_id, required="control")`。

## Home Assistant 连接与同步

管理员在设备中心配置单个本地实例。浏览器只访问同源 API。API 检查根地址及所有解析结果，仅连接回环地址、IPv4 私网和 IPv6 ULA 中允许的地址，固定已检查的目标，禁用代理和重定向，HTTPS 校验证书。每轮通过 [WebSocket API](https://contributors.home-assistant.io/core/internals/websocket-api/) 认证后依次读取 `get_states`、`config/device_registry/list` 和 `config/entity_registry/list`，整轮超时 11 秒，单条响应最多 8 MiB，每个结果最多 2 万项。试连和同步均只读。

按实体 ID 合并注册表与状态，保留停用实体和未注册的状态。仅保留设备标识、名称、品牌、型号及实体标识、独立注册编号、所属设备、名称、状态、单位和单灯控制能力。标记为密码的状态值在构造快照前遮蔽。令牌连同根地址用 Fernet 加密，密钥由后端生成在数据库旁。接口不返回令牌或原始上游错误。试连与配置失败返回 422 或 502，未连接时手动同步返回 409。

API 启动时运行刷新任务，每轮间隔 60 秒，认证失败暂停自动重试。读取上游期间释放数据库连接，写入前重新核对会话和版本。连接配置版本防止旧表单跨管理员覆盖或删除新连接。同步修订号用于丢弃过期结果，冲突返回 409。成功时原子替换完整清单，失败时只更新状态与尝试时间。设备中心在前台每 15 秒读取本地快照，失败时保留过期标记。全局清单仅管理员可读，房间权限不会扩大其可见范围。

## 品牌目录和官方集成

目录随 Web 打包。管理员在设备中心按中英文品牌、别名、类型、协议和集成标识检索。只按设备注册表的厂商名与本地别名规范化后精确匹配，名称和型号不参与归属推断。可清除筛选，查看所有设备和独立实体。目录无法证明某台设备使用了哪个集成，也不改变房间权限。

浏览器在用户点击时才跳转。使用 API 返回的已保存实例根地址和目录中的固定集成标识，打开 HA 的 [配置流程](https://github.com/home-assistant/frontend/blob/20261125.7/src/panels/my/ha-panel-my.ts#L290-L295) 路径 `/config/integrations/dashboard/add?domain=…`。另提供设备与服务页面及手动步骤。新标签页使用 `noopener noreferrer`，配置链接只含集成标识。文档链接固定指向 HA 官网。厂商认证由 HA 处理。

打开指南时保留当次清单的设备 ID，回到中控后由管理员触发原有同步，按同一配置版本计算新增的同厂商设备。后台刷新保留比较基准。连接版本改变时清除指南及旧筛选。离线时保留缓存标记和重试入口。未增加 API、数据库字段或容器，可回退到 2.4 的 Web 镜像。

## Marketplace 社区集成引导

管理员从设备中心或品牌目录进入。社区示例随 Web 打包，本地检索不向 HA、GitHub 或外部搜索服务发送关键词。示例依据 [HA Core 选用的目录源](https://github.com/home-assistant/core/blob/2026.12.3/homeassistant/components/marketplace/const.py#L36-L39)和上游仓库核对，不代表实时可用性。点击外部链接才打开固定的项目仓库或官方说明。中控不下载、安装、更新或执行社区代码。

Web 复用管理员快照中的 HA 地址、连接状态和版本。地址通过根地址检查、状态正常且稳定版本达到 2026.11 时，提供本机 `/marketplace` 与 `/config/integrations` 链接。版本判断不能代替 HA 的权限、启用状态和风险确认。无法确认版本、旧版及断线时保留本地指南和手动排查方法。搜索词、家庭数据和令牌不写入链接。

打开指南时将当前设备 ID 和所有已登记实体 ID 保存在内存中。管理员主动同步成功后，比较同一连接中新出现的设备和独立注册实体。新增筛选只保存标识，仍从当前 HA 清单读取内容，未产生自动绑定。切换连接版本会重建页面并清除比较起点与旧链接。复用已有 API、权限、数据库和容器，可回退到 2.5 Web 镜像。

## 设备绑定与房间控制

`room_bindings` 对 `(kind, target_id)` 唯一约束。整台设备采用 HA 设备 ID，独立实体采用实体注册表中的稳定 `id`。实体改名不会使同名的新实体获得旧权限。绑定写请求包含 `kind`、`target_id`、`room_id`、`previous_id` 和 `config_version`。新增时 `previous_id` 为空，改绑和解除时需提供旧绑定 ID，解除时 `room_id` 为空。新增和改绑均实时读取 HA 并重新验证版本，离线可解除。改绑产生新 ID，过期编辑返回 409。删除房间级联清理绑定，断开或替换 HA 连接在同一事务中清空所有绑定。

只有管理员能查询全局清单。成员访问房间设备前先验证可见性，隐藏与不存在的房间都返回 404。响应不含连接地址、凭据和其他房间数据。控制只接受 `entity_id` 和 `state`，状态限定为 `on` 或 `off`。后端以绑定 ID 查找真实房间，核对路径、当前角色和实体。仅查看的成员收到 403。控制前先读完整 HA 清单，在发送命令前再次验证会话、房间授权、配置版本和实际归属。只调用单个已注册且可用的 `light.turn_on` 或 `light.turn_off`。组灯和无有效注册记录的灯不可控。已满足要求时跳过写入，同一实例内同一盏灯的并发命令会被拒绝。控制后核对返回快照与当前缓存，未确认时不乐观修改状态、不重试。

存在绑定时维护一条 HA 状态订阅。只对已绑定实体的事件触发合并刷新，订阅恢复时补取快照。既有 60 秒同步负责兜底。前台房间详情约每 2 秒刷新本地授权结果，网络请求结束再安排下一轮。切至后台或本地请求失败即隐藏旧设备。HA 离线或快照超过 150 秒时，已授权成员仍可查看带时间标记的缓存，控制暂停。

## 扩展与验证

新增模块可沿用现有 Web 和 API 容器。账号与房间功能可在未配置 HA 或离线时独立使用。

按 [README](../../README.md) 安装依赖。运行 `python3.12 .ai/agent.py check` 校验协作配置，运行 `python3.12 .ai/agent.py verify` 验证 API、Web 构建、浏览器交互和 Compose 重建。公共配置维护见[同步指南](../../.ai/guides/sync.md)。
