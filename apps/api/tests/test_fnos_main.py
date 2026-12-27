"""The dedicated service is usable without any media server or network connection."""
from shutil import copyfile

import pytest
from fastapi.testclient import TestClient

from app import cinema
from app.fnos_main import app

ORIGIN = "https://fnos.test:18621"
CODE = "fnos-temporary-pairing"
LOGIN = {"password": "test-fnos-admin-123"}
CONFIG = "/api/admin/fnos/config"
LOOKUP = "/api/cinema/fnos/availability"
EDIT = dict(revision=0, library_id="family", scenario="normal", imported=False,
            tmdb_enabled=False, family_enabled=False)
TIDE = dict(id="sample-tide", kind="movie", title="潮汐邮局", year="2026")
ORBIT = dict(id="sample-orbit", kind="tv", title="回声航线", year="2026")
SUMMER = dict(id="sample-summer", kind="movie", title="夏日慢车", year="2025")
NEXT = dict(ORBIT, season=2, episode=13)
FAMILY = ("cinema", "test-only-family-128")
TOKEN = "testing.read.token"


def client():
    return TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN, "x-smart-home": "1"})


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CINEMA_SETUP", "1")
    monkeypatch.setenv("CINEMA_PAIRING_CODE", CODE)
    monkeypatch.setenv("CINEMA_SETUP_DIR", str(tmp_path / "admin"))
    monkeypatch.setenv("SMART_HOME_DB", str(tmp_path / "wall.db"))
    monkeypatch.setenv("CINEMA_LAN_PASSWORD", "never-inherit-this")
    monkeypatch.setenv("TMDB_READ_TOKEN", "never-inherit-this")
    return tmp_path


@pytest.fixture
def admin(home):
    with client() as browser:
        assert browser.post("/api/admin/claim", json={"code": CODE, **LOGIN}).status_code == 200
        yield browser


def lookup(browser, *cards, **options):
    r = browser.post(LOOKUP, json={"targets": cards}, **options)
    assert r.status_code == 200, r.text
    assert r.json()["mode"] == "simulation"
    assert "guid" not in r.text and "detail_path" not in r.text
    return r.json()["results"]


@pytest.mark.parametrize("bundled", [True, False])
def test_direct_first_setup_is_atomic_and_keeps_credentials_private(admin, monkeypatch, bundled):
    from app import fnos_live, fnos_discovery, providers, setup_checks

    calls = []

    async def login(url, username, password):
        assert username == "family" and password == "test-password"
        return "test-nas-session"

    async def libraries(url, token):
        assert token == "test-nas-session"
        return [{"id": "main", "name": "家庭片库"}]

    async def probe(config):
        assert config.token == "test-nas-session"
        calls.append("library")
        if calls.count("library") == 1:
            raise ValueError

    async def verify(service, values):
        calls.append(service)

    async def health(_, method, url):
        assert (method, url) == ("GET", fnos_discovery.BUNDLED_URL + "/api/health")
        calls.append("health")
        return {"status": "ok", "auth_enabled": False}

    monkeypatch.setattr(fnos_live, "authorize", login)
    monkeypatch.setattr(fnos_live, "libraries", libraries)
    monkeypatch.setattr(fnos_live, "probe", probe)
    monkeypatch.setattr(setup_checks, "verify", verify)
    monkeypatch.setattr(providers, "_json", health)
    monkeypatch.setenv("FNOS_BUNDLED_PANSOU_URL", fnos_discovery.BUNDLED_URL)
    assert admin.get(CONFIG).json()["bundled_pansou"]
    assert admin.post(CONFIG, json=dict(EDIT, bundled=True)).status_code == 422
    url = "https://nas.test/v/"
    for expected in (422, 200):
        ticket = admin.post("/api/admin/fnos/libraries", json=dict(
            url=url, revision=0, username="family", password="test-password")).json()["ticket"]
        connect = dict(revision=0, url=url, library="main", ticket=ticket, enabled=True)
        edit = dict(EDIT, connect=connect, bundled=bundled, tmdb_enabled=True, tmdb_token=TOKEN,
                    family_enabled=True, family_password=FAMILY[1])
        response = admin.post(CONFIG, json=edit)
        assert response.status_code == expected
        assert all(secret not in response.text for secret in (TOKEN, FAMILY[1], ticket, "test-nas-session"))
        if expected == 422:
            state = admin.get(CONFIG).json()
            assert state["revision"] == 0 and not any(state[k] for k in ("configured", "family_enabled", "live"))
            assert admin.get("/internal/cinema-access", auth=FAMILY).status_code == 403
    assert response.json()["live"] and response.json()["family_enabled"]
    assert admin.get("/internal/cinema-access", auth=FAMILY).status_code == 204
    assert calls.count("health") == (2 if bundled else 0)
    search = admin.get("/api/admin/fnos/search").json()
    assert search["mode"] == ("pansou" if bundled else "manual") and search["using_bundled"] == bundled
    assert not search["items"] and "test-password" not in str(app.state.setup.values)
    assert admin.post(CONFIG, json=dict(edit, revision=1)).status_code == 409


