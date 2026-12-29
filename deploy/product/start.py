"""Run a single product behind its own gateway. Tini forwards signals and reaps orphans."""

from contextlib import closing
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


def probe(connection, path):
    with closing(connection):
        connection.request("GET", path)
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
        probe(HTTPSConnection("127.0.0.1", 8443, timeout=2, context=tls), "/setup")


def serve(product):
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGQUIT):
        signal.signal(sig, stop)

    if os.getenv("SMART_HOME_COMBINED") == "1" and os.getenv("SMART_HOME_BOX") != "1":
        raise SystemExit("组合安装需要启用盒子模式")
    if product == "wall":
        if os.getenv("SMART_HOME_BOX") == "1":
            private_ip(os.getenv("FNOS_TLS_HOST"))
            if os.getenv("SMART_HOME_COMBINED") == "1" and not Path("/certs/server.crt").is_file():
                raise SystemExit("请先启动中枢并挂载中枢证书卷")
        subprocess.run([sys.executable, ROOT / "init_fnos.py"], check=True)
    Path("/run/product-lan.conf").write_text(lan_config() if product == "home" else "")
    if os.getenv("SMART_HOME_BOX") == "1":
        print("HTTPS 证书 SHA-256 指纹", Path("/tls/tls.sha256" if product == "home"
                                              else "/setup-data/tls.sha256").read_text().strip(), flush=True)
    subprocess.run([*NGINX, "-t", "-q"], check=True)
    children = {}
    try:
        if stopping:
            return 0
        children["api"] = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", APPS[product], "--host", "127.0.0.1", "--port", "8000",
             "--no-proxy-headers", "--no-access-log", "--timeout-graceful-shutdown", "5"],
            cwd="/srv", user=10001, group=10001, extra_groups=[], umask=0o077,
        )
        children["nginx"] = subprocess.Popen(NGINX)
        while not stopping:
            for name, child in children.items():
                if child.poll() is not None:
                    print(f"{name} 意外退出，状态码 {child.returncode}", file=sys.stderr)
                    return 1
            time.sleep(0.2)
        return 0
    finally:
        # Do not leave a healthy-looking gateway running after a backend failure.
        for name, child in children.items():
            child.send_signal(signal.SIGQUIT if name == "nginx" else signal.SIGTERM)
        deadline = time.monotonic() + 7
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
