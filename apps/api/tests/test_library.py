from contextlib import asynccontextmanager
from unittest.mock import Mock

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import jellyfin, library


ROOT = "/api/cinema/library"
USER = "a" * 32
KEY = "test-private-key"
MOVIE = {
    "Id": "b" * 32, "Name": "北岸", "OriginalTitle": "North Shore", "Type": "Movie",
    "ProductionYear": 2025, "PlayAccess": "Full", "CommunityRating": 8.21,
    "Overview": "过河以后。", "Genres": ["剧情", "冒险"], "ImageTags": {"Primary": "poster-tag"},
    "BackdropImageTags": ["wide-tag"], "Path": "/private/films/north.mp4",
}
SHOW = {"Id": "c" * 32, "Name": "灯塔", "Type": "Series", "PlayAccess": "Full"}
EPISODE = {"Id": "d" * 32, "Type": "Episode", "SeriesId": SHOW["Id"], "PlayAccess": "Full",
           "ParentIndexNumber": 1, "IndexNumber": 2}


def page(*items, total=None, start=0):
    return httpx2.Response(200, json={
        "Items": items, "TotalRecordCount": len(items) if total is None else total, "StartIndex": start,
    })


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setenv("JELLYFIN_URL", "http://private.test:8096/prefix/")
    monkeypatch.setenv("JELLYFIN_API_KEY", KEY)
    monkeypatch.setenv("JELLYFIN_USER_ID", USER)
    monkeypatch.delenv("TMDB_READ_TOKEN", raising=False)
    calls = []

    def open_client(*responses):
        pending = iter(responses)

        def handle(request):
            assert request.method == "GET" and request.url.host == "private.test"
            assert request.url.path.startswith("/prefix/")
            assert KEY in request.headers["Authorization"] and KEY not in str(request.url)
            assert "browser" not in request.headers.get("Cookie", "")
            calls.append(request.url)
            response = next(pending)
            if isinstance(response, Exception):
                raise response
            return response

        @asynccontextmanager
        async def lifespan(app):
            jf = jellyfin.Jellyfin(transport=httpx2.MockTransport(handle))
            app.state.jellyfin = jf
            app.state.library = library.Library(jf)
            try:
                yield
            finally:
                await jf.close()

        app = FastAPI(lifespan=lifespan)
        app.include_router(library.router)
        app.include_router(jellyfin.router)
        return TestClient(app)

    return open_client, calls


def test_movie_without_tmdb_uses_opaque_ticket_and_rechecks_access(local):
    connect, calls = local
    video = httpx2.Response(200, content=b"video", headers={"Content-Type": "video/mp4"})
    with connect(page(MOVIE), page(MOVIE), video) as client:
        response = client.post(ROOT, json={})
        assert response.headers["Cache-Control"] == "private, no-store"
        assert all(value not in response.text for value in (KEY, USER, MOVIE["Id"], "private", "poster-tag", "wide-tag"))
        result = response.json()
        assert result["status"] == "found" and result["total"] == 1 and result["next"] is None
        film, = result["items"]
        assert film["id"].startswith("library-")
        ticket = film["id"].removeprefix("library-")
        assert film == {
            "id": "library-" + ticket, "title": "北岸", "original": "North Shore", "year": "2025",
            "rating": 8.2, "overview": "过河以后。", "kind": "movie", "genres": ["剧情", "冒险"],
            "poster": f"{ROOT}/art/{ticket}/poster", "backdrop": f"{ROOT}/art/{ticket}/backdrop",
        }
        assert calls[0].params["includeItemTypes"] == "Movie,Series"
        assert calls[0].params["limit"] == "24" and "hasTmdbId" not in calls[0].params
        picked = client.post(ROOT + "/select", json={"id": film["id"]})
        assert all(value not in picked.text for value in (KEY, USER, MOVIE["Id"], "private"))
        source = picked.json()
        assert source["status"] == "found" and source["items"][0]["label"] == "正片"
        assert calls[1].params["ids"] == MOVIE["Id"]
        for url in calls[:2]:
            assert url.params["userId"] == USER and "PlayAccess" in url.params["fields"]
        assert client.get(source["items"][0]["url"]).content == b"video"
        assert calls[-1].path == f"/prefix/Videos/{MOVIE['Id']}/stream"


