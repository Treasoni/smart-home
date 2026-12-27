"""All video requests use local fixtures. No player or external account is contacted."""
import asyncio
import json
import re
from unittest.mock import Mock

import pytest

from app import cinema, fnos_picks, fnos_proxy, fnos_trailers
from app.fnos_main import app
from test_fnos_main import FAMILY, TOKEN, admin, home
from test_fnos_tmdb import KEY

API = "/api/cinema/trailer"
WALL = "/api/admin/fnos/wall"
ACTION = {"x-cinema-action": "trailer"}
VIDEO = dict(type="Trailer", official=True, site="YouTube", key="Ab_-7890xyz",
             iso_639_1="zh", name="untrusted " + TOKEN, id="upstream-id")


def video(client, film="movie-693134", **kwargs):
    return client.post(API, headers=ACTION, json={"id": film}, **kwargs)


def configured(client, monkeypatch, token=TOKEN):
    monkeypatch.setattr(cinema, "_request", lambda *args: [
        {"id": 42, "title": "测试", "adult": False, "name": "测试"}])
    client.post(WALL, json=dict(revision=0, tmdb_token=token, proxy="10.0.0.4:1234")).raise_for_status()
    client.get("/api/cinema/trending").raise_for_status()
    assert "movie-42" in app.state.jobs.seen and "tv-42" in app.state.jobs.seen


def test_built_in_previews_are_read_only_and_available_without_tmdb(admin, monkeypatch):
    monkeypatch.setattr(fnos_proxy, "https", lambda _: pytest.fail("no TMDB without credentials"))
    data = admin.get("/api/cinema/trending").json()
    assert {item["id"] for item in data["items"] if item["trailer"]} == set(fnos_trailers.PRESETS)
    assert {"movie-693134", "movie-157336"} <= set(fnos_trailers.PRESETS)
    for item in fnos_picks.SELECTION.items:
        result = video(admin, item.id)
        assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
        if item.id in fnos_trailers.PRESETS:
            clip, = result.json()["items"]
            assert result.json()["status"] == "found"
            assert clip["site"] == "YouTube" and re.fullmatch(r"[A-Za-z0-9_-]{11}", clip["key"])
        else:
            assert result.json() == {"status": "unconfigured", "items": []}
    assert admin.get("/api/cinema/requests").json()["items"] == []


def test_family_access_same_origin_and_household_budget(admin):
    admin.post(WALL, json=dict(revision=0, family_enabled=True, family_password=FAMILY[1])).raise_for_status()
    admin.cookies.clear()
    assert video(admin).status_code == 401
    assert video(admin, auth=FAMILY).json()["status"] == "found"
    for headers in ({}, ACTION | {"origin": "https://external.test"}, ACTION | {"sec-fetch-site": "cross-site"}):
        assert admin.post(API, json={"id": "movie-129"}, headers=headers, auth=FAMILY).status_code == 403
    app.state.request_times.extend([app.state.request_times[-1]] * 59)
    assert video(admin, auth=FAMILY).status_code == 429


@pytest.mark.parametrize("fields", [
    {"id": "movie-0"}, {"id": "tv-123/videos"}, {"id": "tv-14?language=zh-CN"},
    {"id": "movie-123", "site": "YouTube"}, {"id": "sample-orbit"}, {"id": "movie-0001"},
    {"id": 9}, {"id": "movie-12345678901"}, {"url": "https://example.test/"},
])
def test_reject_user_defined_urls_sites_and_invalid_ids(admin, fields):
    assert admin.post(API, json=fields, headers=ACTION).status_code == 422


