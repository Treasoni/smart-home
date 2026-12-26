# 项目架构

## 技术栈

smart-home 使用 Monorepo、模块化单体后端和 Docker Compose。Web 使用 React、TypeScript、Vite 和 Lucide 图标，API 使用 Python 3.12、FastAPI 和 SQLite。协作工具使用 Python 3.10+ 和 Git，Rulesync 版本由 `.ai/rulesync.lock.json` 固定。

## 目录与模块

- `apps/web` 包含页面、房间表单和同源 HTTP 客户端。开发使用 Vite 代理，容器使用 Nginx。只有本机回环地址发布 Web 端口。
- `apps/web/src/entry.ts` 按路径分别加载房间与影院模块。`/cinema` 使用 Radix Themes，示例和真实想看列表分开写入当前浏览器的 localStorage。收藏保存片目快照，以便下榜后仍能查看。
- `apps/api/app/cinema.py` 在服务端读取可选配置 `TMDB_READ_TOKEN`。配置后并行请求 TMDB 电影和剧集周榜，交错返回简中资料。成功缓存 15 分钟，失败在 20 秒内返回带 Retry-After 的 503。浏览器直接从 TMDB 图片域名加载海报和背景。
- `resolver.py` 处理详情选片，`jellyfin.py` 用媒体类型和 TMDB ID 建立 60 秒内存索引并发放临时播放地址。片库命中或出错均不自动外搜。缺片、未配置片库或主动查找其他来源时，`providers.py` 并发查询已配置的 CMS 与 PanSou，逐组报告状态。
- `apps/web/src/Playback.tsx` 在用户选定来源后才加载媒体。家庭视频由 API 中转，外部视频由浏览器请求，按需加载 hls.js。网盘分享在新窗口打开。
- `DriveTransfer.tsx` 在支持的分享下显示目标目录和转存进度。`transfers.py` 为已配置网盘的分享签发 15 分钟有效的操作票据，点击后调用 `transfer_115.py`、`transfer_quark.py` 或 `transfer_baidu.py`。API 单进程运行，每家网盘同时只执行一个任务。SQLite 的 `cinema_transfers` 只保存去重摘要、状态、原因和更新时间，不保存分享或会话。
- `apps/api/app/main.py` 负责应用生命周期、错误处理和数据库健康检查。`database.py` 负责建表、事务和连接释放。`rooms.py` 管理房间输入、名称唯一性与 CRUD。
- `compose.yaml` 编排 Web 和 API。`SMART_HOME_PORT` 选择宿主机端口。`SMART_HOME_DB` 指定数据库文件，容器挂载整个 `/data` 目录，以保留 SQLite 的事务文件。
- `deploy` 只包含脱敏配置示例。两个镜像分别使用应用子目录和文件白名单构建。
- `.ai/` 保存共享规则，`docs/ai/` 保存任务进度。本机学习记录和工作流运行状态不参与共享。

用户操作从浏览器经 Web 入口到达 API，数据库提交成功后界面重新读取列表。房间 UUID 在改名和重启时保持稳定。列表按创建顺序返回。类型与面积是本地元数据，本阶段没有绑定真实设备。

| 路径 | 方法 | 结果 |
| --- | --- | --- |
| `/api/health` | GET | 检查数据库可读，正常时返回 `status=ok` |
| `/api/cinema/trending` | GET | 返回来源和本周热门片目，未配置时返回 unconfigured 及空列表，由前端展示示例 |
| `/api/cinema/search` | POST | 按片名查询 TMDB 首页，保留电影和剧集，排除人物与成人标记条目 |
| `/api/cinema/resolve` | POST | 返回家庭片库、在线和网盘三组状态与可选结果。主动切换来源时使用 external_only |
| `/api/cinema/play/{ticket}` | GET、HEAD | 凭进程内有效票据中转匹配条目的原视频，支持单段 Range |
| `/api/cinema/transfers/start` | POST | 凭票据提交整份分享或返回已有状态，只有明确失败后才允许主动重试 |
| `/api/cinema/transfers/status` | POST | 凭票据读取本地回执，不向网盘发送保存请求 |
| `/api/rooms` | GET、POST | 列出房间或创建并返回新房间 |
| `/api/rooms/{id}` | GET、PUT、DELETE | 查询、替换房间属性或删除，删除成功返回 204 |

房间写入使用 `name`、`kind`、`area`。错误响应以 `detail` 提示用户，区分不存在、名称冲突、参数无效及存储不可用。未接入认证前限本机访问。

## 扩展与验证

后续接入 HA 时将实体映射与本地房间分开保存，新增模块无需逐个拆分成容器。当前不依赖 HA、消息队列或独立数据库服务。

按 [README](../../README.md) 安装依赖。运行 `python3.12 .ai/agent.py check` 校验协作配置，运行 `python3.12 .ai/agent.py verify` 验证 API、Web 构建、浏览器交互和 Compose 重建。公共配置维护见[同步指南](../../.ai/guides/sync.md)。
