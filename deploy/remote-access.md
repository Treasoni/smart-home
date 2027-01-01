# 手机扫码与公网访问

首次连接在家庭网络完成。管理员绑定公网域名后，家里和外出都可以用同一个 HTTPS 网址。中枢、影视墙和影视墙设置共用这个网址，由中枢账号控制访问。

本页适用于包含扫码功能的合装镜像。使用 `v1.3.0` 的安装需由维护者提供包含此功能的两款镜像及配套配置。

## 首次连接

1. 在安装合装应用的主机上，从安装 Compose 的目录运行以下命令。脚本需要 Python 3.10 或以上，会按主机默认路由选择 IPv4，显示网址、终端二维码和证书指纹，也可导出 PNG。

   ```bash
   python3 deploy/connection-card.py --png smart-home-connect.png
   ```

   有多张网卡或手机和默认路由不在同一网段时，可以添加 `--ip 192.168.1.20`，换成家庭网络中的部署机地址。没有 Python 安装工具的 NAS 可以使用下方 Compose 命令。请把连接卡和指纹通过可信渠道交给客户。

   ```bash
   docker compose exec -T hub python /opt/product/start.py connection 192.168.1.20
   ```

2. 手机连上家庭 Wi-Fi，扫描打开中枢。首次访问按[合装版说明](../README.md#全新安装)核对 HTTPS 证书指纹，再在可信家庭网内创建平台的首位管理员。
3. 部署启用了[局域网名称发现](#局域网名称发现)时，也可以扫描中枢启动日志里的 `.local` 二维码。既有安装会保留当前证书，安装专属 `.local` 名称在下次自动续签时加入证书。续签前可继续使用 IPv4 连接卡和原指纹。

## 绑定公网域名

完成运维配置后，管理员打开「我的账号 → 手机连接」，在「公网访问」输入前缀，例如 `myhome`。等待状态显示「在线」后，保存公网网址或下载二维码。家人扫码后使用自己的账号登录。影视墙仍从中枢内打开，观看与设置沿用现有权限。

公网断开时，可以回到家庭 Wi-Fi，使用原连接卡。更换或停用域名后，旧网址和二维码失效。再次启用时请选择新的前缀。

## 安装人员开通公网接入

### frp 接入

已有 frps、设备登记服务与 Caddy 的部署按 [frp 部署说明](remote/frp/README.md)开通。每台中枢导入一份独立预配，随后由原有中枢管理员设置前缀。中枢镜像内置 frpc，设置页、二维码和家庭 Wi-Fi 入口与下方方式共用。导入前确认中枢镜像支持 frp。

### 已有 SSH 接入

1. 按[公网入口部署说明](remote/README.md)配置服务器、域名与 HTTPS。
2. 在中枢生成这套安装的 SSH 公钥，并将公钥文件交给维护者登记。私钥保存在中枢数据卷中。

   ```bash
   docker compose exec -T --user 10001:10001 hub python -m app.remote_access public-key > household.pub
   ```

3. 从可信渠道取得这套安装的预配文件，导入对应中枢。导入成功后转到中枢页面绑定域名。

   ```bash
   docker compose exec -T --user 10001:10001 hub python -m app.remote_access provision < household.remote.json
   ```

一键升级模式下，使用 `docker exec -i --user 10001:10001 <项目名>-hub ...` 对应上述导入命令。使用新版升级服务将中枢和影视墙升级到支持此功能的版本时，会添加两者的通信卷。首次添加时两款应用都会重建并沿用原数据卷。根目录 `compose.yaml` 也会创建此通信卷。

## 局域网名称发现

在支持主机网络的 Linux Docker 主机上，安装者可启用 mDNS。将环境变量设为实际使用的中枢镜像，再使用同一个 Compose 项目启动。

```bash
export SMART_HOME_DISCOVERY_IMAGE=smart-home:your-build
docker compose -f compose.yaml -f deploy/compose.discovery.yaml up -d
```

如果路由器隔离设备，或手机无法解析 `.local`，使用 IPv4 连接卡。绑定后的公网二维码在家中及外出均可扫描。
