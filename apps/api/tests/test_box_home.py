"""LAN onboarding and the private cinema authorization subrequests."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import secrets
import sqlite3

import pytest

from app.lan_authority import PUBLIC_HOME_COOKIE
from app.security import COOKIE

HOST = "192.168.1.20"
ORIGIN = f"https://{HOST}:8443"


@pytest.fixture
def box(browser, monkeypatch):
    monkeypatch.setenv("SMART_HOME_LAN_IP", HOST)
    monkeypatch.setenv("SMART_HOME_BOX", "1")
    monkeypatch.setenv("SMART_HOME_COMBINED", "1")

    @contextmanager
    def open_box():
        with browser(ORIGIN) as client:
            client.headers.update({"origin": ORIGIN, "x-forwarded-proto": "https"})
            yield client

    return open_box


@pytest.mark.parametrize("combined", ["0", "1"])
def test_lan_first_registration_once(box, monkeypatch, owner, combined):
    monkeypatch.setenv("SMART_HOME_COMBINED", combined)
    with box() as first, box() as second:
        assert first.get("/api/auth/session").json() == {"box": True, "setup_required": True, "user": None}
        for headers in ({"origin": "https://evil.invalid"}, {"x-smart-home": ""}):
            assert first.post("/api/auth/setup", headers=headers, json=owner).status_code == 403
        assert first.post("/api/auth/setup", json={**owner, "password": "short"}).status_code == 422
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda client: client.post("/api/auth/setup", json=owner), (first, second)))
        assert sorted(response.status_code for response in results) == [201, 409]
        created = next(response for response in results if response.status_code == 201)
        assert created.json()["role"] == "admin"
        assert ("cinema" in created.json()) is (combined == "1")
        if combined != "1":
            assert first.get("/internal/watch").status_code == 404
    with box() as restarted:
        assert restarted.post("/api/auth/setup", json=owner).status_code == 409
        assert restarted.post("/api/auth/login", json=owner).status_code == 200
        assert len(restarted.get("/api/users").json()) == 1


def test_cinema_grant_is_separate_and_revocable(box, browser, owner, database):
    relative = {"username": "家人", "password": secrets.token_urlsafe(16)}
    with box() as admin, box() as viewer, browser() as loopback:
        assert admin.get("/internal/manage").status_code == 401
        assert admin.get("/internal/watch").status_code == 401
        assert loopback.get("/internal/watch").status_code == 404
        response = admin.post("/api/auth/setup", json=owner)
        assert response.json()["cinema"] is True
        assert admin.get("/internal/manage").status_code == 204
        assert admin.get("/internal/watch").status_code == 204
        assert admin.get("/internal/watch").content == b""
        cookie = next(item for item in admin.cookies.jar if item.name == COOKIE)
        assert cookie.secure and cookie.path == "/"
        assert "httponly" in response.headers["set-cookie"].lower()
        assert "samesite=strict" in response.headers["set-cookie"].lower()
        assert admin.post("/api/users", json={**relative, "cinema": True}).status_code == 422
        member = admin.post("/api/users", json=relative).json()
        assert member["cinema"] is False
        url = "/api/users/" + member["id"]
        assert viewer.post("/api/auth/login", json=relative).json() == member
        assert viewer.get("/internal/watch").status_code == 403
        assert viewer.patch(url, json={"cinema": True}).status_code == 403
        assert admin.patch(url, json={"cinema": "false"}).status_code == 422
        assert admin.patch(url, json={"cinema": True}).json()["cinema"] is True
        assert admin.get("/api/users").json()[-1]["cinema"] is True
        assert viewer.get("/api/auth/session").json()["user"]["cinema"] is True
        assert viewer.get("/internal/watch").status_code == 204
        assert viewer.get("/internal/manage").status_code == 403
        assert viewer.get("/api/rooms").json() == []
        assert admin.patch(url, json={"cinema": False}).json()["cinema"] is False
        assert viewer.get("/internal/watch").status_code == 403
        assert viewer.get("/api/rooms").status_code == 200
        assert admin.get("/internal/watch").status_code == 204
        assert admin.patch(url, json={"cinema": True}).status_code == 200
        assert admin.patch(url, json={"enabled": False}).status_code == 200
        assert viewer.get("/internal/watch").status_code == 401
        assert admin.patch(url, json={"enabled": True, "role": "admin"}).status_code == 200
        assert admin.patch(url, json={"cinema": False}).status_code == 409
        assert admin.patch(url, json={"role": "member"}).json()["cinema"] is False
        assert viewer.post("/api/auth/login", json=relative).status_code == 200
        assert viewer.get("/internal/watch").status_code == 403
        token = admin.cookies[COOKIE]
        assert admin.post("/api/auth/logout").status_code == 204
        assert COOKIE not in admin.cookies
        assert admin.get("/internal/manage", headers={"cookie": f"{COOKIE}={token}"}).status_code == 401
        with sqlite3.connect(database) as db:
            db.execute("UPDATE sessions SET expires_at=0")
        assert viewer.get("/internal/watch").status_code == 401


def test_switching_modes_does_not_duplicate_or_inherit_cookies(box, monkeypatch, owner):
    monkeypatch.setenv("SMART_HOME_COMBINED", "0")
    with box() as home:
        home.post("/api/auth/setup", json=owner)
        member = home.post("/api/users", json={**owner, "username": "成员"}).json()
        assert "cinema" not in member
        assert home.patch("/api/users/" + member["id"], json={"cinema": True}).status_code == 404
        cookies = home.cookies
    monkeypatch.setenv("SMART_HOME_COMBINED", "1")
    with box() as both:
        both.cookies.update(cookies)
        assert both.get("/api/auth/session").json()["user"] is None
        assert both.post("/api/auth/login", json=owner).status_code == 200
        assert [c.path for c in both.cookies.jar if c.name == COOKIE] == ["/"]
        assert both.get("/internal/watch").status_code == 204
        cookies = both.cookies
    monkeypatch.setenv("SMART_HOME_COMBINED", "0")
    with box() as home:
        home.cookies.update(cookies)
        assert home.get("/api/auth/session").json()["user"] is None
        assert home.post("/api/auth/login", json=owner).status_code == 200
        assert [c.path for c in home.cookies.jar if c.name == COOKIE] == ["/api"]


@pytest.fixture
def automatic(monkeypatch):
    monkeypatch.setenv("SMART_HOME_BOX", "1")
    monkeypatch.setenv("SMART_HOME_COMBINED", "1")
    monkeypatch.setenv("SMART_HOME_AUTO_LAN", "1")
    monkeypatch.setenv("SMART_HOME_LAN_HOST", "smart-home-1a2b3c4d.local")
    monkeypatch.delenv("SMART_HOME_LAN_IP", raising=False)


def test_auto_lan_first_admin_is_unique_across_addresses(automatic, browser, owner):
    origins = (ORIGIN, "https://192.168.1.35:8443")
    users = (owner, {"username": "另一位", "password": secrets.token_urlsafe(16)})
    with browser(origins[0]) as first, browser(origins[1]) as second:
        clients = (first, second)
        for client, origin in zip(clients, origins):
            client.headers.update({"origin": origin, "x-forwarded-proto": "https"})
            assert client.get("/api/auth/session").json()["setup_required"]

        def register(i):
            return clients[i].post("/api/auth/setup", json=users[i]).status_code

        with ThreadPoolExecutor(2) as pool:
            statuses = list(pool.map(register, (0, 1)))
        assert sorted(statuses) == [201, 409]
        winner, loser = statuses.index(201), statuses.index(409)
        admin, moved = clients[winner], clients[loser]
        assert COOKIE not in moved.cookies
        assert len(admin.get("/api/users").json()) == 1
        assert admin.get("/internal/manage").status_code == 204
        room = admin.post("/api/rooms", json={"name": "客厅"}).json()
        assert moved.get("/api/auth/session").json() == {"setup_required": False, "box": True, "user": None}
        stale = {"cookie": f"{COOKIE}={admin.cookies[COOKIE]}"}
        assert moved.get("/api/rooms", headers=stale).status_code == 401
        assert moved.get("/internal/watch", headers=stale).status_code == 401
        assert moved.post("/api/auth/login", json=users[winner]).status_code == 200
        assert moved.get("/api/rooms").json() == [room]
        assert moved.get("/internal/manage").status_code == 204
        assert admin.get("/internal/manage").status_code == 204
        assert admin.get("/internal/manage", headers={"cookie": f"{COOKIE}={moved.cookies[COOKIE]}"}).status_code == 401
    with browser(origins[loser]) as restarted:
        restarted.headers.update({"origin": origins[loser], "x-forwarded-proto": "https"})
        assert restarted.post("/api/auth/setup", json=users[loser]).status_code == 409
        assert restarted.post("/api/auth/login", json=users[winner]).status_code == 200
        assert restarted.get("/api/rooms").json() == [room]


def test_auto_lan_validates_each_request_without_pinning_first_host(automatic, browser, owner):
    with browser("http://127.0.0.1:8000") as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/auth/session").status_code == 400
        assert client.post("/api/auth/setup", json=owner).status_code == 400
        host = HOST + ":8443"
        proto = {"x-forwarded-proto": "https"}
        for bad in ("example.org:8443", "192.168.01.20:8443", "10.0.0.256:8443", "127.0.0.1:8443",
                    "0.0.0.0:8443", "172.32.0.1:8443", "169.254.2.1:8443", "100.64.0.1:8443",
                    "[::1]:8443", HOST, HOST + ":08443", HOST + ":18621", host + ":8443"):
            assert client.get("/api/auth/session", headers={**proto, "host": bad}).status_code == 400
        for extra in ({}, {"x-forwarded-proto": "http"}, {**proto, "forwarded": "host=10.0.0.1"},
                      {**proto, "x-forwarded-host": host}, {**proto, "x-forwarded-port": "8443"}):
            assert client.get("/api/auth/session", headers={"host": host, **extra}).status_code == 400
        headers = [("host", host), ("x-forwarded-proto", "https")]
        for duplicate in headers:
            assert client.get("/api/auth/session", headers=[*headers, duplicate]).status_code == 400
        for origins in ([], [ORIGIN, ORIGIN], ["http://" + host], ["https://10.0.0.1:8443"]):
            response = client.post("/api/auth/setup", json=owner,
                                   headers=headers + [("origin", origin) for origin in origins])
            assert response.status_code == 403
        for ip in ("10.0.0.1", "172.16.0.2", "172.31.0.3", HOST):
            assert client.get("/api/auth/session", headers={**proto, "host": ip + ":8443"}).json() == {
                "setup_required": True, "box": True, "user": None}
        response = client.post("/api/auth/setup", json=owner, headers={**proto, "host": host, "origin": ORIGIN})
        assert response.status_code == 201
        assert all(item in response.headers["set-cookie"].lower()
                   for item in ("httponly", "secure", "samesite=strict", "path=/;"))


def test_auto_lan_rejects_fixed_address_sessions(box, monkeypatch, owner):
    with box() as fixed:
        assert fixed.post("/api/auth/setup", json=owner).status_code == 201
        fixed_cookie = fixed.cookies[COOKIE]
    monkeypatch.setenv("SMART_HOME_AUTO_LAN", "1")
    monkeypatch.setenv("SMART_HOME_LAN_HOST", "smart-home-1a2b3c4d.local")
    with pytest.raises(ValueError, match="固定 IP"), box():
        pass
    monkeypatch.delenv("SMART_HOME_LAN_IP")
    with box() as auto:
        auto.cookies.set(COOKIE, fixed_cookie)
        assert auto.get("/internal/manage").status_code == 401
        assert auto.post("/api/auth/login", json=owner).status_code == 200
    monkeypatch.setenv("SMART_HOME_COMBINED", "0")
    with pytest.raises(ValueError, match="合装模式"), box():
        pass


def test_bound_public_host_requires_local_first_setup_and_owns_its_session(
    automatic, browser, owner, tmp_path, monkeypatch,
):
    host = "our-house.homes.example"
    url = "https://" + host
    binding = tmp_path / "public-host"
    monkeypatch.setenv("SMART_HOME_PUBLIC_HOST_FILE", str(binding))
    remote_headers = {"x-forwarded-proto": "https", "x-smart-home-public": "1", "origin": url}
    local_headers = {"x-forwarded-proto": "https", "origin": ORIGIN}
    with browser(ORIGIN) as local, browser(url) as remote:
        assert remote.get("/api/auth/session", headers=remote_headers).status_code == 400
        binding.write_text(host + "\n")
        for override in ({"host": host + ":443"}, {"host": "other.homes.example"},
                         {"host": HOST + ":8443"}, {"x-smart-home-public": ""},
                         {"x-forwarded-host": host}, {"x-forwarded-proto": "http"}):
            assert remote.get("/api/auth/session", headers={**remote_headers, **override}).status_code == 400
        info = remote.get("/api/auth/session", headers=remote_headers).json()
        assert info == {"setup_required": False, "box": True, "remote": True, "user": None}
        assert remote.post("/api/auth/setup", headers=remote_headers, json=owner).status_code == 403
        assert local.post("/api/auth/setup", headers=local_headers, json=owner).status_code == 201
        assert remote.get("/api/auth/session", headers={
            **remote_headers, "cookie": f"{PUBLIC_HOME_COOKIE}={local.cookies[COOKIE]}",
        }).json()["user"] is None
        assert remote.post("/api/auth/login", headers={**remote_headers, "origin": ORIGIN}, json=owner).status_code == 403
        login = remote.post("/api/auth/login", headers=remote_headers, json=owner)
        login.raise_for_status()
        cookie = login.headers["set-cookie"]
        assert cookie.startswith(PUBLIC_HOME_COOKIE + "=")
        assert "Domain=" not in cookie
        assert all(flag in cookie for flag in ("Path=/", "Secure", "HttpOnly", "SameSite=strict"))
        assert remote.get("/internal/manage", headers=remote_headers).status_code == 204
        assert local.get("/internal/manage", headers={
            **local_headers, "cookie": f"{COOKIE}={remote.cookies[PUBLIC_HOME_COOKIE]}",
        }).status_code == 401
        binding.write_text("other.homes.example\n")
        assert remote.get("/internal/manage", headers=remote_headers).status_code == 400
        assert local.get("/internal/manage", headers=local_headers).status_code == 204
