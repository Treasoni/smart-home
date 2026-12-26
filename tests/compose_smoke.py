"""用独立的 Compose 项目验证 Web、API 和 SQLite。"""

import argparse
from base64 import b64encode
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import subprocess
import time
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
ROOMS = "/api/rooms"


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def web_client(address):
    host, port = address.rsplit(":", 1)
    check(host == "127.0.0.1", "Web 必须只监听本机")

    def request(method, path, body=None, status=200, headers=None):
        data = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json", **(headers or {})} if data else {}
        with closing(HTTPConnection(host, int(port), timeout=5)) as conn:
            conn.request(method, path, data, headers)
            response = conn.getresponse()
            payload = response.read()
            check(response.status == status, f"{method} {path} 预期 {status}，实际 {response.status}")
            if path in ("/", "/cinema") or path.startswith("/internal/"):
                return payload.decode()
            return json.loads(payload) if payload else None

    # A VM may publish the host port shortly after the container becomes healthy.
    deadline = time.monotonic() + 15
    while True:
        try:
            page = request("GET", "/")
            break
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)
    check('id="root"' in page, "首页缺少应用挂载点")
    check(request("GET", "/cinema") == page, "影视墙直达地址应加载应用入口")
    check("data-cinema-lan" not in page, "本机入口不应启用局域网模式")
    request("GET", "/internal/cinema/invalid.mp4", status=404)
    request("GET", "/internal/cinema-access", status=404)
    check(request("GET", "/api/health")["status"] == "ok", "API 健康检查失败")
    check(request("GET", "/api/cinema/trending") == {"source": "unconfigured", "items": []},
          "未配置 TMDB 时应使用本地示例")
    sources = request("POST", "/api/cinema/resolve", {"kind": "movie", "tmdb_id": 42, "title": "测试"})
    check(sources == {key: {"status": "unconfigured", "items": []} for key in ("library", "online", "drives")},
          "未启用片源时应明确返回未配置")
    request("POST", "/api/cinema/transfers/start", {"ticket": "a" * 32}, status=403)
    request("POST", "/api/cinema/transfers/rescan", {"ticket": "a" * 32}, status=403)
    request("POST", "/api/cinema/transfers/start", {"ticket": "a" * 32}, status=410, headers={
        "Origin": "http://" + address, "Sec-Fetch-Site": "same-origin", "X-Cinema-Action": "transfer",
    })
    return request


