import asyncio
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app import cinema, providers
from app.main import app
from app.media_types import Source

PATH = "/api/cinema/resolve"
SEARCH = "/api/cinema/search"
FILM = {"kind": "movie", "tmdb_id": 59, "title": "测试影片", "year": "2025"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("SMART_HOME_DB", str(tmp_path / "db.sqlite3"))
    for name in ("JELLYFIN_URL", "JELLYFIN_API_KEY", "JELLYFIN_USER_ID",
                 "TVBOX_API_URL", "PANSOU_URL", "PANSOU_TOKEN", "TMDB_READ_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(app) as client:
        yield client


def test_no_credentials(client):
    response = client.post(PATH, json=FILM)
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json() == {k: {"status": "unconfigured", "items": []}
                               for k in ("library", "online", "drives")}
    assert client.post(SEARCH, json={"query": "film"}).json()["source"] == "unconfigured"


@pytest.mark.parametrize("status", ["found", "error", "timeout"])
def test_hit_or_indeterminate_library_never_sends_titles_elsewhere(client, monkeypatch, status):
    def library(film):
        if status == "timeout":
            raise TimeoutError("private")
        return Source(status=status)
    monkeypatch.setattr(app.state.jellyfin, "lookup", AsyncMock(side_effect=library))
    external = AsyncMock()
    monkeypatch.setattr(providers, "search_online", external)
    monkeypatch.setattr(providers, "search_drives", external)
    data = client.post(PATH, json=FILM).json()
    assert data["library"]["status"] == ("found" if status == "found" else "error")
    assert data["online"]["status"] == data["drives"]["status"] == "skipped"
    external.assert_not_called()


@pytest.mark.parametrize("explicit", [False, True])
def test_miss_or_explicit_request_searches_concurrently_and_isolates_failures(client, monkeypatch, explicit):
    lookup = AsyncMock(return_value=Source(status="empty"))
    monkeypatch.setattr(app.state.jellyfin, "lookup", lookup)
    ready = asyncio.Event()

    async def online(film):
        await asyncio.wait_for(ready.wait(), timeout=1)
        return Source(status="found", items=[{"label": film.title, "url": "https://media.test/1.mp4"}])

    async def drives(film):
        ready.set()
        raise OSError("private endpoint")

    monkeypatch.setattr(providers, "search_online", online)
    monkeypatch.setattr(providers, "search_drives", drives)
    response = client.post(PATH, json={**FILM, "external_only": explicit})
    data = response.json()
    assert lookup.await_count == (0 if explicit else 1)
    assert data["library"]["status"] == ("skipped" if explicit else "empty")
    assert data["online"]["items"][0]["label"] == FILM["title"]
    assert data["drives"] == {"status": "error", "items": []}
    assert "private endpoint" not in response.text


def test_rejects_untrusted_input_before_lookup(client, monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(app.state.jellyfin, "lookup", lookup)
    for change in [{"title": "  "}, {"kind": "sample"}, {"tmdb_id": 0}, {"tmdb_id": True},
                   {"year": "19"}, {"external_only": "false"}, {"url": "http://localhost"}]:
        assert client.post(PATH, json={**FILM, **change}).status_code == 422
    lookup.assert_not_called()


def test_search_preserves_ranking_and_does_not_resolve_titles(client, monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(app.state.jellyfin, "lookup", lookup)
    film = {"id": 1, "title": "A", "adult": False, "media_type": "movie"}
    tv = {"id": 1, "name": "B", "adult": False, "media_type": "tv"}
    request = Mock(return_value=[tv, {"media_type": "person"}, film, film, {**film, "id": 4, "adult": True}])
    monkeypatch.setattr(cinema, "_request", request)
    app.state.trending.token = "fixture"
    term = "夜晚 & M+M"
    result = client.post(SEARCH, json={"query": term})
    assert [r["id"] for r in result.json()["items"]] == ["tv-1", "movie-1"]
    url = urlsplit(request.call_args.args[0])
    assert url.path == "/3/search/multi"
    assert parse_qs(url.query) == {"query": [term], "include_adult": ["false"], "language": ["zh-CN"]}
    assert "fixture" not in result.text
    for kind, row in [("movie", film), ("tv", tv)]:
        request.return_value = [{**row, "id": 9}]
        data = client.post(SEARCH, json={"query": term, "kind": kind}).json()
        assert data["items"][0]["id"] == kind + "-9"
        assert request.call_args.args[0].startswith("/3/search/" + kind + "?")
    request.side_effect = TimeoutError("fixture")
    failure = client.post(SEARCH, json={"query": term})
    assert failure.status_code == 503 and "fixture" not in failure.text
    assert client.post(SEARCH, json={"query": "   "}).status_code == 422
    lookup.assert_not_called()
