"""Deterministic schedules and mocked TMDB v3 details. No account or network needed."""
import asyncio
from datetime import date, datetime, timezone

import httpx2
import pytest

from app import fnos_schedule as schedule
from app.fnos_catalog import Card, SAMPLE_TITLES

SHOW = Card(id="tv-432", kind="tv", year="2026", title="测试剧")
TOKEN = "private-fixture-credential"
ROOT = "/3/tv/432"


def sample(name):
    title, year = SAMPLE_TITLES[name]
    return Card(id=name, kind="tv", title=title, year=year)


def read(card=SHOW, token=TOKEN, release=0):
    return asyncio.run(schedule.schedule(card, token, release))


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    schedule._cache.clear()
    schedule._pages.clear()
    monkeypatch.setattr(schedule, "_client", lambda: pytest.fail("Unexpected TMDB connection"))
    yield
    schedule._cache.clear()
    schedule._pages.clear()


@pytest.mark.parametrize(("name", "counts"), [
    ("sample-orbit", [13, 13]), ("sample-rain", [4]), ("sample-bamboo", [6, 3]),
])
def test_demo_new_episode_then_new_season_without_network(name, counts, monkeypatch):
    monkeypatch.setattr(schedule, "_today", lambda: date(2021, 1, 1))
    card = sample(name)
    first = read(card, "")
    assert [(row.season, row.episode) for row in first if row.aired] == [
        (s, e) for s, n in enumerate(counts, 1) for e in range(1, n + 1)]
    assert first[-1] == schedule.Episode(len(counts), counts[-1] + 1, None)
    assert len(read(card, release=1)) == len(first)
    update = read(card, release=2)
    assert update[-1] == schedule.Episode(len(counts) + 1, 1, "2021-01-01")
    assert all(ep.aired for ep in update)


def test_air_date_rolls_over_at_beijing_midnight(monkeypatch):
    utc = datetime(2026, 2, 28, 15, 59, tzinfo=timezone.utc)

    class Clock:
        @staticmethod
        def now(zone):
            return utc.astimezone(zone)

    monkeypatch.setattr(schedule, "datetime", Clock)
    row = schedule.Episode(1, 1, "2026-03-01")
    assert not row.aired and not schedule.Episode(1, 2, None).aired
    utc = utc.replace(hour=16, minute=0)
    assert row.aired


@pytest.mark.parametrize("card,token", [
    (SHOW, ""), (SHOW, "x\r\nfoo: bad"), (SHOW, "token value"), (SHOW, "中文"),
    (Card(id="movie-432", kind="movie", year="2026", title="测试剧"), TOKEN),
    (sample("sample-orbit").model_copy(update={"title": "伪造片名"}), TOKEN),
])
def test_invalid_inputs_never_sent(card, token):
    with pytest.raises(ValueError):
        read(card, token)


def series(*seasons):
    return {"id": 432, "adult": False, "first_air_date": "2026-01-01", "number_of_seasons": len(seasons),
            "number_of_episodes": sum(seasons),
            "seasons": [{"season_number": 0, "episode_count": 1, "id": 50}] +
                       [{"season_number": n, "episode_count": count, "id": 50+n}
                        for n, count in enumerate(seasons, 1)]}


def details(season, *episodes):
    return {"season_number": season, "id": 50 + season, "episodes": [
        {"episode_number": n, "season_number": season, "show_id": 432, "air_date": released}
        for n, released in episodes]}


@pytest.fixture
def api(monkeypatch):
    pages = {
        ROOT: series(2, 1),
        ROOT + "/season/1": details(1, (3, "2026-01-03"), (1, "2026-01-01")),
        ROOT + "/season/2": details(2, (1, None)),
    }
    requests = []

    async def handler(request):
        requests.append(request)
        assert request.method == "GET" and request.url.scheme == "https"
        assert request.url.host == "api.themoviedb.org" and request.url.params["language"] == "zh-CN"
        assert TOKEN not in str(request.url) and request.headers["Authorization"].startswith("Bearer ")
        payload = pages[request.url.path]
        if isinstance(payload, Exception):
            raise payload
        if isinstance(payload, httpx2.Response):
            return payload
        return httpx2.Response(200, json=payload)

    monkeypatch.setattr(schedule, "_client", lambda: httpx2.AsyncClient(
        transport=httpx2.MockTransport(handler), follow_redirects=True))
    return pages, requests


