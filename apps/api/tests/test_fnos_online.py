"""Offline tests for the household listener and authenticated source management."""
import asyncio
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from app import fnos_online, fnos_proxy, fnos_sites
from test_fnos_jobs import ADMIN, BASE, CONFIG, home
from test_fnos_quality import wall

EDIT = ADMIN + "/online"
SEARCH = "/api/cinema/online"
ACTION = {"x-cinema-action": "online"}
SOURCE = "https://media.example.org/feed?key=fixture-query-credential"
BOX = "https://box.example.org/tv.json"
VIDEO = "https://video.example.org/movie.webm"


def configure(client, *urls, revision=None):
    if revision is None:
        revision = client.get(EDIT).json()["revision"]
    return client.post(EDIT, json={"enabled": bool(urls), "urls": list(urls), "revision": revision})


def search(client):
    return client.post(SEARCH, headers=ACTION, json={"title": "蓝海", "year": "2025", "kind": "tv"})


def test_online_requires_login_and_same_origin(wall):
    assert search(wall).json() == {"status": "unconfigured", "items": []}
    assert wall.post(SEARCH, json={"title": "蓝海"}).status_code == 403
    assert wall.post(SEARCH, json={"title": "蓝海"}, headers={**ACTION, "origin": "https://other.test"}).status_code == 403
    assert wall.post(SEARCH, json={"title": "蓝海", "url": SOURCE}, headers=ACTION).status_code == 422
    wall.cookies.clear()
    assert wall.get(EDIT).status_code in (401, 403)
    assert search(wall).status_code in (401, 403, 404)


def test_tvbox_subset_search_details_and_redaction(wall, monkeypatch):
    calls = []
    revision = wall.get(CONFIG).json()["revision"]
    wall.post(ADMIN + "/wall", json=dict(revision=revision, proxy="10.1.2.3")).raise_for_status()

    async def fetch(url):
        calls.append(url)
        assert fnos_proxy.proxy() == "http://10.1.2.3:7890"
        if url == BOX:
            return json.dumps({"spider": "https://ignored.test/file.jar", "sites": [
                {"type": 3, "api": "https://ignored.test/api.js"},
                {"api": "//ignored.test/api"}, {"api": "https://127.0.0.1/private"},
                {"api": "file:///test"}, {"api": "http://ignored.test/"},
                {"type": "1", "api": "./vod"}, {"type": 1, "api": "./vod"},
            ]}).encode()
        parts = urlsplit(url)
        params = parse_qs(parts.query)
        if parts.hostname == "media.example.org":
            assert params["key"] == ["fixture-query-credential"]
            if "wd" in params:
                raise TimeoutError
            return b'{"code":1,"list":[]}'
        assert parts.hostname == "box.example.org" and parts.path == "/vod"
        if params["ac"] == ["detail"]:
            assert params["ids"] == ["5"]
            rows = [dict(vod_id=5, vod_play_url=(
                "第一集$%s#重复$%s#第二集$https://video.example.org/2.m3u8"
                "#错误$javascript:bad#局域网$https://localhost/film.mp4"
                "#不安全$http://video.example.org/3.mp4"
                "$$$泄露$https://video.example.org/4.mp4?k=fixture-query-credential" % (VIDEO, VIDEO)
            ))]
        elif "wd" in params:
            assert params["wd"] == ["蓝海"]
            rows = [dict(vod_id=5, vod_name="蓝海", vod_year=2025), dict(vod_id=6, vod_name="绿林")]
        else:
            rows = []
        return json.dumps({"list": rows}).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    result = configure(wall, BOX, SOURCE)
    result.raise_for_status()
    assert result.json()["count"] == 2 and len(calls) == 3
    response = search(wall)
    assert response.json()["status"] == "found"
    assert [r["url"] for r in response.json()["items"]] == [VIDEO, "https://video.example.org/2.m3u8"]
    assert "第一集" in response.json()["items"][0]["label"]
    for value in (result, response, wall.get(EDIT), wall.get(CONFIG)):
        assert "fixture-query-credential" not in value.text and "box.example.org" not in value.text
    assert len(calls) == 6
    assert wall.get(BASE).json()["items"] == []
    configure(wall).raise_for_status()
    assert search(wall).json()["status"] == "unconfigured"
    assert wall.get(CONFIG).json()["proxy"] == "http://10.1.2.3:7890"


@pytest.mark.parametrize("invalid", [
    "http://site.test/api", "https://127.0.0.1/", "https://localhost/", "https://a.local/",
    "https://user:pass@site.test/", "https://site.test:8443/", "file:///test", "https://site.test/#frag",
])
def test_invalid_source_never_fetched(wall, monkeypatch, invalid):
    async def fetch(url):
        pytest.fail("unexpected outbound connection")
    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    assert configure(wall, invalid).status_code == 422


