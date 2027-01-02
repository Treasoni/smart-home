# 用 frp 和 Caddy 接入合装中枢

适用于本分支构建的中枢。家庭端的 frpc 由中枢启停。每套安装开通一次，管理员可以在「我的账号 → 手机连接」里选名字。首次注册仍在家庭 Wi-Fi 上完成。中枢、影视观看和设置共用 `https://名字.devices.example.com/`，登录后分别检查权限。

## 公网机

将示例中的 `example.com` 替换成自己的域名。以下模板假定公网机的 80、443 由这一套 Caddy 独占。共用网关时先合并配置，保留其他站点并安排回退。

如果设备直接使用 `https://名字.example.com/`，在首次初始化登记库之前按下表选定一列。两种方式的控制面都用 `provision.example.com`，隧道都用 `frps.example.com`。现有登记库会校验已保存的基域名。切换命名方式前做好迁移和旧二维码处理，切勿直接清空登记库。

| 配置项 | 设备使用独立子域 | 设备使用一级前缀 |
| --- | --- | --- |
| DNS 主机记录 | `*.devices`、`provision`、`frps` | `*`、`provision`、`frps` |
| frps 的 `subDomainHost` 和登记服务的 `BASE_DOMAIN` | `devices.example.com` | `example.com` |
| Caddy 的 `@known` 和 `@device` 中的设备通配项 | `*.devices.example.com` | `*.example.com` |

使用一级前缀时，先检查原有泛解析服务，保留其他业务需要的精确记录。根域 `@` 不需要指向中枢。原有业务名称应在开放申请前加入保留名单。按需证书检查发现同一个名字指向多个不同地址时会拒绝签发。

