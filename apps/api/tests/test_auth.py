import secrets
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.database import connect
from app.security import COOKIE

AUTH = "/api/auth"
USERS = "/api/users"
ROOMS = "/api/rooms"


def account(name="成员"):
    return {"username": name, "password": secrets.token_urlsafe(16)}


def test_upgrade_preserves_existing_rooms_and_only_allows_one_admin(browser, database):
    database.parent.mkdir()
    with connect(database) as db:
        db.execute("""CREATE TABLE rooms (
            position INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL COLLATE NOCASE UNIQUE, kind TEXT NOT NULL, area REAL
        )""")
        db.execute("INSERT INTO rooms VALUES (1, 'original', '旧居', 'living', 26)")

    with browser() as first, browser() as second:
        assert first.get("/api/health").status_code == 200
        assert first.get(f"{AUTH}/session").json() == {"setup_required": True, "user": None}
        assert first.get(ROOMS).status_code == 401
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(
                lambda c: c.post(f"{AUTH}/setup", json=account()), (first, second)
            ))
        assert sorted(r.status_code for r in responses) == [201, 409]
        winner, loser = (first, second) if responses[0].status_code == 201 else (second, first)
        assert len(winner.get(USERS).json()) == 1
        assert winner.get(ROOMS).json() == [
            {"id": "original", "name": "旧居", "kind": "living", "area": 26}
        ]
        assert loser.get(f"{AUTH}/session").json() == {"setup_required": False, "user": None}


def test_secrets_are_not_returned_or_stored_in_cleartext(browser, owner, database):
    with browser("https://localhost:8443") as client:
        response = client.post(f"{AUTH}/setup", json=owner)
        assert response.status_code == 201
        user = response.json()
        assert user == {"id": user["id"], "username": owner["username"], "role": "admin", "enabled": True}
        assert client.get(f"{AUTH}/session").json() == {"setup_required": False, "user": user}
        cookie = response.headers["set-cookie"].lower()
        assert all(attr in cookie for attr in ("httponly", "secure", "samesite=strict", "max-age="))
        assert client.get(USERS).headers["cache-control"] == "no-store"
        token = client.cookies[COOKIE]
        response = client.post(USERS, json={**owner, "username": "家人"})
        assert response.status_code == 201
        assert response.json()["role"] == "member"
        assert client.get(USERS).json() == [user, response.json()]

        with connect(database) as db:
            hashes = [r[0] for r in db.execute("SELECT password_hash FROM users")]
            assert len(set(hashes)) == 2
            assert all(h.startswith("scrypt-v1$") for h in hashes)
            assert db.execute("SELECT length(digest) FROM sessions").fetchone()[0] == 32
        assert owner["password"].encode() not in database.read_bytes()
        assert token.encode() not in database.read_bytes()


def test_logout_rotation_and_expiry(client, owner, database, browser):
    with browser() as replay:
        replay.cookies.set(COOKIE, client.cookies[COOKIE], path="/api")
        assert replay.get(ROOMS).status_code == 200
        assert client.post(f"{AUTH}/login", json=owner).status_code == 200
        assert replay.get(ROOMS).status_code == 401
        replay.cookies.set(COOKIE, client.cookies[COOKIE], path="/api")
        assert client.post(f"{AUTH}/logout").status_code == 204
        assert COOKIE not in client.cookies
        assert replay.get(ROOMS).status_code == 401
        assert client.post(f"{AUTH}/login", json=owner).status_code == 200
        with connect(database) as db:
            db.execute("UPDATE sessions SET expires_at = 0")
        assert client.get(ROOMS).status_code == 401
        assert client.get(f"{AUTH}/session").json()["user"] is None


def test_anonymous_requests_are_rejected(browser):
    with browser() as anonymous:
        for response in (
            anonymous.get(ROOMS),
            anonymous.get(f"{ROOMS}/example"),
            anonymous.post(ROOMS, json={"name": "客厅"}),
            anonymous.put(f"{ROOMS}/example", json={"name": "客厅"}),
            anonymous.delete(f"{ROOMS}/example"),
            anonymous.get(USERS),
            anonymous.post(USERS, json=account()),
            anonymous.patch(f"{USERS}/example", json={"enabled": False}),
            anonymous.post(f"{AUTH}/password", json={
                "current_password": "unknown", "new_password": secrets.token_urlsafe(16),
            }),
        ):
            assert response.status_code == 401


