"""End-to-end tests of the setup API using an isolated SQLite database."""
from concurrent.futures import ThreadPoolExecutor

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.database import connect
from app.fnos_main import app
from app.main import app as home_app

BASE = "https://cinema.test:8443"
HEADERS = {"Origin": BASE, "X-Smart-Home": "1"}
ADMIN = "/api/admin/"
PWD = "test-only-Password17"
CODE = "test-only-initial-code"
PROOF = {"password": PWD, "code": CODE}
CONFIG = ADMIN + "fnos/config"


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CINEMA_SETUP", "1")
    monkeypatch.setenv("CINEMA_PAIRING_CODE", CODE)
    monkeypatch.setenv("CINEMA_SETUP_DIR", str(tmp_path / "setup"))
    monkeypatch.setenv("SMART_HOME_DB", str(tmp_path / "test.db"))
    return tmp_path


def claim(client):
    response = client.post(ADMIN + "claim", json=PROOF)
    assert response.status_code == 200
    assert response.json()["authenticated"]
    assert all(label in response.headers["set-cookie"] for label in ("HttpOnly", "Secure", "SameSite=strict"))


def test_smart_home_leaves_existing_cinema_data_untouched(home, owner):
    with connect(home / "test.db") as db:
        db.execute("CREATE TABLE cinema_transfers (fingerprint TEXT PRIMARY KEY, status TEXT)")
        db.execute("INSERT INTO cinema_transfers VALUES ('test-item', 'running')")
    headers = {"X-Smart-Home": "1"}
    with TestClient(home_app, base_url="http://127.0.0.1", headers=headers) as client:
        assert client.post("/api/auth/setup", json=owner).status_code == 201
        room = client.post("/api/rooms", json={"name": "书房"})
        assert room.status_code == 201
        for path in (ADMIN + "session", "/api/cinema/trending", "/internal/setup-access", "/internal/cinema-access"):
            assert client.get(path).status_code == 404
    assert not (home / "setup").exists()
    with TestClient(home_app, base_url="http://127.0.0.1", headers=headers) as restarted:
        assert restarted.post("/api/auth/login", json=owner).status_code == 200
        assert restarted.get("/api/rooms").json() == [room.json()]
    with connect(home / "test.db") as db:
        assert db.execute("SELECT status FROM cinema_transfers WHERE fingerprint='test-item'").fetchone()[0] == "running"
        tables = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'cinema_%'")
        assert [row[0] for row in tables] == ["cinema_transfers"]


def test_wall_has_no_legacy_management_or_home_routes(home):
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        claim(client)
        assert client.get(CONFIG).status_code == 200
        for path in (ADMIN + "settings", "/api/ha", "/api/rooms", "/api/cinema/library"):
            assert client.get(path).status_code == 404
        for path in (ADMIN + "apply", ADMIN + "fnos/probe", "/api/cinema/resolve", "/api/cinema/transfer"):
            assert client.post(path, json={}).status_code == 404


def test_pairing_is_fresh_single_use_and_local(home, monkeypatch):
    monkeypatch.delenv("CINEMA_PAIRING_CODE")
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        pair = home / "setup" / "pairing.txt"
        code = pair.read_text().strip()
        assert pair.stat().st_mode & 0o077 == 0
        assert code not in client.get(ADMIN + "session").text
        assert client.get(CONFIG).status_code == 401
        assert client.get("/internal/setup-access").status_code == 401
        assert client.post(ADMIN + "fnos/wall", json={"revision": 0}).status_code == 401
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
        assert client.get(CONFIG).status_code == 401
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


def test_missing_key_does_not_reset_account(home):
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        claim(client)
    (home / "setup/settings.key").rename(home / "key.backup")
    with pytest.raises(RuntimeError, match="settings.key"):
        with TestClient(app, base_url=BASE):
            pass
    assert not (home / "setup/pairing.txt").exists()


def test_single_box_first_password_is_atomic_and_survives_restart(home, monkeypatch):
    monkeypatch.setenv("SMART_HOME_BOX", "1")
    pair = home / "setup" / "pairing.txt"
    passwords = (PWD, PWD + "-second")
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        info = client.get(ADMIN + "session").json()
        assert info["box"] and not info["combined"] and not info["claimed"]
        assert not pair.exists()
        submit = lambda pwd: client.post(ADMIN + "claim", json={"password": pwd}).status_code
        assert submit("short") == 422
        assert client.post(ADMIN + "login", json={"password": PWD}).status_code == 401
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(submit, passwords))
        assert sorted(statuses) == [200, 409]
        assert client.get(CONFIG).status_code == 200
    with TestClient(app, base_url=BASE, headers=HEADERS) as restarted:
        assert restarted.get(ADMIN + "session").json()["claimed"] and not pair.exists()
        assert restarted.post(ADMIN + "claim", json={"password": PWD}).status_code == 409
        for status, password in zip(statuses, passwords):
            response = restarted.post(ADMIN + "login", json={"password": password})
            assert response.status_code == (200 if status == 200 else 401)


ADMIN_TOKEN = "A" * 43
MEMBER_TOKEN = "B" * 43
WATCH = "/internal/cinema-access"
FEED = "/api/cinema/trending"


