# Home 手机连接内测

适合在独立的 Linux 盒子或 NAS 验证扫码、登录、离线和换 IP。请在可信的家庭网络内测试，不要在现用家庭主机上覆盖安装。此包不会导入其他中枢的账号、设备或房间。

## 准备

- 盒子或 NAS 需有 Docker Engine、本机 Docker Compose v2 或更高版本（支持 `up --wait`）、`sha256sum` 和空闲的 TCP 8443。运行 `uname -m`，`aarch64` 或 `arm64` 选 arm64，`x86_64` 选 amd64。
- 主机接家庭路由器，手机连同一主网络。使用单家庭网卡的测试主机。主机会在所有 IPv4 接口监听 8443。不要连接不受信任的网段、做公网端口转发或使用访客 Wi-Fi。自动发现需要局域网允许组播 UDP 5353 和设备互访。
- 先核对内测包来源和校验值。Android 9 或更高版本需可用的系统 WebView。把包里的 `Home-internal.apk` 单独传到测试手机安装。无需安装根证书或修改系统证书信任。iPhone 需要单独签名的 iOS 内测应用，本包不含 iPhone 安装文件。
- 解压到主机上当前用户的私有目录，避免放入 NAS 共享盘、同步目录或网页根目录。镜像和应用都已备齐时，安装和本地连接可以断开外网。

## 第一次启动

在解压目录打开终端，运行一次。

```sh
sh phone-test.sh
```

脚本会校验文件、导入本机镜像、启动独立中枢和局域网发现服务，在 `home-cards` 中产生两张卡。不会给现有中枢升级、重新发卡或开通公网。

1. 在可信屏幕上打开 **connect.png**，手机点桌面「Home → 扫描连接卡」，核对中枢后确认。按提示允许访问本地网络。也可以用「从图片读取」。请勿使用系统相机打开这张卡。
2. 首次创建管理员时，由持有人单独打开 **owner.html**，在 Home 的认领页扫描，或手输卡片上的认领码，设置账号和密码。这张卡只能使用一次，禁止发给其他成员。建号后妥善销毁。
3. 其他成员只需连接卡和管理员分配的个人账号。日常直接点原来的 Home 图标。主机和手机的系统时间要正确。会话过期时重新登录即可。

## 换 IP 实测

先确认原图标可登录。建立一个容易辨认的测试房间。若要测开灯，需另行连接已配好本地灯具的 Home Assistant，内测包不含 HA。

1. 断开路由器外网，关闭手机蜂窝数据，保留家庭 Wi-Fi。关闭再点开 Home，确认能看到刚才的房间。
2. 在路由器上给测试中枢换一个局域网 IP 并让新租约生效，确认旧地址不再属于它。也可将中枢和手机同时移到另一台允许组播的家庭路由器。等待网络恢复。
3. 仍从原图标打开，确认房间和账号不变。无须重扫、重新认领或安装证书。网络切换期间若点过开关，请先核实灯具状态，应用不会在重连后自动补发指令。
4. 如果提示身份不符，核对中枢、连接卡和系统时间。不要忽略安全警告或用陌生连接卡替换绑定。若有意更换了中枢密钥，在「中枢连接」中忘记旧中枢，再扫管理员提供的新卡。

找不到时先检查主机、发现服务、手机本地网络权限和 Wi-Fi 隔离。Android 可点「输入当前 IP」诊断，仍会核对已绑定的身份。手输成功只代表可直连，自动发现仍需单独通过。iOS 依赖 Bonjour 和本地名称解析。

## 查看、停止与再次启动

在原目录按需选用以下命令。停止会保留测试数据。不要追加 `-v`，也不要重复运行首装脚本。

```sh
docker compose -p home-phone-lab -f compose.phone-test.yaml ps
docker compose -p home-phone-lab -f compose.phone-test.yaml logs --tail 15 discovery
docker compose -p home-phone-lab -f compose.phone-test.yaml down
docker compose -p home-phone-lab -f compose.phone-test.yaml up -d --wait
```

若连接卡丢失，可让已登录的管理员在家庭网内打开「我的账号 → 手机连接」，或在主机重新导出连接卡。下方命令只在目标文件不存在时写入。

```sh
(umask 077 && set -C && docker compose -p home-phone-lab -f compose.phone-test.yaml exec -T --user 10001:10001 hub python -m app.connect --png > connect-copy.png)
```

若首位管理员还未创建且认领卡遗失，由持有人在主机核实设备后，用以下命令**补发**。旧认领码会立即失效。请勿用于重置已有账号。

```sh
(umask 077 && set -C && docker compose -p home-phone-lab -f compose.phone-test.yaml exec -T --user 10001:10001 hub python -m app.claim replace --html > new-owner.html)
```

本轮仅验证家庭网内的中枢与本地控制。普通浏览器、PWA、已有旧版安装的地址和证书行为保持原样。远程切换、影视播放和应用商店分发不在本次内测范围。