def test_series_filters_and_orders_episodes(local):
    connect, calls = local
    episodes = page(EPISODE, {**EPISODE, "Id": "e" * 32, "IndexNumber": 1},
                    {**EPISODE, "Id": "1" * 32, "IsMissing": True},
                    {**EPISODE, "Id": "2" * 32, "PlayAccess": "None"},
                    {**EPISODE, "Id": "3" * 32, "SeriesId": "f" * 32})
    with connect(page(SHOW), page(SHOW), episodes) as client:
        film, = client.post(ROOT, json={"kind": "tv", "query": "  灯塔 & 星  "}).json()["items"]
        assert film["kind"] == "tv" and film["original"] == SHOW["Name"]
        assert film["poster"] is None and film["rating"] is None and film["genres"] == []
        assert calls[0].params["searchTerm"] == "灯塔 & 星" and calls[0].params["includeItemTypes"] == "Series"
        assert client.get(f"{ROOT}/art/{film['id'][8:]}/poster").status_code == 404
        choices = client.post(ROOT + "/select", json={"id": film["id"]}).json()["items"]
        assert [choice["label"] for choice in choices] == ["第 1 季 · 第 1 集", "第 1 季 · 第 2 集"]
        assert calls[-1].path == f"/prefix/Shows/{SHOW['Id']}/Episodes"
        assert calls[-1].params["userId"] == USER


def test_pagination_consumes_hidden_rows_and_never_exposes_filtered_metadata(local):
    connect, calls = local
    hidden = (
        {**MOVIE, "PlayAccess": "None"}, {**MOVIE, "PlayAccess": "Trial"},
        {**MOVIE, "IsMissing": True}, {**MOVIE, "LocationType": "Virtual"},
        {**MOVIE, "IsPlaceHolder": True}, {**MOVIE, "Id": "../other"},
        {**MOVIE, "Name": ""}, {**MOVIE, "Name": KEY}, {**MOVIE, "Type": "Episode"},
    )
    first = page(*hidden, *[{**MOVIE, "Id": f"{i:032x}"} for i in range(15)], total=25)
    last = page({**MOVIE, "Overview": "http://private.test:8096/prefix/", "OriginalTitle": KEY}, start=24, total=25)
    with connect(first, last) as client:
        batch = client.post(ROOT, json={"kind": "movie"}).json()
        assert batch["total"] == 25 and batch["next"] == 24 and len(batch["items"]) == 15
        response = client.post(ROOT, json={"kind": "movie", "start": batch["next"]})
        assert KEY not in response.text and "private.test" not in response.text
        assert response.json()["next"] is None and len(response.json()["items"]) == 1
        assert [url.params["startIndex"] for url in calls] == ["0", "24"]


def test_no_user_and_no_images(local, monkeypatch):
    connect, calls = local
    monkeypatch.delenv("JELLYFIN_USER_ID")
    with connect(page({"Name": "远方", "Type": "Movie", "Id": MOVIE["Id"]})) as client:
        film, = client.post(ROOT, json={"kind": "movie"}).json()["items"]
        assert film["poster"] is None and film["backdrop"] is None
        assert "userId" not in calls[0].params and "searchTerm" not in calls[0].params


def test_next_survives_page_with_no_accessible_items(local):
    connect, _ = local
    hidden = {**MOVIE, "PlayAccess": "None"}
    with connect(page(hidden, total=2), page(SHOW, start=1, total=2)) as client:
        empty = client.post(ROOT, json={}).json()
        assert empty == {"status": "empty", "items": [], "total": 2, "next": 1}
        second = client.post(ROOT, json={"start": empty["next"]}).json()
        assert second["items"][0]["title"] == SHOW["Name"] and second["next"] is None


def test_unknown_expired_and_evicted_tickets_never_contact_upstream(local, monkeypatch):
    connect, calls = local
    clock = Mock(return_value=2000)
    monkeypatch.setattr(library, "monotonic", clock)
    monkeypatch.setattr(library, "MAX_TICKETS", 1)
    with connect(page(MOVIE), page(MOVIE)) as client:
        first, second = [client.post(ROOT, json={}).json()["items"][0] for _ in range(2)]
        assert first["id"] != second["id"]
        for fake in (MOVIE["Id"], "library-" + MOVIE["Id"], first["id"]):
            assert client.post(ROOT + "/select", json={"id": fake}).status_code == 410
        clock.return_value += library.TICKET_SECONDS
        assert client.post(ROOT + "/select", json={"id": second["id"]}).status_code == 410
        assert client.get(second["backdrop"]).status_code == 410
        assert len(calls) == 2


