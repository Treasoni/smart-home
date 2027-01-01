"""Mac host transport for the optional, address-aware household HTTPS entry.

Colima publishes Nginx on loopback only. This service relays encrypted bytes, never
terminates TLS, and does not accept bind addresses or commands from the browser.
"""
import argparse
import asyncio
import contextlib
import fcntl
import hashlib
import http.client
import json
import os
import re
import secrets
import signal
import socket
import ssl
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import lan

PORT = 8443
BRIDGE = 18443
LOCAL = 8080


@dataclass(frozen=True)
class Network:
    ip: str
    identity: str


def private_ip(value: str) -> str:
    return lan.settings(value, PORT, Path("."))["SMART_HOME_LAN_IP"]


def run(*args: str) -> str:
    return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=5).strip()


def network() -> Network | None:
    """Stay on the Mac Wi-Fi interface. Don't infer it from a VPN or Docker."""
    try:
        ip = private_ip(run("/usr/sbin/ipconfig", "getifaddr", "en0"))
        router = private_ip(run("/usr/sbin/ipconfig", "getoption", "en0", "router"))
        arp = run("/usr/sbin/arp", "-n", router)
        match = re.search(r"\bat ((?:[\da-fA-F]{1,2}:){5}[\da-fA-F]{1,2}) on en0\b", arp)
        if not match:
            return None
        gateway = bytes(int(part, 16) for part in match.group(1).split(":"))
        if not any(gateway) or gateway[0] & 1:
            return None
        # Wi-Fi access points within the home may have different BSSIDs.
        # No Wi-Fi name or router identifier goes into the public status file.
        return Network(ip, hashlib.sha256(b"home-router-v1\0" + gateway).hexdigest())
    except (ValueError, OSError, subprocess.SubprocessError):
        return None


def atomic(path: Path, data: bytes, mode: int = 0o600) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("使用真实的中控配置目录")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        output.write(data)
        temp = Path(output.name)
    try:
        temp.chmod(mode)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def publish(directory: Path, state: str, ip: str = "", challenge: str = "") -> None:
    path = directory / "mobile/status.json"
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("请检查连接状态目录")
    payload = json.dumps({"state": state, "ip": ip, "challenge": challenge}).encode()
    # A rename can briefly invalidate the guest's cached file handle. Only
    # replace it for real transitions. A healthy heartbeat just moves its mtime.
    if path.is_file() and path.read_bytes() == payload:
        os.utime(path, follow_symlinks=False)
    else:
        atomic(path, payload, 0o644)


def authority(ip: str) -> bytes:
    return f'if ($http_host != "{private_ip(ip)}:{PORT}") {{ return 400; }}\n'.encode()


def initialize(directory: Path) -> None:
    """Install the public-only directory before starting the Compose overlay."""
    if directory.is_symlink() or (directory / "server").is_symlink():
        raise ValueError("请检查证书目录")
    public = directory / "mobile"
    if public.is_symlink():
        raise ValueError("请检查公开目录")
    public.mkdir(mode=0o755, exist_ok=True)
    if set(p.name for p in public.iterdir()) - {"authority.inc", "status.json", "ca.crt"}:
        raise ValueError("公开目录中有意外文件")
    if set(p.name for p in (directory / "server").iterdir()) != {"tls.crt", "tls.key"}:
        raise ValueError("服务器证书目录中有意外文件")
    ca = (directory / "ca.crt").read_text(encoding="ascii")
    der = ssl.PEM_cert_to_DER_cert(ca)
    if ssl.DER_cert_to_PEM_cert(der).strip() != ca.strip():
        raise ValueError("家庭根文件应只包含公开证书")
    ssl.create_default_context(cadata=ca)
    public.chmod(0o755)
    atomic(public / "ca.crt", ca.encode("ascii"), 0o644)
    saved = json.loads((directory / "access.json").read_text())
    atomic(public / "authority.inc", authority(saved["ip"]), 0o644)
    publish(directory, "offline")


def approve_current(directory: Path, expected: str) -> None:
    """One-time installation step, explicitly pinned to the expected host."""
    current = network()
    if not current or current.ip != private_ip(expected):
        raise ValueError("当前网络与安装时不一致")
    atomic(directory / "home-network", current.identity.encode())


