# 在 Docker Hub 发布一键升级

供维护者使用。两种[全新合装交付方式](updates.md)共用同一份签名清单。客户设备定时检查，只有管理员会收到提醒。上传业务镜像后，还需由发布流水线完成最后一步，设备才会发现新版本。

默认仓库是 `docker.io/zhqnboutlook/smart-home`。同一版本始终保留两份 [Docker Hub 镜像索引](dockerhub.md)，分别使用 `vX.Y.Z` 和 `cinema-vX.Y.Z`，每份均须支持 Linux AMD64、ARM64。若只更新影视墙，给旧中枢索引增加新版本标签，保持原摘要。只更新中枢时同理。不要删除旧标签或覆盖已交付的版本。升级服务本身在安装文件中单独固定摘要，不通过本通道替换。

LibreTV 随影视墙发布。影视墙镜像内包含 HTTPS 网关，并在镜像标签中固定 `ghcr.io/librespark/libretv` 的上游镜像摘要。升级服务从该影视墙镜像确定网关和 LibreTV 版本。更换上游摘要时须重新构建、发布影视墙镜像，再按流程生成仍含两份索引摘要的候选清单。

## 第一次准备签名

在受信任的签名机上使用 Python 3.12 和项目 API 环境中的 cryptography。在仓库根目录执行。下面的命令只用于第一次生成密钥。路径须在项目外，已有文件不会被覆盖。

```sh
PYTHON=apps/api/.venv/bin/python
KEY="$HOME/.smart-home-release/signing.pem"
mkdir -p -m 700 "$HOME/.smart-home-release"
"$PYTHON" deploy/publish_update.py keygen --private-key "$KEY"
```

把输出的 Base64 Ed25519 **公钥**独立保存为发布配置 `PUBLIC_KEY`，写入受信任的安装文件。此后每次签名和验签都使用这个公钥。私钥是未加密的 PEM 文件，应使用受限访问的密钥存储和安全备份。禁止把私钥放入源码、构建目录、镜像、安装包、共享日志或客户设备。更换公钥前需先为设备安排可信的密钥迁移。

## 生成候选清单

下面用 `v1.5.0` 作假设示例，假定 `v1.4.0` 已经使用新安装文件。请在发布环境中设置 `PUBLIC_KEY`、`KEY` 和 `PYTHON`，准备本次发行的 UTF-8 纯文本说明。首次交付可令 `MIN_VERSION` 等于 `VERSION`。后续应填写实际验证过的最低兼容版本，包含该版本直到目标版本之前的所有版本。保持旧设备所需的升级路径。

```sh
VERSION=v1.5.0
MIN_VERSION=v1.4.0
mkdir -p workspace/release
printf '%s\n' '改进影视墙播放体验。' > workspace/release/notes.txt
CANDIDATE="workspace/release/$VERSION.json"
"$PYTHON" deploy/publish_update.py prepare \
  --version "$VERSION" --min-version "$MIN_VERSION" \
  --notes-file workspace/release/notes.txt --output "$CANDIDATE" \
  --private-key "$KEY" --public-key "$PUBLIC_KEY"
```

`prepare` 匿名读取双标签索引和四个子清单，核对内容摘要、平台、媒体类型和大小。通过后写出本地候选文件，已有文件不会被覆盖。说明最多 4096 个 UTF-8 字节，完整清单最多 8192 字节。签名覆盖版本、兼容下限、说明、仓库、格式标识和两份镜像索引摘要。

离线演练时，给上面的 `prepare` 增加 `--offline 目录`。在该目录保存两个索引的原始响应文件 `v1.5.0.json` 和 `cinema-v1.5.0.json`。保留原始字节，避免格式化或添加换行导致摘要变化。离线模式只检查索引结构、平台和描述符，无法证明远程内容可用。演练应使用专用测试密钥。可直接运行无网络测试。

```sh
apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_update_channel.py
```

## 接入发布流水线

完成发布授权、[双标签推送与验收](dockerhub.md#发布与验收)和候选文件复核后，才运行下面的 **写入命令**。将该步骤放在流水线末尾，同一仓库的发布任务串行执行。发布机需有支持 OCI 1.1 的 [ORAS CLI](https://oras.land/docs/commands/oras_push/) 和对应仓库的写入凭据。签名材料只需公钥和候选文件。首次创建稳定通道时追加 `--bootstrap`，以后省略。

```sh
"$PYTHON" deploy/publish_update.py publish \
  --public-key "$PUBLIC_KEY" --input "$CANDIDATE"
```

也可以在受信任的正式流水线末尾用下面一条命令合并在线检查、签名和发布。与前面的两步流程二选一，输出文件须为新路径。仅在两款镜像的两种架构均实测通过、更新说明与升级范围获准后执行。演练流程不要调用它。已有的双仓库 GitHub 工作流不会触发此命令。

```sh
"$PYTHON" deploy/publish_update.py release \
  --version "$VERSION" --min-version "$MIN_VERSION" \
  --notes-file workspace/release/notes.txt --output "$CANDIDATE" \
  --private-key "$KEY" --public-key "$PUBLIC_KEY"
```

发布工具先验签，再通过公开仓库重新检查所有清单和候选摘要，确认当前稳定版允许升级。签名异常、标签未齐、索引变化、降级或同版本内容变更都会阻止写入。最后把签名清单内嵌在同仓库 `updates-stable` 标签的 [OCI 制品](https://docs.docker.com/docker-hub/repos/manage/hub-images/oci-artifacts/)注解中，再用设备端同一条检查路径匿名回读。无需向客户分发 ORAS、仓库凭据或源码。

设备识别 `application/vnd.smart-home.release.v1+json` 类型的制品。注解 `io.smart-home.release` 存放清单文件的 Base64 内容。配置和唯一的层都应为 [OCI 空 JSON 描述符](https://github.com/opencontainers/image-spec/blob/main/manifest.md#guidelines-for-artifact-usage)。正式接入时应先在独立测试仓库核对实际 ORAS 生成的格式以及匿名回读结果。

- 写入前的检查失败时，稳定通道不变。修复原因后重新检查。
- 写入时超时或回读失败，远端可能已经生效。用同一份签名文件重试，内容一致会直接成功。不要并发执行第二个版本的发布。
- 发现已发布版本有误时，使用更高的新版本号指回已验证兼容的镜像摘要。保留原版清单、项目镜像及其关联的 LibreTV 上游摘要，供设备失败回退与追溯。

将核对通过的候选文件作为 `python -m deploy.updater.install --release` 的输入，同时指定同一公钥和独立升级服务的镜像索引摘要，生成对应版本的首次安装文件。详见[交付与使用](updates.md)。

发布首个支持 LibreTV 的托管版本前，在独立环境演练全新安装和[早期托管环境的过渡](updates.md#更新早期托管环境的升级服务)。验证两种架构都可拉取固定的上游镜像，并核对一键升级后原观看密码、浏览器片源和失败回退。已有两产品托管环境应先部署兼容升级服务，再接收新版业务镜像。
