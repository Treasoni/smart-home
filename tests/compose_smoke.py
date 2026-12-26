"""用独立的 Compose 项目验证 Web、API 和 SQLite。"""

import argparse
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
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
    request("GET", "/internal/cinema/invalid.mp4", status=404)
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-build", action="store_true", help="使用已构建的镜像")
    args = parser.parse_args()
    project = f"smart-home-test-{uuid4().hex}"

    def compose(*command, capture=False):
        result = subprocess.run(
            ["docker", "compose", "-f", "compose.yaml", "-p", project, *command],
            cwd=ROOT, env={**os.environ, "SMART_HOME_PORT": "0", "TMDB_READ_TOKEN": "",
                           "JELLYFIN_URL": "", "JELLYFIN_API_KEY": "", "JELLYFIN_USER_ID": "",
                           "TVBOX_API_URL": "", "PANSOU_URL": "", "PANSOU_TOKEN": "",
                           "PAN115_COOKIE": "", "PAN115_FOLDER_ID": "", "QUARK_COOKIE": "",
                           "QUARK_FOLDER_ID": "", "BAIDU_COOKIE": "", "BAIDU_FOLDER_PATH": "",
                           "COMPOSE_PROFILES": "", "CINEMA_DAV_URL": "", "CINEMA_DAV_USER": "",
                           "CINEMA_DAV_PASSWORD": "", "CINEMA_CATALOG_VOLUME": "cinema_catalog",
                           "JELLYFIN_CREATE_LIBRARIES": "false"},
            stdout=subprocess.PIPE if capture else None, text=True, check=True,
        )
        if capture:
            return result.stdout.strip()

    def start(option):
        compose("up", "-d", "--wait", "--wait-timeout", "90", option)
        # Recreating the Web container may change its random host port.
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
        request = start("--force-recreate")
        check(request("GET", ROOMS) == [expected], "容器重建后房间数据不一致")
    finally:
        compose("down", "--volumes")
    print("Web、API、房间增删改查及容器重建后的持久化验证通过。")


if __name__ == "__main__":
    main()
