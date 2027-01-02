"""Print the first-login QR code from the Compose host and optionally save a PNG."""

import argparse
import ipaddress
import socket
import subprocess
from pathlib import Path


PRIVATE = tuple(ipaddress.ip_network(block) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def lan_ip(value: str | None) -> str:
    if value is None:
        # UDP connect selects a source address through the routing table without sending packets.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect(("192.0.2.1", 9))
            value = route.getsockname()[0]
    address = ipaddress.IPv4Address(value)
    if not any(address in network for network in PRIVATE):
        raise ValueError("请选择家庭路由器分配给部署机的私网 IPv4 地址")
    return str(address)


def main():
    parser = argparse.ArgumentParser(description="在执行 Docker Compose 的设备上生成首次连接二维码")
    parser.add_argument("--ip", help="多网卡或默认路由不可用时，指定手机所在家庭网络的部署机 IPv4")
    parser.add_argument("--png", type=Path, help="另存一张可交付给客户的 PNG 图片")
    args = parser.parse_args()
    try:
        address = lan_ip(args.ip)
        command = ["docker", "compose", "exec", "-T", "hub", "python", "/opt/product/start.py"]
        subprocess.run([*command, "connection", address], check=True, timeout=20)
        if args.png:
            contents = subprocess.check_output([*command, "connection-png", address], timeout=20)
            if not contents.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("中枢返回的二维码文件无效")
            with args.png.open("xb") as output:
                output.write(contents)
    except (OSError, ValueError, subprocess.SubprocessError):
        parser.exit(1, "无法生成连接卡。请在原 Compose 目录确认 hub 已启动，需要时使用 --ip 指定地址。\n")


if __name__ == "__main__":
    main()
