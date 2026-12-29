# 用 GitHub Actions 发布 GHCR 私有镜像

工作流用 GitHub 自动签发的短期 `GITHUB_TOKEN` 推送，无需保存个人令牌或配置 Harbor 账号。源码仓库须为私有。两款镜像均支持 Linux AMD64 和 ARM64。单装只拉取所选产品的一个镜像，合装由同一份 Compose 文件拉取两款镜像。

| 产品 | GHCR 镜像 | 包含内容 |
| --- | --- | --- |
| 智能家居中控 | `ghcr.io/treasoni/smart-home/smart-home` | 中控网页、设备和户型管理后端 |
| 家庭影视墙 | `ghcr.io/treasoni/smart-home/smart-cinema` | 影视墙及设置网页、影视后端、证书初始化和可选飞牛工具 |

旧的 `api`、`web`、`api-fnos` 包仅供旧版本使用。新版本无需为飞牛功能下载其他镜像。

| 入口 | 结果 |
| --- | --- |
| 推送 `feat/box-compose`、`feat/docker-release` 或手动运行 `Publish versioned Docker images` | 在临时仓库演练，不对外发布 |
| 推送 `release/ghcr-vX.Y.Z` 分支 | 只读核对仓库地址、已有包的可见性与版本顺序，不写入任何镜像 |
| 推送新的 `ghcr-test-<提交前12位>` 标签 | 向 GHCR 实际推送私有测试镜像并下载验证，不上传客户包 |
| 推送新的 `vX.Y.Z` 标签，目标为 GHCR | 经验证和 `production` 环境发布两款私有版本镜像。两种架构回拉验收通过后才更新 `latest` |

## 交付盒子安装文件

### 正式版

