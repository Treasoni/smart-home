"""Exercise LAN TLS and two sessions through a loopback-only Compose test port."""

import json
import socket
import ssl
import time
from contextlib import closing
from http.client import HTTPConnection
from http.cookies import SimpleCookie


class _LoopbackTLS(HTTPConnection):
    """Keep the external IP for certificate and Host checks, overriding only TCP routing."""

    def __init__(self, ip, port, context):
        super().__init__(ip, port, timeout=8)
        self.context = context

    def connect(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=self.timeout) as raw:
            self.sock = self.context.wrap_socket(raw, server_hostname=self.host)


def _check(ok, message):
    if not ok:
        raise AssertionError(message)


def _frame(response, sock, deadline):
    """Read one SSE record from the original socket, without reconnecting."""
    kind, data = b"message", []
    while True:
        remaining = deadline - time.monotonic()
        _check(remaining > 0, "HTTPS 设备事件流未按时送达")
        sock.settimeout(remaining)
        line = response.readline(65536)
        _check(line.endswith(b"\n"), "HTTPS 设备事件流中断或单行过长")
        if line.startswith(b"event:"):
            kind = line[6:].strip()
        elif line.startswith(b"data:"):
            data.append(line[5:].strip())
        elif not line.strip() and data:
            return kind, json.loads(b"\n".join(data))


def _session_cookie(headers, *, expired=False):
    cookies = SimpleCookie(headers.get("Set-Cookie", ""))
    _check(len(cookies) == 1, "应收到一个会话 Cookie")
    cookie = next(iter(cookies.values()))
    _check(cookie["secure"] and cookie["httponly"] and cookie["samesite"].lower() == "strict"
           and cookie["path"] == "/api" and not cookie["domain"], "HTTPS 会话 Cookie 属性错误")
    if expired:
        _check(cookie["max-age"] == "0", "退出未清除会话 Cookie")
    else:
        _check(cookie.value and int(cookie["max-age"]) > 0, "缺少有效会话")
    return f"{cookie.key}={cookie.coded_value}"


