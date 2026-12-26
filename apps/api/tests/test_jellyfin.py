import asyncio
from contextlib import asynccontextmanager
from unittest.mock import Mock

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import jellyfin
from app.media_types import Selection

KEY = "fake-jellyfin-secret"
USER = "a" * 32
MOVIE = {"Id": "b" * 32, "Type": "Movie", "ProviderIds": {"Tmdb": "18"}, "Name": "同名电影"}
SERIES = {"Id": "c" * 32, "Type": "Series", "ProviderIds": {"Tmdb": "18"}}
EPISODE = {"Id": "d" * 32, "Type": "Episode", "SeriesId": SERIES["Id"], "ParentIndexNumber": 1, "IndexNumber": 3}
PICK = {"kind": "movie", "tmdb_id": 18, "title": "同名电影", "year": "2018"}


def page(*rows, total=None):
    return httpx2.Response(200, json={"Items": rows, "TotalRecordCount": len(rows) if total is None else total})


@pytest.fixture
def client_for(monkeypatch):
    monkeypatch.setenv("JELLYFIN_URL", "http://library.local:8096/prefix")
    monkeypatch.setenv("JELLYFIN_API_KEY", KEY)
    monkeypatch.setenv("JELLYFIN_USER_ID", USER)

    def make(handler):
        @asynccontextmanager
        async def lifespan(app):
            app.state.jellyfin = jellyfin.Jellyfin(transport=httpx2.MockTransport(handler))
            try:
                yield
            finally:
                await app.state.jellyfin.close()

        app = FastAPI(lifespan=lifespan)
        app.include_router(jellyfin.router)

        @app.post("/lookup")
        async def match(selection: Selection):
            return await app.state.jellyfin.lookup(selection)

        return TestClient(app)
    return make


def test_missing_config_is_distinct_from_partial_config(client_for, monkeypatch):
    handler = Mock()
    for key in ("JELLYFIN_URL", "JELLYFIN_API_KEY", "JELLYFIN_USER_ID"):
        monkeypatch.delenv(key)
    with client_for(handler) as client:
        assert client.post("/lookup", json=PICK).json()["status"] == "unconfigured"
    monkeypatch.setenv("JELLYFIN_URL", "http://library.local:8096")
    with client_for(handler) as client:
        assert client.post("/lookup", json=PICK).json()["status"] == "error"
    handler.assert_not_called()


def test_provider_match_complete_pagination_and_cache(client_for, monkeypatch):
    clock = Mock(return_value=1000)
    monkeypatch.setattr(jellyfin, "monotonic", clock)
    calls = []

    def handle(request):
        assert request.url.path == "/prefix/Items"
        assert KEY not in str(request.url) and f'Token="{KEY}"' in request.headers["Authorization"]
        params = request.url.params
        assert params["userId"] == USER
        assert params["includeItemTypes"] == "Movie" and params["fields"] == "ProviderIds,PlayAccess"
        calls.append(params["startIndex"])
        if params["startIndex"] == "0":
            return page({**MOVIE, "Id": "e" * 32, "ProviderIds": {"Tmdb": "83"}}, SERIES, total=3)
        return page(MOVIE, total=3)

    with client_for(handle) as client:
        result = client.post("/lookup", json=PICK)
        assert result.json()["status"] == "found"
        assert all(value not in result.text for value in (KEY, USER, MOVIE["Id"], "library.local"))
        assert client.post("/lookup", json={**PICK, "tmdb_id": 54}).json()["status"] == "empty"
        assert calls == ["0", "2"]
        clock.return_value += jellyfin.INDEX_SECONDS
        assert client.post("/lookup", json=PICK).json()["status"] == "found"
        assert calls == ["0", "2", "0", "2"]


def test_concurrent_lookups_share_one_complete_index(client_for):
    calls = []

    async def handle(request):
        calls.append(request.url)
        await asyncio.sleep(0)
        return page(MOVIE)

    async def resolve_twice(library):
        selection = Selection(**PICK)
        return await asyncio.gather(library.lookup(selection), library.lookup(selection))

    with client_for(handle) as client:
        results = client.portal.call(resolve_twice, client.app.state.jellyfin)
        assert [result.status for result in results] == ["found", "found"]
        assert len(calls) == 1


@pytest.mark.parametrize("failure", ["timeout", "unauthorized", "redirect", "invalid", "incomplete", "changed"])
def test_lookup_fails_closed_without_caching_partial_index(client_for, failure):
    def handle(request):
        if request.url.params["startIndex"] == "0":
            return page(MOVIE, total=2)
        if failure == "timeout":
            raise httpx2.ReadTimeout(KEY)
        if failure == "unauthorized":
            return httpx2.Response(401, text=KEY)
        if failure == "redirect":
            return httpx2.Response(302, headers={"Location": "https://other.invalid/"})
        if failure == "invalid":
            return httpx2.Response(200, json={"Error": KEY})
        if failure == "changed":
            return page(total=1)
        return page(total=2)

    handler = Mock(side_effect=handle)
    with client_for(handler) as client:
        for _ in range(2):
            assert client.post("/lookup", json=PICK).json() == {"status": "error", "items": []}
        assert handler.call_count == 4


