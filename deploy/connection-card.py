"""Export a local browser URL or an address-independent Home identity card."""

import argparse
import ipaddress
import re
import socket
import sys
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


def output(*args):
    return subprocess.check_output(["docker", *args], timeout=20).decode("ascii").strip()


def save_png(args, command):
    if not args.png:
        return
    contents = subprocess.check_output(command, timeout=20)
    if not contents.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("中枢返回的二维码文件无效")
    with args.png.open("xb") as stream:
        stream.write(contents)


def enable_discovery(container, host, interface):
    """Install once on the Linux host. Never grant access to a data volume or Docker."""
    if not sys.platform.startswith("linux"):
        raise ValueError("请在 Linux 盒子或 NAS 宿主机上开启局域网发现")
    if not re.fullmatch(r"smart-home-[0-9a-f]{8}\.local", host):
        raise ValueError("中枢名称格式不正确")
    if interface and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,14}", interface):
        raise ValueError("家庭网卡名称无效")
    if interface and interface not in {name for _, name in socket.if_nameindex()}:
        raise ValueError("请在宿主机上指定实际存在的家庭网卡")
    image = output("inspect", "--type", "container", "--format", "{{.Image}}", container)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("无法确认正在运行的中枢镜像")
    name = host.split(".")[0] + "-discovery"
    if output("ps", "-aq", "--filter", "name=^/" + name + "$"):
        raise ValueError(f"已存在 {name}，请检查其状态。原容器保持不变。")
    subprocess.run([
        "docker", "run", "--detach", "--restart=unless-stopped", "--pull=never", "--name", name,
        "--user", "10001:10001", "--read-only", "--no-healthcheck", "--cap-drop=ALL",
        "--network=host", "--security-opt=no-new-privileges", "--entrypoint", "python", image,
        "/opt/product/mdns.py", "--host", host, *(["--interface", interface] if interface else []),
    ], timeout=25, check=True)
    print(f"已启动 {name}。请在同一家庭 Wi-Fi 下用 Home 测试换址重连。")


def phone(args):
    container = args.container or output("compose", "ps", "-q", "hub")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", container):
        raise ValueError("请指定一台已启动的 Home 中枢容器")
    command = ["docker", "exec", "--user", "10001:10001", container, "python", "-m", "app.connect"]
    subprocess.run(command, check=True, timeout=20)
    save_png(args, [*command, "--png"])
    if args.enable_discovery:
        enable_discovery(container, output(*command[1:], "--host"), args.interface)


def main():
    parser = argparse.ArgumentParser(description="在可信安装端生成家庭连接卡")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ip", help="生成普通浏览器二维码时指定当前家庭网卡的 IPv4")
    mode.add_argument("--phone", action="store_true", help="生成不含 IP 的 Home 手机连接卡")
    parser.add_argument("--container", help="指定中枢，例如 smart-home-managed-hub，默认使用 Compose 的 hub")
    parser.add_argument("--enable-discovery", action="store_true", help="另在 Linux 宿主机安装本地发现服务")
    parser.add_argument("--interface", help="限制本地发现只在指定的 Linux 家庭网卡上运行")
    parser.add_argument("--png", type=Path, help="另存一张可交付给客户的 PNG 图片")
    args = parser.parse_args()
    if not args.phone and (args.container or args.enable_discovery or args.interface):
        parser.error("指定容器或安装发现服务时请使用 --phone")
    if args.interface and not args.enable_discovery:
        parser.error("--interface 需要 --enable-discovery")
    try:
        if args.phone:
            phone(args)
        else:
            address = lan_ip(args.ip)
            command = ["docker", "compose", "exec", "-T", "hub", "python", "/opt/product/start.py"]
            subprocess.run([*command, "connection", address], check=True, timeout=20)
            save_png(args, [*command, "connection-png", address])
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    except FileExistsError:
        parser.exit(1, "目标文件已存在，请换一个文件名。原文件保持不变。\n")
    except (OSError, subprocess.SubprocessError):
        parser.exit(1, "无法完成连接卡操作。请检查镜像版本、中枢状态和本机 Docker 权限。\n")


if __name__ == "__main__":
    main()