def check_cinema_lan(address, password):
    host, port = address.rsplit(":", 1)
    check(host == "127.0.0.1", "验收用影院入口必须只监听本机")

    def fetch(path, status, *, login=None, data=None, origin=None):
        headers = {}
        if login is not None:
            headers["Authorization"] = "Basic " + b64encode(("cinema:" + login).encode()).decode()
        if data is not None:
            headers.update({"Content-Type": "application/json", "X-Cinema-Action": "cast",
                            "Origin": origin or "http://" + address, "Sec-Fetch-Site": "same-origin"})
        with closing(HTTPConnection(host, int(port), timeout=5)) as conn:
            conn.request("GET" if data is None else "POST", path,
                         None if data is None else json.dumps(data), headers)
            response = conn.getresponse()
            payload = response.read()
            check(response.status == status, f"影院入口 {path} 预期 {status}，实际 {response.status}")
            if status == 401:
                check(response.getheader("WWW-Authenticate", "").startswith("Basic "), "缺少 Basic 登录提示")
            if status != 404:
                check("no-store" in response.getheader("Cache-Control", ""), "影院入口不应缓存私有响应")
            return payload

    deadline = time.monotonic() + 15
    while True:
        try:
            fetch("/cinema", 401 if password else 403)
            break
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)
    if not password:
        fetch("/api/cinema/trending", 403, login="disabled-test-password")
        return
    fetch("/cinema/tv", 401, login="wrong-password")
    fetch("/api/cinema/trending", 401)
    fetch("/api/cinema/cast/devices", 401, data={})
    fetch("/api/cinema/cast/airplay", 401, data={"url": "/api/cinema/play/invalid"})
    fetch("/api/cinema/play/invalid", 401)
    # Receiver URLs bypass the Basic challenge, but the API must reject an unknown ticket.
    receiver = "/api/cinema/receiver/" + "A" * 43 + ".mp4"
    fetch(receiver, 404)
    fetch(receiver, 403, data={})
    fetch("/api/cinema/receiver/invalid.mp4", 404)
    page = fetch("/cinema", 200, login=password)
    check(b"<html data-cinema-lan" in page and b'id="root"' in page, "未标记局域网影院页面")
    check(fetch("/cinema/tv", 200, login=password) == page, "电视入口未加载影院页面")
    assets = re.findall(r'(?:href|src)="(/assets/[^"]+)"', page.decode())
    check(assets, "未找到影院入口静态资源")
    for path in [*assets, "/favicon.svg", "/films.webp"]:
        fetch(path, 401)
        check(fetch(path, 200, login=password), "影院静态资源为空")
    for path in ("/", "/index.html", "/living-room.webp", "/api/rooms", "/api/health",
                 "/internal/cinema-access", "/internal/cinema/invalid.mp4", "/api/cinema/../rooms",
                 "/api/cinema/%2e%2e/rooms", "/api/cinema/%252e%252e/rooms", "/%63inema", "//cinema"):
        fetch(path, 404, login=password)
    trending = json.loads(fetch("/api/cinema/trending", 200, login=password))
    check(trending == {"source": "unconfigured", "items": []}, "局域网影院 API 异常")
    start = "/api/cinema/cast/open"
    fetch(start, 401, data={})
    fetch(start, 403, login=password, data={}, origin="http://other.test")
    tv = json.loads(fetch(start, 200, login=password, data={}))
    check(re.fullmatch("[0-9]{6}", tv["code"]), "未生成有效的投屏码")
    phone = json.loads(fetch("/api/cinema/cast/join", 200, login=password, data={"code": tv["code"]}))
    fetch("/api/cinema/cast/close", 200, login=password, data=phone)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-build", action="store_true", help="使用已构建的镜像")
    args = parser.parse_args()
    project = f"smart-home-test-{uuid4().hex}"
    password = ""

    def compose(*command, capture=False):
        result = subprocess.run(
            ["docker", "compose", "-f", "compose.yaml", "-p", project, *command],
            cwd=ROOT, env={**os.environ, "SMART_HOME_PORT": "0", "TMDB_READ_TOKEN": "",
                           "JELLYFIN_URL": "", "JELLYFIN_API_KEY": "", "JELLYFIN_USER_ID": "",
                           "TVBOX_API_URL": "", "PANSOU_URL": "", "PANSOU_TOKEN": "",
                           "PAN115_COOKIE": "", "PAN115_FOLDER_ID": "", "QUARK_COOKIE": "",
                           "QUARK_FOLDER_ID": "", "BAIDU_COOKIE": "", "BAIDU_FOLDER_PATH": "",
                           "COMPOSE_PROFILES": "cinema-lan", "CINEMA_LAN_IP": "127.0.0.1",
                           "CINEMA_LAN_PORT": "0", "CINEMA_LAN_PASSWORD": password,
                           "CINEMA_DLNA_LOCATIONS": "", "CINEMA_DLNA_ORIGIN": "",
                           "CINEMA_DAV_URL": "", "CINEMA_DAV_USER": "",
                           "CINEMA_DAV_PASSWORD": "", "CINEMA_CATALOG_VOLUME": "cinema_catalog",
                           "JELLYFIN_CREATE_LIBRARIES": "false"},
            stdout=subprocess.PIPE if capture else None, text=True, check=True,
        )
        if capture:
            return result.stdout.strip()

    def start(option):
        compose("up", "-d", "--wait", "--wait-timeout", "90", option)
        # Recreating the Web container may change its random host port.
        check_cinema_lan(compose("port", "cinema-lan", "8081", capture=True), password)
        return web_client(compose("port", "web", "8080", capture=True))

    try:
        request = start("--no-build" if args.no_build else "--build")
        check(request("GET", ROOMS) == [], "测试数据库应为空")
        room = {"name": "客厅", "kind": "living", "area": 24.5}
        created = request("POST", ROOMS, room, 201)
        check(isinstance(created["id"], str) and created["id"], "缺少房间标识")
        detail = f"{ROOMS}/{created['id']}"
        check(request("GET", detail) == {**room, "id": created["id"]}, "房间详情不一致")
        edited = {**room, "name": "起居室"}
        expected = {**edited, "id": created["id"]}
        check(request("PUT", detail, edited) == expected, "重命名失败或房间标识改变")
        study = request("POST", ROOMS, {"name": "书房", "kind": "study"}, 201)
        request("DELETE", f"{ROOMS}/{study['id']}", status=204)
        check(request("GET", ROOMS) == [expected], "删除后房间列表不一致")
        password = uuid4().hex
        request = start("--force-recreate")
        check(request("GET", ROOMS) == [expected], "容器重建后房间数据不一致")
    finally:
        compose("down", "--volumes")
    print("Web、API、房间持久化及局域网影院访问控制与投屏配对验证通过。")


if __name__ == "__main__":
    main()
