import secrets
from concurrent.futures import ThreadPoolExecutor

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