def test_minimal_service_and_access(admin):
    assert admin.get("/api/health").status_code == 200
    assert admin.get(CONFIG).json()["configured"] is False
    assert admin.get("/api/cinema/trending").json()["source"] == "unconfigured"
    assert lookup(admin, TIDE)[0]["status"] == "unverified"
    for path in ("/api/admin/settings", "/api/admin/apply", "/api/cinema/resolve", "/api/rooms", "/openapi.json"):
        assert admin.get(path).status_code == 404
    assert admin.post(CONFIG, json=EDIT, headers={"origin": "https://other.test"}).status_code == 403
    assert admin.post(CONFIG, json=EDIT, headers={"x-smart-home": ""}).status_code == 403
    assert admin.post(CONFIG, json=EDIT).json()["revision"] == 1
    assert admin.post("/api/admin/logout", json={}).status_code == 200
    assert admin.get(CONFIG).status_code == 401
    assert admin.get("/api/cinema/trending", auth=("cinema", "never-inherit-this")).status_code == 403


def test_shared_scope_seasons_and_namespaces(admin):
    assert admin.post(CONFIG, json=EDIT).status_code == 200
    rows = lookup(admin, TIDE, ORBIT, SUMMER, NEXT, dict(ORBIT, season=1, episode=13),
                  dict(TIDE, id="movie-101"), dict(TIDE, year=""), dict(TIDE, year="2016"))
    assert [r["status"] for r in rows] == [
        "present", "present", "missing", "missing", "present", "missing", "unverified", "unverified"]
    assert rows[1]["episodes"][-1] == {"season": 2, "episode": 12}
    assert rows[3]["entry"] == "none"
    assert admin.post(CONFIG, json=dict(EDIT, revision=1, imported=True)).status_code == 200
    assert lookup(admin, NEXT)[0]["entry"] == "detail"
    assert admin.post(CONFIG, json=dict(EDIT, revision=2, library_id="animation")).status_code == 200
    rows = lookup(admin, TIDE, ORBIT, SUMMER)
    assert [r["status"] for r in rows] == ["missing", "missing", "present"]
    assert not rows[1]["episodes"]
    for extra in [{"library_id": "family"}, {"scenario": "normal"}, {"imported": True}]:
        assert admin.post(LOOKUP, json={"targets": [ORBIT], **extra}).status_code == 422
    for targets in [[], [TIDE] * 41, [dict(TIDE, id="tv-1")], [dict(TIDE, season=1, episode=1)],
                    [dict(ORBIT, episode=13)], [dict(ORBIT, id="sample-tide")], [dict(TIDE, url="untrusted")]]:
        assert admin.post(LOOKUP, json={"targets": targets}).status_code == 422


def test_diagnostic_modes_are_not_missing(admin):
    for i, scenario in enumerate(["offline", "forbidden", "incompatible", "incomplete", "ambiguous", "no_deeplink"]):
        assert admin.post(CONFIG, json=dict(EDIT, revision=i, scenario=scenario)).status_code == 200
        rows = lookup(admin, TIDE, ORBIT, NEXT)
        if scenario == "no_deeplink":
            assert [r["entry"] for r in rows] == ["home", "home", "none"]
        elif scenario == "ambiguous":
            assert rows[-1]["status"] == "unverified"
        else:
            assert all(r["status"] == "unverified" and r["entry"] == "none" and not r["episodes"] for r in rows)


