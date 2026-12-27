# 115 和夸克的部署说明

[家庭用户扫码操作](README.md#115-和夸克快捷连接)只需浏览器和网盘账号。这里说明发布者要预先准备的条件。三种网盘独立启用，百度请见[独立服务说明](baidu-broker.md)。

| 网盘 | 部署方准备什么 | 续期由谁处理 |
| --- | --- | --- |
| 115 | 已获准使用设备码流程的公开数字 App ID | 内置 OpenList 的 115 Open 驱动 |
| 夸克本机登录 | 获准的自管 NAS、内置 OpenList。无需自行申请 App ID 或提供 Cookie | 普通 Quark 驱动保留会话更新，失效后需要本人重新扫码 |
| 夸克合作授权 | 书面许可、安全合规评估、受控 NAS、支持设备授权的合作服务和匹配的 QuarkOpen 应用 | 家庭 API 调用配置的 HTTPS 令牌端点 |
| 百度 | 授权服务域名，密钥留在发行方服务器 | 独立的百度授权服务 |

## 115

1. 在 [115 开放平台](https://open.115.com/)确认应用获准使用设备码、目录读取、视频访问及对应分发方式。请遵守[驱动文档](https://doc.oplist.org/guide/drivers/115_open)中的账号和使用限制，不向公网分发视频。
2. 在**制包机**设置环境变量 `CINEMA_115_APP_ID` 为应用的数字 ID，再从仓库根目录运行以下命令。使用自己的真实值，不能放入 App Secret。家庭安装包只预置公开 ID。可同时设置 `CINEMA_BAIDU_PUBLIC_ORIGIN`。

```sh
sh deploy/package.sh linux/arm64 ./cinema-arm64
```

3. 从源码部署时，可在 `deploy/.env` 中设置同名变量，再运行 `sh deploy/install.sh --build`。已有兼容镜像时，在安装目录更新 `.env` 后执行 `docker compose -f compose.yaml up -d --pull never --wait`。没有 ID 时仍提供自备应用及已有挂载。
4. 在「影院设置 → 网盘直放」选 115，确认看到 115.com，扫码时核对应用名称。家庭主机通过 [115 的设备授权流程](https://github.com/OpenListTeam/115-sdk-go/blob/v0.2.6/auth.go)直接换取授权，无需公共中转。挂载成功后，影院从连接记录中移除令牌副本，交由 [115 Open 驱动](https://github.com/OpenListTeam/OpenList/blob/v4.2.10/drivers/115_open/driver.go#L43-L87)管理。频繁重新授权可能挤掉原授权，优先使用「选择共享文件夹」。

## 夸克本机登录

自托管安装模板默认允许管理员主动选择本机登录。参考 [qrypt](https://github.com/yinzhenyu-su/qrypt/blob/a6583dd506043ef9c6168f9c9a4e2d3f0868042e/docs/for-user/quark-login.md) 的交互与会话核验。二维码由家庭 API 生成，主机通过 HTTPS 直接联系夸克，确认能读取目录后才交给内置 OpenList 的 [Quark 驱动](https://github.com/OpenListTeam/OpenList/blob/v4.2.10/drivers/quark_uc/meta.go)。不安装 qrypt、FUSE 或第三方授权服务。使用网页登录协议的公开客户端标识，不提供独立应用权限或长期刷新令牌。

请对照[夸克网盘服务协议第四部分第 4（1）项](https://terms.alicdn.com/legal-agreement/terms/c_platform_service_agreement/20260130142844546/20260130142844546.html)确认适用许可和必要评估。网页确认仅用于本人授权。未取得相应许可的部署请关闭该入口，使用已有的合规连接。公开发行及分发权限需另行确认。

- 内置 OpenList 持有可访问账号的会话。影院只保存加密的账号标识、挂载位置、校验标记及发布后的专用只读连接。停止共享后若要彻底解绑，需撤销夸克端的登录设备，清理 OpenList 中对应的专用账号和挂载。
- 只在确认新登录且账号匹配时更新原挂载。选择已有连接不会重写登录凭据。切换网盘账号使用独立的挂载，不能接管上一账号的读者。旧挂载被删除后，新扫码会使用新路径，需再次共享。
- 将 `CINEMA_QUARK_LOCAL=0` 写入安装目录的 `.env`，用原 Compose 项目重建 API 即可关闭本机登录。已设置 `CINEMA_QUARK_CONFIG_FILE` 的部署只尝试合作授权。配置失效时不会改走本机登录。

## 夸克私有接入条件

**没有可直接用于公共安装包的夸克授权地址。** 未核实到面向该影院公开的设备码端点。此仓库提供可配置的协议适配器，未提供夸克授权服务器。按[夸克网盘服务协议](https://terms.alicdn.com/legal-agreement/terms/b_end_product_protocol/20230516173016165/20230516173016165.html)确认事先取得明确书面许可、完成必要评估，并核实应用、私有设备、目录读取、下载及播放均在授权范围内。缺少这些条件时，保留默认配置，连接有权使用的现有挂载。

下列配置仅适用于**由获授权方掌控的 NAS**。合作服务必须能签发该应用在 [QuarkOpen 驱动](https://github.com/OpenListTeam/OpenList/blob/v4.2.10/drivers/quark_open/meta.go)中可用的访问和刷新令牌。通用登录服务、网页 Cookie、夸克 TV 登录或其他产品的应用信息不适用。不要把签名密钥下发给其他家庭。OpenList 会保存签名密钥和访问令牌，具有其管理权限或数据卷访问权限的人可以读取它们。

### 私有配置文件

在部署目录内创建 `broker-secrets/quark-private.json`。由合作方提供下列字段，写为一个 UTF-8 JSON 对象，最大 16 KiB。无需将配置粘贴到网页。示例域名、其他产品的回调地址和第三方公共中转地址都无法替代真实合作服务。

| 字段 | 要求 |
| --- | --- |
| `device_endpoint` | 设备授权端点，HTTPS 443，完整路径，无参数或片段 |
| `token_endpoint` | 令牌交换与续期端点，与设备端点同源 |
| `verification_origin` | 许可的手机验证页面 HTTPS 源，可与授权服务不同，不能含路径或参数 |
| `client_id` | 与 QuarkOpen 应用 AppID 相同的客户标识 |
| `sign_key` | 该应用的驱动签名密钥，只提供给内置 OpenList |
| `scope` | 获准的最小读取权限，按合作服务约定用空格分隔 |
| `client_secret` | 可选。仅用于采用 HTTP Basic 的机密 OAuth 客户端 |

授权适配器执行 [RFC 8628 设备授权](https://www.rfc-editor.org/rfc/rfc8628.html#section-3)。设备端点返回 `device_code`、`user_code`、`verification_uri` 和 `expires_in`，可选 `verification_uri_complete` 与 `interval`。基本验证页不含参数。完整验证页仅用于本地生成二维码，两者均须匹配预设验证源。令牌端点接受设备码和刷新令牌两种表单授权，返回 Bearer 访问令牌，首次须同时返回刷新令牌。如返回 scope，必须匹配配置。公共客户端以表单发送 client_id，机密客户端使用 [client_secret_basic](https://www.rfc-editor.org/rfc/rfc6749.html#section-2.3.1)。HTTP 响应必须为 JSON，禁止重定向。

### 启动和维护

在源码目录先构建镜像，然后使用私有覆盖模板。配置文件须能被容器内 UID 10001 读取，并限制其他本机账号访问。遵循[安装目录和挂载要求](README.md#从离线包安装)，不要把私有文件或本模板加入公共离线包。

```sh
sh deploy/package.sh --build
docker compose -f deploy/compose.yaml -f deploy/quark-private.yaml up -d --pull never --wait
```

- 更新配置后使用同一套模板重建 API 容器。缺少配置或格式无效时快捷入口关闭。入口可见仅说明配置可读取，发布前还要核对实号扫码、应用名、授权范围和续期。
- 内置 QuarkOpen 用随机本地引用请求 `/internal/quark/refresh`，真实刷新令牌由家庭 API 加密保存。禁止暴露内部接口或记录查询串。保留 OpenList 默认关闭容器日志的设置。只有家庭 NAS 及获准的授权服务处理网盘凭据。
- 回退时去掉私有覆盖模板并重建 API 容器。保留数据库、`setup-data/settings.key` 和 OpenList 数据卷。去掉模板后旧挂载将不能自动续期。更换授权端点、应用或授权范围后需重新授权。

## 验收清单

- 全新安装只自动初始化一次。已有管理员需原账号验证，原存储不变。使用授权前、确认共享前，家庭入口都不应显示新目录。
- 模拟拒绝、过期、挂载延迟和重启。恢复时应核对原挂载、驱动和私有标识。手动删除已确认的挂载后需要重新授权。
- 共享一个中文目录，在家庭入口确认同级目录不可见，测试视频播放、跳播和同账号重连。使用合作授权时还需验证令牌自动轮换。已开始的播放不会因撤下共享立即断开。
- 撤销账号时，先停止共享，再在服务方撤销授权并清理不用的挂载及读者。影院和备份中仍可能保留旧的加密连接记录。
