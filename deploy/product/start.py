"""Run a single product behind its own gateway. Tini forwards signals and reaps orphans."""

from contextlib import closing
import hashlib
from http.client import HTTPConnection, HTTPSConnection
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import signal
import socket
import ssl
import stat
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parent
NGINX = ["/usr/sbin/nginx", "-c", str(ROOT / "nginx.conf")]
APPS = {"home": "app.main:app", "wall": "app.fnos_main:app"}
TLS_CHECK_SECONDS = 60
WALL_BRIDGE = Path("/run/wall-bridge")

# Nginx checks the *external* port as well as the address, even on static assets.
# Use [.] instead of an escaped dot so the same expression survives nginx parsing.
OCTET = r"(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])"
PRIVATE_IPV4 = rf"(?:10[.]{OCTET}|172[.](?:1[6-9]|2[0-9]|3[01])|192[.]168)[.]{OCTET}[.]{OCTET}"


def auto_lan():
    if os.getenv("SMART_HOME_AUTO_LAN") != "1":
        return False
    if os.getenv("SMART_HOME_COMBINED") != "1" or os.getenv("SMART_HOME_BOX") != "1":
        raise ValueError("自动地址仅支持中枢和影视墙合装")
    if (os.getenv("SMART_HOME_LAN_IP") or os.getenv("FNOS_TLS_HOST")
            or os.getenv("SMART_HOME_HTTPS_PORT", "8443") != "8443"
            or os.getenv("CINEMA_LAN_PORT", "18622") != "18622"):
        raise ValueError("自动地址模式不能指定 IP 或自定义端口")
    return True


def cinema_listeners(directory, lan_host=None, wall_bridge=None):
    from init import valid_lan_host
    if lan_host is not None and not valid_lan_host(lan_host):
        raise ValueError("局域网名称无效")
    directory.mkdir(mode=0o700, exist_ok=True)
    host = lan_host.replace(".", r"\.") + ":" if lan_host else ""
    for port, listener, audience in ((18621, 8443, "manage"), (18622, 8444, "watch")):
        allowed = f"{PRIVATE_IPV4}:{port}"
        if host:
            allowed += f"|{host}{port}"
        listener_directive = ""
        allowed = f"{listener}:(?:{allowed})"
        if wall_bridge is not None:
            path = wall_bridge / f"{audience}.sock"
            recover_bridge(path)
            listener_directive = f"listen unix:{path};\n"
            allowed += "|:[a-z0-9.-]+"
        (directory / f"lan-{port}.conf").write_text(
            listener_directive + f'if ($wall_listener !~ "^(?:{allowed})$") {{ return 400; }}\n'
        )


def recover_bridge(path: Path):
    """After an unclean shutdown only unlink our stale Unix socket, never a live peer."""
    try:
        old = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(old.st_mode):
        raise RuntimeError("中枢通信路径被其他文件占用，请检查通信卷")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        try:
            probe.connect(str(path))
        except ConnectionRefusedError:
            if os.path.samestat(old, path.lstat()):
                path.unlink()
                return
    raise RuntimeError("中枢通信卷已被占用，不能同时启动两个中枢")


