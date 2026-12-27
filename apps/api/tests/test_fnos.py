"""Stage 1 verifies only simulated data, including the actual setup authorization boundary."""
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import fnos
from app.database import connect
from app.main import app
from app.settings import SERVICES

MOVIE = dict(kind="movie", title="潮汐邮局", tmdb_id=101, year="2026")
OLDER = dict(MOVIE, tmdb_id=102, year="2016")
SHOW = dict(kind="tv", title="回声航线", tmdb_id=201, year="2026")
NEXT = dict(SHOW, season=2, episode=13)
REQUEST = dict(scenario="normal", imported=False, targets=[
    MOVIE, OLDER, dict(SHOW, season=1, episode=13), dict(SHOW, season=2, episode=12), NEXT
])
URL = "/api/admin/fnos/probe"
ORIGIN = "https://cinema.test:8443"
HEADERS = {"origin": ORIGIN, "x-smart-home": "1"}


@pytest.fixture
def home(monkeypatch, tmp_path):
    for fields in SERVICES.values():
        for name in fields:
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CINEMA_SETUP", "1")
    monkeypatch.setenv("CINEMA_PAIRING_CODE", "fnos-pairing-test")
    monkeypatch.setenv("CINEMA_SETUP_DIR", str(tmp_path / "setup"))
    monkeypatch.setenv("SMART_HOME_DB", str(tmp_path / "test.db"))


@pytest.fixture
def admin(home):
    with TestClient(app, base_url=ORIGIN, headers=HEADERS) as client:
        assert client.post("/api/admin/claim", json={
            "code": "fnos-pairing-test", "password": "fnos-test-admin-123",
        }).status_code == 200
        yield client


def probe(client, **changes):
    response = client.post(URL, json={**REQUEST, **changes})
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    data = response.json()
    assert data["mode"] == "simulation"
    return data["results"]


def test_setup_only(home, monkeypatch):
    with TestClient(app, base_url=ORIGIN, headers=HEADERS) as client:
        assert client.post(URL, json=REQUEST).status_code == 401
        assert client.post("/api/cinema/fnos/probe", json=REQUEST).status_code == 404
        assert client.get("/openapi.json").status_code == 400
        assert URL not in app.openapi()["paths"]
    monkeypatch.setenv("CINEMA_SETUP", "0")
    with TestClient(app, base_url=ORIGIN, headers=HEADERS) as client:
        assert client.post(URL, json=REQUEST).status_code == 404


def test_admin_isolation_and_input(admin):
    for headers in [{"origin": "https://other.test"}, {"x-smart-home": ""}, {"sec-fetch-site": "cross-site"}]:
        assert admin.post(URL, headers=headers, json=REQUEST).status_code == 403
    for fields in [
        {"scenario": "live"}, {"url": "http://private.test/"}, {"token": "not-accepted"},
        {"targets": []}, {"targets": [NEXT] * 33}, {"imported": "true"},
        {"targets": [dict(NEXT, tmdb_id=False)]}, {"targets": [SHOW]}, {"targets": [dict(MOVIE, season=1)]},
        {"targets": [dict(NEXT, episode=0)]}, {"targets": [dict(MOVIE, title=" ")]},
        {"targets": [dict(MOVIE, year="abcd")]}, {"targets": [dict(MOVIE, kind="film")]},
    ]:
        response = admin.post(URL, json={**REQUEST, **fields})
        assert response.status_code == 422
        assert "not-accepted" not in response.text
    assert admin.post("/api/admin/logout", json={}).status_code == 200
    assert admin.post(URL, json=REQUEST).status_code == 401


