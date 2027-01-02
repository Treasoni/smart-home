# 托管 Home 离线首装

开发版的安装路径。盒子由交付方完成安装和发卡，NAS 自装由家庭管理员执行。同一个版本按目标架构、Docker 镜像存储方式分别打包、实测。当前只在本地 Linux ARM64 容器环境演练。请勿把本页命令用于正在运行的家庭、v1.5.0 安装附件或正式升级通道。

## 安装者

准备一台空白 Linux Docker 主机，或支持 Docker Compose v2、本机 Docker 套接字、按镜像 ID 建容器及本地命名卷的 NAS。确认 8443、18621、18622、18623 端口可用。仅允许家庭网络访问。预先准备 Docker、浏览器和下列三个文件，现场无需互联网。

| 文件 | 用途 |
| --- | --- |
| `images.tar` | 本平台的升级服务、中枢、影视墙和 LibreTV。随装包还包含固定版本的 HA |
| `compose.offline.yaml` | 固定升级镜像、本地公钥、签名版本和镜像 ID 对照表 |
| `SHA256SUMS` | 传输完整性检查。先通过可信交付渠道核对这份文件 |

首次启动前请先[选择 HA 安装方式](#选择-ha-安装方式)。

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
- 断网可完成首注、登录和房间管理。随装包不依赖在线拉取 HA 镜像。需要外部服务的影视、网盘和厂商授权仍需网络。

### 选择 HA 安装方式

在**首次启动前**确定选择。带 HA 的包默认随装。在安装材料目录的 Compose `.env` 中保存下表中的一个取值，后续启动沿用同样设置。没有 HA 镜像的包仅支持 `existing` 或 `skip`。原四镜像且不含该选项的安装继续沿用旧流程。

| 设置 | 安装人员的操作 |
| --- | --- |
| `HOME_HA_MODE=bundled` | 为 HA 预留 TCP 8123。首次仅映射 Docker 主机回环地址，按下文由持有人设置 HA。独立数据卷不随 Home 中枢升级。 |
| `HOME_HA_MODE=existing` | 使用原有 HA，确认中枢和管理员手机都能访问其局域网根地址。Home 不启动、升级、重建或备份该实例。 |
| `HOME_HA_MODE=skip` | 没有 HA 时仍可认领、建房间、查设备型号。以后可手动连接可用实例。 |

重新导入 Compose 不能把已安装家庭改成另一模式。若设置不一致，恢复首次选择再启动，不要删除状态卷。三种模式都不会给 HA 预置账号或把 HA 凭据写进安装包。

### 随装实例的交付与恢复

1. 在 Docker 主机打开 `http://127.0.0.1:8123`。无桌面主机可从可信电脑使用 SSH 本地端口转发，并保持监听在回环地址。**家庭持有人**自行完成 HA 的首次设置并确认能登录。未设置所有者时禁止开放随装实例。
2. 先确认 Linux 主机支持 [HA Container 的主机网络](https://www.home-assistant.io/installation/linux/)，8123 没有其他服务占用，防火墙只允许可信家庭网络访问。未隔离公网、访客网或已有其他 HA 占用此端口时请勿激活。在本机安装材料目录执行下方命令。激活会停止并重建随装容器，复用原数据。
3. 确认手机能够通过家庭地址打开同一台 HA，中枢也能访问该地址。用米家前再核对手机解析的 `homeassistant.local`。在 Home 的[设备中心](../docs/home.md#连接-home-assistant)连接并测试。仅监听端口可用时 HA 可能仍在启动，等到页面恢复且设备清单正常再配置。

```sh
docker compose -f compose.offline.yaml exec -T updater python -m deploy.updater.bundled_ha status
docker compose -f compose.offline.yaml exec -T updater python -m deploy.updater.bundled_ha activate
```

维护命令只在本机由 Docker 操作者执行。将上面命令的最后一项替换为下表所列操作。先确认没有同步进行 Home 升级，通知家人会短暂断开，并为副本预留完整一份卷空间。

| 操作 | 效果 |
| --- | --- |
| `status` | 查看运行、局域网激活、备份及安装包镜像是否变化。状态不代表账号、集成或硬件可用。 |
| `start` / `rebuild` | 启动或使用原卷重建随装容器。 |
| `backup` | 正常停止 HA，完整复制独立卷后重启，记录最近副本。原始数据和副本都包含家庭凭据，需要另行制作受保护的异机备份。 |
| `restore` | 从记录的副本和对应镜像复制到新卷，成功后把切换前的版本保留为下一次可恢复的副本。若恢复到首次设置阶段，须重新核实所有者和激活状态。 |
| `update` | 仅使用已验证的离线包中更高版本的 HA 镜像。在副本上启动并保留原镜像和卷。当前包没有更高版本时不可更新。不会自动拉取在线镜像。 |

卷、镜像和运行记录缺失或所有者不符时，保留所有原件，先查原因。备份与恢复不自动删除历史卷。更新后先检查 HA 日志、设备数量及实际控制，HA 的 HTTP 服务可能早于集成就绪。新版本升级、首次局域网激活、NAS 和实机断电恢复仍须按[兼容记录](../docs/ai/ha-compatibility.md)现场验收。

## 交付方制作材料

仅在可信打包机操作。使用已复核的候选版本和对应的四个基础镜像。随装包还需准备官方 HA 镜像。维护者须先遵循[签名清单流程](update-publishing.md)核对签名密钥、公钥和仓库。打包使用 Python 3.12 和项目 API 虚拟环境。私钥留在打包端的项目外私有文件中，禁止给客户、写入安装目录或进入镜像。

先按已核实的摘要准备目标平台镜像。中枢和影视墙的索引摘要来自已验签清单，升级服务摘要来自经过复核的构建记录，LibreTV 的固定摘要来自影视墙的 `io.smart-home.libretv` 标签。必须使用支持认领的中枢和标有 `io.smart-home.ha=v1` 的升级服务。随装示例使用 `ghcr.io/home-assistant/home-assistant`，默认摘要见 [bundled_ha.py](updater/bundled_ha.py)。可以通过 `--ha-digest` 传入已复核的同仓库新版本摘要。在项目根目录执行下列命令。使用新的输出目录。

```sh
apps/api/.venv/bin/python -m deploy.pack_offline \
  --release "$CANDIDATE" --private-key "$KEY" --public-key "$PUBLIC_KEY" \
  --updater-digest "$UPDATER_DIGEST" --ha-mode bundled --output workspace/home-offline
```

程序按摘要检查本机镜像，校验架构、业务角色及兼容标记。指定 `--ha-mode existing` 或 `--ha-mode skip` 会省去 HA 镜像。签名将本次全部镜像 ID、播放器引用与特定初始版本关联。程序按 ID [导出 Docker 镜像](https://docs.docker.com/reference/cli/docker/image/save/)，不导出客户卷或可变标签。生成的安装文件设置 [Compose 的拉取策略](https://docs.docker.com/reference/compose-file/services/#pull_policy) 为 `never`。新装只按核实的 ID 启动，缺失时不会转为联网拉取。客户侧 Docker 导入后必须能用原 ID 找到镜像，跨存储后端需要重新实测。

### 脱网演练

在具有临时项目和端口权限的本机执行。把以下三个变量指向本地测试镜像，预先缓存影视墙固定引用的 LibreTV。演练环境使用临时签名、本机回环映射和独立卷。升级服务禁用网络，测试拦截意外拉取。浏览器只为当次测试中枢固定证书公钥。该测试不能覆盖真实路由器、物理断电、手机信任或外部家电。

```sh
export UPGRADE_TEST_HUB UPGRADE_TEST_CINEMA UPGRADE_TEST_UPDATER
apps/api/.venv/bin/python -B tests/offline_smoke.py
apps/api/.venv/bin/python -B tests/offline_smoke.py --with-ha
apps/api/.venv/bin/python -B tests/bundled_ha_smoke.py
```

`--with-ha` 需要预先缓存固定的 HA 镜像。同一个新包进行三次全新安装，分别选择随装、已有或跳过。在回环端口和专用测试网桥核对新实例与复用实例，重建升级服务前后检查原设备注册表。`bundled_ha_smoke.py` 用独立临时卷检查所有者、冷备份、重建和恢复。两者均不开放主机网络。

原四镜像演练第一次用 Chrome 识别本地生成的卡片，第二次用新实例验证设备编号不同、旧卡拒绝及手工建号。两次均检查更换地址、重启、重新登录、房间持久化和无自动检查。另可指定 `UPGRADE_TEST_PREVIOUS_HUB` 为旧版中枢镜像并执行 `tests/upgrade_smoke.py --browser` 验证旧账号升级和故障回退。
