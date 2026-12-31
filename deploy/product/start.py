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


def cinema_listeners(directory):
    directory.mkdir(mode=0o700, exist_ok=True)
    for port in (18621, 18622):
        (directory / f"lan-{port}.conf").write_text(
            f'if ($http_host !~ "^{PRIVATE_IPV4}:{port}$") {{ return 400; }}\n'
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


def lan_config():
    box = os.getenv("SMART_HOME_BOX") == "1"
    address = os.getenv("SMART_HOME_LAN_IP")
    port = os.getenv("SMART_HOME_HTTPS_PORT", "8443")
    if not box and address is None and "SMART_HOME_HTTPS_PORT" not in os.environ:
        return ""
    # Only validated values may be inserted into a root-owned nginx configuration.
    if auto_lan():
        recover_bridge(Path("/run/bridge/home.sock"))
        return (ROOT / "auto-lan.conf").read_text().replace("${PRIVATE_IPV4}", PRIVATE_IPV4)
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


def sync_certificate(product):
    from init import prepare_auto_tls
    tls = Path("/tls")
    tls.chmod(0o700)
    return prepare_auto_tls(product, tls, Path("/certs"), tls if product == "home" else Path("/setup-data"))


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


def refresh_certificate(product, nginx, loaded):
    try:
        fingerprint = sync_certificate(product)
        if fingerprint != loaded:
            subprocess.run([*NGINX, "-t", "-q"], check=True, timeout=5, stderr=subprocess.DEVNULL)
            nginx.send_signal(signal.SIGHUP)
            wait_for_certificate(product, fingerprint)
            print("HTTPS 证书 SHA-256 指纹", fingerprint, flush=True)
        return fingerprint
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
        print("HTTPS 证书同步未完成，请检查证书卷和系统时间，将自动重试。", file=sys.stderr, flush=True)
        return loaded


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
    if product == "wall":
        if os.getenv("SMART_HOME_BOX") == "1":
            if automatic:
                cinema_listeners(Path("/run/smart-home"))
            else:
                private_ip(os.getenv("FNOS_TLS_HOST"))
            if not automatic and os.getenv("SMART_HOME_COMBINED") == "1" and not Path("/certs/server.crt").is_file():
                raise SystemExit("请先启动中枢并挂载中枢证书卷")
        subprocess.run([sys.executable, ROOT / "init_fnos.py"], check=True)
    if automatic:
        # If the issuer is still starting or the volume is temporarily unreadable,
        # keep the gateway closed. Never generate an independent wall identity.
        while not stopping:
            try:
                loaded = sync_certificate(product)
                break
            except (ValueError, OSError):
                print("等待有效的 HTTPS 证书，请检查证书卷和系统时间。", file=sys.stderr, flush=True)
                for _ in range(25):
                    if stopping:
                        return 0
                    time.sleep(0.2)
        if stopping:
            return 0
    Path("/run/product-lan.conf").write_text(lan_config() if product == "home" else "")
    if os.getenv("SMART_HOME_BOX") == "1":
        print("HTTPS 证书 SHA-256 指纹", Path("/tls/tls.sha256" if product == "home"
                                              else "/setup-data/tls.sha256").read_text().strip(), flush=True)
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
        children["api"] = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", APPS[product], "--host", "127.0.0.1", "--port", "8000",
             "--no-proxy-headers", "--no-access-log", "--timeout-graceful-shutdown", "5"],
            cwd="/srv", user=10001, group=10001, extra_groups=[], umask=0o077,
            **(search.api_options() if search else {}),
        )
        if search:
            search.api.close()
        children["nginx"] = subprocess.Popen(NGINX)
        next_check = time.monotonic() + TLS_CHECK_SECONDS
        while not stopping:
            for name, child in children.items():
                if child.poll() is not None:
                    print(f"{name} 意外退出，状态码 {child.returncode}", file=sys.stderr)
                    return 1
            if search:
                search.tick()
            if automatic and time.monotonic() >= next_check:
                loaded = refresh_certificate(product, children["nginx"], loaded)
                next_check = time.monotonic() + TLS_CHECK_SECONDS
            time.sleep(0.2)
        return 0
    finally:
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
    elif not sys.argv[1:]:
        raise SystemExit(serve(product))
    else:
        raise SystemExit("用法：start.py [health]")
