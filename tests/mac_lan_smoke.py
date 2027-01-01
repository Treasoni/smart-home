"""Use a disposable home and loopback transport to exercise real DHCP handover."""
import argparse
import asyncio
import hashlib
import http.client
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from compose_smoke import ROOT, check, credentials, smoke_environment, web_client

sys.path.insert(0, str(ROOT / "deploy"))
import mac_lan as mac  # noqa: E402

CARD = "/api/mobile-access"


class TestRelay(mac.Relay):
    """Only the socket routing changes. TLS, Nginx and the server use the real test IPs."""
    async def start(self, address):
        mac.private_ip(address)
        self.listener = await asyncio.start_server(self.accept, "127.0.0.1", 0)

    def accept(self, reader, writer):
        check(writer.get_extra_info("peername")[0] == "127.0.0.1", "只允许本机回环")
        task = asyncio.create_task(self.relay(reader, writer))
        self.clients.add(task)
        task.add_done_callback(self.clients.discard)


async def exercise(directory, project, image, local, bridge):
    current = mac.Network("192.168.88.23", "home")
    other = "192.168.88.24"
    guest = "10.1.2.15"
    mac.atomic(directory / "home-network", b"home")
    gateway = mac.Gateway(directory, project, image, bridge, int(local.split(":")[1]))
    relay = TestRelay(bridge)
    gateway.relay = relay
    admin = web_client(local)
    account = credentials()
    ca_bytes = (directory / "ca.crt").read_bytes()
    root = ssl.PEM_cert_to_DER_cert(ca_bytes.decode("ascii"))
    context = ssl.create_default_context(cafile=str(directory / "ca.crt"))
    fingerprint = hashlib.sha256(root).hexdigest()
    original_connect = socket.create_connection
    original_cert = (directory / "server/tls.crt").read_bytes()

    def route(address, *args, **kwargs):
        if address[0] == "127.0.0.1":
            return original_connect(address, *args, **kwargs)
        check(address[1] == 8443 and address[0] in ("192.168.88.23", other, guest), "非预期目标")
        return original_connect(("127.0.0.1", relay.listener.sockets[0].getsockname()[1]), *args, **kwargs)

    def https(ip, path="/api/health", *, host=None):
        c = http.client.HTTPSConnection(ip, 8443, timeout=5, context=context)
        try:
            c.request("GET", path, headers={"Host": (host or ip) + ":8443"})
            res = c.getresponse()
            return res.status, res.read()
        finally:
            c.close()

    def download(ext):
        c = http.client.HTTPConnection(local, timeout=4)
        try:
            c.request("GET", CARD + "/ca." + ext)
            res = c.getresponse()
            directives = {v.strip().lower() for v in res.getheader("Cache-Control", "").split(",")}
            check(res.status == 200 and directives == {"no-store"}, f"证书状态或缓存策略异常 {res.status} {directives}")
            return res.read()
        finally:
            c.close()

    async def read_card():
        # Record any handover lag across the host/VM file-share boundary.
        card = admin("GET", CARD)
        if card["state"] != gateway.state:
            print("Host/API observed", gateway.state, card["state"], "relay", bool(relay.listener), flush=True)
            for n in range(20):
                await asyncio.sleep(.1)
                card = admin("GET", CARD)
                if card["state"] == gateway.state:
                    print("API updated in", (n+1)*100, "ms", flush=True)
                    break
        check(card["state"] == gateway.state, f"状态不同步 {gateway.state} / {card['state']}")
        return card

    async def verify(address):
        await gateway.tick()
        card = await read_card()
        check(card.get("state") == "ready" and card["url"] == f"https://{address}:8443/", "未更新为新入口")
        check(card["fingerprint"].replace(":", "").lower() == fingerprint, "换址后家庭根不能改变")
        check(card["qr"].startswith("data:image/png;base64,"), "二维码不可用")
        code, payload = await asyncio.to_thread(https, address)
        check(code == 200 and json.loads(payload)["status"] == "ok", "真实 TLS 入口无法访问")
        code, body = await asyncio.to_thread(https, address, "/")
        check(code == 200 and b"data-home-lan" in body, "未返回家庭入口")
        return card

    with patch.object(mac, "network", lambda: current), patch("socket.create_connection", route):
        try:
            first = await verify(current.ip)
            check(download("crt") == ca_bytes and download("cer") == root, "两种公开证书内容不正确")
            # Do not tolerate a stopped/denied interval during a routine heartbeat.
            for _ in range(10):
                gateway.last_probe = 0
                await gateway.tick()
                check(admin("GET", CARD) == first, "更新心跳不应闪断二维码")
                check((await asyncio.to_thread(https, current.ip))[0] == 200, "更新心跳不应中断 HTTPS")
            admin("POST", "/api/auth/setup", account, 201)
            room = admin("POST", "/api/rooms", {"name": "起居室", "kind": "living"}, 201)
            current = mac.Network(other, "home")
            second = await verify(other)
            check(first["qr"] != second["qr"] and "192.168.88.23" not in second["url"], "二维码仍为旧地址")
            check(original_cert != (directory / "server/tls.crt").read_bytes(), "服务器证书未更新")
            check((await asyncio.to_thread(https, other, host="192.168.88.23"))[0] == 400, "旧 Host 被接受")
            try:
                await asyncio.to_thread(https, "192.168.88.23")
            except ssl.SSLCertVerificationError:
                pass
            else:
                raise AssertionError("新入口证书意外接受了旧地址")
            print("同网换址后证书、二维码及 Host 同步更新，旧地址失效，根指纹不变。", flush=True)

            current = mac.Network(guest, "different-network")
            await gateway.tick()
            check(gateway.state == "confirm" and relay.listener is None, "新网络仍在监听")
            card = await read_card()
            check(card["state"] == "confirm" and "qr" not in card and not relay.listener, "新网络不应自动开放")
            admin("POST", CARD + "/approve", {"challenge": card["challenge"]}, 204)
            await verify(guest)
            check(admin("GET", "/api/rooms")[0]["id"] == room["id"], "换址不能清空本机用户和房间")
            current = None
            await gateway.tick()
            check((await read_card())["state"] == "offline" and not relay.listener, "断网后入口没有关闭")
            current = mac.Network(guest, "different-network")
            await verify(guest)
            print("新网络本机确认、断网撤码、同网重连和原房间数据验证通过。", flush=True)
        finally:
            await gateway.stop("offline")