def test_complete_directory_preserves_gaps_and_refreshes_without_crossing_tokens(api, monkeypatch):
    pages, requests = api
    monkeypatch.setattr(schedule, "monotonic", lambda: 100)
    monkeypatch.setattr(schedule, "_today", lambda: date(2026, 1, 2))
    got = read()
    assert [(e.season, e.episode, e.aired) for e in got] == [(1, 1, True), (1, 3, False), (2, 1, False)]
    assert len(requests) == 3 and {r.url.path for r in requests} == set(pages)
    got.clear()
    assert len(read()) == 3 and len(requests) == 3
    assert TOKEN not in repr(schedule._cache)
    read(token="another-token")
    assert len(requests) == 6 and requests[-1].headers["Authorization"] == "Bearer another-token"
    monkeypatch.setattr(schedule, "monotonic", lambda: 221)
    pages[ROOT + "/season/2"] = details(2, (1, "2026-01-02"))
    assert read()[-1].aired and len(requests) == 9


@pytest.mark.parametrize("changes", [
    {"id": 431}, {"adult": True}, {"first_air_date": "2020-03-01"},
    {"seasons": []}, {"seasons": None}, {"number_of_seasons": 1}, {"number_of_episodes": 2},
    series(*([1] * (schedule.MAX_SEASONS + 1))), series(schedule.MAX_EPISODES, 1),
    {"seasons": [{"season_number": True, "episode_count": 3, "id": 51}]},
    {"seasons": [{"season_number": 1, "episode_count": 1, "id": 51}] * 2},
])
def test_invalid_series_prevents_season_requests(api, changes):
    pages, requests = api
    pages[ROOT].update(changes)
    with pytest.raises(ValueError):
        read()
    assert len(requests) == 1 and not schedule._cache


@pytest.mark.parametrize("changes", [
    {"id": 52}, {"season_number": 2}, {"episodes": None}, details(1, (1, None)),
    details(1, (1, None), (1, None)), details(1, (False, None), (2, None)),
    details(1, (0, None), (2, None)), details(1, (1, "2026-02-29"), (2, None)),
    details(1, (1, "20260101"), (2, None)), details(1, (1, 1), (2, None)),
])
def test_incomplete_or_ambiguous_page_invalidates_entire_result(api, changes):
    pages, _ = api
    pages[ROOT + "/season/1"].update(changes)
    with pytest.raises(ValueError):
        read()
    assert not schedule._cache


def test_optional_show_id_on_an_identified_season(api):
    pages, _ = api
    pages[ROOT + "/season/1"]["episodes"][0].pop("show_id")
    assert len(read()) == 3


@pytest.mark.parametrize("changes", [{"show_id": 20}, {"show_id": None}, {"season_number": 1}, {"episode_number": 100000}])
def test_cross_series_and_season_protection(api, changes):
    pages, _ = api
    pages[ROOT + "/season/2"]["episodes"][0].update(changes)
    with pytest.raises(ValueError):
        read()


@pytest.mark.parametrize("path", [ROOT, ROOT + "/season/2"])
@pytest.mark.parametrize("reply", [
    httpx2.Response(302, headers={"Location": "https://untrusted.test/"}),
    httpx2.Response(401), httpx2.Response(200, content=b"x" * (1024 * 1024 + 1)),
    httpx2.ReadTimeout(TOKEN),
])
def test_errors_do_not_leak_credentials_or_cache_partial_results(api, path, reply):
    pages, _ = api
    old = pages[path]
    pages[path] = reply
    with pytest.raises(ValueError) as error:
        read()
    assert TOKEN not in str(error.value) and not schedule._cache
    pages[path] = old
    assert len(read()) == 3
