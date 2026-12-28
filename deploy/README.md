# 部署入口

本仓库提供两套独立应用。第一次安装先看[主分支部署与使用指南](../README.md)。下表中的命令从仓库根目录执行，两套应用可分别安装。

| 用途 | 配置入口 | 操作说明 |
| --- | --- | --- |
| 智能家居 | 根目录 `compose.yaml` | [初次安装和账号](../README.md#部署智能家居) · [家庭 HTTPS](lan.md) |
| 影视墙、在线观影、AirPlay | `deploy/compose.fnos-easy.yaml` | [安装与设置](fnos.md) · [在线片源](fnos.md#在线观影) |
| 影视墙加 Linux 电视自动发现 | `deploy/compose.fnos-tv.yaml` | [DLNA 和 AirPlay](fnos.md#把在线影片投到电视) |

标准版与电视版是**同一影视墙的两种启动配置**。切换时保留相同项目名、端口、数据卷和配对目录，只选一份配置运行。只需 AirPlay 或已有固定 DLNA 设备地址时，可以沿用标准版。

[网盘连接和转存](fnos-skills.md) · [选择播放器](players.md) · [飞牛授权](fnos-cli.md) · [PanSou](fnos-pansou.md) · [已有旧版影院的迁移说明](../docs/legacy-cinema.md)