以 `v1.0.0` 为例。若[正式版验收](#核对正式版和-latest)全部通过，打开对应的 [Actions 运行](https://github.com/Treasoni/smart-home/actions/workflows/publish-images.yml)，在 **Artifacts** 下载 `smart-box-v1.0.0`。解开外层归档，保留 `smart-box-v1.0.0.zip` 和 `smart-box-v1.0.0.zip.sha256`。另一个产物 `smart-home-v1.0.0` 供 [`manage.py` 维护包用户](release/README.md)使用。

安装人员在这两个文件所在目录核对校验值，Linux 用 `sha256sum -c smart-box-v1.0.0.zip.sha256`，macOS 用 `shasum -a 256 -c smart-box-v1.0.0.zip.sha256`。确认结果为 `OK` 后再解压 ZIP，按[无屏盒子指南](box/README.md)选一份 YAML。盒子的 Docker 需有相应私有包的读取权限。

如需从源码重新生成同版本盒子包，在已核对的 `v1.0.0` 标签对应的项目根目录运行以下命令，使用空的输出目录。此命令只生成本地文件。

```sh
python3 deploy/box.py --tag v1.0.0 --output dist/box --bundle
```

生成的 ZIP 和校验文件位于 `dist/box/`。包内附有 `先读我.txt`、`手机图解.html` 和 `新手图解.pdf`。三份配置固定使用 `v1.0.0`，请保留文件里的版本号。授权客户无需源码或 Python。请勿把密码、令牌或证书私钥写入 YAML。

### 测试版

本次已验证的私有测试版为 `ghcr-test-853cbf3fe086`。[发布记录](https://github.com/Treasoni/smart-home/actions/runs/52513138372) · [两个平台的独立回拉结果](https://github.com/Treasoni/smart-home/actions/runs/52520372163)。ARM64 模拟环境中合装与升级在单次探测时限放宽至 15 秒后通过。原生 ARM64 本地构建使用默认 4 秒通过。现场请核对实际盒子的启动状态。

客户使用[无屏盒子指南](box/README.md)和安装人员发来的成品 YAML。请在两个平台的 `ghcr-pull` 都通过后，使用**已验证的测试标签**生成文件。如果当前分支在发布后有新提交，请勿把当前提交号当作镜像版本。

```sh
tag=$(python3 -c 'import json; print(json.load(open("deploy/box/test-images.json"))["tag"])')
python3 deploy/box.py --tag "$tag" --output "dist/$tag"
```

先核对[测试清单](box/test-images.json)的标签和两条镜像摘要与发布记录一致。测试文件只用于对应测试版。旧测试标签仍按原来的安装流程使用。

### 单独复验已经发布的镜像

若测试镜像已推送但回拉失败，保留原标签。把本次发布日志中两款产品的完整镜像摘要和测试标签记入 `deploy/box/test-images.json`。在 `feat/box-compose` 更新清单会启动 `Verify private box images`。此流程只有读取权限，也可以[手动运行](https://github.com/Treasoni/smart-home/actions/workflows/check-box.yml)。正常发新标签时直接检查本次构建结果，不读取旧清单。

点开 AMD64 与 ARM64 的任务日志，分别核对实际标签、两条摘要、匿名拉取拒绝，以及 `compose.home.yaml`、`compose.cinema.yaml`、`upgrade` 和 `compose.both.yaml` 的通过记录。显示跳过时不能交付。ARM64 使用 QEMU，若日志显示连续三次健康检查超时且容器未崩溃，模拟环境仅将单次探测时限放宽到 15 秒再试一次。交付文件保持镜像默认值，请另在目标盒子上实测。

## 在电脑上临时试玩

已经获得私有测试镜像读取权限、想在电脑上临时体验单款产品时，用这条路线。需要在这台电脑上运行 Linux 容器，并有浏览器。以下命令未启用盒子模式，保留本机初始化与影视墙配对步骤。无屏设备请直接用[盒子安装指南](box/README.md)。

**仅用于临时体验。** 下方命令只开放本机端口，不挂载原数据。停止试玩容器后，这次创建的账号和数据会随容器删除。使用临时密码，不要连接真实设备或网盘。

在电脑终端登录。输入有该产品读取权限的 GitHub 用户名，在密码提示处粘贴只读令牌。看到 `Login Succeeded` 后只运行想试的那一款。

```sh
docker login ghcr.io
```

### 试玩中控

```sh
docker run -d --rm --name smart-home-demo -p 127.0.0.1:18080:8080 ghcr.io/treasoni/smart-home/smart-home:ghcr-test-853cbf3fe086
```

在 `docker ps` 里看到 `smart-home-demo` 显示 `healthy` 后，在这台电脑打开 [http://127.0.0.1:18080/](http://127.0.0.1:18080/)。创建一个临时管理员，按[第一次使用中控](../docs/home.md#第一次使用中控)搭一个客厅。这次用的是 `18080`。

### 试玩影视墙

```sh
docker run -d --rm --name smart-cinema-demo -p 127.0.0.1:18621:8443 -p 127.0.0.1:18622:8444 ghcr.io/treasoni/smart-home/smart-cinema:ghcr-test-853cbf3fe086
```

在 `docker ps` 里看到 `smart-cinema-demo` 显示 `healthy` 后，用这条命令查看测试证书指纹和一次性配对码。

```sh
docker exec smart-cinema-demo cat /setup-data/tls.sha256 /setup-data/pairing.txt
```

打开 [https://127.0.0.1:18621/setup](https://127.0.0.1:18621/setup)，按[首次配对](fnos.md#首次配对)核对证书、创建临时管理员。点「打开影视墙」就能选片。若另开了家人入口，在同一台电脑用 [https://127.0.0.1:18622/cinema](https://127.0.0.1:18622/cinema) 测试。

### 试玩结束

确认没有需要保留的数据且名称与本次试玩一致，再运行 `docker stop smart-home-demo` 或 `docker stop smart-cinema-demo`。只停止自己刚创建的容器。使用临时登录的维护者结束后执行 `docker logout ghcr.io`。若提示端口或名称已占用，先检查已有服务，别删除原来的容器。

## 实际发布测试

1. 在 GitHub 的 **Settings → Actions → General** 确认可以运行工作流，允许使用 `actions/` 和 `docker/` 下的动作。检查账户余量。工作流只对发布任务请求 `packages: write`，无需全局放开写权限。
2. 在 **Packages** 确认同名包均为 **Private**，首次发布时可以不存在。旧包如未关联仓库，在包的 **Package settings → Manage Actions access** 为本项目授予写权限。无需给其他项目或客户开放源码。
3. 在已审查的提交上执行以下命令。会创建真实标签并保存两款产品的测试镜像。请勿复用、移动或删除标签后重发。

```sh
tag="ghcr-test-$(git rev-parse HEAD | cut -c1-12)"
git -c push.followTags=false push origin "HEAD:refs/tags/$tag"
```

4. 在 [Actions](https://github.com/Treasoni/smart-home/actions/workflows/publish-images.yml) 查看对应标签。正常顺序是 `verify` → `ghcr-test` → `ghcr-pull`，正式任务 `publish` 跳过。构建前拒绝非私有包，推送后检查每个包的可见性、两种架构的清单和临时部署包校验值。临时包版本为 `v0.0.0`，不创建这个版本的镜像标签。
5. 核对两个 `ghcr-pull` 任务的摘要。每种架构使用独立运行机，避免 Docker 本地存储的同摘要冲突。两台运行机先确认匿名拉取被拒绝，随后使用只读令牌（`contents: read` 用于取测试脚本，`packages: read` 用于取镜像），AMD64、ARM64 都按实际测试标签拉取并与发布摘要核对。两边分别核对平台和部署清单中的摘要，然后分别启动两个镜像，验证网页和接口可用、产品彼此隔离、首次设置后重启仍能登录。ARM64 在 GitHub 的 AMD64 运行机上使用 QEMU 执行。每种架构还会按同一个测试标签生成三份安装文件。用临时回环端口和真实 HTTPS 请求验证首次注册、单装升级合装、授权、撤权与退出。两个平台的三种安装方式全部通过后再交付。

测试不会更新 `latest`、创建正式版本或部署到客户主机。遇到权限错误先核查包的可见性、仓库关联和工作流权限。若部分镜像已推送，请停止交付。修复后使用新提交及对应的新测试标签。重新运行旧的 Actions 任务不会再次推送。

## 正式发布前

在 **Settings → Secrets and variables → Actions → Variables** 将 `RELEASE_REPOSITORY` 设为 `ghcr.io/treasoni/smart-home`。无需 `RELEASE_USERNAME` 或 `RELEASE_PASSWORD`。保护正式标签和 `production` 环境，并确认当前套餐支持[私有仓库部署环境](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)。测试不依赖该环境。经审核后按[正式发布步骤](README.md#发布一个已审查版本)执行。

## 核对正式版和 latest

以首次推送 `v1.0.0` 为例。只有在下面各项都通过后，才可[交付正式版](#正式版)。

1. 在 [Actions](https://github.com/Treasoni/smart-home/actions/workflows/publish-images.yml) 打开该标签的运行。确认 `verify` 通过，`production` 环境允许发布。记录 `smart-home:v1.0.0`、`smart-cinema:v1.0.0` 各自的多架构摘要，确认两个包都为 **Private**。
2. 核对 AMD64 和 ARM64 的回拉结果。每个平台都应拒绝匿名拉取，用只读权限按正式标签下载并核对摘要，中枢单装、影视墙单装和合装都要通过。跳过或失败的检查不能计入通过。
3. 两个平台都通过后，工作流才更新两个包的 `latest`。在已登录 GHCR、具备读取权限的电脑上，逐个比较下面每组输出顶部的 `Digest`。同一产品的 `v1.0.0`、`latest` 与本次发布记录应一致，并且均包含 `linux/amd64` 和 `linux/arm64`。

```sh
docker buildx imagetools inspect ghcr.io/treasoni/smart-home/smart-home:v1.0.0
docker buildx imagetools inspect ghcr.io/treasoni/smart-home/smart-home:latest
docker buildx imagetools inspect ghcr.io/treasoni/smart-home/smart-cinema:v1.0.0
docker buildx imagetools inspect ghcr.io/treasoni/smart-home/smart-cinema:latest
```

若只更新了一个包或摘要不一致，暂停交付并保留发布记录。不要移动或覆盖正式版本标签。`latest` 会随后续正式版改变，客户安装文件固定版本。已有盒子需要维护者备份后再[主动更新](box/README.md#更新已有盒子)。若升级后无法登录或看不到原数据，先停止操作，使用原版本文件及升级前的成套备份恢复。

现场直接下载需要有权读取该包的 GitHub 账号和仅授予 `read:packages` 的经典个人访问令牌。由维护者代装时，使用临时登录环境，结束后清除登录状态，不将发布凭据或个人令牌交给客户。测试中的只读令牌只在 Actions 任务内有效。私有镜像只能限制下载，无法撤回已被复制的镜像或代替软件授权。

参考 [GitHub 容器仓库认证](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)和[包访问权限](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility)。