def test_member_read_only_and_admin_changes_revoke_sessions(client, browser):
    room = client.post(ROOMS, json={"name": "书房"}).json()
    room_url = f"{ROOMS}/{room['id']}"
    data = account()
    new_user = client.post(USERS, json={**data, "role": "member"}).json()
    url = f"{USERS}/{new_user['id']}"
    with browser() as member:
        assert member.post(f"{AUTH}/login", json=data).json() == new_user
        assert member.get(ROOMS).json() == []
        grant = {"room_id": room["id"], "previous": "none", "access": "view"}
        assert client.patch(f"{url}/room-permissions", json={"changes": [grant]}).status_code == 200
        assert member.get(ROOMS).json() == [{**room, "access": "view"}]
        assert member.get(room_url).json() == {**room, "access": "view"}
        for response in (
            member.post(ROOMS, json={"name": "卧室"}),
            member.put(room_url, json={"name": "卧室"}),
            member.delete(room_url),
            member.get(USERS),
            member.post(USERS, json=account("其他")),
            member.patch(url, json={"role": "admin"}),
        ):
            assert response.status_code == 403
        assert client.get(ROOMS).json() == [room]
        assert client.patch(url, json={"enabled": False}).json() == {**new_user, "enabled": False}
        assert member.get(ROOMS).status_code == 401
        disabled = member.post(f"{AUTH}/login", json=data)
        assert disabled.status_code == 401
        assert disabled.json() == member.post(f"{AUTH}/login", json=account("不存在")).json()
        assert client.patch(url, json={"enabled": True}).json() == new_user
        assert member.get(ROOMS).status_code == 401
        assert member.post(f"{AUTH}/login", json=data).status_code == 200
        assert client.patch(url, json={"role": "admin"}).json()["role"] == "admin"
        assert member.get(ROOMS).status_code == 401
        assert member.post(f"{AUTH}/login", json=data).status_code == 200
        assert member.get(USERS).status_code == 200
        new_password = secrets.token_urlsafe(16)
        reset = client.patch(url, json={"password": new_password})
        assert reset.json() == {**new_user, "role": "admin"}
        assert member.get(ROOMS).status_code == 401
        assert member.post(f"{AUTH}/login", json=data).status_code == 401
        assert member.post(f"{AUTH}/login", json={**data, "password": new_password}).status_code == 200


def test_self_password_change_revokes_all_sessions(client, browser):
    data = account()
    client.post(USERS, json=data)
    with browser() as one, browser() as two:
        for member in (one, two):
            assert member.post(f"{AUTH}/login", json=data).status_code == 200
        password = " " + secrets.token_urlsafe(16) + " "
        wrong = {"current_password": secrets.token_urlsafe(16), "new_password": password}
        assert one.post(f"{AUTH}/password", json=wrong).status_code == 400
        assert one.get(ROOMS).status_code == 200
        change = {"current_password": data["password"], "new_password": password}
        assert one.post(f"{AUTH}/password", json=change).status_code == 204
        assert COOKIE not in one.cookies
        assert two.get(ROOMS).status_code == 401
        assert one.post(f"{AUTH}/login", json=data).status_code == 401
        assert one.post(f"{AUTH}/login", json={**data, "password": password.strip()}).status_code == 401
        assert one.post(f"{AUTH}/login", json={**data, "password": password}).status_code == 200
        assert client.get(USERS).status_code == 200


def test_admin_cannot_disable_demote_or_reset_self(client):
    user = client.get(USERS).json()[0]
    for patch in ({"role": "member"}, {"enabled": False}, {"password": secrets.token_urlsafe(16)}):
        assert client.patch(f"{USERS}/{user['id']}", json=patch).status_code == 403
    assert client.get(USERS).json() == [user]


def test_two_admins_cannot_demote_each_other_simultaneously(client, browser):
    second = account("另一管理员")
    client.post(USERS, json={**second, "role": "admin"})
    a, b = client.get(USERS).json()
    with browser() as other:
        assert other.post(f"{AUTH}/login", json=second).status_code == 200
        with ThreadPoolExecutor(2) as pool:
            updates = [
                pool.submit(c.patch, f"{USERS}/{target['id']}", json={"role": "member"})
                for c, target in ((client, b), (other, a))
            ]
        assert sorted(f.result().status_code for f in updates) == [200, 401]
        assert sorted(c.get(USERS).status_code for c in (client, other)) == [200, 401]


def test_user_validation_and_no_secret_echo(client):
    valid = account("  中文 Home  ")
    response = client.post(USERS, json=valid)
    assert response.json()["username"] == "中文 Home"
    assert client.post(USERS, json=account("中文 home")).status_code == 409
    for bad in (
        {"username": "  "}, {"username": "名" * 33}, {"password": "x" * 9},
        {"password": "x" * 129}, {"role": "visitor"}, {"enabled": True},
    ):
        response = client.post(USERS, json={**valid, **bad})
        assert response.status_code == 422
        assert valid["password"] not in response.text
        assert list(response.json()) == ["detail"]
    for bad in ({}, {"enabled": None}, {"enabled": 1}, {"role": "owner"}, {"username": "abc"}):
        assert client.patch(f"{USERS}/unknown", json=bad).status_code == 422
    assert client.patch(f"{USERS}/unknown", json={"role": "admin"}).status_code == 404


