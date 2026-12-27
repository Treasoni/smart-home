# 给安装包发布者的百度统一授权指南

家庭用户只需看[网盘直放](README.md#百度网盘快捷连接)。此服务让多个家庭使用同一个获批应用。仓库不附带公共服务地址、百度应用或密钥。没有配置时，原有自备应用、已有挂载、WebDAV 连接仍可用。

## 上线前准备

- 在[百度网盘开放平台](https://pan.baidu.com/union/console/applist)为产品申请应用。核实应用获准用于设备授权、多人使用、网盘目录读取和官方文件播放，检查配额、发布条件与实际账号限制。不要使用其他产品的应用或令牌。
- 准备独立的授权域名、受信任的 TLS 证书与反向代理。只发布独立授权服务。家庭 NAS、管理页、OpenList 和内部接口都留在私网。
- 运营方在换取、续期时能看到用户的访问令牌和刷新令牌。向用户提供运营主体、权限用途、保留期限、撤销和联系说明。服务代码只向百度请求授权，不代理网盘目录和影片。目录选择限制影院读者可见范围，百度应用本身的权限以用户确认页为准。

## 运行独立服务

以下命令在仓库根目录执行，使用 Docker Compose v2。先构建 API 镜像并生成只属于这套服务的封装密钥。密钥丢失会导致已接入家庭需要重新扫码。

```sh
docker build -t smart-home-setup-api:0.7.0 apps/api
umask 077
mkdir -p deploy/broker-secrets
test -s deploy/broker-secrets/grant-key || docker run --rm --network none smart-home-setup-api:0.7.0 \
  python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())' > deploy/broker-secrets/grant-key
```

通过密码管理器或受保护的编辑器，把 API Key 和 Secret Key 分别写进 `deploy/broker-secrets/client-id`、`deploy/broker-secrets/client-secret`。三个文件各一行，不能放进镜像、安装包、前端或版本库。确保容器内 UID 10001 有只读权限。普通 Linux Docker 可用以下命令设置权限和运行，启用用户映射时按宿主实际 UID 调整。

```sh
sudo chown 10001:10001 deploy/broker-secrets/{client-id,client-secret,grant-key}
sudo chmod 0400 deploy/broker-secrets/{client-id,client-secret,grant-key}
docker compose -p cinema-auth -f deploy/baidu-broker.yaml up -d --wait
curl -fsS http://127.0.0.1:18080/health
```

健康检查只确认配置可加载。服务默认只监听宿主回环地址。反代仅放行以下四条 JSON POST 路由，限制请求体 16 KiB，关闭缓存、请求体与令牌日志。固定 HTTPS，禁止跳转。由反代覆盖转发头，把 `BAIDU_PROXY_IP` 设成容器实际看到的可信代理 IP，避免把所有用户按同一 IP 限流。禁止信任任意来源。另在边缘限制请求速率、监控异常和百度配额。

- `/v1/baidu/start` 和 `/v1/baidu/poll` 发起和查询设备授权。二维码会话至多十分钟，成功后只能领取一次。
- `/v1/baidu/cancel` 主动结束本次扫码。
- `/v1/baidu/refresh` 根据家庭主机的随机凭据和加密授权续期，每次保存新的加密授权。

只运行一个进程、一个副本。待扫码状态、限流与短期防重放记录在内存中。重启会结束待确认会话。跨重启防重放依赖百度刷新令牌轮换。固定应用、域名和封装密钥，使用受控备份。服务不包含用户注册或付费鉴权，开放域名前应评估应用配额和滥用风险。

## 给家庭安装包预置地址

用已部署的 HTTPS 域名替换下方示例。打包脚本只把公开域名写入 Compose 默认值，再计算文件校验和。默认端口为 443，域名后不要加路径。按目标主机替换 CPU 架构。

```sh
CINEMA_BAIDU_PUBLIC_ORIGIN=https://auth.example.org sh deploy/package.sh linux/arm64 cinema-arm64
```

使用源码安装或给已有安装启用时，在安装目录的私有 `.env` 中设置 `CINEMA_BAIDU_BROKER=https://auth.example.org` 后重建 API 容器。切换域名不会把旧授权转发到新服务。需关闭快捷入口时，用 Compose 覆盖文件将 API 容器内的 `CINEMA_BAIDU_BROKER` 设为空串。旧挂载之后将无法自动续期。保留原数据卷和密钥即可恢复原配置。

单户私有部署也可用同一组 Compose 文件。在可信独占 Docker 网络中把 `CINEMA_BAIDU_BROKER` 设为 `http://baidu-broker:8000`，构建镜像、准备上述三个文件，再执行下列命令。以后也使用同一组文件管理该项目。这是内部服务名唯一允许的明文地址，不能发布给其他家庭使用。

```sh
sh deploy/package.sh --build
CINEMA_BAIDU_BROKER=http://baidu-broker:8000 docker compose -f deploy/compose.yaml -f deploy/baidu-broker.yaml up -d --wait
```

## 发布验收与撤销

1. 用全新安装扫码，检查手机上的真实应用名和权限，确认百度设备码、换取和续期均成功。核对新建账号和挂载仅各一份，原有管理员不会被改写。拒绝或超时后应能重新发起。
2. 在含中文名称的测试目录共享可公开的影片。用家庭入口确认只有该目录可见，测试播放、拖动进度、浏览器兼容和会员限制。授权与转存写权限独立。
3. 保留 NAS 数据卷与 `setup-data/settings.key`，重启各服务后恢复目录并复测自动续期。NAS 保留每次授权的加密连接，OpenList 保存访问令牌和本机随机引用。后者通过容器内 `/internal/baidu/refresh` 续期。禁止把该接口、查询字符串、API 端口或 OpenList 数据库公开。
4. 「停止共享」仅撤下家庭观看入口。要撤销百度权限，先在百度账号中解除授权，再移除不再需要的 OpenList 挂载和专用读者。旧加密连接仍留在 NAS 备份及数据库中，失效后请重新扫码。不要直接删除整套数据库或密钥。

协议参考 [百度设备授权 SDK](https://github.com/baidu-netdisk/mcp/blob/main/src/baidu-netdisk/openapi_client/api/auth_api.py)、[百度 OAuth 指南](https://openauth.baidu.com/doc/doc.html)和 [OpenList v4.2.10 百度驱动](https://github.com/OpenListTeam/OpenList/blob/v4.2.10/drivers/baidu_netdisk/util.go#L31-L60)。实际使用 HTTPS 表单 POST，发布前需用获批应用核对设备授权接口兼容性。
