"""Exercise only the disposable controller and cn_probe lamp on the isolated test network."""

from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets

HA = "http://ha:8123"
LIGHT = "light.cn_probe"


def _require(ok, message):
    if not ok:
        raise RuntimeError(message)


def _client(token):
    # Use fixed peers, never system proxies or redirects. Keep the HA bearer and
    # controller session on separate connections, and don't echo request bodies.
    headers = {"X-Smart-Home": "1", "Origin": "http://127.0.0.1:8080", "Content-Type": "application/json"}

    def request(method, path, body=None):
        lamp = path == f"/api/states/{LIGHT}"
        target = "ha:8123" if lamp else "127.0.0.1:8080"
        auth = {"Authorization": f"Bearer {token}"} if lamp else headers
        with closing(HTTPConnection(target, timeout=20)) as conn:
            conn.request(method, path, json.dumps(body).encode() if body is not None else None, auth)
            response = conn.getresponse()
            _require(response.status in (200, 201), f"{method} {path} 返回 {response.status}")
            if not lamp and (cookie := response.getheader("Set-Cookie")):
                headers["Cookie"] = cookie.split(";", 1)[0]
            return json.load(response)

    return request


def _connection(request, token, initial):
    current = request("GET", "/api/ha")
    if initial:
        _require(current["url"] is None, "测试中控已连接其他实例")
    else:
        _require(current["url"] == HA, "原 HA 连接丢失或地址已变更")
        current = request("POST", "/api/ha/sync")
    if initial or current["status"] == "auth_failed":
        # Renew only at the original address. Supplying replace_binding_ids
        # would request a destructive instance replacement.
        current = request("PUT", f"/api/ha?config_version={current['config_version']}",
                          {"url": HA, "token": token})
    _require(current["status"] == "connected", "本次 HA 同步未成功")
    entity = next((e for e in current["entities"] if e["entity_id"] == LIGHT), None)
    _require(entity and entity["can_control"] and entity["device_id"], "未找到可控且已登记的测试灯")
    return current, entity


def check(token: str, state: Path, *, initial: bool) -> dict:
    """Set up one test household, then strictly verify its identity on subsequent runs."""
    request = _client(token)
    _require(request("GET", "/api/auth/session")["setup_required"] is initial, "中控首次设置状态不符")
    if initial:
        _require(not state.exists(), "已存在测试家庭记录")
        login = {"username": "cn_probe", "password": secrets.token_urlsafe(24)}
        user = request("POST", "/api/auth/setup", login)
    else:
        saved = json.loads(state.read_text())
        user = request("POST", "/api/auth/login", saved["login"])
        _require(user["id"] == saved["user_id"], "管理员身份已变更")

    current, entity = _connection(request, token, initial)
    version = current["config_version"]
    if initial:
        room = request("POST", "/api/rooms", {"name": "离线验证", "kind": "study"})
        bindings = request("PUT", "/api/bindings", {
            "kind": "device", "target_id": entity["device_id"], "room_id": room["id"],
            "previous_id": None, "config_version": version,
        })
        _require(len(bindings) == 1, "测试灯绑定失败")
        saved = {"login": login, "user_id": user["id"], "room": room, "binding": bindings[0]}
        with os.fdopen(os.open(state, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            json.dump(saved, stream)

    room_id = saved["room"]["id"]
    binding = saved["binding"]
    _require(request("GET", f"/api/rooms/{room_id}") == saved["room"], "原房间未恢复")
    _require(binding["target_id"] == entity["device_id"] and binding["room_id"] == room_id
             and binding in request("GET", f"/api/bindings?config_version={version}"), "原设备绑定未恢复")

    # Start with a real transition, not a no-op. Restore the previous light
    # state and require the upstream device to agree after each command.
    original = entity["state"]
    for desired in ("off" if original == "on" else "on", original):
        result = request("POST", f"/api/rooms/{room_id}/devices/{binding['id']}/control",
                         {"entity_id": LIGHT, "state": desired})
        _require(result["confirmed"], "中控未确认灯光状态")
        observed = request("GET", f"/api/states/{LIGHT}")
        _require(observed["state"] == desired, "HA 灯光回报与指令不一致")
    return {"ha_version": current["version"], "probe_version": observed["attributes"]["probe_version"],
            "room_id": room_id, "binding_id": binding["id"], "controlled": True}
