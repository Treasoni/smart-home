"""Synthetic fnOS /emby/ responses. No NAS, external identity or media required."""
import asyncio
import json

import httpx2 as httpx
import pytest

from app import fnos_live as live
from app.fnos_catalog import Batch, Card

URL = "https://nas.test:5667"
TOKEN = "test-session-credential"
CONFIG = live.Config(url=URL + "/v/", token=TOKEN, library_id="library")
MOVIE = Card(id="movie-2", kind="movie", title="电影", year="2025")
TV = Card(id="tv-3", kind="tv", title="剧集", year="2026")
EPISODE = TV.model_copy(update={"season": 2, "episode": 3})
VIEWS = {"Items": [{"Id": "library", "Name": "家庭电影", "CollectionType": "mixed"}]}
MOVIE_ROW = {"Id": "movie_id", "Type": "Movie", "Name": "电影", "ProviderIds": {"Tmdb": "2"},
             "PlayAccess": "Full", "ProductionYear": 2025, "ParentId": "library"}
SERIES_ROW = {"Id": "series_id", "Type": "Series", "Name": "剧集", "ProviderIds": {"Tmdb": "3"},
              "PlayAccess": "Full", "ProductionYear": 2026, "ParentId": "library"}
EP_ROW = {"Id": "episode_id", "Type": "Episode", "PlayAccess": "Full",
          "SeriesId": "series_id", "ParentIndexNumber": 2, "IndexNumber": 3}


@pytest.fixture
def service(monkeypatch):
    requests, replies = [], []

    def respond(request):
        assert str(request.url).startswith(URL + "/emby/")
        assert TOKEN not in str(request.url)
        requests.append(request)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json=reply)

    monkeypatch.setattr(live, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond),
                                                                  follow_redirects=True))
    return requests, replies


def page(*rows):
    return {"Items": rows, "TotalRecordCount": len(rows)}


def lookup(service, *replies, targets=(MOVIE,)):
    service[1].extend([{"Id": "family"}, VIEWS, *replies])
    return asyncio.run(live.availability(CONFIG, Batch(targets=list(targets))))


@pytest.mark.parametrize("url", [
    "http://nas.test/", "https://root:pass@nas.test", "https://nas.test/somewhere",
    "https://nas.test/v?key=secret", "https://nas.test/v#", "https://nas.test:999999/v",
    "https://[::1]nas.test", "https://169.254.169.254", "https://[::]", "https://bad\\@good", "https://evil%40good",
])
def test_invalid_server_rejected_before_credentials(service, url):
    with pytest.raises(ValueError):
        live.Config(url=url, token=TOKEN, library_id="library")
    with pytest.raises(ValueError):
        asyncio.run(live.authorize(url, "name", "password"))
    assert not service[0]


def test_authorize_scope_persists_bound_session_without_password(service):
    requests, replies = service
    replies.extend([{"User": {"Id": "family"}, "AccessToken": TOKEN},
                    {"Items": VIEWS["Items"] + [{"Id": "music", "Name": "音乐", "CollectionType": "music"}]},
                    VIEWS, page()])
    token = asyncio.run(live.authorize(URL + "/v", "name", "password"))
    assert "password" not in token
    assert requests[0].url.path == "/emby/Users/AuthenticateByName" and requests[0].method == "POST"
    assert json.loads(requests[0].content) == {"Username": "name", "Pw": "password"}
    with pytest.raises(ValueError):
        asyncio.run(live.libraries("https://other.test", token))
    assert len(requests) == 1
    assert asyncio.run(live.libraries(URL, token)) == [{"id": "library", "name": "家庭电影"}]
    config = live.Config(url=URL, token=token, library_id="library")
    assert TOKEN not in repr(config)
    asyncio.run(live.probe(config))
    assert all(r.method == "GET" and r.headers["X-Emby-Token"] == TOKEN for r in requests[1:])
    assert requests[1].url.path == "/emby/Users/family/Views"
    assert requests[3].url.params["ParentId"] == "library"


def test_redirect_denied_and_secret_echoes_fail_closed(service):
    requests, replies = service
    replies.extend([httpx.Response(307, headers={"location": "https://other.test/"}),
                    {"Id": "family"}, {"Items": []}, {"Id": "family"},
                    {"Items": [{"Id": "library", "Name": TOKEN}]}])
    with pytest.raises(ValueError):
        asyncio.run(live.authorize(URL, "name", "password"))
    with pytest.raises(ValueError):
        asyncio.run(live.probe(CONFIG))
    with pytest.raises(ValueError):
        asyncio.run(live.libraries(URL, TOKEN))
    assert len(requests) == 5


