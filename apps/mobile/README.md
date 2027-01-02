# Home 手机端的家庭连接

第三阶段 T-HOME-03A 内测。Android 与 iOS 共用中枢提供的 Home 页面。手机端负责读卡、寻找中枢和逐次核验身份，不改变系统证书信任。本轮只处理家庭网络中的本地控制，既有网页、PWA 和公网使用方式独立保留。普通浏览器书签不会自动获得手机端的换址能力。

## 试用

先看[手机入口与内测验收说明](../../docs/home-mobile-acceptance.md)，了解家庭应用、网页图标和主机上的开发预览各自能验证的内容。

**有离线内测包**　按[手机连接内测](../../deploy/phone-test.md)在空闲 Linux 主机启动。内测包使用独立数据，不会给现有中枢升级。手机要安装对应的轻量应用。开发预览的 `http://localhost`、Mac 家庭证书入口和已发布的 v1.5.0 镜像没有新连接卡。

**从源码搭建隔离中枢**　在测试主机上的仓库根目录运行以下命令。构建完成后可以断开外网。首次启动会占用 TCP 8443，发现服务在主机网络使用 UDP 5353。仅用于可信、独立的家庭内网。

```sh
docker build -f deploy/product/Dockerfile --target smart-home -t smart-home:phone-internal .
sh deploy/phone-test.sh
```

脚本把两张卡保存在 `deploy/home-cards/`。手机在家庭 Wi-Fi 上打开 Home，扫描 `connect.png`，也可读图或粘贴连接码。核对卡片来源及名称，再允许本地网络访问。新家庭持有人还要在认领页扫描私密的 `owner.html`，或输入其中的认领码。首次建号完成后，成员用自己的账号登录。请勿提交、同步或分发生成的私密文件。详见[两张卡怎样用](../../deploy/home-claim.md#两张卡怎样用)。

## 在新版托管盒子或 NAS 上启用

以下命令要求中枢运行本分支的合装镜像，启用自动局域网 HTTPS，使用安装专属的本地名称和证书，家庭网可直达 8443。先确认已有家庭的数据和 TLS 卷都保留。由安装者在 **Linux 宿主机** 上运行，按实际值替换容器名和家庭网卡名。旧版、证书尚未包含专属名称或证书过期时，拒绝生成手机连接卡。不要清空卷。

```sh
python3 deploy/connection-card.py --phone --container smart-home-managed-hub \
  --enable-discovery --interface eth0 --png home-connect.png
```

- `--enable-discovery` 只在首次安装且没有其他发现服务时用。省略 `--interface` 时自动选择家庭私网接口，多网卡主机请显式指定。脚本以中枢当前镜像启动只读非特权服务，仅传入公开名称，不挂载家庭数据、密钥或 Docker 套接字。请核对服务日志和同网手机实测。用输出的容器名执行 `docker stop <发现服务名>` 可单独停止发现。
- 已用本版本的发现服务时去掉上述两个参数，再换一个输出文件名即可导出连接卡。可在无宿主 Python 的 NAS 上直接运行 `docker exec --user 10001:10001 smart-home-managed-hub python -m app.connect`。管理员也能在已核验的家庭网入口打开「我的账号 → 手机连接」。登录前由安装者发卡。公网管理页不提供手机绑定材料。
- 盒子重启、搬家、切换本地 IP 或同密钥例行续证，无须重新制卡。若有意替换密钥或设备，先核实新卡来源，再从「中枢连接」忘记旧中枢并重新扫描。独立启动的发现服务绑定创建时的名称和镜像，名称或服务版本改变时由安装者停用原发现服务并用新版本重新启用。
- 保留旧版浏览器连接卡的生成方法。浏览器和 PWA 用网址访问，换 IP、证书信任等维护步骤见[手机和平板首次连接](../../docs/home.md#手机和平板首次连接)。

## 构建与验证

Android 9+。准备 JDK 17 以上、Android SDK Platform 37 和 Build Tools 36.0.0。可用 `JAVA_HOME`、`ANDROID_HOME`、`BUILD_TOOLS_VERSION` 指向本机安装。首次从 Maven Central 下载固定依赖并校验摘要。再次构建可加 `--offline`。输出目录含本机内测签名密钥，请只将 APK 交给测试人员，禁止将测试密钥用于发行。

```sh
python3 apps/mobile/android/build.py --test
adb install -r workspace/home-android/Home-internal.apk
```

iOS 17+。用包含 iOS 18 或更新 SDK 的 Xcode 打开 `apps/mobile/ios/Home.xcodeproj`，选择 Home 目标和开发签名团队，按需更换为团队的唯一 Bundle ID，再在 iPhone 或 iPad 运行。相机和本地网络权限在使用时申请。iOS 依赖 Bonjour 与专属名称解析。macOS 上可用 Swift 测试绑定逻辑和 WebKit 内容规则，参数依次为一张测试连接码、匹配与不匹配的 DER 证书文件。不要传入认领码或私钥。

```sh
xcrun swiftc -parse-as-library apps/mobile/ios/HomeIdentity.swift apps/mobile/ios/tests/LinkTest.swift -o /tmp/home-link-test
/tmp/home-link-test "$TEST_LINK" "$TEST_CERT_DER" "$OTHER_CERT_DER"
```

仓库根目录运行以下自动化测试。最后一条只创建隔离的 Docker 网络、临时容器和测试账号，不占用宿主端口。两台中枢交换地址后，测试确认发现报文、登录会话与连接卡保持正确，旧地址上的另一台中枢无法通过验证。

```sh
apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_phone_link.py
npm --prefix apps/web run test:e2e -- phone-connect.spec.ts native-home.spec.ts
python3 tests/phone_link_smoke.py --home smart-home:phone-internal
```

## 信任和重连

- 连接码格式为 `smarthome-lan://pair/v1/smart-home-xxxxxxxx.local/<公钥摘要>`，摘要是 P-256 公钥的 DER SubjectPublicKeyInfo 的 SHA-256 小写十六进制。安装端核对运行中的公开证书与指纹。首次扫码的可信来源很重要，请勿换成陌生人提供的卡。卡中没有 IP、账号、登录凭据或认领码。
- 发现服务发布 `_homehub._tcp.local.`、端口 8443、版本和私网 IPv4，换网卡或换地址后重发。广播只提供地址线索。客户端在传送登录数据前核对专属名称、证书有效性和卡片上的公钥。局域网内不扫网段。手机不会因为 DNS 应答、手填 IP 或持有连接卡就取得账号权限。
- Android 在 Wi-Fi 或有线网络上监听服务变化，必要时可用上次地址或手填私网 IPv4 试连。所有请求仍访问同一专属 HTTPS 来源。写请求通过只交给已核验主页面的消息端口发送一次，断线取消，不自动重试。iOS 通过 Bonjour、系统解析和 WebKit 的服务器信任检查访问同一来源。两个客户端都会在前台主动检查连接，应用回到前台或网络恢复后重新核验。
- 每台手机当前绑定一个家庭。既有会话到期或撤权后要重新登录。断线不排队控制指令，恢复后先看设备实际状态。浏览器添加到桌面、外部影视入口、远程切换和后台控制不属于本轮手机端能力。真实路由器、实体 Android、iPhone 和实体灯具按[换 IP 实测](../../deploy/phone-test.md#换-ip-实测)验收。
