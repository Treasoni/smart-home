"""T-27. Exercise the built images without binding any non-loopback socket."""

import argparse
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
from unittest.mock import patch
from uuid import uuid4

from compose_smoke import HA_URL, ROOT, SMOKE_FILES, START_HA, check, credentials, smoke_environment, web_client
from lan_probe import probe

sys.path.insert(0, str(ROOT / "deploy"))
from lan import certificates, check_service, settings  # noqa: E402


def exercise(directory, browser):
    ip = "192.168.88.23"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    certificates("init", ip, directory, image="smart-home-api:smoke")
    certificates("check", ip, directory, image="smart-home-api:smoke")
    env = {**smoke_environment(), **settings(ip, port, directory)}
    name = "smart-home-lan-test-" + uuid4().hex

    def compose(*args, files=SMOKE_FILES, stdin=None):
        result = subprocess.run(["docker", "compose", "-p", name, *files, *args],
                                env=env, cwd=ROOT, check=True, text=True, input=stdin, stdout=subprocess.PIPE)
        return result.stdout.strip()

    def ports(config):
        services = config["services"]
        check(not services["api"].get("ports"), "API 不得向宿主发布端口")
        return {int(p["target"]): p for p in services["web"]["ports"]}

    def local_client():
        address = compose("port", "web", "8080")
        client = web_client(address)
        conn = HTTPConnection(address, timeout=5)
        try:
            conn.request("GET", "/api/health", headers={"Host": f"{ip}:{port}", "X-Forwarded-Proto": "https"})
            check(conn.getresponse().status == 400, "本机 HTTP 入口不能冒充局域网 HTTPS")
        finally:
            conn.close()
        return client

    def assert_ports(targets):
        for service in ("web", "api"):
            container = compose("ps", "-q", service)
            raw = subprocess.check_output(["docker", "inspect", "--format",
                                           "{{json .NetworkSettings.Ports}}", container], text=True)
            mapped = {int(k.split("/")[0]): v for k, v in json.loads(raw).items() if v}
            check(set(mapped) == (targets if service == "web" else set()), "容器端口范围错误")
            for target, values in mapped.items():
                check(len(values) == 1 and values[0]["HostIp"] == "127.0.0.1", "测试仅允许回环发布")
                if target == 8443:
                    check(int(values[0]["HostPort"]) == port, "HTTPS 发布端口不匹配")

    def lamp_calls():
        script = ("from urllib.request import build_opener, ProxyHandler; "
                  f"print(build_opener(ProxyHandler({{}})).open('{HA_URL}/calls',timeout=3).read().decode())")
        return json.loads(compose("exec", "-T", "api", "python", "-c", script))

    def diagnose(external_port):
        # Route the CLI's own health check to the local test socket. Preserve
        # SNI, certificate validation and the browser's actual Host header.
        connect = socket.create_connection

        def local(address, *args, **kwargs):
            check(address == (ip, external_port), "诊断命令访问了错误地址")
            return connect(("127.0.0.1", port), *args, **kwargs)

        with patch("socket.create_connection", local):
            check_service(ip, external_port, directory, wait=True)

    # Inspect real merged settings first. Only the test transport changes, never
    # the public authority, proxy policy, host checks or certificate identity.
    original = json.loads(compose("config", "--format", "json"))
    local = ports(original)
    check(set(local) == {8080} and local[8080]["host_ip"] == "127.0.0.1", "默认配置应只在本机发布")
    config = json.loads(compose("config", "--format", "json", files=[*SMOKE_FILES, "-f", "compose.lan.yaml"]))
    publish = ports(config)
    check(set(publish) == {8080, 8443} and publish[8080] == local[8080]
          and publish[8443]["host_ip"] == ip and int(publish[8443]["published"]) == port, "HTTPS 地址范围错误")
    mounts = config["services"]["web"]["volumes"]
    check(len(mounts) == 2 and all(m["read_only"] and Path(m["source"]).parent == directory / "server"
          for m in mounts), "Web 只能只读挂载服务器证书和私钥")
    publish[8443]["host_ip"] = "127.0.0.1"
    start = ["up", "-d", "--no-build", "--wait", "--wait-timeout", "90"]
    try:
        compose(*start)
        assert_ports({8080})
        admin = local_client()
        owner, reader = credentials(), credentials()
        admin("POST", "/api/auth/setup", owner, 201)
        member = admin("POST", "/api/users", {**reader, "role": "member"}, 201)
        room_id = admin("POST", "/api/rooms", {"kind": "living", "name": "客厅"}, 201)["id"]
        admin("PATCH", f"/api/users/{member['id']}/room-permissions",
              {"changes": [{"room_id": room_id, "previous": "none", "access": "control"}]})

        compose(*start, files=["-f", "-"], stdin=json.dumps(config))
        assert_ports({8080, 8443})
        diagnose(port)
        admin = local_client()
        admin("POST", "/api/auth/login", owner)
        connection = {"url": HA_URL, "token": secrets.token_urlsafe(32)}
        script = Path(__file__).with_name("ha_fixture.py").read_text(encoding="utf-8")
        compose("exec", "-T", "api", "python", "-c", START_HA, stdin=json.dumps({**connection, "script": script}))
        version = admin("PUT", "/api/ha", connection)["config_version"]
        binding = admin("PUT", "/api/bindings", {"kind": "device", "target_id": "floor", "room_id": room_id,
                        "config_version": version, "previous_id": None})[0]["id"]
        lamp = {"kind": "lamp", "x": 300, "y": 80, "rotation": 0, "binding_id": binding}
        layout = {"room_id": room_id, "x": 0, "y": 0, "width": 400, "depth": 300, "height": 280,
                  "openings": [], "items": [lamp]}
        admin("PUT", "/api/floor-plan", {"revision": 0, "rooms": [layout]})
        control = f"/api/rooms/{room_id}/devices/{binding}/control"
        probe(ip, port, directory / "ca.crt", reader, control, lamp_calls)
        if browser:
            payload = {"ip": ip, "port": port, "caFile": str(directory / "ca.crt"),
                       "reader": reader, "roomName": "客厅", "lampName": "落地灯"}
            subprocess.run(["node", "tests/lan_browser.mjs"], cwd=ROOT, check=True, text=True,
                           input=json.dumps(payload), timeout=150)
            check([call["service"] for call in lamp_calls()] == ["turn_off", "turn_on"] * 2,
                  "浏览器应只新增两次授权灯控")
            # Browsers omit the port from Host and Origin on standard HTTPS.
            certificates("renew", ip, directory, image="smart-home-api:smoke")
            for service in ("web", "api"):
                config["services"][service]["environment"]["SMART_HOME_HTTPS_PORT"] = "443"
            compose(*start, "--force-recreate", files=["-f", "-"], stdin=json.dumps(config))
            assert_ports({8080, 8443})
            diagnose(443)
            print("原根续签、绑定 443 时的标准主机名及部署自检通过。")
        compose(*start, "--force-recreate")
        assert_ports({8080})
        restored = local_client()
        restored("POST", "/api/auth/login", reader)
        check(restored("GET", "/api/rooms")[0]["id"] == room_id, "停用 HTTPS 后房间或授权丢失")
        print("默认本机、可选 HTTPS、证书信任、主机与来源、双会话、模拟灯控、恢复本机均通过。")
    finally:
        compose("down", "--volumes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true", help="额外运行 Firefox 触控双端验证，需要 NSS certutil")
    # Docker Desktop or a VM may share only a specific parent directory.
    folder = Path(os.environ.get("SMART_HOME_TLS_TEST_ROOT") or ROOT / "workspace" / "tls-tests").resolve()
    folder.mkdir(mode=0o700, exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        exercise(Path(temporary), parser.parse_args().browser)