@pytest.mark.parametrize(("film", "token"), [("movie-42", KEY), ("tv-42", TOKEN)])
def test_fixed_origin_cached_metadata_proxy_and_credential_isolation(admin, monkeypatch, film, token):
    configured(admin, monkeypatch, token)
    connection = Mock()
    reply = connection.return_value.getresponse.return_value
    reply.status = 200
    reply.read.return_value = json.dumps(dict(id=42, results=[VIDEO])).encode()
    monkeypatch.setattr(fnos_proxy.http.client, "HTTPSConnection", connection)
    assert video(admin, "movie-999").status_code == 404 and not connection.called
    for _ in range(2):
        result = video(admin, film)
        assert result.json() == dict(status="found", items=[
            dict(site="YouTube", key=VIDEO["key"], name="中文正式预告")])
        assert token not in result.text and TOKEN not in result.text
    assert connection.call_count == 2
    for call in connection.call_args_list:
        assert call.args == ("10.0.0.4", 1234)
    conn = connection.return_value
    assert conn.set_tunnel.call_count == 2 and conn.close.call_count == 2
    assert all(call.args == ("api.themoviedb.org", 443) for call in conn.set_tunnel.call_args_list)
    assert {call.args[1] for call in conn.request.call_args_list} == {
        "/3/" + film.replace("-", "/") + "/videos?language=" + lang +
        ("&api_key=" + token if token == KEY else "") for lang in ("zh-CN", "en-US")}
    for call in conn.request.call_args_list:
        assert call.kwargs["headers"].get("Authorization") == (None if token == KEY else "Bearer " + token)
    admin.post(WALL, json=dict(revision=1, clear_token=True)).raise_for_status()
    assert video(admin, film).json() == {"status": "unconfigured", "items": []}
    assert video(admin).json()["status"] == "found"


def test_rank_official_trailers_dedupe_and_filter_malformed_rows(admin, monkeypatch):
    configured(admin, monkeypatch)
    rows = [None, {}, dict(VIDEO, site=["YouTube"]), dict(VIDEO, site="Other"), dict(VIDEO, key=None),
            dict(VIDEO, official=False), dict(VIDEO, official="true"), dict(VIDEO, type="Featurette"),
            dict(VIDEO, key="x?url=foo12"), dict(VIDEO, site="Vimeo", key="1/other"), dict(VIDEO, key=TOKEN),
            dict(VIDEO, key="a" * 12), dict(VIDEO, iso_639_1="de"), dict(VIDEO, site="YouTube.com"),
            dict(VIDEO, key="abcdefghijk", iso_639_1="en"), dict(VIDEO, site="Vimeo", key="1234", type="Teaser"),
            dict(VIDEO, type="Teaser"), VIDEO]
    monkeypatch.setattr(cinema, "_payload", lambda *_: {"id": 42, "results": rows})
    assert video(admin, "movie-42").json()["items"] == [
        dict(site="YouTube", key=VIDEO["key"], name="中文正式预告"),
        dict(site="Vimeo", key="1234", name="中文先导预告"),
        dict(site="YouTube", key="abcdefghijk", name="英文正式预告"),
    ]


def test_offline_and_mismatched_results_do_not_become_playable(admin, monkeypatch):
    configured(admin, monkeypatch)

    def offline(path, token):
        if "zh-CN" in path:
            raise ValueError("private " + token)
        return {"id": 43, "results": [VIDEO]}

    monkeypatch.setattr(cinema, "_payload", offline)
    assert video(admin, "tv-42").json() == {"status": "error", "items": []}
    assert video(admin).json()["items"][0]["key"] == fnos_trailers.PRESETS["movie-693134"]
    monkeypatch.setattr(cinema, "_payload", lambda *_: {"id": 42, "results": []})
    assert video(admin, "tv-42").json() == {"status": "empty", "items": []}


def test_partial_results_and_parallel_requests_share_lookup(monkeypatch):
    calls = []

    async def page(film, lang, token):
        calls.append(lang)
        await asyncio.sleep(0)
        if lang == "en-US":
            return [dict(VIDEO, key=str(i).zfill(11), iso_639_1="en") for i in range(6)]

    monkeypatch.setattr(fnos_trailers, "_page", page)

    async def check():
        cache = fnos_trailers.Trailers(TOKEN)
        return await asyncio.gather(*(cache.get("tv-42") for _ in range(5)))

    results = asyncio.run(check())
    assert sorted(calls) == ["en-US", "zh-CN"]
    assert all(response["status"] == "found" and len(response["items"]) == 4 for response in results)
    assert len({v["name"] for v in results[0]["items"]}) == 4