def private_ip(address):
    ip = IPv4Address(address or "")
    if not any(ip in IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("请填写盒子的家庭私网 IPv4 地址")
    return str(ip)


def lan_config(lan_host=None):
    box = os.getenv("SMART_HOME_BOX") == "1"
    address = os.getenv("SMART_HOME_LAN_IP")
    port = os.getenv("SMART_HOME_HTTPS_PORT", "8443")
    if not box and address is None and "SMART_HOME_HTTPS_PORT" not in os.environ:
        return ""
    # Only validated values may be inserted into a root-owned nginx configuration.
    if auto_lan():
        from init import valid_lan_host
        if not valid_lan_host(lan_host):
            raise ValueError("局域网名称无效")
        recover_bridge(Path("/run/bridge/home.sock"))
        return ((ROOT / "auto-lan.conf").read_text().replace("${PRIVATE_IPV4}", PRIVATE_IPV4)
                .replace("${LAN_HOST}", lan_host))
    ip = private_ip(address)
    if not (port.isascii() and port.isdigit() and len(port) <= 5 and not port.startswith("0") and int(port) <= 65535):
        raise ValueError("SMART_HOME_HTTPS_PORT 必须是 1 至 65535 的端口号")
    template = Path("/etc/nginx/lan/lan.conf.template").read_text()
    if box:
        from init import prepare_tls
        tls = Path("/tls")
        tls.chmod(0o700)
        prepare_tls(tls, Path("/certs"), tls, ip)
        template = (template.replace("/etc/nginx/tls/tls.crt", "/tls/server.crt")
                    .replace("/etc/nginx/tls/tls.key", "/tls/server.key"))
        if os.getenv("SMART_HOME_COMBINED") == "1":
            recover_bridge(Path("/run/bridge/home.sock"))
            template += "\ninclude /opt/product/bridge.conf;\n"
    return template.replace("${SMART_HOME_LAN_IP}", ip).replace("${SMART_HOME_HTTPS_PORT}", port)


def sync_certificate(product, lan_host):
    from init import _public_file, prepare_auto_tls, write
    tls = Path("/tls")
    tls.chmod(0o700)
    fingerprint = prepare_auto_tls(
        product, tls, Path("/certs"), tls if product == "home" else Path("/setup-data"), lan_host)
    if product == "home":
        # Only publish the public leaf for the unprivileged API. Keep the key
        # and any custom certificate bundle outside the API's readable paths.
        from cryptography import x509
        from cryptography.hazmat.primitives.serialization import Encoding
        leaf = x509.load_pem_x509_certificate((tls / "server.crt").read_bytes()).public_bytes(Encoding.DER)
        public = Path("/run/home-lan.der")
        if not public.is_file() or public.read_bytes() != leaf:
            write(public, leaf)
            public.chmod(0o644)
        pin = Path("/data/tls.sha256")
        contents = (fingerprint + "\n").encode("ascii")
        if not pin.exists() or pin.read_bytes() != contents:
            _public_file(pin, contents)
    return fingerprint


def wait_for_certificate(product, fingerprint):
    """A successful signal alone does not mean the new workers served the certificate."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.load_verify_locations(cafile="/tls/server.crt")
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    for port in ((8443,) if product == "home" else (8443, 8444)):
        for _ in range(10):
            time.sleep(0.1)
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.4) as raw:
                    with context.wrap_socket(raw) as stream:
                        served = hashlib.sha256(stream.getpeercert(binary_form=True)).digest().hex(":").upper()
                if served == fingerprint:
                    break
            except OSError:
                continue
        else:
            raise RuntimeError("证书尚未生效")


def refresh_certificate(product, nginx, loaded, lan_host=None):
    try:
        fingerprint = sync_certificate(product, lan_host)
        if fingerprint != loaded:
            subprocess.run([*NGINX, "-t", "-q"], check=True, timeout=5, stderr=subprocess.DEVNULL)
            nginx.send_signal(signal.SIGHUP)
            wait_for_certificate(product, fingerprint)
            print("HTTPS 证书 SHA-256 指纹", fingerprint, flush=True)
        return fingerprint
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
        print("HTTPS 证书同步未完成，请检查证书卷和系统时间，将自动重试。", file=sys.stderr, flush=True)
        return loaded


def connection_url(lan_host):
    return f"https://{lan_host}:8443/"


def terminal_qr(text):
    """Compact half-block QR for the installation log. The URL is public."""
    try:
        import qrcode
    except ImportError:
        return []
    qr = qrcode.QRCode(border=4)
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    lines = []
    for y in range(0, len(matrix), 2):
        top = matrix[y]
        bottom = matrix[y + 1] if y + 1 < len(matrix) else [False] * len(top)
        lines.append("".join(
            "█" if a and b else "▀" if a else "▄" if b else " " for a, b in zip(top, bottom)))
    return lines


def print_connection(lan_host):
    """First-install delivery: URL and QR without any password or token."""
    url = connection_url(lan_host)
    print("手机连接网址", url, flush=True)
    print("手机连上家庭 Wi-Fi 后扫描下方二维码。", flush=True)
    print("打开浏览器后，先核对 HTTPS 证书 SHA-256 指纹，再创建管理员或登录。", flush=True)
    for line in terminal_qr(url):
        print(line, flush=True)


def read_lan_host(directory) -> str | None:
    from init import valid_lan_host
    path = directory / "lan-host"
    if path.is_symlink():
        raise ValueError("局域网名称文件无效")
    try:
        host = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        # Older hubs share a certificate without publishing a LAN name.
        return None
    if not valid_lan_host(host):
        raise ValueError("局域网名称无效")
    return host


def probe(connection, path, *, headers=None):
    with closing(connection):
        connection.request("GET", path, headers=headers or {})
        if connection.getresponse().status != 200:
            raise SystemExit("服务尚未就绪")


def health(product):
    if product == "home":
        probe(HTTPConnection("127.0.0.1", 8080, timeout=2), "/")
        probe(HTTPConnection("127.0.0.1", 8080, timeout=2), "/api/health")
    else:
        # The public cinema routes intentionally do not expose /api/health.
        probe(HTTPConnection("127.0.0.1", 8000, timeout=2), "/api/health")
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        tls.check_hostname = False  # Customer certificates need not list loopback.
        tls.load_verify_locations(cafile="/tls/server.crt")
        tls.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        probe(HTTPSConnection("127.0.0.1", 8443, timeout=2, context=tls), "/setup",
              headers={"Host": "10.0.0.1:18621"} if auto_lan() else None)


def check_managed_data(product, gate=Path("/run/upgrade-gate")):
    """Only a first installation may create databases, settings keys or a new identity."""
    if os.getenv("SMART_HOME_UPDATES") != "1" or (gate / "initializing").is_file():
        return
    files = [Path(os.environ["SMART_HOME_DB"])]
    if product == "home":
        files.extend([Path("/tls/server.crt"), Path("/tls/server.key")])
    else:
        files.append(Path("/setup-data/settings.key"))
    if not all(p.is_file() and p.stat().st_size for p in files):
        raise SystemExit("原数据库、证书或密钥缺失。请恢复配套数据卷。")


def serve(product):
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGQUIT):
        signal.signal(sig, stop)

    if os.getenv("SMART_HOME_COMBINED") == "1" and os.getenv("SMART_HOME_BOX") != "1":
        raise SystemExit("组合安装需要启用盒子模式")
    automatic = auto_lan()
    check_managed_data(product)
    wall_bridge = WALL_BRIDGE if automatic and WALL_BRIDGE.is_dir() else None
    remote = None
    Path("/run/product-public.conf").write_text("")
    if product == "home" and wall_bridge is not None:
        from remote_runtime import RemoteRuntime
        remote = RemoteRuntime(ROOT / "public.conf", NGINX)
        remote.binding.unlink(missing_ok=True)
    lan_host = None
    if automatic and product == "home":
        from init import prepare_lan_host
        try:
            lan_host = prepare_lan_host(Path("/data"), Path("/tls"))
            # A discovery companion only needs this public name. Never share
            # the SQLite, private TLS or Docker volumes with the host listener.
            names = Path("/run/home-discovery")
            if names.is_dir():
                from init import write
                write(names / "lan-host", (lan_host + "\n").encode("ascii"))
                (names / "lan-host").chmod(0o644)
        except (ValueError, OSError):
            raise SystemExit("局域网名称文件无效，请检查中枢数据卷") from None
    if product == "wall":
        if os.getenv("SMART_HOME_BOX") == "1":
            if not automatic:
                private_ip(os.getenv("FNOS_TLS_HOST"))
            if not automatic and os.getenv("SMART_HOME_COMBINED") == "1" and not Path("/certs/server.crt").is_file():
                raise SystemExit("请先启动中枢并挂载中枢证书卷")
        subprocess.run([sys.executable, ROOT / "init_fnos.py"], check=True)
    if automatic:
        # If the issuer is still starting or the volume is temporarily unreadable,
        # keep the gateway closed. Never generate an independent wall identity.
        while not stopping:
            try:
                if product == "wall":
                    lan_host = read_lan_host(Path("/certs"))
                loaded = sync_certificate(product, lan_host)
                break
            except (ValueError, OSError):
                print("等待有效的局域网名称及 HTTPS 证书，请检查证书卷和系统时间。", file=sys.stderr, flush=True)
                for _ in range(25):
                    if stopping:
                        return 0
                    time.sleep(0.2)
        if stopping:
            return 0
        if product == "wall":
            cinema_listeners(Path("/run/smart-home"), lan_host, wall_bridge)
    Path("/run/product-lan.conf").write_text(lan_config(lan_host) if product == "home" else "")
    if os.getenv("SMART_HOME_BOX") == "1":
        print("HTTPS 证书 SHA-256 指纹", Path("/tls/tls.sha256" if product == "home"
                                              else "/setup-data/tls.sha256").read_text().strip(), flush=True)
    if automatic and product == "home":
        print("Home 手机端使用独立连接卡，可在本机中枢终端运行 python -m app.connect。", flush=True)
        print("浏览器入口若未启用局域网名称发现，请使用部署机 IPv4。", flush=True)
        if os.getenv("SMART_HOME_UPDATES") == "1":
            print("家庭连接卡只含地址。首位管理员还需要本机认领卡。", flush=True)
            print("命令：docker exec smart-home-managed-hub python /opt/product/start.py connection <部署机IPv4>", flush=True)
        else:
            print("命令：docker compose exec -T hub python /opt/product/start.py connection <部署机IPv4>", flush=True)
        print_connection(lan_host)
    subprocess.run([*NGINX, "-t", "-q"], check=True)
    search = None
    if product == "wall" and os.getenv("FNOS_COMPANION") == "1":
        import controller
        controller.prepare_cli()
        search = controller.Search()
    children = {}
    try:
        if stopping:
            return 0
        api_options = search.api_options() if search else {}
        environment = api_options.pop("env", os.environ.copy())
        if lan_host is not None:
            environment["SMART_HOME_LAN_HOST"] = lan_host
        else:
            environment.pop("SMART_HOME_LAN_HOST", None)
        environment["SMART_HOME_REMOTE_CAPABLE"] = "1" if remote else "0"
        children["api"] = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", APPS[product], "--host", "127.0.0.1", "--port", "8000",
             "--no-proxy-headers", "--no-access-log", "--timeout-graceful-shutdown", "5"],
            cwd="/srv", user=10001, group=10001, extra_groups=[], umask=0o077,
            env=environment,
            **api_options,
        )
        if search:
            search.api.close()
        children["nginx"] = subprocess.Popen(NGINX)
        next_check = time.monotonic() + TLS_CHECK_SECONDS
        next_remote = time.monotonic()
        while not stopping:
            for name, child in children.items():
                if child.poll() is not None:
                    print(f"{name} 意外退出，状态码 {child.returncode}", file=sys.stderr)
                    return 1
            if search:
                search.tick()
            if remote and time.monotonic() >= next_remote:
                remote.tick(children["nginx"])
                next_remote = time.monotonic() + 1
            if automatic and time.monotonic() >= next_check:
                loaded = refresh_certificate(product, children["nginx"], loaded, lan_host)
                next_check = time.monotonic() + TLS_CHECK_SECONDS
            time.sleep(0.2)
        return 0
    finally:
        if remote:
            remote.close()
        # Do not leave a healthy-looking gateway running after a backend failure.
        for name, child in children.items():
            child.send_signal(signal.SIGQUIT if name == "nginx" else signal.SIGTERM)
        deadline = time.monotonic() + 7
        if search:
            search.close()
        for child in children.values():
            try:
                child.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    product = (ROOT / "product").read_text().strip()
    if product not in APPS:
        raise SystemExit("无法识别产品镜像")
    if os.getenv("EXPECTED_PRODUCT", product) != product:
        raise SystemExit("镜像与所选产品不符，已停止初始化")
    if sys.argv[1:] == ["health"]:
        health(product)
    elif (product == "home" and auto_lan() and len(sys.argv) == 3
          and sys.argv[1] in {"connection", "connection-png"}):
        try:
            address = private_ip(sys.argv[2])
            fingerprint = Path("/data/tls.sha256").read_text().strip()
            if sys.argv[1] == "connection-png":
                import qrcode
                from qrcode.image.pure import PyPNGImage
                qrcode.make(connection_url(address), image_factory=PyPNGImage, box_size=6).save(sys.stdout.buffer)
            else:
                print("HTTPS 证书 SHA-256 指纹", fingerprint, flush=True)
                print_connection(address)
        except (OSError, ValueError):
            raise SystemExit("请确认中枢已启动，并填写部署机的私网 IPv4 地址") from None
    elif not sys.argv[1:]:
        raise SystemExit(serve(product))
    else:
        raise SystemExit("用法：start.py [health | connection <部署机IPv4> | connection-png <部署机IPv4>]")
