# 托管 Home 离线首装

第一阶段开发版的安装路径。盒子由交付方完成安装和发卡，NAS 自装由家庭管理员执行。同一个版本按目标架构、Docker 镜像存储方式分别打包、实测。当前只在本地 Linux ARM64 容器环境演练。请勿把本页命令用于正在运行的家庭、v1.5.0 安装附件或正式升级通道。

## 安装者

准备一台空白 Linux Docker 主机，或支持 Docker Compose v2、本机 Docker 套接字、按镜像 ID 建容器及本地命名卷的 NAS。确认 8443、18621、18622、18623 端口可用。仅允许家庭网络访问。预先准备 Docker、浏览器和下列三个文件，现场无需互联网。

| 文件 | 用途 |
| --- | --- |
| `images.tar` | 本平台的升级服务、中枢、影视墙和 LibreTV。影视墙镜像同时提供 HTTPS 网关 |
| `compose.offline.yaml` | 固定升级镜像、本地公钥、签名版本和镜像 ID 对照表 |
| `SHA256SUMS` | 传输完整性检查。先通过可信交付渠道核对这份文件 |

**只导入可信的安装材料。** 升级容器能管理本机 Docker。同一存储介质上的校验文件本身无法证明来源。检查文件与签名来源后，在安装材料目录执行下列命令。图形管理器若不支持按 ID 导入或会强制联网拉取，请使用本机 Docker 终端。

```sh
sha256sum -c SHA256SUMS
docker image load --input images.tar
docker compose -f compose.offline.yaml config --quiet
docker compose -f compose.offline.yaml up -d --pull never --no-build --wait --wait-timeout 300
docker compose -f compose.offline.yaml exec -T updater python -m deploy.updater.service status
```

确认校验、导入和启动都成功后按[首次认领](home-claim.md)为本台设备生成认领卡。交付盒子时**不要先替客户创建账号**。换网络后连接当前地址，卡片仍有效。请保存原始安装材料与数据卷。不要复制已启动家庭的身份或密钥作为另一台设备的模板。

- 自装家庭在本机终端发卡，页面中完成本地管理员注册。以后用本地账号登录。无需域名、公网激活码或云端账号。
- 镜像缺失、本机架构或 ID 不符时，保留原安装和卷。先核对 Docker 环境，再补齐同一批可信文件并重新导入。不要改成 `latest` 或从其他家庭拷贝卷。
- 离线安装文件关闭定时更新检查。需要更新时，管理员在联网后主动选择「系统更新 → 检查更新」，后续仍按签名通道更新。此操作和[自愿登记公网访问](remote-access.md#开通设备)相互独立。
- 断网可完成首注、登录和房间管理。这个安装包没有随装 Home Assistant。需要外部服务的影视、网盘和厂商授权仍需网络。

## 交付方制作材料

仅在可信打包机操作。使用已复核的候选版本和对应的四个本地镜像。维护者须先遵循[签名清单流程](update-publishing.md)核对签名密钥、公钥和仓库。打包使用 Python 3.12 和项目 API 虚拟环境。私钥留在打包端的项目外私有文件中，禁止给客户、写入安装目录或进入镜像。

先按已核实的摘要准备目标平台镜像。中枢和影视墙的索引摘要来自已验签清单，升级服务摘要来自经过复核的构建记录，LibreTV 的固定摘要来自影视墙的 `io.smart-home.libretv` 标签。必须使用支持认领的中枢和支持离线清单的升级服务。在项目根目录执行下列命令。使用新的输出目录。

```sh
apps/api/.venv/bin/python -m deploy.pack_offline \
  --release "$CANDIDATE" --private-key "$KEY" --public-key "$PUBLIC_KEY" \
  --updater-digest "$UPDATER_DIGEST" --output workspace/home-offline
```

程序按摘要检查本机镜像，校验架构、业务角色及兼容标记。签名将本次四个镜像 ID、播放器引用与特定初始版本关联。程序按 ID [导出 Docker 镜像](https://docs.docker.com/reference/cli/docker/image/save/)，不导出客户卷或可变标签。生成的安装文件设置 [Compose 的拉取策略](https://docs.docker.com/reference/compose-file/services/#pull_policy) 为 `never`。新装只按核实的 ID 启动，缺失时不会转为联网拉取。客户侧 Docker 导入后必须能用原 ID 找到镜像，跨存储后端需要重新实测。

### 脱网演练

在具有临时项目和端口权限的本机执行。把以下三个变量指向本地测试镜像，预先缓存影视墙固定引用的 LibreTV。演练环境使用临时签名、本机回环映射和独立卷。升级服务禁用网络，测试拦截意外拉取。浏览器只为当次测试中枢固定证书公钥。该测试不能覆盖真实路由器、物理断电、手机信任或外部家电。

```sh
export UPGRADE_TEST_HUB UPGRADE_TEST_CINEMA UPGRADE_TEST_UPDATER
apps/api/.venv/bin/python -B tests/offline_smoke.py
```

第一次用 Chrome 识别本地生成的卡片，第二次用新实例验证设备编号不同、旧卡拒绝及手工建号。两次均检查更换地址、重启、重新登录、房间持久化和无自动检查。另可指定 `UPGRADE_TEST_PREVIOUS_HUB` 为旧版中枢镜像并执行 `tests/upgrade_smoke.py --browser` 验证旧账号升级和故障回退。
