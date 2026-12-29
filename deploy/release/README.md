# Smart Home 客户安装与维护

一份安装包可分别安装两款产品。每款产品的网页和后端都在同一个镜像里，默认只启动一个容器。

| 需要的产品 | 安装命令 | 只拉取这个镜像 | 默认端口 |
| --- | --- | --- | --- |
| 智能家居中控 | `install home` | `smart-home` | 8080 |
| 家庭影视墙 | `install wall` | `smart-cinema` | 管理员 18621，家人 18622 |

两款产品可装在同一台机器上。每个实例使用单独的 `--project`、`--state` 和端口。安装包内的 `manifest.json` 固定镜像摘要，发布新包不会自动升级已安装的实例。

## 首次安装

在运行 Docker 的 Linux 主机上操作。需要 AMD64 或 ARM64、Docker Engine、支持 `--wait` 和 `--pull never` 的现代 Docker Compose、Python 3.10+、可读写的本地磁盘和仓库只读账号。请让同一可信维护账号执行全部操作。状态目录需要可供 Docker 绑定挂载，支持文件锁、硬链接和 Unix 权限。客户无需安装 Git、Node 或 Python 第三方依赖。

以下版本、仓库、客户代号和内网地址均为示例。先从可信维护者取得压缩包和校验值，通过独立可信渠道核对摘要。使用 GHCR 时，登录账号只需有对应产品的读取权限。按 `docker login` 的交互提示输入账号和只读令牌。不要把仓库密码写入包、命令行或状态目录。

```sh
sha256sum -c smart-home-v1.0.0.tar.gz.sha256
tar -xzf smart-home-v1.0.0.tar.gz
docker login ghcr.io
home="$HOME/smart-home-data/a-home"
wall="$HOME/smart-home-data/a-wall"
python3 smart-home-v1.0.0/manage.py install home --project a-home --state "$home"
python3 smart-home-v1.0.0/manage.py install wall --project a-wall --state "$wall" --bind-ip 192.168.1.20
```

- 只运行需要的安装命令。中控默认仅在本机 `http://127.0.0.1:8080` 提供服务，首次创建管理员。可用 `--port 18080` 改端口。若需手机访问，安装时增加 `--lan-ip 192.168.1.20 --https-port 8443`，同时保留本机入口。用 `status` 查看当前 `lan` 目录，只将 `ca.crt` 传给家中设备，核对指纹后信任，再访问 `https://192.168.1.20:8443`。私钥留在主机。
- 影视墙默认绑定回环地址。示例绑定指定家庭地址后，管理员打开 `https://192.168.1.20:18621/setup`，在主机运行下方命令查看配对码。核对证书指纹后完成首次设置。在管理页开放家人入口后，家人使用 `https://192.168.1.20:18622/cinema`。禁止把管理端口暴露到公网。
- 影视墙可传 `--admin-port`、`--family-port`、`--tls-host`、`--cert-dir`（含 server.crt 和 server.key）。不附带 PanSou。影片、海报、网盘与外部设备仍依赖各自的网络和授权。
- 影视墙已内置飞牛工具，安装时加 `--fnos-cli` 才会启用。Linux 上需要自动发现投屏设备时，可加 `--dlna-ip 192.168.1.20`。这会用同一份影视墙镜像多启动一个发现服务容器，只有它使用主机网络。
- 若目标主机已经缓存所选产品的精确镜像摘要，安装和升级可加 `--cached` 跳过拉取。普通安装包只包含部署文件。

```sh
docker exec "$(docker ps -q --filter label=com.docker.compose.project=a-wall --filter label=com.docker.compose.service=api)" cat /setup-data/tls.sha256 /setup-data/pairing.txt
```

## 指定客户升级

先校验并解压新包，然后在目标客户主机执行新包的管理器。始终传原状态目录的绝对路径。目录需独立于解压目录，建议让程序创建，已有目录权限须为 0700。不要移动状态目录。

```sh
python3 smart-home-v1.1.0/manage.py status --state "$home"
python3 smart-home-v1.1.0/manage.py update --state "$home"
python3 smart-home-v1.1.0/manage.py status --state "$home"
```

先检查当前项目、数据和旧镜像，再下载目标版本。预检查失败时不停止旧服务。进入维护窗口后，脚本停止目标项目、保存完整快照，再启动新版本并检查服务。请暂停用户操作和外部写入。更新后登录原账号检查房间、设备绑定、权限或影视墙设置，确认正常再更新其他客户。重复执行相同版本的升级不会重建容器。同版本号禁止换包。

**原来用安装包分别运行前端和后端的客户**也按以上步骤升级，使用新版 `manage.py` 和原来的 `--state`。工具会读取原部署清单，在备份完成后移除该项目的旧容器，复用数据卷、端口和已启用的选项。旧版部署文件会保留在状态目录中。回退时，新版管理器会用旧版部署文件和本机的旧镜像恢复原来的服务。请保留这些镜像。

## 备份、回退和中断恢复

```sh
python3 smart-home-v1.1.0/manage.py backup --state "$home"
python3 smart-home-v1.1.0/manage.py rollback --state "$home" --confirm-restore
```

`backup` 会短暂停机，输出备份路径并重启原版本。`rollback` 默认回到上次升级前的版本和数据，或用 `--backup 备份目录名` 指定本实例的快照。切换前会备份当前版本。新版启动失败时会尝试用升级前快照自动恢复。恢复写入新卷和新目录，保留原卷，避免原地覆盖。**快照之后的修改不会出现在恢复版中**，外部设备操作或网盘写入也不会被撤销。请核对后再开放访问。

- 异常中断时保留 `pending.json`。检查报错、端口、权限、磁盘容量和 Docker 后，用 `recover --state "$home" --confirm-restore` 完成恢复。不要手工删记录，首次安装中断只重试原安装。
- 正常停机后用 `start --state "$home"` 按原配置启动。已启用家庭 HTTPS 时，可用 `renew --state "$home"` 停机备份并用原根证书续签。
- 状态目录中的 `versions/` 保存部署包，`current.json` 记录当前卷、绑定目录和配置，`backups/` 保存版本配置和含数据库、证书、密钥的未加密快照。限制读写权限，另做加密异机备份。保留新旧版本的镜像缓存并为快照和恢复卷预留空间。脚本不会自动删除旧卷或快照。不要执行卷清理或镜像清理。

## 从已停止的项目复制数据

仅在从源码部署迁移或另建独立实例时使用。脚本支持原标准分体部署和通过安装包安装的单镜像部署。原地升级请使用上面的 `update`。

先用 `docker compose ls -a` 确认原项目名和已用功能，保存原配置、证书及完整数据备份，按原配置停止该项目并保留容器。用新项目名和空状态目录执行对应的安装命令，增加 `--from-project 原项目名`。脚本从已停止的标准项目复制数据，不修改原卷。家庭 HTTPS 需同时提供原地址、端口和 `--lan-dir 原证书目录`。源码部署的证书目录通常为 `workspace/lan`，安装包部署的目录可通过 `status` 查看。影视墙保持原地址、端口、证书主机名、CLI 与投屏选项。

不同组件布局（如含 PanSou 或外部整理目录）需要先单独核对，工具会拒绝直接迁移。确认原账号、户型或影视墙设置正常前保留旧项目。若需回到旧项目，先停止新项目，再按原部署配置启动旧项目，避免两端同时执行定时任务。
