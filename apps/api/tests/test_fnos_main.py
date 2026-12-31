"""The dedicated service is usable without any media server or network connection."""
import json
from shutil import copyfile
from stat import S_IMODE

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
    feed = admin.get("/api/cinema/trending").json()
    assert feed["source"] == "collection" and len(feed["items"]) >= 20
    assert all(not movie["id"].startswith("sample-") for movie in feed["items"])
    wall = admin.post(LOOKUP, json={"targets": [TIDE]}).json()
    assert wall["mode"] == "wall" and wall["results"][0]["status"] == "missing"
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


def test_wall_only_family_and_proxy_are_independent_of_library(admin, monkeypatch):
    url = "/api/admin/fnos/wall"
    for value in ["127.0.0.1", "http://admin@192.168.1.1:7890", "169.254.169.254", "10.0.1.5:0",
                  "192.168.1.20:65536", "10.0.1.1/api", "proxy.example", "https://10.0.1.1:8080"]:
        assert admin.post(url, json=dict(revision=0, proxy=value)).status_code == 422
    result = admin.post(url, json=dict(revision=0, proxy="192.168.1.2", family_enabled=True, family_password=FAMILY[1]))
    assert result.status_code == 200
    assert result.json()["wall_only"] and result.json()["proxy"] == "http://192.168.1.2:7890"
    assert FAMILY[1] not in result.text and "192.168.1.2" not in app.state.setup.database.read_bytes().decode(errors="ignore")
    assert admin.post(url, json=dict(revision=0, proxy="")).status_code == 409
    assert admin.get("/internal/cinema-access", auth=FAMILY).status_code == 204
    film = admin.get("/api/cinema/trending").json()["items"][0]
    assert film["poster"].startswith("/api/cinema/art/w500/")
    assert admin.get("/api/cinema/art/w500/other.jpg").status_code == 404
    assert admin.post(url, json=dict(revision=1, proxy="")).json()["family_enabled"]
    assert admin.get(film["poster"]).status_code == 404
    assert admin.post(url, json=dict(revision=2, family_enabled=False)).status_code == 200
    assert admin.get("/internal/cinema-access", auth=FAMILY).status_code == 403


def test_libretv_address_uses_existing_wall_permissions_and_revision(home, monkeypatch):
    config = "/api/admin/fnos/wall"
    playback = "/api/cinema/libretv"
    default = "http://192.168.1.40:28622"
    address = "https://[fd12:3456::1]:8443/view"
    monkeypatch.setenv("FNOS_LIBRETV_URL", default)
    monkeypatch.setenv("FNOS_LIBRETV_PORT", "18623")
    with client() as owner:
        assert owner.get(playback).status_code == 403
        owner.post("/api/admin/claim", json={"code": CODE, **LOGIN}).raise_for_status()
        assert owner.get(CONFIG).json()["libretv_url"] == default
        assert owner.get(playback).json() == {"url": default}
        for invalid in ("/cinema", "//libre.test", "javascript:alert(1)", "ftp://libre.test",
                        "https://private-secret@libre.test", "https://libre.test?", "https://libre.test#",
                        "https://libre.test?token=private-secret", "https://libre.test/#private-secret",
                        "https://libre.test:0", "https://libre.test:65536", "https://libre.test:",
                        "https://[fd12:3456::1]bad:8443", "https://libre.test\\@other.test",
                        " https://libre.test", "https://libre.test/a b", "https://libre.test/\n",
                        "https://libre.test/" + "影" * 230):
            failed = owner.post(config, json={"revision": 0, "libretv_url": invalid})
            assert failed.status_code == 422
            assert "private-secret" not in failed.text
        changed = owner.post(config, json={"revision": 0, "libretv_url": address,
                             "family_enabled": True, "family_password": FAMILY[1]})
        assert changed.status_code == 200
        assert changed.json()["revision"] == 1 and changed.json()["libretv_url"] == address
        stale = owner.post(config, json={"revision": 0, "libretv_url": ""})
        assert stale.status_code == 409
        viewer = client()
        try:
            assert viewer.get(playback).status_code == 401
            result = viewer.get(playback, auth=FAMILY)
            assert result.json() == {"url": address}
            assert result.headers["cache-control"] == "private, no-store"
            assert viewer.post(config, auth=FAMILY, json={"revision": 1, "libretv_url": ""}).status_code == 401
        finally:
            viewer.close()

    with client() as restored:
        restored.post("/api/admin/login", json=LOGIN).raise_for_status()
        assert restored.get(CONFIG).json()["libretv_url"] == address
        assert restored.post(config, json={"revision": 1, "libretv_url": ""}).json()["libretv_url"] == default
        monkeypatch.setenv("FNOS_LIBRETV_URL", "https://private-secret@libre.test")
        assert restored.get(playback).json() == {"url": "", "port": 18623}
        monkeypatch.delenv("FNOS_LIBRETV_URL")
        automatic = restored.get(CONFIG).json()
        assert automatic["libretv_url"] == "" and automatic["libretv_port"] == 18623
        for invalid in ("0", "65536", "-1", " 18623", "18.623", "１８６２３", "18623/test"):
            monkeypatch.setenv("FNOS_LIBRETV_PORT", invalid)
            assert restored.get(playback).json() == {"url": ""}
            assert restored.get(CONFIG).json()["libretv_port"] is None