def test_failed_replacement_preserves_sources_and_distinguishes_offline_from_empty(wall, monkeypatch):
    offline = False

    async def fetch(url):
        if url.startswith(BOX):
            return b'{"list":[{"unrelated":true}]}'
        if offline:
            raise ValueError("fixture-query-credential")
        return b'{"list":[]}' if "ac=list" in url else b""

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    revision = wall.get(EDIT).json()["revision"]
    configure(wall, SOURCE).raise_for_status()
    assert configure(wall, revision=revision).status_code == 409
    saved = wall.get(EDIT).json()
    bad = configure(wall, SOURCE, BOX)
    assert bad.status_code == 422 and "fixture-query-credential" not in bad.text
    assert wall.get(EDIT).json() == saved
    assert search(wall).json()["status"] == "empty"
    offline = True
    assert search(wall).json() == {"status": "error", "items": []}
    assert wall.get(EDIT).json() == saved


def test_parallel_cms_search_keeps_late_quality_and_partial_page_on_timeout(wall, monkeypatch):
    # A serial search cannot pass this barrier within its timeout.
    hosts = set()
    ready, low_quality_done, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def fetch(url):
        host = urlsplit(url).hostname
        params = parse_qs(urlsplit(url).query)
        assert host in {"media.example.org", "high.test", "partial.test", "offline.test"}
        if "wd" not in params and "ids" not in params:
            return b'{"list":[]}'
        if params.get("ac") == ["detail"]:
            assert host == "partial.test" and params["ids"] == ["2"]
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        hosts.add(host)
        if len(hosts) == 4:
            ready.set()
        await ready.wait()
        if host == "offline.test":
            raise TimeoutError
        if host == "high.test":
            await low_quality_done.wait()
            rows = [dict(vod_name="蓝海", vod_play_from="internal-4K", vod_play_url=(
                f"重复${VIDEO}#第1集$https://video.example.org/hi.mp4"
                "#回显$https://video.example.org/private.mp4?k=fixture-query-credential"
            ))]
        elif host == "partial.test":
            rows = [dict(vod_name="蓝海", vod_play_url="第1集$https://video.example.org/medium.webm",
                         vod_remarks="1080p"), dict(vod_name="蓝海", vod_id=2)]
        else:
            rows = [dict(vod_name="蓝海", vod_play_url=f"第1集${VIDEO}", vod_play_from="720P")]
            low_quality_done.set()
        return json.dumps({"list": rows}).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    monkeypatch.setattr(fnos_online, "_SOURCE_SECONDS", 0.25)
    configure(wall, SOURCE, "https://high.test/cms", "https://partial.test/cms",
              "https://offline.test/cms").raise_for_status()
    result = search(wall)
    assert cancelled.is_set()
    assert [item["quality"] for item in result.json()["items"]] == [720, 2160, 1080]
    assert "fixture-query-credential" not in result.text and "internal" not in result.text


def test_quality_uses_only_specific_grade_hints_and_no_source_data(wall, monkeypatch):
    async def fetch(url):
        if "wd=" not in url:
            return b'{"list":[]}'
        return json.dumps({"list": [
            dict(vod_name="蓝海", vod_year=2025, vod_remarks="1080p",
                 vod_play_from="private-hd-4K$$$private-720P$$$unspecified", vod_play_url=(
                     "第1集$https://video.test/a.mp4#第2集 ８Ｋ$https://video.test/b.webm"
                     "#第3集 4K/1080p$https://video.test/c.webm"
                     "$$$第1集$https://video.test/d.mp4#第2集$https://video.test/2560x1440/e.mp4"
                     "$$$第1集$https://video.test/f.mp4"
                 )),
            dict(vod_name="蓝海", vod_year=2025, vod_play_url=(
                "第720集$https://4k.video.test/1080/episode-2025.mp4?token=8k"
                "#第2集$https://video.test/2160%70/e.mp4"
            )),
            dict(vod_name="蓝海", vod_year=2025, vod_resolution=720, vod_play_url=VIDEO),
        ]}).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    configure(wall, SOURCE).raise_for_status()
    response = search(wall)
    assert [item.get("quality") for item in response.json()["items"]] == [
        2160, 4320, None, 720, 1440, 1080, None, 2160, 720]
    assert "private" not in response.text
    assert all(set(item) <= {"url", "relay", "provider", "label", "quality"} for item in response.json()["items"])


@pytest.mark.parametrize("kind,page", [("movie", 20), ("tv", 200)])
def test_long_series_preserves_original_page_and_includes_each_backup_line(wall, monkeypatch, kind, page):
    async def fetch(url):
        if "wd=" not in url:
            return b'{"list":[]}'
        prefix = "b" if url.startswith(BOX) else "a"
        lines = ["#".join(f"第{i}集$https://video.example.org/{prefix}{line}-{i}.mp4" for i in range(1, 201))
                 for line in range(8)]
        return json.dumps({"list": [dict(vod_name="蓝海", vod_play_url="$$$".join(lines))]}).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    configure(wall, SOURCE, BOX).raise_for_status()
    result = wall.post(SEARCH, headers=ACTION, json={"title": "蓝海", "kind": kind}).json()
    items = result["items"]
    assert len(items) == len({item["url"] for item in items}) == page * 4
    assert len({item["provider"] for item in items}) == 16
    assert [item["url"] for item in items[:page]] == [
        f"https://video.example.org/a0-{i}.mp4" for i in range(1, page + 1)]
    assert len({item["provider"] for item in items if item["label"].endswith(f"第{page}集")}) >= 2
    assert all("quality" not in item for item in items)
