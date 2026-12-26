# 当前开发进度

## 已完成

T-01 已安装 Codex 和 Claude Code 共享模板，设置 Git 路径白名单，补充首次使用说明。

T-02 · 已完成工程框架与房间管理。Web 通过同源 API 访问模块化后端，SQLite 存在独立卷。房间使用稳定 ID，改名不改变标识。未接入真实设备。

## 正在进行

当前阶段已验收。后续工作见[任务表](tasks.md)。

## 验证记录

T-01 的 `python3.12 .ai/agent.py doctor` 和 `python3.12 .ai/agent.py check` 均已通过。在仅含共享文件的临时目录执行 `python3.12 .ai/agent.py sync --offline` 后，再次检查通过。使用 `git check-ignore --no-index` 验证了 25 个隐私路径样例。

T-02 于 2026-12-26 完成 P5 交接。`python3.12 .ai/agent.py verify --run development T-02` 的四项检查全部通过。包括 15 个 API 测试、TypeScript 与 Vite 生产构建、2 个 Chrome 浏览器测试和 Compose 联调。

浏览器分别使用桌面与手机尺寸，检查了取消删除、独立浏览器读取、保存中断和重试。Compose 测试用单独的项目名和空卷创建两间房、改名并删除其一，重建容器后确认剩余房间和编号不变。仅用 Git 允许的文件再次构建镜像成功。另验证 18 个隐私路径均被忽略。

## 当前问题

没有阻塞。容器验收使用临时 Linux ARM64 环境，未覆盖 x86 主机、真实手机或生产部署。重新运行验收前需准备 Docker Compose、Chrome 和本地开发依赖。

## 下一步

下一阶段先设计本地登录和用户权限，再接入 Home Assistant 验证一盏灯。回退应用时保留数据库卷，使用兼容版本恢复服务。