def probe(ip, port, ca_file, reader, control, calls):
    """Use only the disposable member, lamp, root CA and API created by compose_smoke."""
    trusted = ssl.create_default_context(cafile=str(ca_file))
    origin = f"https://{ip}:{port}"
    session = "/api/auth/session"
    lamp = "light.floor_lamp"
    devices = control.rsplit("/", 2)[0]
    room_id = devices.split("/")[-2]
    events = f"/api/device-events?room_id={room_id}"
    off = {"entity_id": lamp, "state": "off"}
    on = {"entity_id": lamp, "state": "on"}

    def request(method, path, body=None, *, cookie=None, replace=None, expected=(200,)):
        headers = {"Origin": origin, "X-Smart-Home": "1"} if method == "POST" else {}
        if cookie:
            headers["Cookie"] = cookie
        if body is not None:
            headers["Content-Type"] = "application/json"
        headers.update(replace or {})
        with closing(_LoopbackTLS(ip, port, trusted)) as conn:
            conn.request(method, path, json.dumps(body) if body is not None else None,
                         {k: v for k, v in headers.items() if v is not None})
            with conn.getresponse() as response:
                _check(response.status in expected,
                       f"HTTPS {method} {path} 预期 {expected}，实际 {response.status}")
                data = response.read()
                if response.status == 200 and path.startswith("/api/"):
                    data = json.loads(data)
                return data, response.headers

    # Only retry initial connection failures while the VM publishes the port.
    deadline = time.monotonic() + 15
    while True:
        try:
            health, _ = request("GET", "/api/health")
            break
        except (ConnectionError, TimeoutError, ssl.SSLEOFError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)
    _check(health["status"] == "ok", "HTTPS API 健康检查失败")
    page, _ = request("GET", "/")
    _check(b'id="root"' in page and b"<html data-home-lan" in page, "HTTPS 未提供独立的家居首页")
    for path in ("/cinema", "/cinema/tv", "/setup", "/api/admin/session", "/api/cinema/trending",
                 "/internal/cinema-access", "/internal/setup-access"):
        request("GET", path, expected=(404,))
    request("POST", "/api/cinema/cast/devices", {}, expected=(404,))
    for name, context in ((ip, ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)), ("192.0.2.1", trusted)):
        with closing(_LoopbackTLS(name, port, context)) as conn:
            try:
                conn.connect()
            except ssl.SSLCertVerificationError:
                continue
            raise AssertionError("未信任根证书或访问地址错误时应拒绝连接")

    _check(request("GET", session)[0] == {"setup_required": False, "user": None}, "匿名会话异常")
    request("POST", "/api/auth/setup", reader, expected=(403,))
    request("POST", control, off, expected=(401,))
    request("GET", events, expected=(401,))

    def login():
        user, headers = request("POST", "/api/auth/login", reader)
        token = _session_cookie(headers)
        _check(user["role"] == "member" and request("GET", session, cookie=token)[0]["user"] == user,
               "HTTPS 成员登录或刷新失败")
        return token

    def logout(token, command):
        _, headers = request("POST", "/api/auth/logout", cookie=token, expected=(204,))
        _session_cookie(headers, expired=True)
        _check(request("GET", session, cookie=token)[0]["user"] is None, "退出后旧会话仍有效")
        request("POST", control, command, cookie=token, expected=(401,))

    phone, tablet = login(), login()
    _check(phone != tablet, "两端会话未独立签发")
    for host in ("localhost", f"127.0.0.1:{port}", ip, f"other.invalid:{port}"):
        request("GET", "/", replace={"Host": host}, expected=(400,))
        request("POST", control, off, cookie=phone, expected=(400,),
                replace={"Host": host, "X-Forwarded-Host": f"{ip}:{port}", "X-Forwarded-Proto": "https"})

    for headers in (
        {"Origin": None}, {"Origin": "null"}, {"Origin": "https://other.invalid"},
        {"Origin": f"https://{ip}"}, {"Origin": f"http://{ip}:{port}", "X-Forwarded-Proto": "http"},
        {"Origin": "http://localhost", "Forwarded": "proto=http;host=localhost", "X-Forwarded-Host": "localhost"},
        {"Sec-Fetch-Site": "cross-site"}, {"X-Smart-Home": None},
    ):
        request("POST", control, off, cookie=phone, replace=headers, expected=(403,))
    _check(calls() == [], "未授权请求不应产生 HA 调用")

    def matches(room, command):
        return room is not None and not room["stale"] and any(
            e["entity_id"] == lamp and e["state"] == command["state"] and e["can_control"]
            for device in room["devices"] for e in device["entities"]
        )

    def readback(observer, command):
        # A concurrent HA update can defer confirmation. Read back without retrying a write.
        deadline = time.monotonic() + 8
        while True:
            room, _ = request("GET", devices, cookie=observer)
            if matches(room, command):
                return
            _check(time.monotonic() < deadline, "HTTPS 灯控后状态未同步")
            time.sleep(0.2)

    with closing(_LoopbackTLS(ip, port, trusted)) as conn:
        conn.request("GET", events, headers={"Cookie": tablet, "Accept": "text/event-stream", "Origin": origin})
        sock = conn.sock
        with conn.getresponse() as response:
            _check(response.status == 200 and response.headers.get_content_type() == "text/event-stream"
                   and "no-store" in response.headers.get("Cache-Control", ""),
                   "HTTPS 设备事件流响应错误")
            version = 0

            def next_room(deadline):
                nonlocal version
                kind, data = _frame(response, sock, deadline)
                if kind == b"heartbeat":
                    return None
                expected = "snapshot" if not version else "update"
                _check(kind == b"message" and data["type"] == expected and data["version"] == version + 1,
                       "HTTPS 设备事件类型或版本错误")
                version = data["version"]
                _check(set(data["rooms"]) == {room_id} and not data["removed"], "设备推送超出授权范围")
                return data["rooms"][room_id]

            _check(matches(next_room(time.monotonic() + 5), on), "平板首帧灯态错误")
            # Exercise the production proxy past its ordinary 20-second idle timeout.
            idle = time.monotonic()
            while (room := next_room(idle + 15)) is not None:
                _check(matches(room, on), "空闲期间灯态发生变化")
            time.sleep(max(0, idle + 21 - time.monotonic()))
            start = time.monotonic()
            request("POST", control, off, cookie=phone)
            while True:
                room = next_room(start + 1.5)
                if matches(room, off):
                    break
            print(f"HTTPS 事件流空闲 21 秒后跨端关灯推送用时 {(time.monotonic() - start) * 1000:.1f} 毫秒。")
    readback(tablet, off)
    logout(phone, on)
    request("POST", control, on, cookie=tablet)
    readback(tablet, on)
    logout(tablet, off)
    _check(calls() == [{"entity_id": lamp, "service": "turn_" + state} for state in ("off", "on")],
           "HTTPS 灯控应仅产生一次关灯和一次开灯")
