# 项目概览

## 用途

smart-home 是本地家庭中控的开发项目。提供房间管理和家庭影院。影视墙默认展示示例，可启用 TMDB 周榜与搜索、Jellyfin 片库播放和缺片时的在线源与网盘查询。配置网盘后可一键转存选中的 115、夸克和百度分享。后续按计划加入用户权限、Home Assistant 接入、2D 编辑、3D 预览和 PWA。

启用只读 WebDAV 后，选中的新转存可虚拟挂载到 Jellyfin。扫描成功后可直接播放电影或选择剧集。Jellyfin 和 OpenList 可通过 Compose 选装，也可复用现有服务。

已有网盘影片可在「影院设置 → 网盘直放」选择并共享文件夹。手机、电脑和电视可直接浏览和播放，独立于 Jellyfin、转存和在线搜片。

安装包可预置[百度统一授权服务](../../deploy/baidu-broker.md)或 [115 公开应用 ID](../../deploy/drive-auth.md)。家庭管理员扫码后选择目录。全新内置 OpenList 自动初始化，旧安装按需验证原管理员。获许可的自管 NAS 可使用夸克本机扫码，亦可使用私有合作授权或已有的 OpenList、WebDAV。

## 使用入口

新装优先使用[一键部署和网页向导](../../deploy/README.md)。手机或电脑通过 HTTPS 进入 `/setup`，凭安装目录里的配对码创建影院管理员。初始化随附片库或连接原 Jellyfin，连接其他服务并单独设置家庭观看密码。保留原本机部署方式和独立数据卷。

手机可在“连接电视”选择 DLNA 设备，或在 Safari 播放器打开 AirPlay 系统列表。支持原生投屏的电视无需打开浏览器。Linux 服务器可用 Compose 的 `dlna` 配置同时启用影院入口和自动发现。

手机和桌面使用 `/cinema`，电视浏览器使用 `/cinema/tv`。两端可直接浏览 Jellyfin，电视支持遥控器独立选片或接收手机投送。跨设备使用时按 [README](../../README.md#手机和电视一起看) 启用带密码的独立影院入口。

从仓库根目录运行 `docker compose up -d --build --wait`，在本机打开 [Web 入口](http://127.0.0.1:8080)。开发模式和验证方式见[项目说明](../../README.md)。协作前先读[任务表](tasks.md)和[进度](progress.md)。
