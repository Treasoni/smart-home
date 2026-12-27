"""End-to-end tests of the setup API using an isolated SQLite database."""
import os
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app import cinema, providers, setup_jellyfin, webdav
from app.main import app
from app.settings import SERVICES, setting
from app.setup import COOKIE

BASE = "https://cinema.test:8443"
HEADERS = {"Origin": BASE, "X-Smart-Home": "1"}
ADMIN = "/api/admin/"
PWD = "test-only-Password17"
CODE = "test-only-initial-code"
PROOF = {"password": PWD, "code": CODE}
LAN = {"CINEMA_LAN_PASSWORD": "lan-password-example", "CINEMA_LAN_IP": "192.168.1.90"}


@pytest.fixture
def home(monkeypatch, tmp_path):
    for fields in SERVICES.values():
        for name in fields:
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CINEMA_SETUP", "1")
    monkeypatch.setenv("CINEMA_PAIRING_CODE", CODE)
    monkeypatch.setenv("CINEMA_SETUP_DIR", str(tmp_path / "setup"))
    monkeypatch.setenv("CINEMA_BUNDLED", "1")
    monkeypatch.setenv("SMART_HOME_DB", str(tmp_path / "test.db"))
    return tmp_path


def claim(client):
    response = client.post(ADMIN + "claim", json=PROOF)
    assert response.status_code == 200
    assert response.json()["authenticated"]
    assert all(label in response.headers["set-cookie"] for label in ("HttpOnly", "Secure", "SameSite=strict"))


@pytest.fixture
def admin(home):
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        claim(client)
        yield client


def edit(client, service, values, revision=0, *, test=False, disable=False):
    return client.post(ADMIN + ("test" if test else "apply"), json={
        "service": service, "revision": revision, "values": values, "disable": disable,
    })


def test_home_and_cinema_have_independent_admin_sessions(home, owner, monkeypatch):
    monkeypatch.setenv("SMART_HOME_LAN_IP", "192.168.50.1")
    monkeypatch.setenv("SMART_HOME_HTTPS_PORT", "8443")
    local = "http://127.0.0.1"
    headers = {**HEADERS, "Origin": local}
    with TestClient(app, base_url=local, headers=headers) as client:
        assert client.post("/api/auth/setup", json=owner).status_code == 201
        room = client.post("/api/rooms", json={"name": "书房"})
        assert room.status_code == 201
        assert client.get(ADMIN + "settings").status_code == 401
        client.cookies.clear()
        assert client.post(ADMIN + "claim", json=PROOF).status_code == 200
        assert client.get(ADMIN + "settings").status_code == 200
        for path in ("/api/ha", "/api/rooms"):
            assert client.get(path).status_code == 401
        lan = {"host": "192.168.50.1:8443", "x-forwarded-proto": "https"}
        for path in (ADMIN + "session", "/api/cinema/trending", "/internal/setup-access", "/internal/cinema-access"):
            assert client.get(path, headers=lan).status_code == 404

    with TestClient(app, base_url=local, headers=headers) as restarted:
        assert restarted.get(ADMIN + "session").json()["claimed"]
        assert restarted.post("/api/auth/login", json=owner).status_code == 200
        assert restarted.get("/api/rooms").json() == [room.json()]
        assert restarted.get(ADMIN + "settings").status_code == 401


def test_old_install_has_no_setup(home, monkeypatch):
    monkeypatch.delenv("CINEMA_SETUP")
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        assert not client.get(ADMIN + "session").json()["enabled"]
        assert client.post(ADMIN + "claim", json=PROOF).status_code == 404
        assert client.get(ADMIN + "settings").status_code == 404
        assert not (home / "setup").exists()


def test_pairing_is_fresh_single_use_and_local(home, monkeypatch):
    monkeypatch.delenv("CINEMA_PAIRING_CODE")
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        pair = home / "setup" / "pairing.txt"
        code = pair.read_text().strip()
        assert pair.stat().st_mode & 0o077 == 0
        assert code not in client.get(ADMIN + "session").text
        assert client.get(ADMIN + "settings").status_code == 401
        assert client.get("/internal/setup-access").status_code == 401
        assert edit(client, "lan", LAN).status_code == 401
        assert edit(client, "lan", LAN, test=True).status_code == 401
        app.state.setup.deadline = -1
        assert client.post(ADMIN + "claim", json={"code": code, "password": PWD}).status_code == 403
        next_code = pair.read_text().strip()
        assert next_code != code
        data = {"code": next_code, "password": PWD}
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda _: client.post(ADMIN + "claim", json=data).status_code, range(2)))
        assert sorted(statuses) == [200, 409]
        assert not pair.exists()
        assert client.get("/internal/setup-access").status_code == 204
        assert client.post(ADMIN + "logout", json={}).status_code == 200
        assert client.get(ADMIN + "settings").status_code == 401
        assert client.post(ADMIN + "claim", json=data).status_code == 409
        assert client.post(ADMIN + "login", json={"password": "incorrect"}).status_code == 401
        assert client.post(ADMIN + "login", json={"password": PWD}).status_code == 200