def test_failures_are_limited_across_clients_and_expire(client, database, owner, browser):
    with browser() as stranger:
        for _ in range(5):
            assert stranger.post(f"{AUTH}/login", json=account(owner["username"])).status_code == 401
        blocked = client.post(f"{AUTH}/login", json=owner)
        assert blocked.status_code == 429
        assert "retry-after" in blocked.headers
        with connect(database) as db:
            db.execute("UPDATE login_failures SET failed_at = failed_at - 61")
        assert client.post(f"{AUTH}/login", json=owner).status_code == 200


def test_local_origin_and_custom_header_required_for_writes(browser, owner):
    with browser("http://localhost:8126") as c:
        assert c.get("/api/health", headers={"host": "external.example"}).status_code == 400
        assert c.get("/api/health", headers={"host": "localhost.attacker.example"}).status_code == 400
        assert c.get("/api/health", headers={"host": "[::1]:8000"}).status_code == 200
        for headers in (
            {"origin": "http://external.example"}, {"origin": "null"},
            {"origin": "http://localhost:3333"}, {"origin": "https://localhost:8126"},
            {"sec-fetch-site": "cross-site"}, {"sec-fetch-site": "same-site"},
            {"X-Smart-Home": "0"},
        ):
            assert c.post(f"{AUTH}/setup", json=owner, headers=headers).status_code == 403
        del c.headers["X-Smart-Home"]
        assert c.post(f"{AUTH}/setup", json=owner).status_code == 403
        headers = {"origin": "http://localhost:8126", "X-Smart-Home": "1", "sec-fetch-site": "same-origin"}
        assert c.post(f"{AUTH}/setup", json=owner, headers=headers).status_code == 201
        assert c.post(ROOMS, json={"name": "客厅"}).status_code == 403
        assert c.delete(f"{ROOMS}/unknown").status_code == 403
        assert c.patch(f"{USERS}/unknown", json={"enabled": True}).status_code == 403
        assert "access-control-allow-origin" not in c.options(USERS).headers


@pytest.mark.parametrize("address, port", [
    (None, "8443"), ("", None), ("0.0.0.0", None), ("127.0.0.1", None),
    ("172.32.1.1", None), ("100.64.0.1", None), ("169.254.2.1", None),
    ("home.local", None), ("::1", None), ("192.168.0.1:8443", None),
    ("10.1.1.2", ""), ("10.1.1.2", "0443"), ("10.1.1.2", "0"), ("10.1.1.2", "65536"),
])
def test_invalid_lan_settings_fail_before_initialization(browser, database, monkeypatch, address, port):
    for key, value in (("SMART_HOME_LAN_IP", address), ("SMART_HOME_HTTPS_PORT", port)):
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match="SMART_HOME_"), browser():
        pytest.fail("invalid settings reached startup")
    assert not database.exists()


def test_lan_requires_opt_in_exact_host_tls_and_origin(browser, owner, monkeypatch):
    monkeypatch.delenv("SMART_HOME_LAN_IP", raising=False)
    monkeypatch.delenv("SMART_HOME_HTTPS_PORT", raising=False)
    host = "192.168.10.15:8443"
    origin = "https://" + host
    proxy = {"x-forwarded-proto": "https"}
    with browser(origin) as disabled:
        assert disabled.get("/api/health", headers=proxy).status_code == 400
    monkeypatch.setenv("SMART_HOME_LAN_IP", "192.168.10.15")
    # The reverse proxy talks plain HTTP to the API even when serving HTTPS.
    with browser("http://" + host) as lan:
        for headers in (
            {}, {"x-forwarded-proto": "http"}, {"x-forwarded-proto": "https,http"},
            {"forwarded": "proto=https"}, {"x-forwarded-host": host},
            [("x-forwarded-proto", "https")] * 2,
            [("host", host), ("host", host), ("x-forwarded-proto", "https")],
        ):
            assert lan.get("/api/health", headers=headers).status_code == 400
        lan.headers.update(proxy)
        for other in ("192.168.10.15", "192.168.10.15:8444", "192.168.10.16:8443", "localhost"):
            assert lan.get("/api/health", headers={"host": other}).status_code == 400
        assert lan.get("/api/health").status_code == 200
        assert lan.get(ROOMS).status_code == 401
        for headers in (
            {}, {"origin": "null"}, {"origin": "http://" + host},
            {"origin": "https://192.168.10.15"}, {"origin": "https://localhost"},
            {"origin": origin, "sec-fetch-site": "cross-site"},
            {"origin": origin, "x-smart-home": "0"},
            [("origin", origin)] * 2,
            [("origin", origin), ("x-smart-home", "1"), ("x-smart-home", "1")],
            [("origin", origin), ("sec-fetch-site", "same-origin"), ("sec-fetch-site", "same-site")],
        ):
            assert lan.post(ROOMS, json={"name": "书房"}, headers=headers).status_code == 403
        lan.headers.update({"origin": origin, "sec-fetch-site": "same-origin"})
        assert lan.post(ROOMS, json={"name": "书房"}).status_code == 401
        setup = lan.post(f"{AUTH}/setup", json=owner)
        assert setup.status_code == 403 and "本机" in setup.json()["detail"]
        assert lan.get(f"{AUTH}/session").json() == {"setup_required": True, "user": None}


