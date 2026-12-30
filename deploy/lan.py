"""管理可选的家庭 HTTPS 入口。只依赖 Python 3 标准库和本机 Docker Compose。"""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import time
from http.client import HTTPSConnection, HTTPException

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "workspace" / "lan"
CONFIG = HOME / "access.json"
BASE = ["docker", "compose", "-f", "compose.dev.yaml"]
LAN = [*BASE, "-f", "compose.lan.yaml"]


def settings(ip, port, directory):
    address = ipaddress.IPv4Address(ip)
    if str(address) != ip or not any(address in ipaddress.IPv4Network(block)
                                     for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("请使用服务主机的家庭内网 IPv4 地址")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("端口需要在 1 至 65535 之间")
    return {"SMART_HOME_LAN_IP": ip, "SMART_HOME_HTTPS_PORT": str(port),
            "SMART_HOME_TLS_DIR": str(directory / "server")}


def certificates(action, ip, directory, *, image="smart-home-api:local"):
    # Run the project's pinned cryptography in a disposable, offline container.
    # This container does not mount room data or publish any ports.
    if directory.is_symlink():
        raise ValueError("请勿将证书目录设为符号链接")
    if action == "init":
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    user = ["--user", f"{os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else []
    mount = f"type=bind,source={directory},target=/tls" + (",readonly" if action == "check" else "")
    result = subprocess.run(
        ["docker", "run", "--pull=never", "--network", "none", "--rm", "-i", *user, "--mount", mount,
         "--entrypoint", "python", image, "-", action, ip, "/tls"],
        cwd=ROOT, input=Path(__file__).with_name("lan_cert.py").read_bytes(),
    )
    if result.returncode:
        raise ValueError("证书操作未完成。请确认已构建本项目 API 镜像，Docker 可挂载证书目录，且文件权限正确。")


def check_service(ip, port, directory, *, wait=False):
    context = ssl.create_default_context(cafile=str(directory / "ca.crt"))
    leaf = ssl.PEM_cert_to_DER_cert((directory / "server" / "tls.crt").read_text(encoding="ascii"))
    deadline = time.monotonic() + (12 if wait else 0)
    while True:
        client = HTTPSConnection(ip, port, timeout=4, context=context)
        try:
            client.connect()
            if client.sock.getpeercert(binary_form=True) != leaf:
                raise ValueError("服务仍在使用另一张证书，请重新执行 enable")
            client.request("GET", "/api/health")
            response = client.getresponse()
            if response.status != 200 or json.load(response).get("status") != "ok":
                raise ValueError("HTTPS 服务未返回正常的 API 健康状态")
            return
        except (ConnectionError, TimeoutError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.3)
        finally:
            client.close()


def restore_local():
    # Recovery must work even if a certificate or saved settings were lost.
    subprocess.run([*BASE, "up", "-d", "--wait", "--force-recreate"], cwd=ROOT, check=True)
    print("已恢复默认本机访问。")


def enable(ip, port, directory):
    env = {**os.environ, **settings(ip, port, directory)}
    # Reject a stale DHCP address before recreating a working deployment.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((ip, 0))
    try:
        subprocess.run([*LAN, "up", "-d", "--wait", "--force-recreate"], cwd=ROOT, env=env, check=True)
        check_service(ip, port, directory, wait=True)
    except (OSError, HTTPException, ValueError, subprocess.CalledProcessError):
        # A port conflict can leave Web stopped after API recreation.
        print("未能启用家庭 HTTPS，正在恢复本机入口。")
        restore_local()
        raise


def run():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    for name, help_text in (("init", "生成本地证书与访问配置"), ("renew", "使用原根证书续签或更换地址")):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("ip", nargs="?" if name == "renew" else None, help="服务主机的家庭内网 IPv4 地址")
        cmd.add_argument("--port", type=int, help="HTTPS 端口，初始化默认 8443，续签沿用原端口")
    sub.add_parser("enable", help="启用家庭 HTTPS 入口并检查连接")
    sub.add_parser("check", help="检查证书和 HTTPS 服务")
    sub.add_parser("disable", help="仅保留本机访问，保留账号、房间和证书")
    args = cli.parse_args()

    if args.action == "disable":
        restore_local()
        return

    if args.action != "init" and not CONFIG.is_file():
        raise ValueError("请先运行 python3 deploy/lan.py init 地址")
    saved = {"port": 8443} if args.action == "init" else json.loads(CONFIG.read_text(encoding="utf-8"))
    if args.action in ("init", "renew"):
        ip = args.ip or saved["ip"]
        port = args.port if args.port is not None else saved["port"]
        settings(ip, port, HOME)
        certificates(args.action, ip, HOME)
        CONFIG.write_text(json.dumps({"ip": ip, "port": port}) + "\n", encoding="utf-8")
        print("请仅将 workspace/lan/ca.crt 传到需要访问的设备。核对指纹后安装并信任。")
        print("配置已保存，尚未应用。执行 python3 deploy/lan.py enable 使配置生效。")
        return

    ip, port = saved["ip"], saved["port"]
    settings(ip, port, HOME)
    certificates("check", ip, HOME)
    if args.action == "enable":
        enable(ip, port, HOME)
    else:
        check_service(ip, port, HOME)
    print("证书、主机地址和 API 校验通过。请在家庭 Wi-Fi 内打开", f"https://{ip}" + ("" if port == 443 else f":{port}"))


if __name__ == "__main__":
    try:
        run()
    except (OSError, HTTPException, KeyError, ValueError, TypeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"操作失败，请核对服务主机地址、证书和 Docker 状态。{error}\n"
                         "如需恢复本机访问，运行 python3 deploy/lan.py disable。") from None