@pytest.mark.parametrize("headers", [
    {"origin": "https://untrusted.example"}, {"origin": ""}, {"x-smart-home": ""},
    {"sec-fetch-site": "cross-site"}, {"content-type": "text/plain"},
])
def test_required_same_origin(home, headers):
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        assert client.post(ADMIN + "claim", json=PROOF, headers=headers).status_code == 403
        assert not app.state.setup.claimed


def test_http_is_local_only(home):
    with TestClient(app, base_url="http://192.168.1.50") as client:
        assert client.post(ADMIN + "claim", json=PROOF, headers={
            "Origin": "http://192.168.1.50", "X-Smart-Home": "1",
        }).status_code == 403


def test_bad_proofs_throttled(home):
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        for _ in range(8):
            assert client.post(ADMIN + "claim", json={"code": "bad", "password": PWD}).status_code == 403
        assert client.post(ADMIN + "claim", json=PROOF).status_code == 429


def test_lan_draft_immediate_apply_and_restart(home):
    password = LAN["CINEMA_LAN_PASSWORD"]
    headers = {"Authorization": "Basic " + b64encode(("cinema:" + password).encode()).decode()}
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        claim(client)
        token = client.cookies[COOKIE]
        assert edit(client, "lan", LAN, test=True).status_code == 200
        assert client.get("/internal/cinema-access", headers=headers).status_code == 403
        assert edit(client, "lan", LAN).status_code == 200
        assert client.get("/internal/cinema-access", headers=headers).status_code == 204
        assert edit(client, "lan", LAN).status_code == 409
        assert edit(client, "lan", {"CINEMA_LAN_IP": "203.0.113.invalid"}, 1).status_code == 422
        assert edit(client, "lan", {"CINEMA_LAN_IP": "192.168.1.88"}, 1).status_code == 200
        response = client.get(ADMIN + "settings")
        assert password not in response.text and "no-store" in response.headers["cache-control"]
        assert response.json()["secrets"] == ["CINEMA_LAN_PASSWORD"]
        assert "CINEMA_LAN_PASSWORD" not in os.environ
        assert not any(x.encode() in (home / "test.db").read_bytes() for x in (password, PWD, CODE))
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        assert not (home / "setup" / "pairing.txt").exists()
        assert client.get(ADMIN + "settings", headers={"cookie": f"{COOKIE}={token}"}).status_code == 401
        assert client.get(ADMIN + "settings", headers=headers).status_code == 401
        assert client.get("/internal/cinema-access", headers=headers).status_code == 204
        assert client.post(ADMIN + "login", json={"password": PWD}).status_code == 200
        assert client.get(ADMIN + "settings").json()["values"]["CINEMA_LAN_IP"] == "192.168.1.88"


def test_missing_key_does_not_reset_account(home):
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        claim(client)
    (home / "setup/settings.key").rename(home / "key.backup")
    with pytest.raises(RuntimeError, match="settings.key"):
        with TestClient(app, base_url=BASE):
            pass
    assert not (home / "setup/pairing.txt").exists()


def test_inherited_stop_persists_across_restart(monkeypatch, home):
    monkeypatch.setenv("TMDB_READ_TOKEN", "env-secret")
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        claim(client)
        assert "tmdb" in client.get(ADMIN + "settings").json()["inherited"]
        assert edit(client, "tmdb", {}, disable=True).status_code == 200
        assert not app.state.trending.token
    with TestClient(app, base_url=BASE) as client:
        assert client.get("/api/cinema/trending").json()["source"] == "unconfigured"
        assert os.environ["TMDB_READ_TOKEN"] == "env-secret"


def test_tmdb_refresh_and_failed_validation_preserves_current(admin, monkeypatch):
    def fetch(kind, token):
        if token != "first-sentinel":
            raise ValueError(token)
        return cinema._films([{"title": "样片", "id": 42, "adult": False}], kind)
    monkeypatch.setattr(cinema, "_fetch", fetch)
    assert edit(admin, "tmdb", {"TMDB_READ_TOKEN": "first-sentinel"}).status_code == 200
    assert admin.get("/api/cinema/trending").json()["items"][0]["title"] == "样片"
    response = edit(admin, "tmdb", {"TMDB_READ_TOKEN": "invalid-sentinel"}, 1)
    assert response.status_code == 422 and "invalid-sentinel" not in response.text
    assert app.state.trending.token == "first-sentinel"
    assert "first-sentinel" not in admin.get(ADMIN + "settings").text


