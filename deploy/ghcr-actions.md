# 用 GitHub Actions 发布 GHCR 私有镜像

工作流用 GitHub 自动签发的短期 `GITHUB_TOKEN` 推送，无需保存个人令牌或配置 Harbor 账号。源码仓库须为私有。两款镜像均支持 Linux AMD64 和 ARM64。单装只拉取所选产品的一个镜像，合装由同一份 Compose 文件拉取两款镜像。

| 产品 | GHCR 镜像 | 包含内容 |
| --- | --- | --- |
| 智能家居中控 | `ghcr.io/treasoni/smart-home/smart-home` | 中控网页、设备和户型管理后端 |
| 家庭影视墙 | `ghcr.io/treasoni/smart-home/smart-cinema` | 影视墙及设置网页、影视后端、证书初始化和可选飞牛工具 |

旧的 `api`、`web`、`api-fnos` 包仅供旧版本使用。新版本无需为飞牛功能下载其他镜像。

| 入口 | 结果 |
| --- | --- |
| 推送 `feat/box-compose`、`feat/docker-release` 或手动运行 | 在临时仓库演练，不对外发布 |
| 推送新的 `ghcr-test-<提交前12位>` 标签 | 向 GHCR 实际推送私有测试镜像并下载验证，不上传客户包 |
| 推送新的 `vX.Y.Z` 标签 | 经过验证和 `production` 环境后发布到已配置的仓库，并上传客户包 |

## 交付盒子安装文件

本次已验证的私有测试版为 `ghcr-test-853cbf3fe086`。[发布记录](https://github.com/Treasoni/smart-home/actions/runs/52513138372) · [两个平台的独立回拉结果](https://github.com/Treasoni/smart-home/actions/runs/52520372163)。ARM64 模拟环境中合装与升级在单次探测时限放宽至 15 秒后通过。原生 ARM64 本地构建使用默认 4 秒通过。现场请核对实际盒子的启动状态。

客户使用[无屏盒子指南](box/README.md)和安装人员发来的成品 YAML。请在两个平台的 `ghcr-pull` 都通过后，使用**已验证的测试标签**生成文件。如果当前分支在发布后有新提交，请勿把当前提交号当作镜像版本。

```sh
tag=$(python3 -c 'import json; print(json.load(open("deploy/box/test-images.json"))["tag"])')
python3 deploy/box.py --tag "$tag" --output "dist/$tag"
```

先核对 [测试清单](box/test-images.json) 的标签和两条镜像摘要与发布记录一致。三份文件对应同一批镜像，无需用户填写版本、安装 Python 或下载源码。新项目用三份中的一份，管理端需要先登录 GHCR 并拥有所选包的只读权限。请勿将密码、令牌或证书私钥发进配置文件。旧测试标签仍按原来的安装流程使用。

### 单独复验已经发布的镜像

发布成功后若回拉失败，保留原标签。把本次发布日志中两款产品的完整镜像摘要和测试标签记入 `deploy/box/test-images.json`。在 `feat/box-compose` 更新清单会启动 `Verify private box images`。此流程只有读取权限，也可以在工作流已进入默认分支后手动运行。正常发新标签时直接检查本次构建结果，不读取旧清单。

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

现场直接下载需要有权读取该包的 GitHub 账号和仅授予 `read:packages` 的经典个人访问令牌。由维护者代装时，使用临时登录环境，结束后清除登录状态，不将发布凭据或个人令牌交给客户。测试中的只读令牌只在 Actions 任务内有效。私有镜像只能限制下载，无法撤回已被复制的镜像或代替软件授权。

参考 [GitHub 容器仓库认证](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)和[包访问权限](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility)。