def main(directory, api_image, web_image):
    project = "smart-home-mobile-test-" + uuid4().hex
    env = {**smoke_environment(), "SMART_HOME_LAN_DIR": str(directory), "SMART_HOME_BRIDGE_PORT": "0"}
    override = directory / "images.json"
    override.write_text(json.dumps({"services": {"api": {"image": api_image}, "web": {"image": web_image}}}))

    def compose(*args):
        return subprocess.check_output(["docker", "compose", "-p", project, "-f", "compose.dev.yaml",
                                        "-f", "compose.mac.yaml", "-f", str(override), *args],
                                       cwd=ROOT, env=env, text=True, timeout=150).strip()

    ip = "192.168.88.23"
    mac.lan.certificates("init", ip, directory, image=api_image)
    (directory / "access.json").write_text(json.dumps({"ip": ip, "port": 8443}))
    mac.initialize(directory)
    plan = json.loads(compose("config", "--format", "json"))
    ports = plan["services"]["web"]["ports"]
    check(len(ports) == 2 and all(p["host_ip"] == "127.0.0.1" for p in ports), "测试仅能发布回环地址")
    check(not plan["services"]["api"].get("ports"), "不应发布 API 端口")
    check(plan["volumes"]["room_data"]["name"] == project + "_room_data", "测试数据卷未隔离")
    try:
        compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "90")
        local = compose("port", "web", "8080")
        tls = compose("port", "web", "8443")
        check(local.startswith("127.0.0.1:") and tls.startswith("127.0.0.1:"), "测试范围错误")
        before = compose("ps", "-q")
        asyncio.run(exercise(directory, project, api_image, local, int(tls.split(":")[1])))
        check(sorted(compose("ps", "-q").split()) == sorted(before.split()), "换址不应重建容器")
        print("仅热加载 Web 配置，家居服务容器未重建。")
    finally:
        compose("down", "--volumes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-image", default="smart-home-api:smoke")
    parser.add_argument("--web-image", default="smart-home-web:smoke")
    args = parser.parse_args()
    parent = Path(os.getenv("SMART_HOME_TLS_TEST_ROOT") or ROOT / "workspace/tls-tests").resolve()
    parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=parent) as temp:
        main(Path(temp), args.api_image, args.web_image)
