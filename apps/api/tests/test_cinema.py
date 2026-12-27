import json
from io import BytesIO
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import cinema
from app.main import app

PATH = "/api/cinema/trending"
TOKEN = "fake-read-token"
MOVIE = {
    "id": 42, "media_type": "movie", "adult": False,
    "title": "  冰川  ", "original_title": "Glacier", "release_date": "2025-04-02",
    "genre_ids": [878, 18, -1], "overview": "冰川上的旅途。",
    "vote_average": 7.83, "vote_count": 42,
    "poster_path": "/poster.jpg", "backdrop_path": "/scene.jpg",
}
SHOW = {
    "id": 42, "media_type": "tv", "adult": False,
    "name": "夏日", "original_name": "Summer", "first_air_date": "2026-06-01",
    "genre_ids": [10759, 16], "vote_average": 0, "vote_count": 0,
}


@pytest.fixture
def upstream(monkeypatch, tmp_path):
    monkeypatch.setenv("SMART_HOME_DB", str(tmp_path / "test.sqlite3"))
    monkeypatch.setenv("TMDB_READ_TOKEN", TOKEN)
    data = {"movie": [MOVIE], "tv": [SHOW]}

    def connect(host, timeout):
        assert host == "api.themoviedb.org" and 0 < timeout <= 5
        connection = Mock()

        def getresponse():
            method, path = connection.request.call_args.args
            assert method == "GET" and path in {
                "/3/trending/movie/week?language=zh-CN", "/3/trending/tv/week?language=zh-CN",
            }
            headers = connection.request.call_args.kwargs["headers"]
            assert headers["Authorization"] == f"Bearer {TOKEN}"
            rows = data[path.split("/")[3]]
            response = BytesIO(json.dumps({"results": rows, "debug": TOKEN}).encode())
            response.status = 200
            return response

        connection.getresponse.side_effect = getresponse
        return connection

    factory = Mock(side_effect=connect)
    monkeypatch.setattr(cinema.http.client, "HTTPSConnection", factory)
    return factory, data


def test_no_token_never_contacts_tmdb(upstream, monkeypatch):
    factory, _ = upstream
    monkeypatch.delenv("TMDB_READ_TOKEN")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get(PATH).json() == {"source": "unconfigured", "items": []}
    factory.assert_not_called()


def test_weekly_results_are_interleaved_and_sanitized(upstream):
    factory, data = upstream
    data["movie"] = [
        None, {}, {**MOVIE, "adult": True}, {**MOVIE, "adult": "false"},
        {**MOVIE, "id": True}, {**MOVIE, "title": " "}, {**MOVIE, "media_type": "person"},
        {**MOVIE, "title": "\ud83d"},
        MOVIE, MOVIE,
        {**MOVIE, "id": 90, "poster_path": "//example.org/a.jpg", "backdrop_path": "/../a.jpg",
         "genre_ids": [True, {}], "vote_count": 0, "overview": [], "release_date": 1999},
    ]
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get(PATH, params={"url": "https://example.org", "language": "en"})
        assert response.status_code == 200
        assert TOKEN not in response.text and TOKEN not in client.get("/openapi.json").text
    assert factory.call_count == 2
    result = response.json()
    assert result["source"] == "tmdb"
    movie, show, extra = result["items"]
    assert movie == {
        "id": "movie-42", "kind": "movie", "title": "冰川", "original": "Glacier",
        "year": "2025", "genres": ["科幻", "剧情"], "rating": 7.8, "overview": "冰川上的旅途。",
        "poster": "https://image.tmdb.org/t/p/w500/poster.jpg",
        "backdrop": "https://image.tmdb.org/t/p/w1280/scene.jpg",
    }
    assert show == {
        "id": "tv-42", "kind": "tv", "title": "夏日", "original": "Summer",
        "year": "2026", "genres": ["动作冒险", "动画"], "rating": None, "overview": "",
        "poster": None, "backdrop": None,
    }
    assert extra["id"] == "movie-90" and extra["genres"] == []
    assert extra["overview"] == extra["year"] == ""
    assert extra["poster"] is extra["backdrop"] is extra["rating"] is None


def test_refresh_after_cache_expiry(upstream, monkeypatch):
    factory, data = upstream
    clock = Mock(return_value=100)
    monkeypatch.setattr(cinema, "monotonic", clock)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        original = client.get(PATH).json()
        data["movie"] = [{**MOVIE, "title": "新片"}]
        clock.return_value += cinema.CACHE_SECONDS - 1
        assert client.get(PATH).json() == original
        assert factory.call_count == 2
        clock.return_value += 1
        assert client.get(PATH).json()["items"][0]["title"] == "新片"
        assert factory.call_count == 4


@pytest.mark.parametrize("failure", [
    "timeout", "redirect", "unauthorized", "broken", "invalid-results", "oversized", "empty",
])
def test_upstream_failures_are_redacted_and_temporarily_cached(upstream, monkeypatch, failure):
    factory, data = upstream
    connect = factory.side_effect
    if failure == "timeout":
        factory.side_effect = TimeoutError(TOKEN)
    elif failure == "empty":
        data["movie"], data["tv"] = [], []
    else:
        factory.side_effect = None
        response = factory.return_value.getresponse.return_value
        response.status = {"redirect": 302, "unauthorized": 401}.get(failure, 200)
        if failure == "oversized":
            response.read.return_value = json.dumps({"results": [MOVIE]}).encode() + b" " * cinema.MAX_RESPONSE_BYTES
        elif failure == "invalid-results":
            response.read.return_value = b'{"results":"unexpected"}'
        else:
            response.read.return_value = TOKEN.encode()
    clock = Mock(return_value=100)
    monkeypatch.setattr(cinema, "monotonic", clock)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get(PATH)
        assert response.status_code == 503
        assert response.headers["Retry-After"] == str(cinema.RETRY_SECONDS)
        assert response.json() == {"detail": "热门影视资料暂时不可用，请稍后再试"}
        factory.side_effect = connect
        data["movie"], data["tv"] = [MOVIE], [SHOW]
        clock.return_value += 2
        cached = client.get(PATH)
        assert cached.status_code == 503
        assert cached.headers["Retry-After"] == str(cinema.RETRY_SECONDS - 2)
        assert client.get("/api/health").json() == {"status": "ok"}
        clock.return_value += cinema.RETRY_SECONDS - 2
        assert client.get(PATH).status_code == 200
