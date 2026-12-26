# Smart Home

本地智能家居中控提供房间管理和家庭影院。可以在浏览器中管理房间、记录类型与面积，也可以挑选影片、建立想看列表。新数据库没有预置房间，默认运行无需 Home Assistant 或云端账号。

## 用 Docker Compose 运行

在已启动 Docker Engine、安装 Compose v2 的机器上，从仓库根目录运行以下命令。首次构建需要联网下载公开依赖。

```sh
docker compose up -d --build --wait
docker compose ps
```

打开 [本地中控](http://127.0.0.1:8080)。首页会显示服务连接状态。若端口已占用，可将 [端口配置示例](deploy/compose.env.example) 的内容写入根目录的本地 `.env` 文件，调整 `SMART_HOME_PORT` 后重新启动。

- Web 是唯一的宿主机入口，绑定在 `127.0.0.1`，通过 Nginx 转发 `/api`。本阶段没有登录认证，仅供本机使用。
- API 使用 SQLite，数据存储在 Compose 管理的 `room_data` 卷内。重建时沿用同一 Compose 项目名和数据卷。
- 用 `docker compose logs --tail=60 web api` 排查错误。检查 [API 健康状态](http://127.0.0.1:8080/api/health) 时，正常结果为 `{"status":"ok"}`。
- 用 `docker compose down` 停止并移除容器，保留数据卷。添加 `--volumes` 会删除房间数据。

## 试用家庭影院

从中控右上角选择“影视”，或打开[影视墙](http://127.0.0.1:8080/cinema)。可切换精选、浏览电影和剧集、按类型筛选，在当前列表中搜索中文片名或原名。点海报查看简介，点书签加入想看。想看按示例和 TMDB 分开保存在当前浏览器，清除站点数据会移除记录。

默认使用原创示例，片名、评分和片源均为虚构。要显示 TMDB 的电影和剧集周榜，可按以下步骤启用。

1. 在 [TMDB 账户设置](https://www.themoviedb.org/settings/api)获取 API Read Access Token。
2. 参考 [Compose 示例](deploy/compose.env.example)，在仓库根目录本机 `.env` 中填写 `TMDB_READ_TOKEN`，不带 `Bearer` 前缀。保留已有设置，不要提交令牌。单独运行后端时，在启动 Uvicorn 前给 API 进程设置同名环境变量。
3. 再运行 `docker compose up -d --build --wait`，刷新影视墙。标题旁标有 TMDB 时，页面使用两类周榜的首页，优先展示中文资料。API 缓存 15 分钟，图片由浏览器从 TMDB 加载。上游出错时页面显示示例和重试提示。

当前提供选片和收藏。详情里的 Jellyfin、在线影视及 115 等网盘仅在示例模式展示，尚未接入播放、转存与投屏。数据来源见页面底部“关于与数据来源”和[第三方声明](THIRD_PARTY_NOTICES.md)。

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
