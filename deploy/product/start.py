"""Run a single product behind its own gateway. Tini forwards signals and reaps orphans."""

from contextlib import closing
from http.client import HTTPConnection, HTTPSConnection
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import signal
import ssl
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parent
NGINX = ["/usr/sbin/nginx", "-c", str(ROOT / "nginx.conf")]
APPS = {"home": "app.main:app", "wall": "app.fnos_main:app"}


def lan_config():
    address = os.getenv("SMART_HOME_LAN_IP")
    port = os.getenv("SMART_HOME_HTTPS_PORT", "8443")
    if address is None and "SMART_HOME_HTTPS_PORT" not in os.environ:
        return ""
    # Only validated values may be inserted into a root-owned nginx configuration.
    ip = IPv4Address(address or "")
    if not any(ip in IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("SMART_HOME_LAN_IP 必须是家庭私网地址")
    if not (port.isascii() and port.isdigit() and len(port) <= 5 and not port.startswith("0") and int(port) <= 65535):
        raise ValueError("SMART_HOME_HTTPS_PORT 必须是 1 至 65535 的端口号")
    template = Path("/etc/nginx/lan/lan.conf.template").read_text()
    return template.replace("${SMART_HOME_LAN_IP}", str(ip)).replace("${SMART_HOME_HTTPS_PORT}", port)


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

    if product == "wall":
        subprocess.run([sys.executable, ROOT / "init_fnos.py"], check=True)
    Path("/run/product-lan.conf").write_text(lan_config() if product == "home" else "")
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