def test_same_title_different_year_and_same_number_different_seasons(admin):
    with connect(app.state.db_path) as db:
        before = list(db.iterdump())
        rows = probe(admin)
        assert [r["status"] for r in rows] == ["present", "missing", "present", "present", "missing"]
        assert [r["detail_path"] for r in rows] == [
            "/v/movie/tide-2026", None, "/v/tv/episode/orbit-s1-e13", "/v/tv/episode/orbit-s2-e12", None
        ]
        after = probe(admin, imported=True)
        assert after[:4] == rows[:4]
        assert after[4]["status"] == "present"
        assert after[4]["detail_path"] == "/v/tv/episode/orbit-s2-e13"
        assert probe(admin) == rows
        assert list(db.iterdump()) == before


def test_negative_paths_never_report_missing(admin):
    for scenario in ("offline", "forbidden", "incompatible", "incomplete"):
        for row in probe(admin, scenario=scenario, imported=True):
            assert row["status"] == "unverified"
            assert row["detail_path"] is None and row["entry"] == "none"
    rows = probe(admin, scenario="no_deeplink")
    assert rows[0]["status"] == "present"
    assert rows[0]["entry"] == "home" and rows[0]["home_path"] == "/v/"
    assert rows[1]["entry"] == "none"
    assert all(row["detail_path"] is None for row in rows)
    ambiguous = probe(admin, scenario="ambiguous")
    assert [row["status"] for row in ambiguous] == ["present", "missing", "present", "present", "unverified"]


def snapshot(*items, **changes):
    return fnos.Snapshot(**{"library_id": "family", "complete": True, "visible": True,
                            "detail_supported": True, "items": items, **changes})


def film(**changes):
    return fnos.Item(**{**MOVIE, "guid": "title", "readable": True, **changes})


def test_library_status_is_never_inferred_from_empty_or_ambiguous_search_results():
    target = fnos.Target(**MOVIE)
    assert fnos.lookup(snapshot(), target).status == "missing"
    for library in [
        snapshot(complete=False), snapshot(visible=False), snapshot(film(), visible=False),
        snapshot(film(), complete=False), snapshot(film(readable=False)), snapshot(film(year="2016")),
        snapshot(film(tmdb_id=None)), snapshot(film(tmdb_id=333, title="潮 汐 邮 局")),
        snapshot(film(), film(guid="duplicate")),
    ]:
        result = fnos.lookup(library, target)
        assert result.status == "unverified"
        assert result.entry == "none" and result.detail_path is None
    # TMDB IDs live in separate namespaces for movies and series.
    assert fnos.lookup(snapshot(film(kind="tv")), target).status == "missing"
    assert fnos.lookup(snapshot(film(title="Tidal Letters")), target).status == "present"


def test_season_scope_incomplete_unreadable_and_duplicate_episodes():
    target = fnos.Target(**NEXT)
    ep = fnos.Episode(guid="ep13", season=2, episode=13, readable=True)

    def lookup(episodes, complete=True):
        item = fnos.Item(**SHOW, guid="series", episodes=episodes, episodes_complete=complete, readable=True)
        return fnos.lookup(snapshot(item), target).status

    assert lookup((), complete=False) == "unverified"
    assert lookup((ep.model_copy(update={"season": 0}),)) == "missing"
    assert lookup((ep.model_copy(update={"readable": False}),)) == "unverified"
    assert lookup((ep, ep)) == "unverified"
    assert lookup((ep, ep.model_copy(update={"season": 1}))) == "unverified"
    assert lookup((ep,)) == "present"


def test_season_in_a_separate_untagged_directory_is_not_proven_missing():
    target = fnos.Target(**NEXT)
    item = fnos.Item(**SHOW, guid="series", episodes_complete=True, readable=True)
    loose = item.model_copy(update={"guid": "loose", "tmdb_id": None, "episodes": (
        fnos.Episode(guid="ep13", season=2, episode=13, readable=True),
    )})
    assert fnos.lookup(snapshot(item, loose), target).status == "unverified"


@pytest.mark.parametrize("guid", ["//evil.example", ".", "..", "x?user=secret", "a/b", "a%2Fb", "", "a"*129])
def test_cannot_inject_a_remote_detail_path(guid):
    with pytest.raises(ValidationError):
        film(guid=guid)
