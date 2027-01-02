# 公网入口部署

本页适用于 OpenSSH 入口。按 frps 和设备登记服务部署时，使用 [frp 与 Caddy 部署说明](frp/README.md)。两套方式使用相同的中枢账号与影视墙入口。

公网机在同一网络命名空间运行 Caddy、OpenSSH 和域名登记服务，三者通过公网机的回环地址通信。家庭中枢主动连接 OpenSSH。Caddy 按已绑定域名查找对应安装的回环端口，把请求通过 SSH 隧道送往家庭中枢。影视墙沿用同一域名。部署前根据公网机现有的 HTTPS 和 SSH 配置核对端口、服务账户及权限。

## 公网机配置

1. 使用专供家庭入口的基域名。在下列配置中用 `homes.example.com` 表示它。把 `*.homes.example.com` 和 `connect.homes.example.com` 的 DNS 解析到公网机。给 `*.homes.example.com` 准备浏览器信任的证书、完整证书链和私钥，并安排续期后重新加载 Caddy。
2. 使用支持 `forward_auth` 的 Caddy 2 和 OpenSSH，启动前将配置合并入生产机现有配置并校验。Caddy 使用 `SMART_HOME_PUBLIC_DOMAIN=homes.example.com`、`SMART_HOME_CONTROL_HOST=connect.homes.example.com`、`SMART_HOME_TLS_CERT=/path/fullchain.pem` 和 `SMART_HOME_TLS_KEY=/path/privkey.pem`。如已有 HTTPS 网关，应核对 443 监听、续期流程，以及示例 Caddy 全局选项对现有站点的影响。所有配置使用同一个基域名。
3. 为 Python 3 登记服务准备仅服务账号可读写的状态目录。用服务管理器持久运行 `python3 deploy/remote/control.py --database /var/lib/smart-home-remote/registry.sqlite --domain homes.example.com serve`。服务监听 `127.0.0.1:17880`。备份登记库及仍在运行时产生的 SQLite WAL 或使用 SQLite 在线备份工具，恢复后核对绑定与已退休前缀。
4. 建立专用 SSH 账号 `smart-home-tunnel`。根据实际系统合并 `sshd.conf.example`，校验 `sshd -t` 及该帐号的有效配置后再重新加载服务。用管理员权限维护 `/etc/smart-home/authorized_keys`，使该帐号可读，只有管理员可写。给 Caddy、OpenSSH 和登记服务预留 `127.0.0.1:20000–29999`，防止其他本机进程占用这些端口。公网防火墙只需开放 HTTPS 与配置的 SSH 接入端口。

上线后，TLS 由公网机终止。经过回环端口的 HTTP 流量仅限公网机本地，跨网传输由 SSH 保护。登记库保存安装标识、SSH 公钥、凭据摘要、网关密钥和域名分配记录。HTTPS 服务会处理家庭的登录、家居和影视请求，应按生产访问要求保护该服务器及其日志。

## 给家庭安装签发配置

家庭端在本地生成 SSH 密钥，把 `ssh-ed25519` 公钥文件交给运维。设备私钥由家庭端保管。运维用服务账号调用登记脚本，选择独立的内部安装标识。

```bash
umask 077
python3 deploy/remote/control.py --database /var/lib/smart-home-remote/registry.sqlite \
  --domain homes.example.com provision household-01 --public-key household-01.pub \
  --ssh-host connect.homes.example.com --ssh-host-key /etc/ssh/ssh_host_ed25519_key.pub \
  > household-01.remote.json
```

预配文件包含 `control_url`、`control_token`、`gateway_token`、`ssh_host`、`ssh_port`、`ssh_user`、`ssh_host_public_key`、`tunnel_port`。确认 SSH 服务启用了上述 host 公钥对应的密钥。妥善交付预配文件，安装者导入对应家庭设备即可。该文件含有凭据，应限制读取并避免写入共享日志或聊天记录。

每次签发或撤销后，从同一登记库重新导出授权清单，由运维原子替换专用账号的授权文件。清单中每个公钥只能申请自己的回环端口。更新授权文件会影响下一次 SSH 认证。

```bash
python3 deploy/remote/control.py --database /var/lib/smart-home-remote/registry.sqlite \
  --domain homes.example.com authorized-keys
```

家庭管理员在中枢里绑定所选前缀后，外网可访问对应的 HTTPS 网址。先验证 `connect` 以外的未绑定域名返回 404、已绑定域名能进入登录页、重连后地址保持一致，再验证影视墙和真实手机访问。

## 停用某套安装

```bash
python3 deploy/remote/control.py --database /var/lib/smart-home-remote/registry.sqlite \
  --domain homes.example.com revoke household-01
```

撤销后，登记库立即停止为该安装发放新路由。重新导出并替换授权清单，阻止该公钥再次连接。如需立即关闭已有的 SSH/HTTP 连接，另行终止这套安装对应的 SSH 会话。旧域名前缀和分配过的回环端口继续保留在登记库中。保留旧前缀能避免历史二维码把访客引到另一个家庭。
