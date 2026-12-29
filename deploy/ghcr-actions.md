# 用 GitHub Actions 发布 GHCR 私有镜像

工作流用 GitHub 自动签发的短期 `GITHUB_TOKEN` 推送，无需保存个人令牌或配置 Harbor 账号。源码仓库须为私有。两款镜像均支持 Linux AMD64 和 ARM64。每款都能独立启动，安装时只拉取所选的一个镜像。

| 产品 | GHCR 镜像 | 包含内容 |
| --- | --- | --- |
| 智能家居中控 | `ghcr.io/treasoni/smart-home/smart-home` | 中控网页、设备和户型管理后端 |
| 家庭影视墙 | `ghcr.io/treasoni/smart-home/smart-cinema` | 影视墙及设置网页、影视后端、证书初始化和可选飞牛工具 |

旧的 `api`、`web`、`api-fnos` 包仅供旧版本使用。新版本无需为飞牛功能下载其他镜像。

| 入口 | 结果 |
| --- | --- |
| 推送 `feat/docker-release` 或手动运行 | 在临时仓库演练，不对外发布 |
| 推送新的 `ghcr-test-<提交前12位>` 标签 | 向 GHCR 实际推送私有测试镜像并下载验证，不上传客户包 |
| 推送新的 `vX.Y.Z` 标签 | 经过验证和 `production` 环境后发布到已配置的仓库，并上传客户包 |

## 实际发布测试

1. 在 GitHub 的 **Settings → Actions → General** 确认可以运行工作流，允许使用 `actions/` 和 `docker/` 下的动作。检查账户余量。工作流只对发布任务请求 `packages: write`，无需全局放开写权限。
2. 在 **Packages** 确认同名包均为 **Private**，首次发布时可以不存在。旧包如未关联仓库，在包的 **Package settings → Manage Actions access** 为本项目授予写权限。无需给其他项目或客户开放源码。
3. 在已审查的提交上执行以下命令。会创建真实标签并保存两款产品的测试镜像。请勿复用、移动或删除标签后重发。

```sh
tag="ghcr-test-$(git rev-parse HEAD | cut -c1-12)"
git -c push.followTags=false push origin "HEAD:refs/tags/$tag"
```

4. 在 [Actions](https://github.com/Treasoni/smart-home/actions/workflows/publish-images.yml) 查看对应标签。正常顺序是 `verify` → `ghcr-test` → `ghcr-pull`，正式任务 `publish` 跳过。构建前拒绝非私有包，推送后检查每个包的可见性、两种架构的清单和临时部署包校验值。临时包版本为 `v0.0.0`，不创建这个版本的镜像标签。
5. 核对两个 `ghcr-pull` 任务的摘要。每种架构使用独立运行机，避免 Docker 本地存储的同摘要冲突。两台运行机先确认匿名拉取被拒绝，随后使用只读令牌（`contents: read` 用于取测试脚本，`packages: read` 用于取镜像），AMD64 按标签拉取，ARM64 按摘要拉取。两边分别核对平台和部署清单中的摘要，然后分别启动两个镜像，验证网页和接口可用、产品彼此隔离、首次设置后重启仍能登录。ARM64 在 GitHub 的 AMD64 运行机上使用 QEMU 执行。两款产品在两种架构上都通过后才算成功。

测试不会更新 `latest`、创建正式版本或部署到客户主机。遇到权限错误先核查包的可见性、仓库关联和工作流权限。若部分镜像已推送，请停止交付。修复后使用新提交及对应的新测试标签。重新运行旧的 Actions 任务不会再次推送。

## 正式发布前

在 **Settings → Secrets and variables → Actions → Variables** 将 `RELEASE_REPOSITORY` 设为 `ghcr.io/treasoni/smart-home`。无需 `RELEASE_USERNAME` 或 `RELEASE_PASSWORD`。保护正式标签和 `production` 环境，并确认当前套餐支持[私有仓库部署环境](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)。测试不依赖该环境。经审核后按[正式发布步骤](README.md#发布一个已审查版本)执行。

现场直接下载需要有权读取该包的 GitHub 账号和仅授予 `read:packages` 的经典个人访问令牌。由维护者代装时，使用临时登录环境，结束后清除登录状态，不将发布凭据或个人令牌交给客户。测试中的只读令牌只在 Actions 任务内有效。私有镜像只能限制下载，无法撤回已被复制的镜像或代替软件授权。

参考 [GitHub 容器仓库认证](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)和[包访问权限](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility)。