def test_bundled_libretv_password_is_managed_only_by_wall_admin(admin, home, monkeypatch):
    route = "/api/admin/fnos/libretv/password"
    playback = "/api/cinema/libretv"
    wall = "/api/admin/fnos/wall"
    directory = home / "libretv-auth"
    directory.mkdir()
    credential = directory / "password.json"
    monkeypatch.setenv("FNOS_LIBRETV_PORT", "18623")
    monkeypatch.setenv("FNOS_LIBRETV_PASSWORD_DIR", str(directory))
    monkeypatch.delenv("FNOS_LIBRETV_HAS_ENV_PASSWORD", raising=False)

    def settings(configured):
        result = admin.get(CONFIG).json()
        assert result["libretv_password_managed"] is True
        assert result["libretv_password_configured"] is configured
        assert result["libretv_port"] == 18623

    def save(password, confirmation=None, **kwargs):
        return admin.post(route, json={"password": password,
                                       "confirmation": password if confirmation is None else confirmation}, **kwargs)

    settings(False)
    assert admin.get(playback).json() == {"url": ""}
    admin.post(wall, json={"revision": 0, "family_enabled": True, "family_password": FAMILY[1]}).raise_for_status()
    secret = "观看密码 example-1234"
    viewer = client()
    try:
        assert viewer.post(route, auth=FAMILY, json={"password": secret, "confirmation": secret}).status_code == 401
    finally:
        viewer.close()
    assert save(secret, headers={"origin": "https://elsewhere.test"}).status_code == 403
    assert save("short").status_code == 422
    assert save("one\0with-nul-2027").status_code == 422
    assert save(secret, "different-password").status_code == 422
    assert not credential.exists()

    monkeypatch.setenv("FNOS_LIBRETV_HAS_ENV_PASSWORD", "1")
    settings(True)
    assert admin.get(playback).json() == {"url": "", "port": 18623}
    credential.write_text('{"password": ""}')
    settings(False)
    assert admin.get(playback).json() == {"url": ""}

    for password in (secret, "a new viewing password"):
        assert save(password).json() == {"configured": True}
        assert json.loads(credential.read_text()) == {"password": password}
        assert S_IMODE(credential.stat().st_mode) == 0o640
        assert list(directory.iterdir()) == [credential]
        assert password not in admin.get(CONFIG).text
        assert password.encode() not in app.state.setup.database.read_bytes()
        settings(True)

    override = "https://external-libretv.test/"
    admin.post(wall, json={"revision": 1, "libretv_url": override}).raise_for_status()
    assert admin.get(CONFIG).json()["libretv_password_managed"] is False
    assert save(secret).status_code == 409
    assert admin.get(playback).json() == {"url": override}
    admin.post(wall, json={"revision": 2, "libretv_url": ""}).raise_for_status()
    settings(True)
    monkeypatch.delenv("FNOS_LIBRETV_HAS_ENV_PASSWORD")
    assert admin.get(playback).json() == {"url": "", "port": 18623}


def test_wall_key_and_separate_daily_weekly_cache(admin, monkeypatch):
    from app import fnos_proxy
    calls = []
    key = "a" * 32

    class Reply:
        status = 200

        def read(self, limit):
            return b'{"results":[{"adult":false,"id":100,"title":"Film","release_date":"2020-05-06"}]}'

    class Connection:
        def __init__(self, host, port, timeout):
            assert host == "10.0.0.3" and port == 1234

        def set_tunnel(self, host, port):
            assert (host, port) == ("api.themoviedb.org", 443)

        def request(self, method, path, headers):
            assert method == "GET" and path.endswith("&api_key=" + key)
            assert "Authorization" not in headers
            calls.append(path.split("?")[0])

        def getresponse(self):
            return Reply()

        def close(self):
            pass

    monkeypatch.setattr(fnos_proxy.http.client, "HTTPSConnection", Connection)
    url = "/api/admin/fnos/wall"
    result = admin.post(url, json=dict(revision=0, tmdb_token=key, proxy="10.0.0.3:1234"))
    assert result.json()["tmdb_enabled"] and key not in result.text
    for _ in range(2):
        for period in ("week", "day"):
            data = admin.get("/api/cinema/trending?period=" + period)
            assert data.json()["items"][0]["released"] == "2020-05-06" and key not in data.text
    assert len(calls) == 5 and calls.count("/3/trending/tv/day") == calls.count("/3/trending/tv/week") == 1
    assert admin.post(url, json=dict(revision=1, clear_token=True)).json()["tmdb_enabled"] is False


