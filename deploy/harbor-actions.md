# 在 GitHub Actions 演练并发布到 Harbor

[GHCR 私有镜像测试](ghcr-actions.md)使用独立标签，不访问 Harbor。下表只列出与 Harbor 相关的入口。

**Harbor 上线前就能演练。** 先用 [GitHub Actions 工作流](../.github/workflows/publish-images.yml)检查构建和打包。只有正式发布需要配置私库，发布成功也不会自动升级客户主机。

| 触发方式 | 运行的任务 | 结果 |
| --- | --- | --- |
| 推送 `feat/docker-release` 分支 | `verify` 和 `rehearsal` 并行 | 在临时仓库演练 |
| 手动运行 **Run workflow** | `verify` 和 `rehearsal` 并行 | 即使指定版本标签也只演练 |
| 推送新的正式版本标签，如 `v1.0.0` | `verify` → `publish` | 推送到 Harbor，上传客户部署包 |

## 先在 GitHub 演练

1. 在 [Settings → Actions → General](https://github.com/Treasoni/smart-home/settings/actions) 确认已启用 Actions，允许工作流中使用的 `actions/` 和 `docker/` 动作。检查私有仓库的 Actions 可用额度。
2. 首次演练前，确认 `feat/docker-release` 提交包含工作流、[打包脚本](build_release.py)、部署工具和测试。务必连同共用构建步骤 [`.github/actions/build-release/action.yml`](../.github/actions/build-release/action.yml) 一起提交。审查并获准推送后，在该分支执行下方命令，推送新提交时不附带版本标签。

```sh
git -c push.followTags=false push -u origin feat/docker-release
```

3. 打开 [Actions](https://github.com/Treasoni/smart-home/actions)，找到 **Publish versioned Docker images**，核对提交编号。工作流进入默认分支后，有写权限的维护者也可在这里点 **Run workflow**，选分支后再点一次确认。[手动运行说明](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)
4. 查看 **Summary**。`verify` 运行应用和部署测试。`rehearsal` 用测试版本 `v0.0.0` 将 `smart-home`、`smart-cinema` 推入仅该运行机可访问的临时仓库，核对 `linux/amd64`、`linux/arm64` 和测试包。两项成功、`publish` 跳过即为演练通过。

演练固定使用 GitHub 托管机，不读取 Harbor 密钥，不上传客户部署包。临时仓库随任务结束清除。演练无法验证正式发布机能否访问 Harbor，也无法验证现场的下载权限。

## 正式发布前配置一次

**服务器维护者** 负责公网服务器、域名、有效的 HTTPS 证书及 Harbor。确认发布机和客户机能访问该域名，然后准备以下内容。

1. 在 Harbor 的 **Projects → New Project** 创建普通[私有项目](https://goharbor.io/docs/main/working-with-projects/create-projects/)，如 `smart-home`。保持 **Public** 和 **Proxy Cache** 关闭。[代理缓存项目不支持推送](https://goharbor.io/docs/main/administration/configure-proxy-cache/)。
2. 在项目的 **Robot Accounts → New Robot Account** 建立[发布机器人](https://goharbor.io/docs/main/working-with-projects/project-configuration/create-robot-accounts/)，只授予 **Pull Repository** 和 **Push Repository**。保存完整用户名、令牌和到期时间。每家客户另建只授予 **Pull Repository** 的机器人。
3. 在该项目的 **Policy → Tag Immutability** 添加[标签不可变规则](https://goharbor.io/docs/main/working-with-projects/working-with-images/create-tag-immutability-rules/)，让两个仓库的 `v*` 标签都受保护，防止被同名版本覆盖。

**GitHub 仓库管理员** 打开 [Settings → Environments](https://github.com/Treasoni/smart-home/settings/environments)，新建或打开 `production`。个人私有仓库需要 Pro，组织私有仓库需要 Team 或 Enterprise。[套餐与环境限制](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)

| 配置位置 | 名称 | 填写内容 |
| --- | --- | --- |
| [Settings → Secrets and variables → Actions → Variables](https://github.com/Treasoni/smart-home/settings/variables/actions) | `RELEASE_REPOSITORY` | 实际域名和项目名，如 `registry.example.com/smart-home`。省略协议、末尾斜杠、镜像名和版本号 |
| `production` → Environment secrets | `RELEASE_USERNAME` | 发布机器人的完整用户名，保留前缀和特殊字符 |
| `production` → Environment secrets | `RELEASE_PASSWORD` | 发布机器人的令牌 |

通常只填以上三项。若 Harbor 限制入口 IP，再把仓库变量 `RELEASE_RUNNER` 设为可访问 Harbor 的专用 Linux 运行机标签。它只影响 `publish`。请勿把令牌写入代码、普通变量或安装包。

在 `production` 的 **Deployment branches and tags** 选择 **Selected branches and tags**，添加 **Tag** 规则 `v*`。再到 **Settings → Rules → Rulesets** 限制只有发布负责人可创建 `v*` 标签，并禁止修改或删除已发布标签。[标签规则说明](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository)

## 获准发布后再推送版本标签

只有正式版本标签的首次运行能够发布。[Re-run jobs 会沿用原来的提交和标签](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs)，因此在重跑时工作流会跳过 `publish`。即使重跑后测试全绿，也请确认有对应的制品。需要重新发布时使用新版本号。

1. 核对正式提交、分发许可和未使用的版本号，按[正式发布步骤](README.md#发布一个已审查版本)只推一个新标签。以下用 `v1.0.0` 举例。
2. 在本次 Actions 的 **Summary** 确认 `verify` 和 `publish` 成功。到 Harbor 查看 `smart-home` 项目，两个仓库都应出现 `v1.0.0`。若只推送了部分镜像，暂停交付，修复后换新版本号。
3. 在 **Artifacts** 下载 `smart-home-v1.0.0`，解开外层 ZIP，保留 `smart-home-v1.0.0.tar.gz` 和 `smart-home-v1.0.0.tar.gz.sha256`。在空白测试机上用客户只读账号按[安装说明](release/README.md#首次安装)试装。先核对校验值、登录和数据，再逐家交付。

**权限边界**　停用客户账号可阻止该账号继续下载，无法阻止复制已下载的镜像或停用已安装的副本。本流程不包含软件激活或设备授权。
