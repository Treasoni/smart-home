# Docker Hub 合装镜像

[用户安装入口](../README.md#全新安装) · [源码开发](../docs/development.md) · [旧版安装包](README.md)

新安装只需按[首页三条命令](../README.md#全新安装)操作。根配置使用 [zhqnboutlook/smart-home](https://hub.docker.com/r/zhqnboutlook/smart-home/tags) 的两个公开标签。中枢为 `v1.3.0`，影视墙为 `cinema-v1.3.0`。两者均支持 Linux AMD64 和 ARM64。中枢沿用 v1.2.0 镜像。已有部署请[备份并更新原项目](../README.md#停机备份与升级)，也可以[只更新影视墙](media.md#只更新影视墙)。以下步骤供维护者复验或准备后续版本。

## 本地构建与验证

验证已发布版本时，在仓库根目录执行下列命令。合装测试只用本机已有镜像，所以先拉取根配置中指定的两个版本。

```sh
docker compose config --quiet
docker compose config --images
docker compose pull
python3 tests/auto_lan_smoke.py
```

若要验证尚未发布的源码，请按[本机构建说明](README.md#不发布的本机验收)准备本地镜像，再用下列命令生成临时测试文件。仅替换两个服务的镜像地址，保留根配置。测试脚本始终以 `--pull never` 启动。

```sh
mkdir -p workspace
sed -E -e '/^  hub:$/ { n; s@^    image: .*@    image: smart-home:smoke@; }' \
       -e '/^  cinema:$/ { n; s@^    image: .*@    image: smart-cinema:smoke@; }' \
       compose.yaml > workspace/combined-local.yaml
python3 tests/auto_lan_smoke.py --compose workspace/combined-local.yaml
```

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

维护者应选择尚未占用的新版本号，确认已获发布授权，复核镜像内容、[第三方许可](../THIRD_PARTY_NOTICES.md)和分发范围。不要把登录凭据、家庭数据或证书放进仓库、构建上下文或镜像。

单仓库模式使用 `docker.io/命名空间/smart-home` 完整路径。下例仅检查当前配置，不登录、不推送。

```sh
python3 deploy/box.py --repository docker.io/zhqnboutlook/smart-home --tag v1.3.0 --check-root
```

准备下个版本时，可改用 `--output` 指定新目录并生成候选文件。检查镜像版本后再替换根文件，同时更新首页的版本信息。只传命名空间会使用旧的双仓库布局。

## 发布与验收

下一版全新合装的自动提醒还需要[签名发布步骤](update-publishing.md)。只有双产品、双架构和兼容路径均验证完成后，才更新稳定通道。两种交付方式共用[一键升级安装文件](updates.md)。

同一仓库中的两个标签分别对应 Dockerfile 的 `smart-home` 和 `smart-cinema` 目标。按产品保留两份独立索引，每份都应包含 `linux/amd64` 和 `linux/arm64`。在两个标签均已上传并核对成功后再更新默认分支。

- [GitHub 工作流](../.github/workflows/publish-images.yml)的手动运行仅做演练。旧的 Docker Hub 正式标签任务使用双仓库布局，不能用于当前单仓库。不要用它发布这一版或覆盖已有镜像。
- 用空白凭据分别拉取两个标签，核对平台及索引摘要。在干净机器上从[公开仓库](https://github.com/Treasoni/smart-home)克隆，原样执行首页安装命令，确认不依赖本地镜像、环境文件和源码构建。
- 用同一份根配置复验首次登录、授权及换址。另按[家庭网络实测](#家庭网络实测)检查路由器和访问设备。记录平台、摘要和结果，不记录真实家庭 IP、密码或令牌。