def test_episodes_only_list_available_files_from_matched_show(client_for, monkeypatch):
    monkeypatch.delenv("JELLYFIN_USER_ID")

    def handle(request):
        assert "userId" not in request.url.params
        if request.url.path == "/prefix/Items":
            assert request.url.params["includeItemTypes"] == "Series"
            return page(MOVIE, SERIES)
        if request.url.path == f"/prefix/Shows/{SERIES['Id']}/Episodes":
            assert request.url.params["isMissing"] == "false"
            return page(
                EPISODE, {**EPISODE, "Id": "e" * 32, "IndexNumber": 1},
                {**EPISODE, "Id": "1" * 32, "LocationType": "Virtual"},
                {**EPISODE, "Id": "2" * 32, "IsMissing": True},
                {**EPISODE, "Id": "3" * 32, "SeriesId": "4" * 32},
            )
        assert request.url.path == f"/prefix/Videos/{EPISODE['Id']}/stream"
        return httpx2.Response(200, content=b"episode", headers={"Content-Type": "video/mp4"})

    with client_for(handle) as client:
        result = client.post("/lookup", json={**PICK, "kind": "tv"}).json()
        assert [c["label"] for c in result["items"]] == ["第 1 季 · 第 1 集", "第 1 季 · 第 3 集"]
        assert client.get(result["items"][1]["url"]).content == b"episode"


def test_proxy_allows_only_matched_tickets_and_video_headers(client_for, monkeypatch):
    clock = Mock(return_value=1000)
    monkeypatch.setattr(jellyfin, "monotonic", clock)
    streamed = []

    def handle(request):
        if request.url.path == "/prefix/Items":
            return page(MOVIE)
        assert request.url.path == f"/prefix/Videos/{MOVIE['Id']}/stream"
        assert request.url.query == b"static=true"
        assert KEY in request.headers["Authorization"] and "secret=browser" not in request.headers.get("Cookie", "")
        assert request.headers["Range"] == "bytes=2-4"
        streamed.append(request.method)
        return httpx2.Response(206, content=b"cde", headers={
            "Content-Type": "video/mp4", "Content-Length": "3", "Accept-Ranges": "bytes",
            "Content-Range": "bytes 2-4/10", "Set-Cookie": KEY, "X-Private": USER,
        })

    with client_for(handle) as client:
        url = client.post("/lookup", json=PICK).json()["items"][0]["url"]
        assert url.startswith("/api/cinema/play/")
        assert client.get("/api/cinema/play/" + MOVIE["Id"]).status_code == 404
        assert client.get(url, headers={"Range": "bytes=0-2,7-8"}).status_code == 416
        for method in ("HEAD", "GET"):
            video = client.request(method, url + "?id=other", headers={
                "Range": "bytes=2-4", "Cookie": "secret=browser", "Authorization": "Bearer browser",
            })
            assert video.status_code == 206
            assert video.headers["Content-Length"] == "3" and video.headers["Content-Range"] == "bytes 2-4/10"
            assert video.headers["Accept-Ranges"] == "bytes" and video.headers["Content-Type"] == "video/mp4"
            assert "Set-Cookie" not in video.headers and "X-Private" not in video.headers
            assert video.content == (b"" if method == "HEAD" else b"cde")
        clock.return_value += jellyfin.TICKET_SECONDS
        assert client.get(url).status_code == 404
        assert streamed == ["HEAD", "GET"]


@pytest.mark.parametrize("status", [200, 302, 403, 416, 503])
def test_playback_errors_never_forward_upstream_body_or_redirect(client_for, status):
    def handle(request):
        if request.url.path == "/prefix/Items":
            return page(MOVIE)
        assert request.url.host == "library.local"
        return httpx2.Response(status, text=KEY, headers={
            "Location": f"https://other.invalid/{KEY}", "Content-Range": "bytes */10",
        })

    with client_for(handle) as client:
        url = client.post("/lookup", json=PICK).json()["items"][0]["url"]
        video = client.get(url)
        assert video.status_code == (416 if status == 416 else 502)
        assert KEY not in video.text and "Location" not in video.headers
        if status == 416:
            assert video.headers["Content-Range"] == "bytes */10"


def test_stream_cleanup_after_read_failure(client_for):
    class BrokenStream(httpx2.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b"first"
            raise httpx2.ReadError("disconnected")

        async def aclose(self):
            self.closed = True

    broken = BrokenStream()

    def handle(request):
        if request.url.path == "/prefix/Items":
            return page(MOVIE)
        return httpx2.Response(200, stream=broken, headers={"Content-Type": "video/mp4"})

    with client_for(handle) as client:
        url = client.post("/lookup", json=PICK).json()["items"][0]["url"]
        with pytest.raises(httpx2.ReadError):
            client.get(url)
        assert broken.closed