def test_simulation_and_wall_can_be_switched_without_deleting_the_old_queue(admin):
    assert admin.post(CONFIG, json=EDIT).status_code == 200
    write = {"x-cinema-action": "request"}
    endpoint = "/api/cinema/requests"
    assert admin.post(endpoint, json=SUMMER, headers=write).status_code == 202
    url = "/api/admin/fnos/wall"
    assert admin.post(url, json=dict(revision=1, wall_only=True)).json()["wall_only"]
    assert not admin.get(endpoint).json()["items"]
    item = admin.get("/api/cinema/trending").json()["items"][0]
    movie = {k: item[k] for k in ("id", "kind", "year", "title")}
    assert admin.post(endpoint, json=movie | {"quality": "4k"}, headers=write).status_code == 202
    assert not admin.post(url, json=dict(revision=2, wall_only=False)).json()["wall_only"]
    assert admin.get(endpoint).json()["items"][0]["target"] == SUMMER
    assert admin.post(url, json=dict(revision=3, wall_only=True)).json()["wall_only"]
    assert admin.get(endpoint).json()["items"][0]["target"] == movie | {"quality": "4k"}


def test_player_preferences_never_require_nas_and_preserve_queue(admin, monkeypatch):
    from app import fnos_cli
    monkeypatch.setattr(fnos_cli, "run", lambda *_args, **_kwargs: pytest.fail("unexpected NAS call"))
    url = "/api/admin/fnos/wall"
    assert admin.get(CONFIG).json()["player"] == "none"
    assert admin.post(url, json={"revision": 0, "player": "other"}).status_code == 422
    item = admin.get("/api/cinema/trending").json()["items"][0]
    film = {k: item[k] for k in ("id", "kind", "title", "year")}
    endpoint = "/api/cinema/requests"
    assert admin.post(endpoint, json=film, headers={"x-cinema-action": "request"}).status_code == 202
    for revision, player in enumerate(("infuse", "filmly", "quark", "fnos", "none")):
        result = admin.post(url, json=dict(revision=revision, player=player))
        assert result.json()["player"] == player and result.json()["wall_only"]
        family = admin.get(endpoint).json()
        assert family["player"] == player and family["items"][0]["target"] == film
        assert "proxy" not in family and "official" not in family


def test_player_recommendation_preferences_are_private_and_survive_restart(home):
    url = "/api/admin/fnos/wall"
    drives = ["quark", "baidu", "115"]
    with client() as owner:
        owner.post("/api/admin/claim", json={"code": CODE, **LOGIN}).raise_for_status()
        initial = owner.get(CONFIG).json()
        assert initial["player_drives"] == [] and initial["player_environment"] == "direct"
        for invalid in (["other"], [115], ["baidu", "baidu"], drives + ["quark"], "115"):
            assert owner.post(url, json=dict(revision=0, player="quark", player_drives=invalid)).status_code == 422
        assert owner.post(url, json=dict(revision=0, player_environment="other")).status_code == 422
        assert owner.get(CONFIG).json() == initial
        owner.post(url, json=dict(revision=0, player="infuse", family_enabled=True,
                                  family_password=FAMILY[1])).raise_for_status()
        saved = owner.post(url, json=dict(revision=1, player_drives=drives, player_environment="apple_share")).json()
        assert saved["player"] == "infuse" and saved["player_drives"] == drives and saved["revision"] == 2
        assert owner.post(url, json=dict(revision=1, player_drives=[])).status_code == 409
        assert b"apple_share" not in (home / "wall.db").read_bytes()

    with client() as browser:
        assert browser.get(CONFIG, auth=FAMILY).status_code == 401
        assert browser.post(url, auth=FAMILY, json=dict(revision=2, player_drives=[])).status_code == 401
        family = browser.get("/api/cinema/requests", auth=FAMILY).json()
        assert family["player"] == "infuse" and "player_drives" not in family and "player_environment" not in family
        browser.post("/api/admin/login", json=LOGIN).raise_for_status()
        assert browser.get(CONFIG).json() == saved
        changed = browser.post(url, json=dict(revision=2, player="quark")).json()
        assert changed["player_drives"] == drives and changed["player_environment"] == "apple_share"
        cleared = browser.post(url, json=dict(revision=3, player_drives=[], player_environment="direct")).json()
        assert cleared["player"] == "quark" and cleared["player_drives"] == [] and cleared["family_enabled"]


def test_recommendation_cannot_switch_legacy_library_implicitly(admin):
    url = "/api/admin/fnos/wall"
    admin.post(CONFIG, json=EDIT).raise_for_status()
    edit = dict(revision=1, player_drives=["quark"], player_environment="fnos")
    assert admin.post(url, json=dict(edit, player="quark")).status_code == 409
    saved = admin.post(url, json=edit).json()
    assert saved["player"] == "fnos" and not saved["wall_only"] and saved["player_drives"] == ["quark"]
