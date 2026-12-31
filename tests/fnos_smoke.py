"""Exercise the wall gateways with temporary credentials, no NAS, TV or external site."""
from base64 import b64encode
from contextlib import closing
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import secrets
import shutil
import ssl
import subprocess
import tempfile
import time
from uuid import uuid4

from compose_smoke import ROOT, check, smoke_environment


def exercise(directory: Path):
    project = "fnos-wall-test-" + uuid4().hex
    env = {**smoke_environment(), "FNOS_ADMIN_PORT": "0", "FNOS_FAMILY_PORT": "0",
           "FNOS_BIND_IP": "127.0.0.1"}
    cli = ["docker", "compose", "-p", project, "-f", "deploy/compose.fnos.yaml"]

    # Some Docker VMs can only mount files under a particular shared directory.
    # Copy just the three public inputs there. All credentials, data and TLS
    # material live in this project's disposable volumes, never in bind mounts.
    def public(name):
        shutil.copyfile(ROOT / "deploy" / name, directory / name)
        return f"{directory / name}:/{name}:ro"

    (directory / "certs").mkdir()
    setup = "test_setup:/setup-data"
    api, web = "smart-home-api:smoke", "smart-home-web:smoke"
    shutil.copyfile(ROOT / "deploy/nginx.fnos.conf", directory / "nginx.fnos.conf")
    override = {
        "volumes": {"test_setup": {}},
        "services": {
            "init": {"image": api, "volumes": [setup, public("init.py"), public("init_fnos.py"),
                                              f"{directory / 'certs'}:/certs:ro"]},
            "api": {"image": api, "volumes": [setup]},
            "web": {"image": web, "volumes": [
                f"{directory / 'nginx.fnos.conf'}:/etc/nginx/conf.d/default.conf:ro"]},
        },
    }
    overlay = directory / "smoke.json"
    overlay.write_text(json.dumps(override), encoding="utf-8")

    def compose(*args):
        return subprocess.check_output([*cli, "-f", str(overlay), *args], cwd=ROOT, env=env, text=True).strip()

    config = json.loads(compose("config", "--format", "json"))
    check(config["name"] == project and set(config["services"]) == {"init", "api", "web"},
          "测试只允许独立影视墙")
    check(not config["services"]["api"]["environment"].get("CINEMA_DLNA_LOCATIONS"),
          "测试不得配置真实电视")
    for volume in config["volumes"].values():
        check(not volume.get("external") and volume["name"].startswith(project + "_"), "测试卷未隔离")
    for name, service in config["services"].items():
        check(service["image"] == (web if name == "web" else api) and service.get("network_mode") != "host",
              "影视墙只允许隔离的测试镜像及网络")
        for port in service.get("ports", []):
            check(port["host_ip"] == "127.0.0.1" and str(port["published"]) == "0",
                  "影视墙测试仅允许回环地址和动态端口")
        for mount in service["volumes"]:
            if mount["type"] != "volume":
                check(mount["type"] == "bind" and mount["read_only"] and
                      Path(mount["source"]).resolve().parent == directory, "只允许临时目录下的只读挂载")

    try:
        compose("up", "-d", "--wait", "--wait-timeout", "90", "--no-build", "--pull", "never")
        admin = compose("port", "web", "8443")
        family = compose("port", "web", "8444")
        context = ssl.create_default_context(cadata=compose("exec", "-T", "web", "cat", "/tls/server.crt"))

        def request(address, path, *, data=None, headers=None, status=200):
            check(address.startswith("127.0.0.1:"), "影视墙端口不在本机回环地址")
            post = data is not None
            fields = {"Origin": "https://" + address, "Content-Type": "application/json",
                      "X-Cinema-Action": "cast", "X-Smart-Home": "1"} if post else {}
            fields.update(headers or {})
            with closing(HTTPSConnection(address, context=context, timeout=6)) as conn:
                conn.request("POST" if post else "GET", path, json.dumps(data) if post else None, fields)
                with conn.getresponse() as response:
                    check(response.status == status, f"{path} 预期 {status}，实际 {response.status}")
                    if address == family:
                        check(not response.getheader("Set-Cookie"), "家人入口不得设置管理会话")
                    return response.read(), response.headers

        deadline = time.monotonic() + 15
        while True:
            try:
                page, _ = request(admin, "/setup")
                break
            except (ConnectionError, TimeoutError, ssl.SSLEOFError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.25)
        check(b"<html data-fnos" in page, "未加载影视墙设置")
        devices = "/api/cinema/cast/devices"
        online = "/api/cinema/libretv"
        request(admin, devices, data={}, status=401)
        request(family, devices, data={}, status=403)
        request(admin, online, status=401)
        request(family, online, status=403)
        code = compose("exec", "-T", "api", "cat", "/setup-data/pairing.txt")
        _, headers = request(admin, "/api/admin/claim", data={"code": code, "password": secrets.token_hex(18)})
        owner = {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}
        revision = json.loads(request(admin, "/api/admin/fnos/config", headers=owner)[0])["revision"]
        password = secrets.token_hex(18)
        libre_tv = "https://libretv.test/"
        request(admin, "/api/admin/fnos/wall", headers=owner,
                data={"revision": revision, "family_enabled": True, "family_password": password,
                      "libretv_url": libre_tv})
        viewer = {"Authorization": "Basic " + b64encode(("cinema:" + password).encode()).decode()}
        request(family, devices, data={}, headers=owner, status=401)
        request(admin, devices, data={}, headers=viewer, status=401)
        request(family, "/setup", headers=viewer, status=404)
        request(family, "/api/admin/session", headers=viewer, status=404)
        for entry, identity in ((admin, owner), (family, viewer)):
            html, _ = request(entry, "/cinema", headers=identity)
            check(b"<html data-fnos" in html and (b"data-cinema-lan" in html) == (entry == family),
                  "入口未区分管理员和家人")
            payload, headers = request(entry, online, headers=identity)
            check(json.loads(payload) == {"url": libre_tv} and headers["Cache-Control"] == "private, no-store",
                  "在线地址应仅向获授权的观看者提供")
            request(entry, "/api/rooms", headers=identity, status=404)
            request(entry, "/cinema/tv", headers=identity, status=404)
            request(entry, "/api/cinema/cast/open", data={}, headers=identity, status=404)
            request(entry, devices, headers=identity, status=405)
            request(entry, devices, data={}, headers={**identity, "Origin": "https://other.invalid"}, status=403)
            payload, _ = request(entry, devices, data={}, headers=identity)
            check(json.loads(payload) == {"enabled": False, "devices": []}, "默认部署不能搜索真实家庭设备")
    finally:
        compose("down", "--volumes")


if __name__ == "__main__":
    folder = Path(os.environ.get("SMART_HOME_TLS_TEST_ROOT") or ROOT / "workspace" / "tls-tests").resolve()
    folder.mkdir(mode=0o700, exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        exercise(Path(temporary))
    print("影视墙首次设置、HTTPS、LibreTV 地址访问和投屏权限隔离均通过。")
