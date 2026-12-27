"""用独立的 Compose 项目验证 Web、API 和 SQLite。"""

import argparse
from base64 import b64encode
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import secrets
import struct
import subprocess
import sys
import time
import zlib
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
SMOKE_FILES = ["-f", "compose.yaml", "-f", "tests/compose.smoke.yaml"]
ROOMS = "/api/rooms"
SESSION = "/api/auth/session"
BINDINGS = "/api/bindings"
PLAN = "/api/floor-plan"
LEVELS = PLAN + "?version=2"
MODELS = "/api/models"
TEXTURES = "/api/textures"
HA = "/api/ha"
HA_URL = "http://127.0.0.1:18733"

# Keep the fixture on the disposable API container's loopback. Recreating
# that container stops it while the database and key survive in the volume.
START_HA = """
import json, os, subprocess, sys, time
from urllib.request import ProxyHandler, build_opener

config = json.load(sys.stdin)
server = subprocess.Popen(
    [sys.executable, "-c", config["script"]],
    env={**os.environ, "SMART_HOME_E2E_HA_TOKEN": config["token"]},
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    start_new_session=True,
)
client = build_opener(ProxyHandler({}))
deadline = time.monotonic() + 10
while server.poll() is None and time.monotonic() < deadline:
    try:
        with client.open(config["url"] + "/health", timeout=1) as response:
            if response.status == 200:
                sys.exit(0)
    except OSError:
        time.sleep(0.1)
sys.exit("HA fixture failed to start")
"""


def smoke_environment(password=None):
    # Ignore the operator's .env and media accounts, mounts and extra profiles.
    prefixes = ("COMPOSE_", "SMART_HOME_", "CINEMA_", "TMDB_", "JELLYFIN_", "TVBOX_",
                "PANSOU_", "PAN115_", "QUARK_", "BAIDU_", "OPENLIST_")
    env = {key: value for key, value in os.environ.items() if not key.startswith(prefixes)}
    return {**env, "COMPOSE_DISABLE_ENV_FILE": "1", "SMART_HOME_PORT": "0",
            "COMPOSE_PROFILES": "cinema-lan" if password is not None else "",
            "CINEMA_LAN_IP": "127.0.0.1", "CINEMA_LAN_PORT": "0", "CINEMA_LAN_PASSWORD": password or "",
            "CINEMA_CATALOG_VOLUME": "cinema_catalog"}


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def web_client(address):
    host, _ = address.rsplit(":", 1)
    check(host == "127.0.0.1", "Web 必须只监听本机")
    client = build_opener(ProxyHandler({}), HTTPCookieProcessor())

    def request(method, path, body=None, status=200, *, metadata=None, texture_name=None, extra_headers=None):
        headers = {"X-Smart-Home": "1", "Origin": f"http://{address}"} if method != "GET" else {}
        headers.update(extra_headers or {})
        if metadata is not None:
            data = body
            headers["Content-Type"] = "application/octet-stream"
            headers["X-Model-Meta"] = quote(json.dumps(metadata, ensure_ascii=False), safe="")
        elif texture_name is not None:
            data = body
            headers["Content-Type"] = "image/png"
            headers["X-Texture-Name"] = quote(texture_name, safe="")
        else:
            data = json.dumps(body).encode() if body is not None else None
            if data:
                headers["Content-Type"] = "application/json"
        req = Request(f"http://{address}{path}", data, headers, method=method)
        try:
            response = client.open(req, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            payload = response.read()
            check(response.status == status, f"{method} {path} 预期 {status}，实际 {response.status}")
            if path.startswith(TEXTURES + "/") and path.endswith(("/file", "/thumbnail")) and status == 200:
                check(response.headers.get_content_type() == "image/webp"
                      and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP", "贴图未转为 WebP")
                return payload
            if path.endswith("/file") and status == 200:
                check(response.headers.get_content_type() == "model/gltf-binary", "模型媒体类型错误")
                return payload
            if path.endswith(".webp"):
                check(payload[:4] == b"RIFF" and payload[8:12] == b"WEBP", f"空间配图缺失 {path}")
                return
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
    request("POST", "/api/cinema/transfers/start", {"ticket": "a" * 32}, status=410, extra_headers={
        "Origin": "http://" + address, "Sec-Fetch-Site": "same-origin", "X-Cinema-Action": "transfer",
    })
    return request


def credentials():
    return {"username": f"test{secrets.token_hex(5)}", "password": secrets.token_urlsafe(24)}


def model_fixture():
    # Exercise the reverse proxy with a GLB larger than Nginx's default 1 MiB.
    binary = struct.pack("<9f", 0, 0, 0, 1, 0, 1, 0, 1, 0) * 30_000
    doc = {
        "asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "buffers": [{"byteLength": len(binary)}], "bufferViews": [{"buffer": 0, "byteLength": len(binary)}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "type": "VEC3", "count": len(binary) // 12,
                       "min": [0, 0, 0], "max": [1, 1, 1]}],
    }
    info = json.dumps(doc).encode()
    info += b" " * (-len(info) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, 28 + len(info) + len(binary), len(info), b"JSON")
            + info + struct.pack("<I4s", len(binary), b"BIN\0") + binary)