def test_jellyfin_reconfigured_without_leaking_key(admin, monkeypatch):
    check = AsyncMock(return_value="可访问")
    monkeypatch.setattr(setup_jellyfin, "check_jellyfin", check)
    old = app.state.jellyfin
    data = {"JELLYFIN_URL": "https://nas.test", "JELLYFIN_API_KEY": "test-key"}
    assert edit(admin, "jellyfin", data).status_code == 200
    assert app.state.jellyfin != old and app.state.jellyfin.client is not None
    assert edit(admin, "jellyfin", {"JELLYFIN_URL": "https://other.test"}, 1, test=True).status_code == 422
    assert check.await_count == 1
    app.state.active_media = 1
    assert edit(admin, "jellyfin", {}, 1, disable=True).status_code == 409
    app.state.active_media = 0
    assert edit(admin, "jellyfin", {}, 1, disable=True).status_code == 200
    assert app.state.jellyfin.client is None


def test_builtin_only_on_explicit_managed_apply(admin, monkeypatch):
    configure = AsyncMock(return_value={"JELLYFIN_URL": "http://jellyfin:8096",
                          "JELLYFIN_API_KEY": "dedicated-key", "JELLYFIN_CREATE_LIBRARIES": "true"})
    monkeypatch.setattr(setup_jellyfin, "setup_bundled", configure)
    assert edit(admin, "builtin", {"PASSWORD": PWD}, test=True).status_code == 422
    assert edit(admin, "builtin", {"PASSWORD": PWD, "JELLYFIN_URL": "https://other.test"}).status_code == 422
    configure.assert_not_called()
    assert edit(admin, "builtin", {"PASSWORD": PWD}).status_code == 200
    assert "dedicated-key" not in admin.get(ADMIN + "settings").text
    assert app.state.jellyfin.client
    app.state.setup.bundled = False
    assert edit(admin, "builtin", {"PASSWORD": PWD}, 1).status_code == 422
    assert configure.await_count == 1


def test_provider_drafts_and_scoped_override(admin, monkeypatch):
    cms = AsyncMock(return_value=[])
    monkeypatch.setattr(providers, "_cms_rows", cms)
    assert edit(admin, "tvbox", {"TVBOX_API_URL": "https://cms.test/?token=secret-test"}).status_code == 200
    assert "secret-test" not in admin.get(ADMIN + "settings").text
    async def search(*args, **kwargs):
        assert setting("PANSOU_TOKEN") == "pan-token"
        return {"data": {"total": 0}}
    monkeypatch.setattr(providers, "_json", search)
    data = {"PANSOU_URL": "https://pan.test", "PANSOU_TOKEN": "pan-token"}
    assert edit(admin, "pansou", data, 1).status_code == 200
    assert setting("PANSOU_TOKEN") == ""
    assert edit(admin, "pansou", {"PANSOU_URL": "https://another.test"}, 2).status_code == 422
    assert edit(admin, "pansou", {"TMDB_READ_TOKEN": "ignored"}, 2).status_code == 422


@pytest.mark.parametrize("service, values, drive", [
    ("pan115", {"PAN115_COOKIE": "TEST=fixture", "PAN115_FOLDER_ID": "123"}, "115"),
    ("quark", {"QUARK_COOKIE": "TEST=fixture", "QUARK_FOLDER_ID": "0"}, "quark"),
    ("baidu", {"BAIDU_COOKIE": "BDUSS=fixture", "BAIDU_FOLDER_PATH": "/test"}, "baidu"),
])
def test_transfer_and_dav(admin, monkeypatch, service, values, drive):
    assert edit(admin, service, values).status_code == 200
    assert drive in app.state.transfers.accounts
    monkeypatch.setattr(webdav.WebDAV, "top_names", AsyncMock(return_value=set()))
    dav = {"CINEMA_DAV_URL": "https://cloud.test/dav", "CINEMA_DAV_USER": "reader",
           "CINEMA_DAV_PASSWORD": "dav-pass", webdav.PATHS[drive]: "/movies"}
    assert edit(admin, "webdav", dav, 1).status_code == 200
    assert app.state.mounts.dav.paths == {drive: "/movies"}
    assert "fixture" not in admin.get(ADMIN + "settings").text
    assert edit(admin, "webdav", {"CINEMA_DAV_URL": "https://user:pass@example.test/dav"}, 2).status_code == 422
    assert edit(admin, "webdav", {"CINEMA_DAV_URL": "https://other.test/dav"}, 2).status_code == 422
    assert edit(admin, "webdav", {"CINEMA_DAV_USER": "other-user"}, 2).status_code == 422
    assert edit(admin, service, {service.upper() + "_PROFILE": "other"}, 2).status_code == 422
    assert edit(admin, service, {}, 2, disable=True).status_code == 200
    assert drive not in app.state.transfers.accounts