1. 在权威 DNS 设置三条 A 记录。主机记录分别为 `*.devices`、`provision`、`frps`，值均为这台服务器的公网 IPv4。逐一查询三个名称，泛解析用一个任意新前缀验证。现有主站与根泛解析可以继续使用原目标。核实三类名称都没有指向其他机器的 A 或 AAAA 记录。
2. 核对云安全组和主机防火墙的入站 TCP 80、443、7000，保留管理通道。登记服务 8000、HTTP 转发 8080、管理面板 7500 和 Caddy 管理端 2019 都只监听回环。先备份服务文件、配置及数据库，核实有无已连接的设备。已有 frpc 需适配新鉴权后才能重连。
3. 使用 [frp 0.73.0](https://github.com/fatedier/frp/releases/tag/v0.73.0) 和 [frps 模板](frps.toml.example)。公网机的 `subDomainHost` 要与登记服务的 `BASE_DOMAIN` 完全相同。使用独立随机面板密码和 32 字节的随机令牌，令牌采用 64 位十六进制。令牌只通过服务器受保护文件和每台中枢预配交付。内置 [frps 鉴权插件](https://gofrp.org/en/docs/features/common/server-plugin/) 还会校验该设备的独立凭据、代理类型与已绑定前缀。
4. 创建 frps 专用证书。客户端只信任预配中的证书并核对 `frps.example.com`。浏览器 HTTPS 证书由 Caddy 独立管理。以下命令仅适用于初次创建，已有文件时停止。更换隧道证书前需安排重新预配。

   ```bash
   (
     set -eu
     umask 077
     cd /opt/frps
     test ! -e frps.key && test ! -e frps.crt || exit 1
     openssl req -x509 -nodes -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
       -days 1095 -keyout frps.key -out frps.crt -subj /CN=frps.example.com \
       -addext subjectAltName=DNS:frps.example.com -addext extendedKeyUsage=serverAuth \
       -addext basicConstraints=critical,CA:FALSE
     chown frps:frps frps.key frps.crt frps.toml
     chmod 600 frps.key frps.crt frps.toml
     install -m 0644 frps.crt /opt/provision-api/frps.crt
     sudo -u frps frps verify -c /opt/frps/frps.toml
   )
   ```

5. 将 [main.py](main.py) 和 [schema.sql](schema.sql) 安装到 `/opt/provision-api`。环境为 Python 3.12、FastAPI、Pydantic 2 与 Uvicorn。服务使用独立用户 `provision`，数据库及预配环境文件权限为 0600。保留原设备与名称表，新增独立的设备授权表。旧演示行没有隧道授权。以下是 `provision-api.env` 的格式，令牌需与 frps 一致。文件每行一个键值对，使用未加引号的值。

   ```ini
   DB_PATH=/opt/provision-api/provision.db
   BASE_DOMAIN=devices.example.com
   FRPS_ADDR=frps.example.com
   FRPS_PORT=7000
   PUBLIC_IPV4=203.0.113.10
   COOLDOWN_DAYS=7
   FRP_TOKEN=REPLACE_WITH_RANDOM_TOKEN
   ```

6. 在上述目录以 `provision` 运行 `.venv/bin/python main.py init`。systemd 设置 `WorkingDirectory=/opt/provision-api`、`EnvironmentFile=/opt/provision-api/provision-api.env`、`User=provision`、`UMask=0077` 和 `Restart=on-failure`。启动命令如下。

   ```ini
   ExecStart=/opt/provision-api/.venv/bin/uvicorn main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
   ```

7. 先启动登记服务，再启动 frps。使用 [Caddyfile](Caddyfile) 和支持 [按需 HTTPS](https://caddyserver.com/docs/caddyfile/options#on-demand-tls) 的 Caddy 2。校验配置成功后再加载。签发前 `/tls/ask` 只放行登记服务和已命名的设备，设有 `PUBLIC_IPV4` 时还要确认 DNS 唯一指向该 IP。每次访问设备仍通过 `/_route` 核对授权，旧证书不会恢复失效路由。这两个接口和 frps 插件均只供本机服务使用。

## 预装和自装开通

1. 先备份登记库并升级服务端的 main.py、schema.sql 和 Caddy 路由。初始化会增建 activation_codes 表，保留原设备。核对登记服务能读取 FRP_TOKEN 和同目录的 frps.crt。校验并重载 Caddy 后，向控制域名的 /v1/devices/activate 发送带空 JSON 对象的 POST 应返回 422。未部署该路由时盒子会等待重试。
2. 在新中枢的 Compose 文件里给 hub 的 environment 增加 `SMART_HOME_PROVISION_URL: https://provision.example.com`，替换为实际控制域名。使用含本功能的合装镜像。未配置时仍可用旧的预配方式。现有 SSH 或 frp 配置优先，不会在升级后自动申请新设备。
3. 在公网机登记目录以 provision 用户执行以下命令。每次指定新的私有输出目录，数量为 1 至 1000。指定单台编号时省略 --count。仅在命令成功后使用生成的文件。

   ```sh
   .venv/bin/python main.py codes --kind factory --count 10 --output-dir factory-batch
   .venv/bin/python main.py codes box-100 --kind self --output-dir self-batch
   .venv/bin/python main.py status box-100
   ```

   文件名为设备编号，文件内容是该设备专用的一次性凭据。通过受控渠道分发。数据库仅保存激活码摘要。未使用的码持续有效，遗失时用 `.venv/bin/python main.py revoke box-100` 撤销，再用新编号签发。状态查询可能返回 pending、activated、bound、revoked 或 unknown，分别表示待兑换、已开通、已绑定、已撤销或编号不存在。

4. 预装时在每台新盒子自己的持久卷上执行以下命令。将输入文件替换为分配给这台盒子的 factory 文件，交付后按实际家庭地址生成局域网连接卡。

   ```sh
   docker compose run --rm --no-deps -T --user 10001:10001 --entrypoint python hub -m app.remote_access factory < box-file.txt
   docker compose up -d
   ```

   本分支新中枢写入出厂码后只在本地待命。家庭管理员须在家庭网络中打开「我的账号 → 手机连接」并选择「同意并登记本机」。旧版尚未完成兑换的预装记录也等待确认。已完成的登记和原有绑定继续使用。发布版 v1.5.0 会自动兑换，不能用该版验证自愿登记。

   自装时启动中枢后由家庭管理员在[手机连接](../../remote-access.md)输入 self 码。两种码分开发放。通用镜像、安装包和连接卡均不得包含凭据。记录编号与设备的对应关系，写入后清理分发副本，切勿克隆已写入的卷。凭据由持有者首次兑换，没有硬件防复制能力。重置丢失数据卷后应撤销原编号并重新开通。

5. 设备在首次请求前保存随机生成的两份凭据。超时和服务不可用时自动退避重试，最长约五分钟。重启后沿用同一请求，开通成功后删除本机待激活文件。开通只登记设备，绑定域名后才启用隧道。停用网址不释放激活码。撤销设备后原码和原设备都不能重新开通。

## 手工预配与停用

安装人员在部署中枢的主机上运行。将 `operations` 替换成自己已验证主机身份且有对应权限的 SSH 目标，`household-01` 替换成唯一安装编号。预配通过标准输入直接送入正确的中枢，不输出到屏幕、聊天或仓库。

```bash
set -o pipefail
ssh -T operations 'cd /opt/provision-api && sudo -n -u provision .venv/bin/python main.py issue household-01' \
  | docker compose exec -T --user 10001:10001 hub python -m app.remote_access provision
```

若传输中断，先撤销原编号，再用新编号预配。公网机不会保存可找回的明文领取码。服务器撤销命令如下。

```bash
ssh -T operations 'cd /opt/provision-api && sudo -n -u provision .venv/bin/python main.py revoke household-01'
```

用户在中枢页面停用只解除域名，运维撤销会禁用整台安装。新请求立即停止路由，已有长连接可能继续到关闭时。中枢每 30 秒同步，收到撤销结果后清理绑定并结束 frpc。已用名字不会分给另一个家庭，原设备重新使用同一名字默认冷却 7 天。每台设备 24 小时最多申请 5 个新名字。连续无效请求会暂时限流。

## 验收与回退

- 在公网机检查 `systemctl is-active provision-api frps caddy` 与 `ss -lntp`。匿名访问 `https://provision.example.com/v1/binding` 应返回 401，访问该域名的 `/docs` 与 `/_route` 应返回 404。未绑定的新设备名不应获签。排错顺序为权威 DNS、缓存、安全组及端口、证书、设备绑定、隧道。
- 在家庭 Wi-Fi 扫描局域网连接卡，创建首位管理员，绑定名字。改用移动网络扫描公网二维码，检查登录、观看和设置权限。断开后核对家庭入口，重连后核对原网址，改名或停用后复测旧地址。二维码只包含网址。
- 保留服务和 TLS 文件的受限备份。使用 SQLite 的 `.backup` 创建一致性备份，并对备份运行 `PRAGMA integrity_check`。回退时先恢复原 Caddy 入口以关闭新路由，再恢复原 frps 和登记服务配置并核对各端口。保留已产生的登记数据，避免用空库覆盖有效的设备记录。