@pytest.fixture
def bridge(monkeypatch):
    """Select the same private socket as Compose and model live hub decisions."""
    grants = {ADMIN_TOKEN: {"watch", "manage"}, MEMBER_TOKEN: {"watch"}}

    def reply(request):
        assert request.method == "GET" and request.url.host == "home"
        assert request.url.path in ("/internal/manage", "/internal/watch")
        assert "authorization" not in request.headers
        token = request.headers["cookie"].removeprefix("smart_home_session=")
        assert len(token) == 43
        if token not in grants:
            raise httpx2.ConnectError("No bridge")
        return httpx2.Response(204 if request.url.path.split("/")[-1] in grants[token] else 403)

    def transport(*, uds, trust_env):
        assert uds == "/run/bridge/home.sock" and trust_env is False
        return httpx2.MockTransport(reply)

    monkeypatch.setattr(httpx2, "AsyncHTTPTransport", transport)
    monkeypatch.setenv("SMART_HOME_BOX", "1")
    monkeypatch.setenv("SMART_HOME_COMBINED", "1")
    return grants


def test_combined_claim_and_settings_require_active_home_administrator(home, bridge):
    data = {"password": PWD}
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        for token in ("", "invalid", MEMBER_TOKEN):
            client.cookies.set("smart_home_session", token)
            assert not client.get(ADMIN + "session").json()["home_admin"]
            assert client.post(ADMIN + "claim", json=data, headers={"X-Home-Admin": "1"}).status_code == 403
        client.cookies.set("smart_home_session", ADMIN_TOKEN)
        assert client.get(WATCH).headers["x-wall-status"] == "unconfigured"
        assert client.post(ADMIN + "claim", json=data).status_code == 200
        assert client.post(ADMIN + "claim", json=data).status_code == 409
        assert client.get(ADMIN + "session").json()["authenticated"]
        assert client.get("/internal/setup-access").status_code == 204
        assert client.get(CONFIG).json()["combined"]
        assert client.post(ADMIN + "fnos/wall", json={
            "revision": 0, "family_enabled": True, "family_password": "old-family-pass",
        }).status_code == 403
        # A stale movie administrator cookie cannot be inherited by another account.
        client.cookies.set("smart_home_session", MEMBER_TOKEN)
        assert client.post(ADMIN + "login", json=data).status_code == 403
        assert client.get("/internal/setup-access").status_code == 403
        assert client.get(CONFIG).status_code == 403
        assert not client.get(ADMIN + "session").json()["authenticated"]
        bridge[MEMBER_TOKEN].add("manage")
        assert client.get(CONFIG).status_code == 401
        assert client.post(ADMIN + "login", json=data).status_code == 200
        assert client.get(CONFIG).status_code == 200
        bridge[MEMBER_TOKEN].clear()
        assert client.get(CONFIG).status_code == 403
        assert client.get(FEED).status_code == 403


def test_combined_permissions_are_live_and_do_not_fall_back_to_shared_password(home, bridge):
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        client.cookies.set("smart_home_session", ADMIN_TOKEN)
        client.post(ADMIN + "claim", json={"password": PWD}).raise_for_status()
        app.state.setup.values["FNOS_PASSWORD"] = "old-family-pass"
        client.cookies.clear()
        client.auth = ("cinema", "old-family-pass")
        assert client.get(WATCH).status_code == 403
        client.cookies.set("smart_home_session", MEMBER_TOKEN)
        assert client.get(WATCH).status_code == 204
        assert client.get(FEED).status_code == 200
        assert client.get("/api/cinema/requests").status_code == 200
        bridge[MEMBER_TOKEN].clear()
        assert client.get(WATCH).headers["x-wall-status"] == "no-access"
        assert client.get(FEED).status_code == 403
        assert client.get("/api/cinema/requests").status_code == 403
        bridge[MEMBER_TOKEN].add("watch")
        assert client.get(FEED).status_code == 200
        del bridge[MEMBER_TOKEN]
        assert client.get(FEED).status_code == 403
        assert "www-authenticate" not in client.get(WATCH).headers


def test_old_wall_upgrade_keeps_settings_and_requires_home_access_when_combined(home, monkeypatch):
    family = ("cinema", "family-password")
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        assert client.post(ADMIN + "claim", json={"password": PWD}).status_code == 403
        claim(client)
        client.post(ADMIN + "fnos/wall", json={
            "revision": 0, "family_enabled": True, "family_password": family[1],
        }).raise_for_status()
    key = (home / "setup/settings.key").read_bytes()
    monkeypatch.setenv("SMART_HOME_BOX", "1")
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        assert client.post(ADMIN + "claim", json={"password": "test-replace-password"}).status_code == 409
        assert client.post(ADMIN + "login", json={"password": PWD}).status_code == 200
        assert client.get(CONFIG).json()["family_enabled"]
        assert client.get(WATCH, auth=family).status_code == 204
    monkeypatch.setenv("SMART_HOME_COMBINED", "1")
    with TestClient(app, base_url=BASE, headers=HEADERS) as client:
        assert client.get(ADMIN + "session").json()["claimed"]
        assert client.post(ADMIN + "login", json={"password": PWD}).status_code == 403
        assert client.get(WATCH, auth=family).status_code == 403
        assert (home / "setup/settings.key").read_bytes() == key
