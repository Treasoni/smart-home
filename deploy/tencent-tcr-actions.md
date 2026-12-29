# 从零配置腾讯云私有镜像仓库和 GitHub Actions

如果只想先验证 GitHub Actions，请直接[在 GitHub 演练](harbor-actions.md#先在-github-演练)，无需购买实例或配置私库。使用自建 Harbor 时，按 [Harbor 发布指南](harbor-actions.md) 操作。

照着做一次，目标是在腾讯云 TCR 看到同一版本的两份私有镜像，从 GitHub 下载一份部署包，并在一台测试机上装好智能家居中控。

**只做配置就停在第 6 步。** 第 7 步会向 GitHub 推送代码并演练，第 8 步会触发真实发布。发布后，已安装的客户不会自动升级。下面用 `v1.0.0` 演示，若已用过，请把全文的版本号换成一个新版本。

[建私库](#第-2-步-在腾讯云建一个私有命名空间和两个仓库) · [配网络](#第-3-步-让发布机和测试机都能访问-tcr) · [建账号](#第-4-步-创建两种-tcr-服务级账号) · [接入发布机](#第-5-步-把专用发布机接入-github) · [填变量和密钥](#第-6-步-填两个仓库变量和两个环境密钥) · [首次发布](#第-7-步-首次把发布工作流放到-github) · [试装](#第-10-步-用客户权限试装一次) · [排错](#卡住时从哪里查)

| 在哪里操作 | 这台机器负责什么 | 需要什么权限 |
| --- | --- | --- |
| 开发电脑，例如你的 Mac | 配置网页、提交代码、推送版本标签 | GitHub 仓库管理和发布权限、腾讯云 TCR 管理权限 |
| 发布机，一台专用 Linux 主机 | 接收 GitHub 的 `publish` 任务，构建并上传镜像 | 任务运行时由 GitHub 提供 TCR 读写凭据 |
| 测试机或客户的 Linux 主机 | 下载指定版本的镜像并运行应用 | 该客户自己的 TCR 只读凭据，无需源码或 GitHub 账号 |

## 第 1 步 先确认 GitHub 和网络条件

1. 在电脑上登录 GitHub，打开[本项目的 Environments](https://github.com/Treasoni/smart-home/settings/environments)。仓库菜单路径是 **Settings → Environments**。确认能看到 **New environment** 或已有的 `production`。
2. 找不到入口时，先确认你有仓库管理权限，再看[套餐限制](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)。个人私有仓库使用这套环境密钥需要 GitHub Pro。组织私有仓库可用 Team 或 Enterprise。若目前是个人 Free，先决定是否升级，再花钱开云资源。保持仓库私有，不要把密码写进 YAML。
3. 打开 [Settings → Actions → General](https://github.com/Treasoni/smart-home/settings/actions)，确认 Actions 已启用。若限制了允许的动作，请对照[工作流](../.github/workflows/publish-images.yml)放行其中的 `actions/` 和 `docker/` 动作。保留 `contents: read` 即可。核对账户的 Actions 用量、预算和存储额度。[GitHub 权限说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository)
4. 确认有一台可信的专用 Linux 主机，可以通过固定公网出口访问 TCR，或接入 TCR 所在地域的腾讯云私有网络（VPC）。没有现成主机时，可考虑同地域的云服务器（CVM），另计费用。不要用存放客户数据的 NAS 跑发布任务。
5. 准备一台空白 Linux 测试机（AMD64 或 ARM64），安装 Python 3.10+、Docker Engine 和 Docker Compose 插件。Ubuntu 可按 [Docker 官方教程](https://docs.docker.com/engine/install/ubuntu/)安装。用今后负责安装的用户执行 `docker version` 和 `docker compose version`，确认能访问 Docker 服务，避免中途切换用户。

本教程用**固定公网出口的专用发布机**演示。GitHub 普通托管机的出口会变化，不能只放行开发电脑的 IP，也不要把 GitHub 的整段地址加入白名单。[GitHub 对出口 IP 的建议](https://docs.github.com/en/actions/reference/runners/github-hosted-runners#ip-addresses)

**过关标志**　能使用 GitHub 环境，知道哪台机器负责发布、哪台负责试装，以及它们分别从哪里访问仓库。

## 第 2 步 在腾讯云建一个私有命名空间和两个仓库

这里选 **TCR 企业版的基础规格**，方便使用公网白名单、独立服务级账号和版本不可变。个人版缺少本教程使用的网络控制与版本保护。按[腾讯云规格表](https://cloud.tencent.com/document/product/1141/104731)，基础版有 10 个服务级账号名额，发布账号也会占用一个。

1. 打开[腾讯云 TCR 控制台](https://console.cloud.tencent.com/tcr)，进入 **企业版 → 实例管理**。已有合适的企业版实例可以复用。新建前先看[费用组成](https://cloud.tencent.com/document/product/1141/40540)。按量实例按小时结算，另外还有对象存储（COS）的存储、访问和公网流量费用。
2. 按[创建实例说明](https://cloud.tencent.com/document/product/1141/51110)完成实名认证及所需服务授权。点 **新建**，选靠近发布机和客户的地域、企业版基础规格，输入全局唯一的实例名。确认订单金额后再购买。实例名会影响默认域名，购买后不能修改。
3. 等实例可用，复制控制台显示的**默认实例域名**。下文以 `myhome.tencentcloudcr.com` 举例，**所有地址都要换成你自己的**。全程在页面顶部选同一个地域、同一个实例。
4. 进入 [命名空间](https://cloud.tencent.com/document/product/1141/41803) → **新建**，名称填 `smart-home`，访问级别选 **私有**。进入 [镜像仓库](https://cloud.tencent.com/document/product/1141/41811) → **新建**，每次选这个命名空间，分别创建下表中的两个仓库。
5. 进入 [版本管理 → 版本不可变](https://cloud.tencent.com/document/product/1141/58200) → **新建规则**，选择 `smart-home` 并启用保护。若页面提供 `latest` 预设，它保护除 `latest` 之外的所有版本，能覆盖本项目的 `v1.0.0` 等标签。保留已交付和回退所需的镜像，检查自动清理策略。

| 仓库名称栏只填 | 用途 | 首次成功后会看到 |
| --- | --- | --- |
| `smart-home` | 智能家居网页和后端 | `smart-home/smart-home:v1.0.0` |
| `smart-cinema` | 家庭影视墙网页、后端和可选飞牛工具 | `smart-home/smart-cinema:v1.0.0` |

**过关标志**　同一私有命名空间里能看到两个仓库。现在版本列表为空很正常。发布时构建两份镜像，现场只下载所选产品。

## 第 3 步 让发布机和测试机都能访问 TCR

### 使用固定公网出口

1. 在发布机所属的云服务器、弹性公网 IP 或 NAT 网关控制台查**实际出网 IPv4**。测试机也要查它自己网络的出口。若用了代理，以实际访问 TCR 的出口为准。不要填 `192.168.x.x` 这类内网地址。
2. 打开 TCR 的 [访问控制 → 公网访问](https://cloud.tencent.com/document/product/1141/41837)，点 **开启公网访问入口**。入口开启后默认仍拒绝所有来源。
3. 点 **添加公网白名单**，分别填写发布机和测试机的出口地址，并备注用途。单个地址可以写成 `203.0.113.10/32` 这样的格式，示例 IP 需替换。不要填 `0.0.0.0/0`。客户宽带换 IP 后，拉取新版本前要更新白名单，及时移除旧地址。

### 如果发布机在腾讯云 VPC 内

可以让发布机走内网。在 [访问控制 → 内网访问](https://cloud.tencent.com/document/product/1141/41838) 点 **接入私有网络**，选发布机的 VPC 和有空余 IP 的子网。等待 **链路正常** 并显示内网解析 IP，点 **管理自动解析**，开启默认域名的解析。用 `getent hosts` 加实例域名检查，结果应与内网解析 IP 相符。

这样发布机和客户可共用同一个默认域名。部署包会保存这个域名。VPC 外的客户仍需单独配置公网白名单或接通私网。两端全走内网时可以保持公网入口关闭。

### 分别在两台机器上检查

```sh
printf '粘贴 TCR 默认实例域名，不含 https:// 和路径\n'
read -r registry
curl -sS -i --connect-timeout 10 --max-time 20 "https://$registry/v2/"
```

**过关标志**　未登录时收到 `401 Unauthorized` 并带有 Registry 的认证提示，通常说明已经连到了仓库。有些配置会返回 `200`。若出现 DNS 错误、超时、证书异常或 `403`，先检查域名、出口、白名单和解析，别跳过证书检查。后续还要用真实的只读登录和拉取验证权限。

## 第 4 步 创建两种 TCR 服务级账号

打开 TCR 的 [访问凭证 → 服务级账号](https://cloud.tencent.com/document/product/1141/89137)，选中实例，点 **新建**。按下表分别创建两个账号，每次只勾选 `smart-home` 命名空间。设置有效期，保存到密码管理器并设置到期提醒。默认有效期为 30 天，创建结果中的密码只展示一次。

| 创建时填的名称 | 完整用户名示例 | 授权 | 凭据放在哪里 |
| --- | --- | --- | --- |
| `smart-ci` | `tcr$smart-ci` | 读写 | 第 6 步 GitHub 的 `production` 环境 |
| `pilot-a` | `tcr$pilot-a` | 只读 | 只交给测试机的维护者 |

示例账号的权限覆盖整个命名空间。只购买一款产品的客户如需自行下载，请先将读取权限限制到对应仓库，并验证另一款无法下载。

复制控制台生成的**完整用户名**，包括 `tcr$` 前缀。在 GitHub 网页中原样粘贴，不加引号。这里用的是 TCR 服务级账号密码，腾讯云登录密码、云 API 密钥和 GitHub 令牌都用不上。

在**测试机**上按 [Docker 登录说明](https://docs.docker.com/reference/cli/docker/login/)配置凭据存储并保护该用户的配置目录。下方命令中的用户名换成你的只读账号，保留单引号，防止终端把 `$` 后面的内容当成变量。只在 `Password` 提示出现时粘贴密码。

```sh
printf '再次粘贴 TCR 默认实例域名\n'
read -r registry
docker login --username 'tcr$pilot-a' "${registry:?请先输入实例域名}"
```

**过关标志**　看到 `Login Succeeded`。这一步确认账号可以登录，第 10 步才实际验证拉取。每家客户单独创建只读账号，便于单独停用。该权限覆盖整个命名空间的可读版本。若需要按客户隔离可见镜像，要另行划分授权范围。

## 第 5 步 把专用发布机接入 GitHub

Runner 是接收并执行 GitHub Actions 任务的程序。这里选 **Ubuntu 24.04 x64** 的独立主机。只允许可信维护者提交可在这台主机运行的工作流。Docker 权限很高，自定义标签只负责分配任务，不能隔离恶意代码。[自托管 Runner 安全说明](https://docs.github.com/en/actions/reference/security/secure-use)

1. 按 [Docker 的 Ubuntu 安装步骤](https://docs.docker.com/engine/install/ubuntu/)安装 Engine 和 Buildx，准备一个专用的普通 Linux 用户，例如 `gh-runner`。按[用户授权说明](https://docs.docker.com/engine/install/linux-postinstall/)配置好 Docker 权限后重新登录。用该用户执行下方检查，记下 `id -un` 输出的用户名，`docker version` 应同时显示 Client 和 Server。
2. 确认发布机能通过出站 HTTPS 访问 [GitHub Actions 所需域名](https://docs.github.com/en/actions/reference/runners/self-hosted-runners)、GitHub Releases、Docker Hub、PyPI、npm 和 TCR。工作流会用 QEMU 和 Buildx 构建两种架构，Docker 需允许相应的特权容器。无需为 GitHub 开放入站 Docker 端口。

```sh
id -un
git --version
docker version
docker buildx version
df -h
```

3. 用电脑打开本项目的 [Settings → Actions → Runners](https://github.com/Treasoni/smart-home/settings/actions/runners) → **New self-hosted runner**，选择 **Linux** 和 **x64**。
4. 在**发布机**上用该普通用户逐条执行页面的 **Download** 和 **Configure** 命令，包含下载校验和 `./config.sh` 注册。使用当前页面生成的短期令牌，不要转发或写入仓库。名称可填 `home-builder-01`，遇到 **additional labels** 时输入 `smart-home-publish`，工作目录可用默认值。漏填后可在 Runner 详情页的 **Labels** 补上。[注册说明](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/add-runners) · [添加标签](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/apply-labels)
5. 注册完成后，在刚才的 Runner 目录安装 [systemd 服务](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/configure-the-application)。若已用 `./run.sh` 前台试跑，先按 Ctrl+C 停止前台进程。让有 sudo 权限的管理员执行下面三行。把 `gh-runner` 换成刚才记下的普通用户名，避免服务以管理员或 root 身份运行。

```sh
sudo ./svc.sh install gh-runner
sudo ./svc.sh start
sudo ./svc.sh status
```

**过关标志**　GitHub 的 Runners 页面显示 **Idle**，并能看到 `smart-home-publish` 标签。发布机不需要手动保存 TCR 读写密码。

## 第 6 步 填两个仓库变量和两个环境密钥

先对照这张表。**左侧名称照抄，右侧示例值换成你自己的。** 只在 GitHub 配置一次，工作流会自动读取这些值，无需修改 YAML。

| 名称 | GitHub 保存位置 | 应填的值 |
| --- | --- | --- |
| `RELEASE_REPOSITORY` | Repository variables | `myhome.tencentcloudcr.com/smart-home` |
| `RELEASE_RUNNER` | Repository variables | `smart-home-publish`，第 5 步的自定义标签 |
| `RELEASE_USERNAME` | production → Environment secrets | 发布账号的完整用户名，例如 `tcr$smart-ci` |
| `RELEASE_PASSWORD` | production → Environment secrets | 同一个读写账号的密码 |

### 6.1　仓库变量

进入 [Settings → Secrets and variables → Actions → Variables](https://github.com/Treasoni/smart-home/settings/variables/actions)，点 **New repository variable**，输入 **Name** 和 **Value**，点 **Add variable**。重复一次，保存表格前两行。[GitHub 变量说明](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-variables)

- `RELEASE_REPOSITORY` 只拼接域名和命名空间。不要带 `https://`、末尾斜杠、产品仓库名、版本号或凭据。工作流会追加仓库名和标签。
- `RELEASE_RUNNER` 填单个标签，避免填主机名、IP 或列表。留空时 `publish` 会使用 GitHub 托管的 `ubuntu-24.04`，不适合上面配置的固定出口白名单。
- 正式发布需要在进入 `production` 前确定仓库地址和发布机。这两个值建在**仓库级**。演练固定使用 GitHub 托管机和临时仓库。[变量生效时间](https://docs.github.com/en/actions/reference/workflows-and-actions/variables)

### 6.2　生产环境

1. 打开 [Settings → Environments](https://github.com/Treasoni/smart-home/settings/environments) → **New environment**，输入 `production`，点 **Configure environment**。已存在就直接打开。
2. 在 **Deployment branches and tags** 选择 **Selected branches and tags** → **Add deployment branch or tag rule**，把 **Ref type** 选成 **Tag**，填 `v*` 并保存。检查没有额外放行普通分支的规则。私有仓库使用 Pro 或 Team 时不提供 **Required reviewers**，可以通过合并前审查和下一节的标签规则把关。[环境设置说明](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
3. 在同一页的 **Environment secrets** 点 **Add environment secret**，依次添加表格后两行。保存后看得到名称，不能回看明文。不要再向仓库级 Secrets 或 Variables 复制密码。[GitHub 密钥说明](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets)

### 6.3　限制谁能发布

在 [Settings → Rules → Rulesets](https://github.com/Treasoni/smart-home/settings/rules) 选择 **New ruleset → New tag ruleset**。建议建两条规则，均设为 **Active**，在 **Target tags → Add target → Include by pattern** 填 `v*`。[创建规则集](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository) · [各项限制的含义](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets)

| 规则集名称示例 | 勾选 | Bypass list |
| --- | --- | --- |
| `release-create` | Restrict creations | 只加允许发布的角色，例如由你独自管理时选仓库管理员，允许其直接创建标签 |
| `release-lock` | Restrict updates、Restrict deletions | 保持为空，防止已发布标签被移动或删除 |

**过关标志**　两个变量、两个环境密钥、环境的 Tag 规则和两条标签规则都已保存。核对自己能创建发布标签。标签规则只限制名称与操作者，仍需人工确认它指向审查过的代码。

> **今天只想把配置准备好，可以停在这里。** 以上步骤没有向 TCR 推送项目镜像。已经开通的云资源仍可能计费。

## 第 7 步 首次把发布工作流放到 GitHub

若 GitHub 的 `main` 已包含新版工作流和全部发布文件，可直接[手动演练](harbor-actions.md#先在-github-演练)。核对成功后再到第 8 步。在本地新建分支或保存 YAML，GitHub 都不会自动收到这些文件。

在**开发电脑**上，从原项目根目录进入这次的独立工作树。如果终端已经在 `feat/docker-release` 的根目录，可跳过 `cd`。

```sh
git worktree list
cd .worktrees/docker-release
git branch --show-current
git status --short --untracked-files=all
```

确认分支显示 `feat/docker-release`。对照实际变更，逐项审阅工作流、引用的构建脚本、部署工具、测试、文档和路径白名单。新文件也要检查。在 Git 客户端逐项暂存，或用 `git add -- 文件路径` 指定已审阅文件。同一文件混有其他改动时用 `git add -p -- 文件路径` 选择自己的改动。不要整目录暂存或提交密码、`.env`、客户数据、备份和生成的部署包。

再次查看状态和暂存差异，确认没有遗漏工作流引用的新文件，特别是 `.github/actions/build-release/action.yml`，也没有包含无关改动。应纳入的文件若没有显示，先用 `git check-ignore -v -- 文件路径` 核对忽略规则。

```sh
git status --short --untracked-files=all
git diff --cached --check
git diff --cached --stat
git diff --cached
```

确认暂存内容无误且已获准提交、推送后，再执行下面两行。推送新提交会触发演练，不会上传镜像到 TCR。

```sh
git commit -m "feat: 支持版本化 Docker 镜像发布与客户独立升级" &&
git -c push.followTags=false push -u origin feat/docker-release
```

打开 GitHub 的 **Actions → Publish versioned Docker images**，确认并行运行的 `verify` 和 `rehearsal` 都已成功，`publish` 跳过。进入 **Pull requests → New pull request**，选择 `base: main` 和 `compare: feat/docker-release`，查看 **Files changed**，确认工作流、打包脚本、安装工具及测试齐全。创建合并请求，审查并按仓库规则合并。

**过关标志**　在 GitHub 的 `main` 分支能打开工作流、[共用构建步骤](../.github/actions/build-release/action.yml)和打包脚本，记录合并后要发布的提交编号。此时可通过 **Run workflow** 再次演练。手动运行始终只演练，不上传客户部署包。

## 第 8 步 核对版本，再推送一个新标签

先在**开发电脑**核查。下列命令只下载主分支信息并查询标签，不会发布镜像。

```sh
git fetch origin main
release_commit=$(git rev-parse origin/main)
git log -1 --oneline "$release_commit"
git ls-tree -r --name-only "$release_commit" -- .github/workflows/publish-images.yml .github/actions/build-release/ deploy/build_release.py deploy/release/
git tag --list v1.0.0
git ls-remote --tags origin refs/tags/v1.0.0
```

只有以下项目都通过才继续。

- [ ] `git fetch` 成功，提交编号与审查过的 `main` 提交一致，文件列表包含工作流、共用构建步骤、打包脚本和安装工具。
- [ ] 最后两条命令成功且无输出，TCR 的两个仓库也都没有 `v1.0.0`。
- [ ] 发布机在线且空闲。第 6 步的配置已复核，镜像、素材和附带组件允许分发。

**以下命令会触发真实发布，可能产生费用。** 在刚才同一个终端执行。只推这一个新标签。格式须为 `v主版本.次版本.修订号`，如 `v1.0.0`。避免 `v1.0`、`v1.0.0-beta`、`v01.0.0` 或 `latest`。

```sh
git tag -a v1.0.0 "$release_commit" -m "发布 v1.0.0" &&
git -c push.followTags=false push origin refs/tags/v1.0.0
```

**过关标志**　进入[本项目 Actions](https://github.com/Treasoni/smart-home/actions)，能看到 **Publish versioned Docker images** 的新运行，标签和提交与预期一致。[标签推送触发条件](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#push)

## 第 9 步 检查任务、镜像和部署包

1. 点开本次标签推送触发的运行。先看 `verify`，它在 GitHub 托管机上运行 API、部署、网页、浏览器及 Compose 测试。失败时发布任务会跳过。
2. `verify` 通过后看 `publish`。如果环境有审批并显示 **Waiting**，由授权人核对标签与提交后批准。专用发布机会登录 TCR，依次上传 `smart-home`、`smart-cinema`，按摘要检查每份镜像包含 `linux/amd64` 和 `linux/arm64`，最后打包。
3. 到 TCR 的 **镜像仓库** 依次点开两个仓库，确认都出现 `v1.0.0`。在 GitHub 本次运行的 **Summary → Artifacts** 点击 `smart-home-v1.0.0`。[下载构建产物](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts)
4. 解开下载的外层 ZIP，妥善归档 `smart-home-v1.0.0.tar.gz` 和 `smart-home-v1.0.0.tar.gz.sha256`。GitHub 上的产物有保留期限。当前工作流只上传到 Actions，不会自动创建 GitHub Release。

**过关标志**　两个任务都绿、两个仓库版本齐全，手上有压缩包和校验文件。包内 `manifest.json` 用摘要锁定镜像，镜像本身仍需从 TCR 下载。客户只需要这两个文件和自己的只读凭据，凭据用独立的安全渠道交付。

## 第 10 步 用客户权限试装一次

回到第 1 步的**空白 Linux 测试机**，使用第 4 步已登录只读账号的用户。确认 `docker compose up --help` 中有 `--wait` 和 `--pull`（支持 `never`），且本机端口 18080、项目名 `pilot-home` 和状态目录尚未使用。

将两个文件放入同一个空目录，进入该目录。先通过独立可信渠道核对发布者提供的 SHA-256，再运行检查。

```sh
python3 --version
docker compose version
sha256sum -c smart-home-v1.0.0.tar.gz.sha256
```

看到 `OK` 后再解压和安装。校验失败就停下，重新取得文件并核验来源。

```sh
tar -xzf smart-home-v1.0.0.tar.gz
state="$HOME/smart-home-data/pilot-home"
python3 smart-home-v1.0.0/manage.py install home --project pilot-home --state "$state" --port 18080
python3 smart-home-v1.0.0/manage.py status --state "$state"
curl -fsS http://127.0.0.1:18080/api/health
```

**过关标志**　状态里能看到 `pilot-home` 和发布版本，服务健康。用测试机本机浏览器打开 `http://127.0.0.1:18080`，完成管理员初始化并登录。若测试机没有桌面，可在 Mac 上用 `ssh -L 18080:127.0.0.1:18080 用户名@测试机地址` 连接并保持终端打开，再用 Mac 浏览器访问上面的地址。不要把管理端口开放到公网。

试装通过后，按[客户安装与维护手册](release/README.md)部署影视墙、启用局域网 HTTPS 或迁移旧项目。以后发布新版本时重复第 8～10 步，用新的试装项目或在测试副本上验证升级。给指定客户升级时，用**新包的** `manage.py update` 配合该客户**原来的** `--state`，先安排维护窗口并检查备份。其他客户继续使用原版本。

## 卡住时从哪里查

| 现象 | 先查这一处 |
| --- | --- |
| 推送后 Actions 没有运行 | 确认推送的是 `feat/docker-release` 新提交或新的正式版本标签，提交包含对应工作流，Actions 已启用。 |
| `rehearsal` 成功但没有客户包 | 功能分支推送和手动运行只会演练。正式发布见第 8 步。 |
| GitHub 拒绝创建标签 | 查看规则集的创建权限和 Bypass list，确认操作者是允许发布的角色。不要强推。 |
| 发布目标或打包输入检查失败 | 看第一条错误。检查提交是否缺文件。正式发布时再核对仓库级 `RELEASE_REPOSITORY` 和标签格式。 |
| `publish` 一直排队 | 看 Runners 是否在线、标签是否与 `RELEASE_RUNNER` 完全一致。若显示环境等待或拒绝，查 `production` 的批准和 **Tag** 规则。 |
| 登录失败、`unauthorized` 或 `denied` | 先用第 3 步确认网络。再查完整用户名、有效期、环境密钥和命名空间权限。发布用读写，试装用只读。 |
| 能登录但拉取中断 | 检查测试机出口是否变化，防火墙能否访问 TCR 返回的下载地址和 COS。登录成功只验证了认证环节。 |
| 构建失败，尤其是 `smart-cinema` | 查看失败步骤首条错误。检查磁盘、Docker 权限、QEMU、Docker Hub、GitHub Releases 与 npm 的连通性。不要跳过下载校验。 |
| 只出现部分镜像，或没有部署包 | 暂停交付，记录失败的运行和已上传版本。修复后换新版本重新发布，不要移动旧标签或覆盖已有镜像。 |

**日常维护**　到期前轮换账号并验证新凭据，再停用旧账号。客户退出时撤销其只读账号和不再需要的白名单。撤销访问可阻止后续拉取，无法远程删除客户已下载的镜像。若凭据泄露，立即禁用、换发并核查访问记录。