@pytest.mark.parametrize("ip, port", [("10.2.0.5", "443"), ("172.31.2.1", "9443")])
def test_lan_sessions_bound_to_entry_and_secure_on_issue_and_clear(browser, owner, monkeypatch, ip, port):
    monkeypatch.setenv("SMART_HOME_LAN_IP", ip)
    monkeypatch.setenv("SMART_HOME_HTTPS_PORT", port)
    origin = f"https://{ip}" + ("" if port == "443" else f":{port}")
    proxy = {"origin": origin, "x-forwarded-proto": "https"}

    def check_cookie(response, status):
        assert response.status_code == status
        cookie = response.headers["set-cookie"].lower()
        for attr in ("secure", "httponly", "samesite=strict", "path=/api"):
            assert attr in cookie
        assert ("max-age=0" in cookie) == (status == 204)

    with browser() as local, browser(origin) as lan:
        user = local.post(f"{AUTH}/setup", json=owner).json()
        lan.headers.update(proxy)
        # Check Set-Cookie on the internal hop where request.url initially uses HTTP.
        with browser(origin.replace("https:", "http:")) as upstream:
            check_cookie(upstream.post(f"{AUTH}/login", json=owner, headers=proxy), 200)
        check_cookie(lan.post(f"{AUTH}/login", json=owner), 200)
        assert lan.get(f"{AUTH}/session").json()["user"] == user
        token = lan.cookies[COOKIE]
        assert local.get(ROOMS, headers={"cookie": f"{COOKIE}={token}"}).status_code == 401
        local_token = local.cookies[COOKIE]
        assert lan.get(ROOMS, headers={"cookie": f"{COOKIE}={local_token}"}).status_code == 401
        assert lan.post(ROOMS, json={"name": "客厅"}, headers={"origin": "https://other"}).status_code == 403
        assert local.get(ROOMS).json() == []
        assert lan.post(ROOMS, json={"name": "客厅"}).status_code == 201
        assert local.get(ROOMS).json() == lan.get(ROOMS).json()
        check_cookie(lan.post(f"{AUTH}/logout"), 204)
        assert COOKIE not in lan.cookies
        assert lan.get(ROOMS, headers={"cookie": f"{COOKIE}={token}"}).status_code == 401
        assert local.get(ROOMS).status_code == 200
        check_cookie(lan.post(f"{AUTH}/login", json=owner), 200)
        change = {"current_password": owner["password"], "new_password": secrets.token_urlsafe(16)}
        check_cookie(lan.post(f"{AUTH}/password", json=change), 204)
        assert local.get(ROOMS).status_code == 401
        assert COOKIE not in lan.cookies


def test_lan_port_change_keeps_only_the_local_session_valid(browser, owner, monkeypatch):
    ip = "10.2.0.9"
    monkeypatch.setenv("SMART_HOME_LAN_IP", ip)
    monkeypatch.setenv("SMART_HOME_HTTPS_PORT", "8443")
    with browser() as local:
        assert local.post(f"{AUTH}/setup", json=owner).status_code == 201
        local_cookie = local.cookies[COOKIE]
    origin = f"https://{ip}:8443"
    with browser(origin) as phone:
        headers = {"origin": origin, "x-forwarded-proto": "https"}
        assert phone.post(f"{AUTH}/login", json=owner, headers=headers).status_code == 200
        phone_cookie = phone.cookies[COOKIE]
    # Browsers share cookies across ports on the same host.
    monkeypatch.setenv("SMART_HOME_HTTPS_PORT", "9443")
    with browser(f"https://{ip}:9443") as moved, browser() as local:
        moved.cookies.set(COOKIE, phone_cookie, path="/api")
        local.cookies.set(COOKIE, local_cookie, path="/api")
        assert moved.get(ROOMS, headers={"x-forwarded-proto": "https"}).status_code == 401
        assert local.get(ROOMS).status_code == 200
