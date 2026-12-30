import asyncio
import json

import httpx2 as httpx
import pytest

from app import fnos_sites, fnos_tvbox, providers
from app.media_types import Selection


FILM = Selection(kind="movie", tmdb_id=7, title="冰川", original="Glacier", year="2025")
CMS = "https://cms.test/api.php/provide/vod/?key=private-key"
MP4 = "https://media.test/film.mp4?signature=token"
HLS = "https://media.test/film.m3u8"


@pytest.fixture
def upstream(monkeypatch):
    requests, replies = [], []

    async def fetch(url):
        requests.append(httpx.URL(url))
        result = replies.pop(0)
        if isinstance(result, Exception):
            raise result
        return json.dumps(result).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    return requests, replies


def cms_matches(selection, address=CMS):
    matches, _ = asyncio.run(fnos_tvbox.search(fnos_tvbox.Source(address), selection, 1, timeout=7))
    return matches


def search(selection, address=CMS):
    matches = cms_matches(selection, address)
    assert matches is not None
    return providers._result(matches, len(matches))


def test_cms_search_then_batch_details_only_for_matching_ids(upstream):
    requests, replies = upstream
    replies.extend([
        {"code": 1, "list": [
            {"vod_id": 8, "vod_name": "别的电影"}, {"vod_id": "9,10", "vod_name": "冰川"},
            {"vod_id": 1, "vod_name": "冰川"}, {"vod_id": 2, "vod_name": "Glacier"},
        ]},
        {"code": 1, "list": [
            {"vod_id": 8, "vod_name": "冰川", "vod_play_url": "https://media.test/wrong.mp4"},
            {"vod_id": "1", "vod_year": "1991", "vod_play_url": "旧版$https://media.test/old.mp4"},
            {"vod_id": 2, "vod_year": 2025, "vod_play_url": f"高清${HLS}#预告${MP4}$$$重复${HLS}"},
        ]},
    ])
    result = search(FILM)
    assert result.status == "found"
    assert [item.url for item in result.items] == [HLS, MP4, "https://media.test/old.mp4"]
    assert result.items[0].label == "Glacier (2025) · 高清"
    assert "private-key" not in result.model_dump_json()
    assert [dict(req.params) for req in requests] == [
        {"key": "private-key", "ac": "list", "wd": FILM.title},
        {"key": "private-key", "ac": "detail", "ids": "1,2"},
    ]
    assert all(r.host == "cms.test" for r in requests)


def test_cms_multiple_sources_isolate_outage_and_preserve_episode_order(upstream):
    requests, replies = upstream
    replies.extend([
        httpx.ReadTimeout("private-key"),
        {"list": [{"vod_name": "冰川 第一季", "vod_play_url": f"第1集${MP4}#第2集${HLS}"}]},
    ])
    show = FILM.model_copy(update={"kind": "tv"})
    assert cms_matches(show) is None
    result = search(show, "http://cms-2.test/vod")
    assert result.status == "found" and [choice.url for choice in result.items] == [MP4, HLS]
    assert [req.host for req in requests] == ["cms.test", "cms-2.test"]
    assert result.items[1].label.endswith("第2集")
    assert "private-key" not in result.model_dump_json()


def test_cms_no_scripts_pages_or_nonpublic_video_targets(upstream):
    requests, replies = upstream
    bad = [
        "javascript:alert(1)", "ftp://media.test/file.mp4", "//media.test/file.mp4",
        "https://host.test/watch?next=.m3u8", "https://person@host.test/file.mp4",
        "https://host.test:oops/file.mp4", "https://host.test/file.mp4\nmalformed.mp4",
        "http://localhost/file.mp4", "http://[::1]/file.mp4", "http://127.1/file.mp4",
        "http://10.0.0.1/file.mp4", "http://[oops/file.mp4", "https://media.test/watch.html",
    ]
    replies.append({"list": [False, {}, {"vod_name": "冰川", "vod_play_url": "#".join(bad)}]})
    assert search(FILM).status == "empty"
    assert len(requests) == 1


def test_trusted_cms_local_media_requires_same_origin_and_no_echoed_credentials(upstream):
    local = "http://192.168.0.10:8000/vod?api_key=private-key"
    requests, replies = upstream
    clip = "http://192.168.0.10:8000/clips/film.webm"
    urls = [
        clip, "https://192.168.0.10:8000/clip.mp4", "http://192.168.0.10:8001/clip.mp4",
        "http://192.168.0.11:8000/clip.mp4", clip + "?auth=private%2Dkey",
        "https://media.test/private-key/film.mp4", "private-key$https://media.test/preview.mp4",
    ]
    replies.append({"list": [{"vod_name": "冰川", "vod_play_url": "#".join(urls)}]})
    result = search(FILM, local)
    assert [item.url for item in result.items] == [clip]
    assert "private-key" not in result.model_dump_json()
    assert len(requests) == 1


def test_share_link_host_and_path_must_match_provider():
    bad = [
        "http://115.com/s/test", "https://115.com.evil.test/s/test",
        "https://115.com@evil.test/s/test", "https://evil.test\\@115.com/s/test",
        "https://115.com:8443/s/test", "https://115.com/redirect?url=/s/test",
        "https://115.com/s/../redirect", "https://115.com/s/%2e%2e", "javascript:alert(1)",
        "https://115.com/s/ab\ncd", "https://pan.baidu.com/s/example", None, {},
    ]
    assert not any(providers.share_link(providers._text(url), "115") for url in bad)


@pytest.mark.parametrize("failure", [httpx.ReadTimeout("private-key"), {"list": 4},
                                     {"code": 403, "list": [], "msg": "private-key"}])
def test_failed_search_returns_no_candidates(upstream, failure):
    requests, replies = upstream
    replies.append(failure)
    assert cms_matches(FILM) is None
    assert len(requests) == 1
