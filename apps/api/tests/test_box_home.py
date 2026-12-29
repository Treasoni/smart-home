"""LAN onboarding and the private cinema authorization subrequests."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import secrets
import sqlite3

import pytest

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