def granted(local_port: int, challenge: str) -> bool:
    connection = http.client.HTTPConnection("127.0.0.1", local_port, timeout=2)
    try:
        connection.request("GET", "/api/mobile-access/grant")
        reply = connection.getresponse()
        return reply.status == 200 and json.loads(reply.read(256)).get("grant") == challenge
    except (ValueError, AttributeError, OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


class Relay:
    """An address change closes the listener AND existing long-lived streams."""

    def __init__(self, bridge: int):
        self.bridge = bridge
        self.listener: asyncio.Server | None = None
        self.clients: set[asyncio.Task] = set()

    async def start(self, address: str) -> None:
        self.listener = await asyncio.start_server(self.accept, private_ip(address), PORT, family=socket.AF_INET)

    async def close(self) -> None:
        if self.listener:
            self.listener.close()
            self.listener = None
        tasks = list(self.clients)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def accept(self, reader, writer):
        try:
            private_ip(writer.get_extra_info("peername")[0])
        except (TypeError, ValueError):
            writer.close()
            return
        if not self.listener or len(self.clients) >= 128:
            writer.close()
            return
        task = asyncio.create_task(self.relay(reader, writer))
        self.clients.add(task)
        task.add_done_callback(self.clients.discard)

    async def relay(self, reader, writer):
        async def copy(source, target):
            while block := await source.read(65536):
                target.write(block)
                await target.drain()

        proxy = None
        pipes = []
        try:
            upstream, proxy = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", self.bridge), 4)
            pipes = [asyncio.create_task(copy(reader, proxy)), asyncio.create_task(copy(upstream, writer))]
            await asyncio.wait(pipes, return_when=asyncio.FIRST_COMPLETED)
        except (OSError, TimeoutError):
            pass
        finally:
            writer.close()
            if proxy:
                proxy.close()
            for pipe in pipes:
                pipe.cancel()
            await asyncio.gather(*pipes, return_exceptions=True)


class Gateway:
    def __init__(self, directory: Path, project: str, api_image: str,
                 bridge: int = BRIDGE, local_port: int = LOCAL):
        self.directory = directory
        self.project = project
        self.api_image = api_image
        self.local_port = local_port
        self.relay = Relay(bridge)
        self.active: Network | None = None
        self.pending: Network | None = None
        self.challenge = ""
        self.last_probe = 0.
        self.state = ""
        self.reload_needed = False
        self.renew_needed = False

    def status(self, state: str, ip: str = "", challenge: str = "") -> None:
        publish(self.directory, state, ip, challenge)
        self.state = state

    def trusted(self, net: Network) -> bool:
        try:
            return (self.directory / "home-network").read_text() == net.identity
        except FileNotFoundError:
            return False

    async def stop(self, reason: str):
        self.active = None
        self.pending = None
        await self.relay.close()
        self.status(reason)

    def configure(self, ip: str):
        saved = json.loads((self.directory / "access.json").read_text())
        new = {"ip": private_ip(ip), "port": PORT}
        if self.renew_needed or saved != new:
            self.reload_needed = True
            lan.certificates("renew", ip, self.directory, image=self.api_image)
            atomic(self.directory / "access.json", (json.dumps(new) + "\n").encode())
            self.renew_needed = False
        policy = self.directory / "mobile/authority.inc"
        if policy.read_bytes() != authority(ip):
            self.reload_needed = True
            atomic(policy, authority(ip), 0o644)
        if self.reload_needed:
            web = run("docker", "ps", "--filter", f"label=com.docker.compose.project={self.project}",
                      "--filter", "label=com.docker.compose.service=web", "--format", "{{.ID}}")
            if not re.fullmatch(r"[0-9a-f]{12,64}", web):
                raise ValueError("未找到本项目的唯一 Web 容器")
            run("docker", "exec", web, "nginx", "-t")
            run("docker", "exec", web, "nginx", "-s", "reload")
            self.reload_needed = False

    async def check(self, net: Network):
        await asyncio.to_thread(lan.check_service, net.ip, PORT, self.directory)
        if await asyncio.to_thread(network) != net:
            await self.stop("offline")
            return
        self.active = net
        self.last_probe = time.monotonic()
        self.status("ready", net.ip)

    async def tick(self):
        net = await asyncio.to_thread(network)
        if not net:
            await self.stop("offline")
            return
        if self.active == net and self.trusted(net):
            if time.monotonic() - self.last_probe >= 5:
                await self.check(net)
            return
        if self.active:
            await self.stop("offline")
        if not self.trusted(net):
            if net != self.pending:
                self.pending = net
                self.challenge = secrets.token_hex(16)
                self.status("confirm", net.ip, self.challenge)
                return
            if not await asyncio.to_thread(granted, self.local_port, self.challenge):
                self.status("confirm", net.ip, self.challenge)
                return
            if await asyncio.to_thread(network) != net:
                await self.stop("offline")
                return
            atomic(self.directory / "home-network", net.identity.encode())
        self.pending = None
        self.status("checking", net.ip)
        await asyncio.to_thread(self.configure, net.ip)
        if await asyncio.to_thread(network) != net:
            await self.stop("offline")
            return
        self.status("checking", net.ip)
        await self.relay.start(net.ip)
        # Wait for Nginx's new workers without publishing a speculative QR.
        for attempt in range(5):
            try:
                await self.check(net)
                return
            except (ValueError, OSError, http.client.HTTPException):
                if attempt == 4:
                    raise
                await asyncio.sleep(.35)

    async def serve(self, end: asyncio.Event):
        try:
            while not end.is_set():
                try:
                    await self.tick()
                except (ValueError, OSError, subprocess.SubprocessError, http.client.HTTPException) as error:
                    # A stale Nginx worker can survive a crash between a file replacement and reload.
                    self.renew_needed = isinstance(error, ssl.SSLCertVerificationError)
                    self.reload_needed = True
                    await self.stop("error")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(end.wait(), 8 if self.state == "error" else 2)
        finally:
            await self.stop("stopped")


async def serve(args):
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", args.api_image):
        raise ValueError("请指定本次安装的 API 镜像摘要")
    gateway = Gateway(args.directory, args.project, args.api_image)
    quit_event = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, quit_event.set)
    await gateway.serve(quit_event)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "serve"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--project", default="smart-home")
    parser.add_argument("--api-image", default="")
    parser.add_argument("--trust-current", help="安装时已确认的本机 Wi-Fi 地址")
    args = parser.parse_args()
    os.umask(0o077)
    with (args.directory / "mobile.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "init":
            initialize(args.directory)
            if args.trust_current:
                approve_current(args.directory, args.trust_current)
        else:
            asyncio.run(serve(args))


if __name__ == "__main__":
    main()