@pytest.mark.parametrize("recheck", [page(), page(SHOW), page({**MOVIE, "PlayAccess": "None"})])
def test_revoked_or_changed_item_cannot_be_played(local, recheck):
    connect, _ = local
    with connect(page(MOVIE), recheck) as client:
        film, = client.post(ROOT, json={}).json()["items"]
        assert client.post(ROOT + "/select", json={"id": film["id"]}).json() == {"status": "empty", "items": []}


def test_failed_episode_query_exposes_no_partial_result(local):
    connect, _ = local
    with connect(page(SHOW), page(SHOW), page(EPISODE, total=2), httpx2.ReadTimeout(KEY)) as client:
        film, = client.post(ROOT, json={}).json()["items"]
        result = client.post(ROOT + "/select", json={"id": film["id"]})
        assert result.json() == {"status": "error", "items": []}


def test_jellyfin_art_proxies_only_known_types_and_ignores_browser_headers(local):
    connect, calls = local
    png = b"\x89PNG\r\n\x1a\nimage"
    headers = {"Content-Type": "image/png", "Set-Cookie": KEY, "X-Private": KEY}
    with connect(page(MOVIE), httpx2.Response(200, content=png, headers=headers),
                 httpx2.Response(200, content=png, headers=headers)) as client:
        film, = client.post(ROOT, json={}).json()["items"]
        for key, image in (("poster", "Primary"), ("backdrop", "Backdrop")):
            art = client.get(film[key] + "?id=ignored", headers={"Authorization": "browser", "Cookie": "browser=yes"})
            assert art.content == png and art.headers["Content-Type"] == "image/png"
            assert art.headers["X-Content-Type-Options"] == "nosniff"
            assert KEY not in str(art.headers) and "Set-Cookie" not in art.headers
            assert calls[-1].path == f"/prefix/Items/{MOVIE['Id']}/Images/{image}"
            assert "id" not in calls[-1].params


@pytest.mark.parametrize("failure", [
    httpx2.Response(302, headers={"Location": "https://other.invalid/" + KEY}),
    httpx2.Response(403, text=KEY),
    httpx2.Response(200, text=KEY, headers={"Content-Type": "image/svg+xml"}),
    httpx2.Response(200, text=KEY, headers={"Content-Type": "image/jpeg"}),
    httpx2.Response(200, content=b"\xff\xd8\xff" + b"x" * library.ART_BYTES, headers={"Content-Type": "image/jpeg"}),
    httpx2.ReadTimeout(KEY),
])
def test_untrusted_art_is_never_returned(local, failure):
    connect, calls = local
    with connect(page(MOVIE), failure) as client:
        film, = client.post(ROOT, json={}).json()["items"]
        result = client.get(film["poster"])
        assert result.status_code == 502 and KEY not in result.text
        assert "Location" not in result.headers and len(calls) == 2


@pytest.mark.parametrize("failure", [
    httpx2.Response(401, text=KEY), httpx2.Response(302, headers={"Location": "https://other.invalid/"}),
    httpx2.ReadTimeout(KEY), page(total=42), page(MOVIE, start=2),
])
def test_library_errors_are_sanitized(local, failure):
    connect, _ = local
    with connect(failure) as client:
        assert client.post(ROOT, json={}).json() == {"status": "error", "items": [], "total": 0, "next": None}


def test_config_and_validation(local, monkeypatch):
    connect, calls = local
    monkeypatch.delenv("JELLYFIN_API_KEY")
    with connect() as client:
        assert client.post(ROOT, json={}).json()["status"] == "error"
    monkeypatch.delenv("JELLYFIN_URL")
    monkeypatch.delenv("JELLYFIN_USER_ID")
    with connect() as client:
        assert client.post(ROOT, json={}).json()["status"] == "unconfigured"
        for bad in ({"start": -1}, {"start": True}, {"userId": USER}, {"query": "x" * 121}, {"kind": "invalid"}):
            assert client.post(ROOT, json=bad).status_code == 422
        assert not calls
