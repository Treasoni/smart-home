# Docker Hub 合装镜像

[用户安装入口](../README.md#全新安装) · [源码开发](../docs/development.md) · [旧版安装包](README.md)

第 1～6 阶段只使用本地镜像。Docker Hub 用户名或组织名留到发布前确定。当前不推送镜像、不打发布标签、不更改仓库可见性。

## 本地构建与验证

在仓库根目录执行，使用 Docker Compose v2、Buildx、Python 3.12 和本机架构的 Linux 容器。请先确保本地没有要保留的同名测试镜像。构建可能联网下载基础镜像、依赖和经校验的飞牛 CLI、Skill 文件。两条 `--load` 命令把镜像载入本机 Docker，不会推送。

```sh
docker buildx build --load -f deploy/product/Dockerfile --target smart-home -t smart-home:smoke .
docker buildx build --load -f deploy/product/Dockerfile --target smart-cinema -t smart-cinema:smoke .
docker compose config --quiet
docker compose config --images
python3 tests/auto_lan_smoke.py
```

`config --images` 应只列出 `smart-home:smoke` 和 `smart-cinema:smoke`。根配置使用 `pull_policy: never`。本机缺少镜像时重新构建，禁止从第三方仓库拉取同名镜像。此阶段不要把根配置发给别人直接安装。

[合装测试](../tests/auto_lan_smoke.py)使用随机项目、独立卷、本机回环端口和模拟设备。它不拉取镜像，检查三个 HTTPS 入口的证书、首位管理员、影视管理权限、成员授权和撤权、模拟换址后的会话隔离以及容器重建后的数据。结束时清理测试项目和卷。该测试无法验证路由器、主机防火墙或手机浏览器的行为。

加上 `--rotate` 可在临时卷中触发一次证书轮换。测试核对三个端口的新证书、原会话、容器 ID 与重启次数。平时由中枢在自签证书剩余不足 14 天时续签，两个服务每分钟检查一次并按需重载。备份证书卷时保留隐藏目录及相对符号链接。

### 可选的浏览器测试

准备 Node.js 24、npm 和本机 Google Chrome。单独运行以下命令。

```sh
npm --prefix apps/web ci
python3 tests/auto_lan_smoke.py --browser
```

[浏览器测试](../tests/auto_lan_browser.mjs)用只监听本机回环地址的 CONNECT 代理模拟两个内网地址，仅转发指定的测试地址和端口。脚本先核对测试卷中的证书指纹，再用真实 Chrome 处理证书警告，通过网页创建中枢和影视墙管理员，在第二个地址重新登录并打开影视页面。此项验证不能替代真实家庭网络和手机实测。

### 家庭网络实测

只在干净的测试机上运行。先核对没有旧项目或同名数据卷，清除影响本次测试的 Compose 环境覆盖。按[启动前的网络要求](../README.md#全新安装)限制访问，在首位管理员完成设置之前，其他能访问中枢的设备也能抢先注册。

```sh
docker compose up -d --wait
docker compose ps
docker compose exec -T hub cat /tls/tls.sha256
```

1. 等待 `hub` 和 `cinema` 都健康。在路由器中查看部署机的内网 IPv4，使用另一台设备按[三个入口及证书核对方法](../README.md#我该打开哪个网址)登录。每个入口都应提供同一证书。浏览器可能因自签或 IP 不匹配而阻止访问，记录实际结果。
2. 在网页创建中枢管理员，再从中枢进入影视墙设置。核对普通成员授权前、授权后和撤权后的观看权限，确认普通成员进不了管理页。
3. 在测试网络给主机更换内网地址，保留原容器。打开新 IP 加原端口，核对指纹并重新登录，检查房间和观看授权。最后用 `docker compose stop` 停止测试服务，保留卷。

## 发布前准备

仅供维护者使用。确认获得发布授权后，再执行公开和发布操作。

1. 检查现有仓库的完整历史、工作流、发布产物和可见的协作资料，排除真实家庭数据、凭据和私有配置。复核[第三方许可](../THIRD_PARTY_NOTICES.md)及镜像、素材的分发权限。此时仍保持 GitHub 仓库私有。
2. 在同一个 Docker Hub 命名空间准备 **Public** 仓库 `smart-home` 和 `smart-cinema`。在 GitHub Actions 仓库变量中设置 `RELEASE_REPOSITORY`，格式为 `docker.io/用户名或组织名`，不加协议、产品名或版本。保护 `production` 环境和发布标签，将发布账号及限权令牌分别存为环境机密 `RELEASE_USERNAME`、`RELEASE_PASSWORD`，不要写进仓库或部署文件。
3. 选取两款镜像均未用过的正式版本 `vX.Y.Z`。在本机终端设置与仓库变量相同的 `RELEASE_REPOSITORY` 和本次 `VERSION`。下方命令适用于 POSIX Shell，输出目录需为新目录。

```sh
python3 deploy/box.py --repository "$RELEASE_REPOSITORY" --tag "$VERSION" --output "dist/dockerhub-$VERSION"
docker compose -f "dist/dockerhub-$VERSION/compose.yaml" config --images
```

[生成工具](box.py)只生成一份 `compose.yaml`。确认两款镜像都来自预定的 `docker.io/命名空间`、固定到同一版本，拉取策略均为 `missing`。人工审阅差异后，用生成文件替换待发布版本的根 `compose.yaml`，同步更新首页的开发版提示。执行以下检查。

```sh
python3 deploy/box.py --repository "$RELEASE_REPOSITORY" --tag "$VERSION" --check-root
docker compose config --quiet
docker compose config --images
```

`--check-root` 仅检查本地文件。仍有 `:smoke`、两款版本不一致或目标命名空间不符都应停止发布。用户无需设置上述变量、运行生成工具或编辑 YAML。

## 发布与验收

手动运行[发布工作流](../.github/workflows/publish-images.yml)或推送 `feat/dockerhub-deploy` 分支只做演练。CI 在运行器本地的临时仓库构建镜像，按摘要取回，在 `linux/amd64` 和 `linux/arm64` 上分别运行合装测试，不发布到 Docker Hub。

仅在确认发布的提交上首次推送新的正式版本标签时，才触发对应的 Docker Hub 发布。标签、根配置与仓库变量须一致。工作流先校验配置，检查目标标签是否已存在，再构建并推送两款镜像的两个架构版本。

发布后检查两个架构的 `dockerhub-pull` 任务。它们使用空的 Docker 凭据配置匿名拉取两款指定版本，核对平台和发布摘要，再用同一份根配置运行合装测试。任一环节失败时不要宣布可用或覆盖已上传的版本，修复后换用新版本号。

**两款镜像在两个架构上都通过匿名拉取、摘要核对和合装测试后，才可公开现有 GitHub 仓库。** 先确认默认分支提供对应的根文件。公开后在未登录 Docker Hub 且无本地镜像缓存的干净部署机上，按[首页三条命令](../README.md#全新安装)和上面的[家庭网络实测](#家庭网络实测)复验。记录测试平台、版本、摘要和结果，不记录家庭 IP、密码或令牌。