def test_native_movie_series_and_episode_routes_are_bound_to_the_verified_id(service):
    movie, series, episode = "4" * 32, "a" * 32, "B" * 32
    data = lookup(service, page(dict(MOVIE_ROW, Id=movie), dict(SERIES_ROW, Id=series)),
                  page(dict(EP_ROW, Id=episode, SeriesId=series)),
                  targets=(MOVIE, TV, EPISODE, EPISODE.model_copy(update={"episode": 4})))
    film, show, part, missing = data["results"]
    assert film["detail_path"] == "/v/movie/" + movie and film["play_path"] == "/v/video/" + movie
    assert show["detail_path"] == "/v/tv/" + series and "play_path" not in show
    assert part["detail_path"] == "/v/tv/episode/" + episode and part["play_path"] == "/v/video/" + episode
    assert missing["status"] == "missing" and not {"detail_path", "play_path"}.intersection(missing)
    assert TOKEN not in str(data) and all(r.headers["X-Emby-Authorization"] == r.headers["Authorization"]
                                         for r in service[0])


def test_never_link_an_account_or_access_token(service):
    secret, user = "a" * 32, "b" * 32
    for guid in (secret, user):
        service[1].extend([{"Id": user}, VIEWS, page(dict(MOVIE_ROW, Id=guid))])
        data = asyncio.run(live.availability(CONFIG.model_copy(update={"token": secret}), Batch(targets=[MOVIE])))
        assert guid not in str(data) and data["results"][0]["status"] == "unverified"


def test_live_movie_pagination_and_episode_scope(service):
    result = lookup(service, dict(page(MOVIE_ROW), TotalRecordCount=2),
                    dict(page(SERIES_ROW), TotalRecordCount=2, StartIndex=1),
                    page(EP_ROW), targets=(MOVIE, TV, EPISODE, EPISODE.model_copy(update={"season": 1})))
    assert result["home_url"] == URL + "/v/" and result["mode"] == "live"
    assert [r["status"] for r in result["results"]] == ["present", "present", "present", "missing"]
    assert result["results"][1]["episodes"] == [{"season": 2, "episode": 3}]
    assert result["results"][2]["entry"] == "home"
    assert all(key not in str(result) for key in (TOKEN, "series_id", "episode_id", "movie_id"))
    assert [r.url.params["ParentId"] for r in service[0][2:]] == ["library", "library", "series_id"]
    assert service[0][3].url.params["StartIndex"] == "1"


@pytest.mark.parametrize("reply", [
    httpx.Response(401), httpx.Response(503), httpx.ReadTimeout("private details"),
    httpx.Response(200, content=b" " * 1_048_577), {"TotalRecordCount": 1, "Items": []},
    page(dict(MOVIE_ROW, ParentId="private")), page(dict(MOVIE_ROW, PlayAccess="None")),
    page(dict(MOVIE_ROW, LocationType="Virtual")), page(dict(MOVIE_ROW, ProductionYear=2020)),
    page(dict(MOVIE_ROW, ProviderIds={})), page(MOVIE_ROW, MOVIE_ROW),
    page(dict(MOVIE_ROW, ProductionYear=None)), page(dict(MOVIE_ROW, PlayAccess=None)),
    page(dict(MOVIE_ROW, ProviderIds={"TMDB": "2", "Tmdb": "456"})),
    page(MOVIE_ROW, dict(MOVIE_ROW, Id="other")), dict(page(MOVIE_ROW), StartIndex=1),
    dict(page(MOVIE_ROW), TotalRecordCount=100_000),
])
def test_unavailable_library_never_triggers_save_or_navigation(service, reply):
    data = lookup(service, reply)
    assert data["results"][0]["status"] == "unverified" and "home_url" not in data


def test_missing_target_only_after_complete_check(service):
    data = lookup(service, page())
    assert data["results"][0]["status"] == "missing" and "home_url" not in data
    sample = Card(id="sample-tide", title="潮汐邮局", year="2026", kind="movie")
    data = asyncio.run(live.availability(CONFIG, Batch(targets=[sample])))
    assert data["results"][0]["status"] == "unverified" and len(service[0]) == 3


@pytest.mark.parametrize("episodes", [
    page(dict(EP_ROW, SeriesId="other")), page(dict(EP_ROW, TopParentId="private")),
    page(dict(EP_ROW, IsMissingEpisode=True)), page(EP_ROW, dict(EP_ROW, Id="duplicate")),
    page(dict(EP_ROW, ParentIndexNumber=None)), page(dict(EP_ROW, Id="series_id")), page(dict(EP_ROW, Id="library")),
])
def test_episode_ambiguity_and_scope(service, episodes):
    data = lookup(service, page(SERIES_ROW), episodes, targets=(EPISODE,))
    assert data["results"][0]["status"] == "unverified" and "home_url" not in data


def test_inconsistent_second_page_discards_first(service):
    data = lookup(service, dict(page(MOVIE_ROW), TotalRecordCount=2), page(SERIES_ROW))
    assert data["results"][0]["status"] == "unverified" and "home_url" not in data
