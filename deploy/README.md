# 部署入口

**全新安装**请从[仓库首页](../README.md)开始。根目录的 [compose.yaml](../compose.yaml) 同时启动智能家居中枢和家庭影视墙，无需指定部署机 IP 或修改 API 地址。首次启动自动拉取两款公开镜像。维护者可查看 [Docker Hub 发布说明](dockerhub.md)。

**已有安装**请保留原项目名、配置、数据卷与密钥。新版合装使用独立的 `smart-home-lan` 项目，不会导入旧版数据。若旧服务占用端口，先确认服务归属，切勿删除已有容器或数据卷来腾出端口。

## 按手里的东西选步骤

| 你手上有什么 | 从这里开始 |
| --- | --- |
| 无屏盒子安装文件或带三份 YAML 的 ZIP | [盒子安装指南](box/README.md)。解压后只导入一份，两个都要就选 `compose.both.yaml`。用手机创建管理员，无需配对码 |
| 已经装好盒子，想升级或加装另一款 | [更新已有盒子](box/README.md#更新已有盒子) · [从单装改成合装](box/README.md#从单装改成合装) |
| 一个网址，服务已装好 | [建第一个客厅](../docs/home.md#第一次使用中控)或[选第一部电影](fnos.md#第一次使用影视墙)，跳过安装 |
| 带 `manage.py` 的维护包和校验文件 | [首次安装](release/README.md#首次安装)，选择[中控](release/README.md#安装智能家居中控)或[影视墙](release/README.md#安装家庭影视墙)。一个产品下载一个镜像 |
| `manage.py` 和已安装的服务 | [查看状态](release/README.md#日常维护) · [升级](release/README.md#指定客户升级) · [备份和回退](release/README.md#备份回退和中断恢复) |
| GHCR 私有镜像的读取权限 | 安装人员可[选取或生成带版本的盒子文件](ghcr-actions.md#交付盒子安装文件)。有测试版权限时也可[在电脑上临时试玩](ghcr-actions.md#在电脑上临时试玩) |
| 旧版源码安装，或需要从源码构建镜像 | 见[用源码自建](#用源码自建)。已有安装先看[停机备份与升级](../README.md#停机备份与升级) |

## 选择交付文件

以 GHCR 正式版 `v1.0.0` 为例。如果[正式发布任务](https://github.com/Treasoni/smart-home/actions/workflows/publish-images.yml)全部通过，安装人员可在对应运行的 **Artifacts** 按下表选一个包。先解开 Actions 下载的外层归档，核对其中安装包的校验值。

| 安装方式 | Actions 产物名称 | 解开外层归档后保留的文件 |
| --- | --- | --- |
| 新装无屏盒子，或更新已有盒子项目 | `smart-box-v1.0.0` | `smart-box-v1.0.0.zip` 和 `smart-box-v1.0.0.zip.sha256`。[校验后解压](ghcr-actions.md#正式版)，只导入一份 YAML，镜像固定在 `v1.0.0` |
| 使用 `manage.py` 安装或维护 | `smart-home-v1.0.0` | `smart-home-v1.0.0.tar.gz` 和 `smart-home-v1.0.0.tar.gz.sha256`。按[随包说明](release/README.md)操作，镜像按摘要锁定 |

已有项目沿用原安装方式。更新前保留旧文件和数据备份。盒子用户可搭配[打印版 PDF](../docs/quick-start.pdf)或[手机离线版 HTML](../docs/quick-start.html)。若已安装好，直接发实际网址。合装家庭使用中枢网址，单独影视墙的家人使用观看网址。

## 用源码自建

下面的配置用于开发和维护原有的源码部署。启动、检查、备份和恢复同一项目时，使用相同的 `-f` 参数和原项目名。维护者可跳到[发布客户部署包](#发布客户部署包)。

| 用途 | 配置入口 | 操作说明 |
| --- | --- | --- |
| 智能家居 | `docker compose -f compose.dev.yaml` | [本机开发](../docs/development.md#本机开发) · [家庭 HTTPS](lan.md) |
| 影视墙、在线观影、AirPlay | `deploy/compose.fnos-easy.yaml` | [安装与设置](fnos.md) · [在线片源](fnos.md#在线观影) |
| 影视墙加 Linux 电视自动发现 | `deploy/compose.fnos-tv.yaml` | [DLNA 和 AirPlay](fnos.md#把在线影片投到电视) |
| 中枢、影视墙和 LibreTV | `compose.yaml` + `compose.combined-libretv.yaml` | [源码合装预览](media.md#源码合装预览) |

标准版与电视版是**同一影视墙的两种启动配置**。切换时保留相同项目名、端口、数据卷和配对目录，只选一份配置运行。只需 AirPlay 或已有固定 DLNA 设备地址时，可以沿用标准版。

**旧版源码项目备份**　更新前先用 `docker compose ls` 核对原项目名和配置文件。停止要维护的服务，再用 Docker 或 NAS 的备份功能保存完整数据，连同配置和密钥一起加密保管。

- **中控**　若当前目录已使用新版配置，运行 `docker compose -f compose.dev.yaml stop`，备份整个 `room_data` 卷、本机 `.env` 和已有的 `workspace/lan/`。若曾用 `-p` 指定项目名，停机和恢复时都要指定原名。已启用家庭 HTTPS 的项目按[证书与更新](lan.md#证书与更新)恢复。
- **影视墙**　沿用原项目名和原配置文件[停机](../README.md#停机备份与升级)，备份 `fnos_data`、`fnos_tls` 和整个配对目录（默认 `deploy/fnos-setup/`，含 `settings.key`），另存自定义证书和配置。

[网盘连接和转存](fnos-skills.md) · [选择播放器](players.md) · [飞牛授权](fnos-cli.md) · [PanSou](fnos-pansou.md) · [已有旧版影院的迁移说明](../docs/legacy-cinema.md)

## 发布客户部署包

本节说明原有私有仓库的交付流程。公开镜像按 [Docker Hub 发布说明](dockerhub.md)准备，用户使用根目录合装文件。

**先演练**　推送 `feat/box-compose` 或 `feat/docker-release` 分支，或在 `Publish versioned Docker images` 中点 **Run workflow**。两种方式都会并行运行 `verify` 和 `rehearsal`，不发布客户包。另有[私有镜像只读复验](ghcr-actions.md#单独复验已经发布的镜像)，用于核对已经发布的测试版本。

**GHCR 实际测试**　用[专用测试标签](ghcr-actions.md#实际发布测试)将两款产品的双架构镜像推到私有仓库，验证匿名拉取被拒绝，再用只读权限下载，分别启动并检查页面、接口和重启后的登录。测试不上传客户包。

**正式发布**　按实际仓库选择 [GHCR 发布指南](ghcr-actions.md#正式发布前)或 [Harbor 发布指南](harbor-actions.md)或[腾讯云 TCR 教程](tencent-tcr-actions.md)。使用其他仓库时按下方通用步骤配置。

维护者只需在构建端准备好发布环境。客户无需源码。直接从 GHCR 下载私有镜像的操作者需要获授权的 GitHub 身份。发布动作和现场升级分别进行。已有的源码部署不受工作流影响。

### 配置一次

下列账号和密钥配置适用于外部仓库。GHCR 使用工作流自带的临时令牌，按 [GHCR 说明](ghcr-actions.md)操作。

1. 在可从国内访问的私有仓库建立私有命名空间和 `smart-home`、`smart-cinema` 两个仓库，保留旧版本，建议开启版本标签不可变。确认构建节点能访问 GitHub、基础镜像和依赖源、目标仓库，客户能访问目标仓库及其认证与镜像下载地址。
2. 在 GitHub 仓库 **Settings → Secrets and variables → Actions → Variables** 设置 `RELEASE_REPOSITORY`，如 `registry.example.com/smart-home`。不加协议、末尾斜杠、凭据或标签。若仓库限制入口 IP，可将仓库变量 `RELEASE_RUNNER` 设为有固定出口的专用 Linux Runner 标签，支持 Docker、Buildx 和 QEMU。默认构建节点为 `ubuntu-24.04`。
3. 在 **Settings → Environments → production** 设置环境机密 `RELEASE_USERNAME` 和 `RELEASE_PASSWORD`，仅授予发布所需仓库读写权限。保护 `v*` 标签和发布环境，限制有权创建标签的维护者和可部署的标签。套餐支持时可要求部署审批，仅对已审查提交发布。客户分别使用私有仓库的只读账号，禁用某个客户的凭据不会停止其已安装的本地版本。
4. 新版本上线前检查第三方声明，确认有权分发镜像、素材和可选组件。每款产品的镜像都包含对应网页和后端。只有影视墙镜像内置飞牛 CLI，默认关闭。可选的投屏发现复用它启动独立容器。不会打包或拉取 PanSou。

### 发布一个已审查版本

正式发布仅在新标签首次触发时执行。`Re-run jobs` 不会重新发布已有版本。若发布失败，修复后换一个新版本号。

确认当前 `HEAD` 是已审查的目标提交，包含[发布工作流](../.github/workflows/publish-images.yml)和同一版本的部署工具，且本地、远端和镜像仓库都未使用过该版本号。只有推送新的 `v主版本.次版本.修订号` 标签才会进入 `verify` 和 `publish`。以下命令会触发真实发布，演练时不要运行。

```sh
git tag -a v1.0.0 -m "发布 v1.0.0" HEAD &&
git -c push.followTags=false push origin refs/tags/v1.0.0
```

[GitHub Actions 的标签事件](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#push)先触发 API、部署工具、Web、浏览器和容器验证。通过后，发布任务按 [Docker 多架构构建流程](https://docs.docker.com/build/ci/github-actions/multi-platform/)推送两个产品镜像，逐个按摘要核对 Linux AMD64 和 ARM64 清单，再生成部署包。普通分支推送不会发布。部分镜像已上传而后续步骤失败时，禁止交付不完整版本，修复后用新版本号重发。

如果目标为 GHCR，还要核对两个平台上的中枢单装、影视墙单装和合装共六组检查。全部通过后，工作流才会把两款私有镜像各自的 `latest` 指向该版本已验证的多架构摘要。详情见[正式版验收](ghcr-actions.md#核对正式版和-latest)。其他仓库按各自发布指南交付 `smart-home` 维护包。

发布成功后[选择交付文件](#选择交付文件)，保留安装包、校验文件、镜像摘要及发布记录。先给一家试用，核对登录和数据，再逐家[更新盒子](box/README.md#更新已有盒子)或[升级维护包](release/README.md#指定客户升级)。仓库账号能否拉取历史版本取决于实际授权策略。

### 不发布的本机验收

以下命令供开发者运行。两条 `docker buildx build` 命令生成单品和维护包测试专用的本地镜像，不会更改根目录合装使用的公开版本。单品测试和维护包测试不能代替合装后用另一台设备核对登录与影视权限。

```sh
apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_release*.py
apps/api/.venv/bin/python tests/compose_smoke.py
docker buildx build --load -f deploy/product/Dockerfile --target smart-home -t smart-home:smoke .
docker buildx build --load -f deploy/product/Dockerfile --target smart-cinema -t smart-cinema:smoke .
apps/api/.venv/bin/python tests/product_smoke.py --home smart-home:smoke --cinema smart-cinema:smoke
apps/api/.venv/bin/python tests/release_smoke.py
```

最后一项使用本机 Docker Unix 套接字、刚生成的两个 `:smoke` 镜像、随机项目和回环端口，不登录私有仓库。需要本地镜像标签能解析为摘要，且 Docker 可以挂载临时目录。路径限制见[开发说明](../docs/development.md#测试与验收)。两个正常版本的测试包使用相同应用镜像，另模拟缺镜像和错误镜像。上线前还应使用真实新旧版本，在两种架构的测试机上核对仓库只读权限、镜像下载时间、重启与断网启动，并演练从升级前快照恢复。