def texture_fixture():
    # A greyscale pattern with metadata, deliberately larger than the proxy's default 1 MiB.
    def chunk(tag, payload):
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload))

    width, height = 3072, 768
    row = b"\0" + bytes(range(256)) * (width // 256)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"tEXt", b"Comment\0fixture-private-note") + chunk(b"IDAT", zlib.compress(row * height, 0))
            + chunk(b"IEND", b""))


def upload_texture(request, as_member):
    png = texture_fixture()
    request("POST", TEXTURES, png[:32], 422, texture_name="残缺图片")
    check(request("GET", TEXTURES) == [], "无效图片不应入库")
    texture = request("POST", TEXTURES, png, 201, texture_name="横纹 01")
    path = f"{TEXTURES}/{texture['id']}"
    image = request("GET", path + "/file")
    thumbnail = request("GET", path + "/thumbnail")
    check(texture == {"id": texture["id"], "name": "横纹 01", "width": 2048, "height": 512,
                      "size": len(image), "uses": 0}, "贴图缩放或存储信息错误")
    check(image != thumbnail and b"fixture-private-note" not in image + thumbnail, "缩略图错误或原始元数据未移除")
    request("POST", TEXTURES, png, 409, texture_name="同图副本")
    as_member("GET", TEXTURES, status=403)
    as_member("POST", TEXTURES, png[:32], 403, texture_name="成员贴图")
    as_member("GET", path + "/file", status=403)
    as_member("GET", path + "/thumbnail", status=403)
    as_member("PATCH", path, {"name": "成员改名"}, 403)
    as_member("DELETE", path, status=403)
    return texture, image, thumbnail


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
                 "/setup", "/api/admin/session", "/api/auth/session", "/api/ha",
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

    def compose(*command, capture=False, stdin=None):
        result = subprocess.run(
            ["docker", "compose", *SMOKE_FILES, "-p", project, *command],
            cwd=ROOT, env=smoke_environment(password),
            input=stdin, stdout=subprocess.PIPE if capture else None, text=True, check=True,
        )
        if capture:
            return result.stdout.strip()

    def start(option):
        compose("up", "-d", "--wait", "--wait-timeout", "90", option)
        # Re-check the random port and give each user an independent cookie jar.
        check_cinema_lan(compose("port", "cinema-lan", "8081", capture=True), password)
        address = compose("port", "web", "8080", capture=True)
        return web_client(address), web_client(address)

    def start_ha(connection):
        script = Path(__file__).with_name("ha_fixture.py").read_text(encoding="utf-8")
        compose("exec", "-T", "api", "python", "-c", START_HA,
                stdin=json.dumps({**connection, "script": script}))

    def lamp_calls():
        # Read the fixture's call log directly without exposing its port on the host.
        script = (
            "from urllib.request import ProxyHandler, build_opener; "
            f"print(build_opener(ProxyHandler({{}})).open('{HA_URL}/calls', timeout=3).read().decode())"
        )
        return json.loads(compose("exec", "-T", "api", "python", "-c", script, capture=True))

    try:
        request, as_member = start("--no-build" if args.no_build else "--build")
        check(request("GET", SESSION) == {"setup_required": True, "user": None}, "应先设置管理员")
        request("GET", ROOMS, status=401)
        request("GET", HA, status=401)
        request("GET", PLAN, status=401)
        request("GET", MODELS, status=401)
        request("GET", TEXTURES, status=401)
        owner, reader = credentials(), credentials()
        admin = request("POST", "/api/auth/setup", owner, 201)
        check(admin["role"] == "admin" and admin["enabled"], "首个账户应为可用的管理员")
        check(request("GET", SESSION) == {"setup_required": False, "user": admin}, "管理员会话异常")
        member = request("POST", "/api/users", {**reader, "role": "member"}, 201)
        check(request("GET", ROOMS) == [], "测试数据库应为空")
        check(request("GET", PLAN) == {"revision": 0, "rooms": []}, "新项目不应预置户型")
        room = {"name": "客厅", "kind": "living", "area": 24.5}
        created = request("POST", ROOMS, room, 201)
        check(isinstance(created["id"], str) and created["id"], "缺少房间标识")
        detail = f"{ROOMS}/{created['id']}"
        check(request("GET", detail) == {**room, "id": created["id"]}, "房间详情不一致")
        edited = {**room, "name": "起居室"}
        expected = {**edited, "id": created["id"]}
        check(request("PUT", detail, edited) == expected, "重命名失败或房间标识改变")
        study = request("POST", ROOMS, {"name": "书房", "kind": "study"}, 201)
        study_detail = f"{ROOMS}/{study['id']}"

        check(as_member("POST", "/api/auth/login", reader) == member, "成员登录失败")
        check(as_member("GET", SESSION)["user"]["role"] == "member", "成员角色异常")
        check(as_member("GET", ROOMS) == [], "默认不应看到未授权房间")
        missing = as_member("GET", f"{ROOMS}/{uuid4()}", status=404)
        check(as_member("GET", detail, status=404) == missing, "未授权房间应与不存在的房间返回相同错误")

        permissions = f"/api/users/{member['id']}/room-permissions"
        room_id = created["id"]
        grant = {"room_id": room_id, "name": edited["name"], "kind": edited["kind"]}
        hidden = {"room_id": study["id"], "name": study["name"], "kind": study["kind"], "access": "none"}

        def change(previous, access):
            return {"changes": [{"room_id": room_id, "previous": previous, "access": access}]}

        def check_member_cannot_manage_rooms():
            as_member("POST", ROOMS, {"name": "卧室"}, 403)
            as_member("PUT", detail, room, 403)
            as_member("DELETE", detail, status=403)

        initial = request("GET", permissions)
        check(len(initial) == 2 and {**grant, "access": "none"} in initial and hidden in initial,
              "初始权限清单不正确")
        as_member("GET", permissions, status=403)
        as_member("PATCH", permissions, change("none", "control"), 403)
        updated = request("PATCH", permissions, change("none", "view"))
        check(len(updated) == 2 and {**grant, "access": "view"} in updated and hidden in updated,
              "授权应只影响指定房间")
        visible = {**expected, "access": "view"}
        check(as_member("GET", ROOMS) == [visible], "原会话应立即看到获授权的房间")
        check(as_member("GET", detail) == visible, "查看权限下房间详情不一致")
        check(as_member("GET", study_detail, status=404) == missing, "书房应保持隐藏")
        check_member_cannot_manage_rooms()

        request("DELETE", study_detail, status=204)
        check(request("GET", ROOMS) == [expected], "删除后房间列表不一致")
        controlled = [{**grant, "access": "control"}]
        check(request("PATCH", permissions, change("view", "control")) == controlled, "控制权限未保存")
        check(as_member("GET", detail) == {**expected, "access": "control"}, "控制权限未即时生效")
        check_member_cannot_manage_rooms()

        connection = {"url": HA_URL, "token": secrets.token_urlsafe(32)}
        start_ha(connection)
        request("GET", "/interior.webp")
        for image in ("living", "bedroom", "kitchen", "dining", "study", "bath", "balcony", "other", "hub"):
            request("GET", f"/spaces/{image}.webp")
        initial_ha = request("GET", HA)
        check(initial_ha["status"] == "unconfigured", "新项目不应预置 HA 连接")
        probe = request("POST", f"{HA}/test", connection)
        check(probe["device_count"] == 3 and probe["entity_count"] == 5, "HA 试连清单不完整")
        check(request("GET", HA) == initial_ha, "试连不应保存配置")
        saved = request("PUT", HA, connection)
        check(saved["status"] == "connected" and saved["last_sync"], "HA 首次同步失败")
        check(any(e["entity_id"] == "light.floor_lamp" for e in saved["entities"]), "缺少灯光实体")
        check(connection["token"] not in json.dumps(saved), "HA 令牌不应出现在响应中")
        as_member("GET", HA, status=403)
        as_member("POST", f"{HA}/sync", status=403)
        as_member("DELETE", HA, status=403)

        version = saved["config_version"]
        binding_path = f"{BINDINGS}?config_version={version}"
        devices = f"{detail}/devices"
        lamp = "light.floor_lamp"
        target = {
            "kind": "device", "target_id": "floor", "room_id": room_id,
            "config_version": version, "previous_id": None,
        }
        check(as_member("GET", devices)["devices"] == [], "未绑定的设备不应对成员可见")
        as_member("GET", binding_path, status=403)
        as_member("PUT", BINDINGS, target, status=403)
        bindings = request("PUT", BINDINGS, target)
        check(len(bindings) == 1 and bindings[0]["room_id"] == room_id
              and bindings[0]["target_id"] == "floor", "客厅灯具绑定失败")
        binding_id = bindings[0]["id"]
        control = f"{devices}/{binding_id}/control"
        turn_off = {"entity_id": lamp, "state": "off"}
        turn_on = {"entity_id": lamp, "state": "on"}
        as_member("PUT", BINDINGS, {**target, "previous_id": binding_id, "room_id": None}, 403)

        metadata = {"name": "木凳", "category": "座椅", "width": 38, "depth": 36, "height": 42, "format": "gltf"}
        packed = model_fixture()
        request("POST", MODELS, packed[:-4], 422, metadata=metadata)
        check(request("GET", MODELS) == [], "损坏的模型不应入库")
        model = request("POST", MODELS, packed, 201, metadata=metadata)
        model_path = f"{MODELS}/{model['id']}"
        check(model == {**metadata, "id": model["id"], "size": len(packed), "uses": 0}, "模型导入信息错误")
        request("POST", MODELS, packed, 409, metadata={**metadata, "name": "重复文件"})
        as_member("GET", MODELS, status=403)
        as_member("GET", model_path + "/file", status=403)
        as_member("DELETE", model_path, status=403)
        stool = {
            "kind": "custom", "model_id": model["id"], "x": 264, "y": 198, "rotation": 0, "binding_id": None,
            "width": 38, "depth": 36, "height": 42, "material": "wood", "color": "#B56845",
        }
        texture, image, thumbnail = upload_texture(request, as_member)
        texture_path = f"{TEXTURES}/{texture['id']}"
        texture_ref = {"material": "texture", "texture_id": texture["id"]}
        finish = {**texture_ref, "scale": 120, "tile_height": 70, "rotation": 45,
                  "tiling": "mirror-x", "offset_x": -23, "offset_y": 8}
        wall = {"wall": 3, "finish": {**texture_ref, "scale": 60, "rotation": 270}}
        surfaces = {
            "walls": {"material": "paint", "color": "#f3E7D2"},
            "floor": finish, "ceiling": {"material": "concrete"}, "overrides": [wall],
        }

        # The bounding boxes overlap. Measured perpendicular to the long edges,
        # the centres are 36 / sqrt(2) cm apart, just over the 25 cm needed.
        fixture = {
            "kind": "lamp", "x": 100, "y": 50, "rotation": 45, "binding_id": binding_id,
            "width": 50, "depth": 20, "height": 178, "material": "metal", "color": "#a1B2c3",
        }
        table = {
            "kind": "table", "x": 100, "y": 86, "rotation": 45, "binding_id": None,
            "width": 84, "depth": 30, "height": 76, "material": "wood",
        }
        chair = {"kind": "chair", "x": 260, "y": 148, "rotation": 0, "binding_id": None, "color": "#D4b399"}
        bench = {
            "kind": "bench", "x": 30, "y": 100, "rotation": 90, "binding_id": None,
            "material": "leather", "color": "#8A6B42",
        }
        # Default-size lamp bases still touch at x=320.
        aligned = {"kind": "lamp", "x": 340, "y": 60, "rotation": 90, "binding_id": None}
        neighbor = {**aligned, "x": 300}
        # The closest corner (216, 72) is exactly 90 cm from the hinge at (270, 0).
        tangent = {**neighbor, "x": 196, "y": 92}
        window = {"wall": 0, "kind": "window", "offset": 100, "width": 140, "height": 175, "sill": 105}
        door = {"wall": 0, "kind": "door", "offset": 225, "hinge": "end"}
        side_door = {"wall": 1, "kind": "door", "offset": 200}
        double = {"wall": 2, "kind": "door", "door_type": "double", "direction": "out", "width": 150, "height": 230}
        slider = {"wall": 3, "kind": "door", "door_type": "sliding", "slide": "end", "width": 100, "height": 200}
        outward = {"wall": 4, "kind": "door", "door_type": "single", "direction": "out", "width": 135, "height": 225}
        openings = [window, side_door, door, double, slider, outward]
        layout = {
            "room_id": room_id, "x": 0, "y": 0, "width": 400, "depth": 300, "height": 280,
            "vertices": [{"x": x, "y": y} for x, y in (
                (0, 0), (400, 0), (400, 300), (220, 300), (220, 180), (0, 180),
            )],
            "openings": openings,
            "items": [fixture, table, aligned, neighbor, tangent, chair, bench, stool],
            "surfaces": surfaces,
        }
        empty_plan = request("GET", PLAN)
        plan = request("PUT", PLAN, {**empty_plan, "rooms": [layout]})
        check(plan["rooms"] == [layout] and plan["revision"] > empty_plan["revision"], "异形户型保存失败")
        request("DELETE", texture_path, status=409)
        updated_texture = {**texture, "name": "浅灰横纹", "uses": 2}
        check(request("PATCH", texture_path, {"name": "浅灰横纹"}) == updated_texture, "贴图改名或引用计数错误")
        request("DELETE", model_path, status=409)
        details = {"name": "圆木凳", "category": "座椅", "width": 40, "depth": 40, "height": 45}
        updated_model = {**model, **details, "uses": 1}
        check(request("PATCH", model_path, details) == updated_model, "修改模型默认尺寸或引用计数错误")
        check(request("GET", PLAN) == plan, "修改库内默认尺寸不应调整已放置家具")

        def replace_opening(original, **changes):
            return {"openings": [{**gap, **changes} if gap is original else gap for gap in openings]}

        def replace_item(original, **changes):
            return {"items": [{**item, **changes} if item is original else item for item in layout["items"]]}

        for edit, reason in (
            (replace_item(neighbor, x=301), "家具重叠"),
            (replace_item(tangent, x=197), "灯座进入门扇开启范围"),
            (replace_item(table, y=85), "斜放的桌子移动 1 厘米后撞灯"),
            (replace_item(fixture, rotation=315), "灯座旋转后撞桌"),
            (replace_item(fixture, depth=22), "灯座加深后撞桌"),
            (replace_item(fixture, height=281), "灯具高度超过墙高"),
            (replace_item(table, width=None), "桌宽显式传空值"),
            (replace_item(table, rotation=360), "旋转角度超出范围"),
            (replace_item(bench, x=40), "默认尺寸的长凳撞桌"),
            (replace_item(fixture, kind="chair"), "餐椅占用灯具绑定"),
            (replace_item(bench, material="plastic"), "材质不在目录内"),
            (replace_item(table, material=None), "材质显式传空值"),
            (replace_item(chair, color="#123"), "颜色使用三位简写"),
            (replace_item(chair, color="#12gg56"), "颜色包含非十六进制字符"),
            (replace_item(fixture, color=None), "颜色显式传空值"),
            (replace_item(bench, model_id=model["id"]), "内置家具带有自定义模型引用"),
            ({"surfaces": {**surfaces, "overrides": [wall, wall]}}, "同一面墙重复覆盖"),
            ({"surfaces": {**surfaces, "floor": {**finish, "scale": 9}}}, "贴图重复宽度过小"),
            ({"surfaces": {**surfaces, "floor": {**finish, "tile_height": 601}}}, "贴图重复高度过大"),
            ({"surfaces": {**surfaces, "floor": {**finish, "rotation": 360}}}, "贴图旋转角度无效"),
            ({"surfaces": {**surfaces, "floor": {**finish, "tiling": "other"}}}, "贴图平铺方式无效"),
            ({"surfaces": {**surfaces, "floor": {**finish, "offset_y": -1001}}}, "贴图偏移超出范围"),
            (replace_opening(door, hinge="start"), "换铰链后门扇撞灯"),
            (replace_opening(window, offset=101), "同墙门窗间距不足"),
            (replace_opening(window, sill=106), "窗顶超出墙高"),
            (replace_opening(slider, width=101), "推拉门距墙端不足"),
            (replace_opening(slider, direction="out"), "推拉门指定外开"),
            (replace_opening(double, hinge="start"), "双开门指定单侧铰链"),
            (replace_opening(double, direction="in"), "双开门内开与侧门相撞"),
            (replace_opening(outward, height=None), "门高显式传空值"),
        ):
            request("PUT", PLAN, {**plan, "rooms": [{**layout, **edit}]}, 422)
            check(request("GET", PLAN) == plan, f"{reason}应拒绝整次保存并保留原版本")

        # The outward single door on wall 4 opens into the adjoining room.
        hall_id = request("POST", ROOMS, {"name": "玄关"}, 201)["id"]
        hall = {
            "room_id": hall_id, "x": 0, "y": 180, "width": 220, "depth": 150, "height": 280,
            "openings": [], "items": [],
        }
        joined = request("PUT", PLAN, {**plan, "rooms": [layout, hall]})
        blocked = {**hall, "items": [{**neighbor, "x": 135, "y": 60}]}
        request("PUT", PLAN, {**joined, "rooms": [layout, blocked]}, 422)
        check(request("GET", PLAN) == joined, "外开门与邻室家具相撞时应保留原版本")
        request("DELETE", f"{ROOMS}/{hall_id}", status=204)
        plan = request("GET", PLAN)
        check(plan["rooms"] == [layout], "删除邻室后应保留本房间的门窗与灯具")
        as_member("GET", PLAN, status=403)
        as_member("PUT", PLAN, {**plan, "rooms": []}, 403)
        ground = {"id": "ground", "name": "1F", "elevation": 0, "rooms": []}
        basement = {"id": "basement", "name": "B1", "elevation": -300, "rooms": []}
        upper = {"id": "upper", "name": "2F", "elevation": 320, "rooms": [layout]}
        check(request("GET", LEVELS) == {"revision": plan["revision"], "levels": [{**ground, "rooms": [layout]}]},
              "单层户型应位于 1F")
        building = request("PUT", LEVELS, {"revision": plan["revision"], "levels": [basement, ground, upper]})
        check(building == {"revision": plan["revision"] + 1, "levels": [basement, ground, upper]},
              "迁至二楼时不应更改户型内容")
        request("PUT", PLAN, {"revision": building["revision"], "rooms": []}, 409)
        as_member("GET", LEVELS, status=403)
        as_member("PUT", LEVELS, building, 403)
        # Place a private flight and two openings across the other two floors.
        halls = [request("POST", ROOMS, {"name": name}, 201) for name in ("地下门厅", "一层门厅")]
        endpoints = [r["id"] for r in halls]

        def foyer(index):
            return {**hall, "room_id": endpoints[index], "y": 0, "width": 600, "depth": 500}

        link = {"lower_room_id": endpoints[0], "upper_room_id": endpoints[1], "upper_level_id": "ground"}
        links = [
            {**link, "id": "stairs", "kind": "stairs", "direction": "east",
             "x": 100, "y": 50, "width": 350, "depth": 100},
            {**link, "id": "atrium", "kind": "void", "x": 100, "y": 200, "width": 200, "depth": 200},
            {**link, "id": "opening", "kind": "opening", "x": 350, "y": 200, "width": 65, "depth": 90},
        ]
        connected = [{**basement, "rooms": [foyer(0)], "structures": links}, {**ground, "rooms": [foyer(1)]}, upper]
        building = request("PUT", LEVELS, {**building, "levels": connected})
        check(building["levels"] == connected, "跨层结构保存失败")
        request("DELETE", f"{ROOMS}/{endpoints[0]}", status=409)
        private = [{"room_id": r["id"], "name": r["name"], "kind": r["kind"], "access": "none"} for r in halls]
        check(lamp_calls() == [], "编辑户型不应触发真实设备操作")

        def check_lamp(state, access="control", stale=False):
            inventory = as_member("GET", devices)
            check(inventory["access"] == access and inventory["stale"] == stale, "设备权限或缓存状态错误")
            items = inventory["devices"]
            check(len(items) == 1 and items[0]["binding_id"] == binding_id, "房间内仅应包含已绑定的灯")
            entities = items[0]["entities"]
            check(len(entities) == 1 and entities[0]["entity_id"] == lamp
                  and entities[0]["state"] == state, "成员看到的灯光状态不正确")
            check(entities[0]["can_control"] == (access == "control" and not stale), "控制能力与权限不符")

        def switch_off():
            check_lamp("on")
            check(as_member("POST", control, turn_off)["confirmed"], "HA 未确认关灯")
            check_lamp("off")
            check(lamp_calls() == [{"entity_id": lamp, "service": "turn_off"}], "应只向绑定的灯发一次关灯命令")

        switch_off()
        before_restart = request("GET", HA)
        request("POST", "/api/auth/logout", status=204)
        request("GET", ROOMS, status=401)
        password = uuid4().hex
        request, as_member = start("--force-recreate")
        check(request("GET", SESSION) == {"setup_required": False, "user": None}, "重建后账户状态异常")
        check(request("POST", "/api/auth/login", owner) == admin, "重建后原管理员无法登录")
        check(request("GET", ROOMS) == [expected, *halls], "容器重建后房间数据不一致")
        check(request("GET", permissions) == controlled + private, "容器重建后授权不一致")
        check(as_member("POST", "/api/auth/login", reader) == member, "重建后原成员无法登录")
        check(as_member("GET", ROOMS) == [{**expected, "access": "control"}], "成员权限未持久化")
        check(request("GET", binding_path) == bindings, "重建后房间绑定发生变化")
        check(request("GET", MODELS) == [updated_model], "重建后模型库或引用计数发生变化")
        check(request("GET", model_path + "/file") == packed, "重建后模型数据发生变化")
        as_member("GET", model_path + "/file", status=403)
        check(request("GET", TEXTURES) == [updated_texture], "重建后贴图库或引用计数发生变化")
        check(request("GET", texture_path + "/file") == image, "重建后贴图内容发生变化")
        check(request("GET", texture_path + "/thumbnail") == thumbnail, "重建后缩略图发生变化")
        as_member("GET", texture_path + "/file", status=403)
        check(request("GET", LEVELS) == building, "重建后楼层、跨层结构、轮廓、门窗、贴图、家具或灯具绑定发生变化")
        projection = as_member("GET", PLAN + "/visible")["levels"]
        check(len(projection) == 1 and "structures" not in projection[0], "成员不应看到私有楼层和洞口")
        clear = {**building, "levels": [basement, ground, upper], "removed_room_ids": endpoints}
        request("PUT", LEVELS, clear, 422)
        building = request("PUT", LEVELS, {**clear, "removed_structure_ids": [s["id"] for s in links]})
        for endpoint in endpoints:
            request("DELETE", f"{ROOMS}/{endpoint}", status=204)
        # Move the room back before explicitly removing the two empty levels.
        first_floor = {**ground, "rooms": [layout]}
        moved = request("PUT", LEVELS, {**building, "levels": [basement, first_floor, {**upper, "rooms": []}]})
        single = request("PUT", LEVELS, {**moved, "levels": [first_floor], "removed_level_ids": ["upper", "basement"]})
        plan = {"revision": single["revision"], "rooms": [layout]}
        check(request("GET", PLAN) == plan, "移回一楼后单层接口应保留全部户型内容")

        # Wait for the startup refresh before requesting a manual sync.
        deadline = time.monotonic() + 15
        cached = request("GET", HA)
        while cached["status"] == "connected" and time.monotonic() < deadline:
            time.sleep(0.2)
            cached = request("GET", HA)
        check(cached["status"] == "offline" and cached["error"], "重建后未检测到 HA 离线")
        for key in ("url", "config_version", "devices", "entities"):
            check(cached[key] == before_restart[key], f"离线时应保留 HA 的 {key}")
        # A state event can finish refreshing the same snapshot during shutdown.
        check(before_restart["last_sync"] <= cached["last_sync"] <= cached["last_attempt"],
              "离线时应保留最后一次成功同步的时间")
        check_lamp("off", stale=True)
        as_member("POST", control, turn_on, 409)

        start_ha(connection)
        recovered = request("POST", f"{HA}/sync")
        check(recovered["status"] == "connected" and not recovered["error"]
              and recovered["last_sync"] > cached["last_sync"], "容器重建后无法使用已保存的 HA 凭据")
        check(lamp_calls() == [], "恢复时不应重放离线期间的命令")
        check(request("GET", binding_path) == bindings and request("GET", PLAN) == plan,
              "离线恢复不应改变设备绑定和户型")
        # The same request as the UI's token renewal must keep the existing
        # member's control URL and the 3D lamp without writing a new binding.
        endpoint = f"{HA}?config_version={version}"
        request("PUT", endpoint, {**connection, "replace_binding_ids": []}, 409)
        renewed = request("PUT", endpoint, {**connection, "replace_binding_ids": None})
        check(renewed["config_version"] > version and connection["token"] not in json.dumps(renewed),
              "同实例更新令牌后配置版本或响应异常")
        version = renewed["config_version"]
        check(request("GET", f"{BINDINGS}?config_version={version}") == bindings and request("GET", PLAN) == plan,
              "过期更换确认和同实例更新令牌不应改变设备绑定和户型")
        switch_off()
        request("PATCH", permissions, change("control", "view"))
        check_lamp("off", access="view")
        as_member("POST", control, turn_on, 403)
        revoked = request("PATCH", permissions, change("view", "none"))
        check(revoked == [{**grant, "access": "none"}], "权限撤销失败")
        check(as_member("GET", ROOMS) == [], "撤销后原会话仍能列出房间")
        check(as_member("GET", detail, status=404) == missing, "撤销后房间详情未隐藏")
        check(request("GET", detail) == expected, "撤销权限不应删除房间")

        check(as_member("GET", devices, status=404) == missing, "撤权后设备清单应隐藏")
        as_member("POST", control, turn_on, 404)
        check(lamp_calls() == [{"entity_id": lamp, "service": "turn_off"}], "越权操作不应送达 HA")

        request("DELETE", f"{HA}?config_version={version}", status=204)
        check(request("GET", f"{BINDINGS}?config_version=0") == [], "断开后仍有绑定")
        check(request("GET", devices)["devices"] == [], "断开后房间中仍有设备")
        detached = request("GET", PLAN)
        check(detached["rooms"] == [{**layout, **replace_item(fixture, binding_id=None)}]
              and detached["revision"] > plan["revision"], "断开 HA 后应保留户型和材质颜色并清除灯具绑定")
        reset_lamp = detached["rooms"][0]["items"][0]
        del reset_lamp["material"], reset_lamp["color"]
        restored = request("PUT", PLAN, detached)
        check(restored["rooms"] == detached["rooms"] and request("GET", PLAN) == restored,
              "恢复灯具默认外观后不应再返回材质或颜色，其他家具应保持原样")
        request("DELETE", model_path, status=409)
        restored["rooms"][0]["items"].remove(stool)
        del restored["rooms"][0]["surfaces"]["overrides"]
        one_use = request("PUT", PLAN, restored)
        check(request("GET", TEXTURES) == [{**updated_texture, "uses": 1}], "地板贴图应仍有一次引用")
        request("DELETE", texture_path, status=409)
        del one_use["rooms"][0]["surfaces"]
        cleared = request("PUT", PLAN, one_use)
        check(cleared["rooms"] == one_use["rooms"] and request("GET", PLAN) == cleared, "默认材质恢复失败")
        request("DELETE", texture_path, status=204)
        request("GET", texture_path + "/file", status=404)
        request("GET", texture_path + "/thumbnail", status=404)
        check(request("GET", TEXTURES) == [], "清除全部引用后应可删除贴图")
        request("DELETE", model_path, status=204)
        request("GET", model_path + "/file", status=404)
        check(request("GET", MODELS) == [], "移除全部引用后应可删除模型")
        check(request("GET", HA) == initial_ha, "断开 HA 后仍保留连接或设备")
        request("POST", f"{HA}/sync", status=409)
    finally:
        compose("down", "--volumes")
    print("Web、API、登录、房间授权与撤销、多层户型、HA 绑定与灯控、断线恢复、影院隔离与投屏配对、容器重建后的持久化验证通过。")


if __name__ == "__main__":
    main()
    subprocess.run([sys.executable, "-B", str(ROOT / "tests" / "lan_smoke.py")], cwd=ROOT, check=True)