def test_tmdb_trending_search_and_failed_updates(admin, monkeypatch):
    def request(path, token):
        if token != TOKEN:
            raise ValueError("private upstream error " + token)
        if path.startswith("/3/trending/tv"):
            return [dict(id=1396, name="绝命毒师", first_air_date="2008-01-20", adult=False)]
        return [dict(id=27205, media_type="movie", title="盗梦空间", release_date="2010-07-16", adult=False)]

    monkeypatch.setattr(cinema, "_request", request)
    edit = dict(EDIT, tmdb_enabled=True, tmdb_token=TOKEN)
    assert admin.post("/api/admin/fnos/check", json=edit).status_code == 200
    assert admin.get(CONFIG).json()["revision"] == 0
    saved = admin.post(CONFIG, json=edit)
    assert saved.json()["tmdb_enabled"] and TOKEN not in saved.text
    trending = admin.get("/api/cinema/trending").json()
    assert trending["source"] == "tmdb"
    cards = [{k: row[k] for k in ("id", "title", "kind", "year")} for row in trending["items"]]
    assert all(row["status"] == "present" for row in lookup(admin, *cards))
    assert lookup(admin, dict(cards[1], season=1, episode=7))[0]["entry"] == "detail"
    result = admin.post("/api/cinema/search", json={"query": "盗梦空间", "kind": "all"})
    assert result.json()["items"][0]["id"] == "movie-27205"
    assert admin.post(CONFIG, json=EDIT).status_code == 409
    invalid = admin.post(CONFIG, json=dict(edit, revision=1, library_id="animation", tmdb_token="invalid-token"))
    assert invalid.status_code == 422 and "invalid-token" not in invalid.text
    assert admin.get(CONFIG).json() == saved.json()
    assert lookup(admin, TIDE)[0]["status"] == "present"
    assert admin.post(CONFIG, json=dict(edit, revision=1, tmdb_token="")).json()["tmdb_enabled"]
    assert not admin.post(CONFIG, json=dict(EDIT, revision=2)).json()["tmdb_enabled"]
    assert admin.get("/api/cinema/trending").json()["source"] == "unconfigured"


def test_reopen_copied_settings_and_family_revocation(home, monkeypatch):
    with client() as owner:
        owner.post("/api/admin/claim", json={"code": CODE, **LOGIN}).raise_for_status()
        edit = dict(EDIT, family_enabled=True, family_password=FAMILY[1], library_id="animation")
        for changes in [{"family_password": "short"}, {"family_password": "中文" * 10}, {"library_id": "hidden"},
                        {"scenario": "live"}, {"fnos_url": "https://untrusted"}, {"imported": FAMILY[1]}]:
            r = owner.post(CONFIG, json=edit | changes)
            assert r.status_code == 422 and FAMILY[1] not in r.text
        response = owner.post(CONFIG, json=edit)
        assert response.json()["family_enabled"] and FAMILY[1] not in response.text
        assert "no-store" in response.headers["cache-control"]
        assert FAMILY[1].encode() not in (home / "wall.db").read_bytes()
    copyfile(home / "wall.db", home / "restore.db")
    (home / "restore").mkdir()
    copyfile(home / "admin/settings.key", home / "restore/settings.key")
    monkeypatch.setenv("SMART_HOME_DB", str(home / "restore.db"))
    monkeypatch.setenv("CINEMA_SETUP_DIR", str(home / "restore"))
    with client() as browser:
        assert browser.get("/api/admin/session").json()["claimed"]
        assert browser.get("/api/cinema/trending").status_code == 401
        assert browser.get("/api/cinema/trending", auth=("cinema", "wrong")).status_code == 401
        assert browser.get("/internal/cinema-access", auth=FAMILY).status_code == 204
        assert browser.get(CONFIG, auth=FAMILY).status_code == 401
        assert browser.post(CONFIG, json=EDIT, auth=FAMILY).status_code == 401
        assert [r["status"] for r in lookup(browser, TIDE, SUMMER, auth=FAMILY)] == ["missing", "present"]
        browser.post("/api/admin/login", json=LOGIN).raise_for_status()
        assert browser.get(CONFIG).json()["library_id"] == "animation"
        browser.post(CONFIG, json=dict(EDIT, revision=1)).raise_for_status()
        browser.post("/api/admin/logout", json={}).raise_for_status()
        assert browser.get("/internal/cinema-access", auth=FAMILY).status_code == 403
        assert browser.get("/api/cinema/trending", auth=FAMILY).status_code == 403
