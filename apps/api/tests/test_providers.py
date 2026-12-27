import asyncio
import json

import httpx2 as httpx
import pytest

from app import providers
from app.media_types import Selection


FILM = Selection(kind="movie", tmdb_id=7, title="冰川", original="Glacier", year="2025")
CMS = "https://cms.test/api.php/provide/vod/?key=private-key"
PANSOU = "https://index.test/pansou/"
MP4 = "https://media.test/film.mp4?signature=token"
HLS = "https://media.test/film.m3u8"
SHARE = "https://115.com/s/example?password=abcd"


@pytest.fixture
def upstream(monkeypatch):
    for key in ("TVBOX_API_URL", "PANSOU_URL", "PANSOU_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    requests = []
    replies = []

    def respond(request):
        requests.append(request)
        result = replies.pop(0)
        if isinstance(result, Exception):
            raise result
        return result if isinstance(result, httpx.Response) else httpx.Response(200, json=result)

    original = httpx.AsyncClient

    def client(**kwargs):
        assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
        assert kwargs["timeout"].read <= 5 and kwargs["timeout"].connect <= 2
        return original(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(providers.httpx, "AsyncClient", client)
    return requests, replies


def test_no_service_configured_never_sends_titles(upstream):
    requests, _ = upstream
    for search in (providers.search_online, providers.search_drives):
        assert asyncio.run(search(FILM)).status == "unconfigured"
    assert requests == []


def test_cms_search_then_batch_details_only_for_matching_ids(monkeypatch, upstream):
    monkeypatch.setenv("TVBOX_API_URL", CMS)
    monkeypatch.setenv("PANSOU_TOKEN", "private-token")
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
    result = asyncio.run(providers.search_online(FILM))
    assert result.status == "found"
    assert [item.url for item in result.items] == [HLS, MP4, "https://media.test/old.mp4"]
    assert result.items[0].label == "Glacier (2025) · 高清"
    assert "private-key" not in result.model_dump_json()
    assert [dict(req.url.params) for req in requests] == [
        {"key": "private-key", "ac": "list", "wd": FILM.title},
        {"key": "private-key", "ac": "detail", "ids": "1,2"},
    ]
    assert all(r.method == "GET" and r.url.host == "cms.test" for r in requests)
    assert all("authorization" not in r.headers for r in requests)


def test_cms_multiple_sources_isolate_outage_and_preserve_episode_order(monkeypatch, upstream):
    monkeypatch.setenv("TVBOX_API_URL", f"{CMS},http://cms-2.test/vod\n{CMS}")
    requests, replies = upstream
    replies.extend([
        httpx.ReadTimeout("private-key"),
        {"list": [{"vod_name": "冰川 第一季", "vod_play_url": f"第1集${MP4}#第2集${HLS}"}]},
    ])
    show = FILM.model_copy(update={"kind": "tv"})
    result = asyncio.run(providers.search_online(show))
    assert result.status == "found" and [choice.url for choice in result.items] == [MP4, HLS]
    assert [req.url.host for req in requests] == ["cms.test", "cms-2.test"]
    assert result.items[1].label.endswith("第2集")
    assert "private-key" not in result.model_dump_json()


def test_cms_no_scripts_pages_or_nonpublic_video_targets(monkeypatch, upstream):
    monkeypatch.setenv("TVBOX_API_URL", CMS)
    requests, replies = upstream
    bad = [
        "javascript:alert(1)", "ftp://media.test/file.mp4", "//media.test/file.mp4",
        "https://host.test/watch?next=.m3u8", "https://person@host.test/file.mp4",
        "https://host.test:oops/file.mp4", "https://host.test/file.mp4\nmalformed.mp4",
        "http://localhost/file.mp4", "http://[::1]/file.mp4", "http://127.1/file.mp4",
        "http://10.0.0.1/file.mp4", "http://[oops/file.mp4", "https://media.test/watch.html",
    ]
    replies.append({"list": [False, {}, {"vod_name": "冰川", "vod_play_url": "#".join(bad)}]})
    assert asyncio.run(providers.search_online(FILM)).status == "empty"
    assert len(requests) == 1


@pytest.mark.parametrize("wrapped", [True, False])
def test_pansou_grouped_shares_115_auth_and_rank(monkeypatch, upstream, wrapped):
    monkeypatch.setenv("PANSOU_URL", PANSOU)
    if wrapped:
        monkeypatch.setenv("PANSOU_TOKEN", "private-token")
    requests, replies = upstream
    groups = {
        "quark": [{"note": "冰川 1991", "url": "https://pan.quark.cn/s/old"}],
        "115": [{"url": SHARE, "note": "冰川"}, {"url": SHARE, "note": "冰川 (2025)", "password": "abcd"}],
        "baidu": [{"url": "https://pan.baidu.com/s/share-1?pwd=6543", "note": "Glacier"}],
        "aliyun": [{"url": "https://www.alipan.com/s/example", "note": "冰川", "password": "<bad>"}],
    }
    data = {"total": 5, "merged_by_type": groups}
    replies.append({"code": 0, "data": data} if wrapped else data)
    result = asyncio.run(providers.search_drives(FILM))
    assert result.status == "found"
    assert [i.provider for i in result.items] == ["115 网盘", "百度网盘", "阿里云盘", "夸克网盘"]
    assert result.items[0].code == "abcd" and result.items[0].url == SHARE
    assert result.items[2].code == "" and "private-token" not in result.model_dump_json()
    request, = requests
    assert request.method == "POST" and str(request.url) == PANSOU + "api/search"
    assert request.headers.get("authorization") == ("Bearer private-token" if wrapped else None)
    assert json.loads(request.content) == {
        "kw": FILM.title, "res": "merge", "cloud_types": ["baidu", "quark", "aliyun", "115"],
    }


def test_share_link_host_and_path_must_match_provider(monkeypatch, upstream):
    monkeypatch.setenv("PANSOU_URL", PANSOU)
    requests, replies = upstream
    bad = [
        "http://115.com/s/test", "https://115.com.evil.test/s/test",
        "https://115.com@evil.test/s/test", "https://evil.test\\@115.com/s/test",
        "https://115.com:8443/s/test", "https://115.com/redirect?url=/s/test",
        "https://115.com/s/../redirect", "https://115.com/s/%2e%2e", "javascript:alert(1)",
        "https://115.com/s/ab\ncd", "https://pan.baidu.com/s/example", None, {},
    ]
    replies.append({"merged_by_type": {
        "115": [{"url": url} for url in bad], "fake": [{"url": SHARE}], "baidu": 123,
    }})
    assert asyncio.run(providers.search_drives(FILM)).status == "empty"
    assert len(requests) == 1


@pytest.mark.parametrize("failure", ["redirect", "oversize", "broken", "timed-out", "invalid", "denied"])
def test_upstream_errors_are_bounded_and_redacted(monkeypatch, upstream, failure):
    monkeypatch.setenv("TVBOX_API_URL", CMS)
    monkeypatch.setenv("PANSOU_URL", PANSOU)
    requests, replies = upstream
    for search in (providers.search_online, providers.search_drives):
        replies.append({
            "redirect": httpx.Response(302, headers={"location": "https://unexpected.test"}),
            "oversize": httpx.Response(200, content=b'{"list":[],"merged_by_type":{}}' + b" " * providers.MAX_BYTES),
            "broken": httpx.Response(200, text="private-key"),
            "timed-out": httpx.ReadTimeout("private-key"),
            "invalid": {"data": "bad", "list": 4},
            "denied": {"code": 403, "data": {"total": 0}, "list": [], "msg": "private-key"},
        }[failure])
        result = asyncio.run(search(FILM))
        assert result.model_dump() == {"status": "error", "items": []}
    assert len(requests) == 2


def test_pansou_zero_total_can_omit_groups(monkeypatch, upstream):
    monkeypatch.setenv("PANSOU_URL", PANSOU)
    _, replies = upstream
    replies.append({"code": 0, "data": {"total": 0}})
    assert asyncio.run(providers.search_drives(FILM)).status == "empty"


def test_trusted_cms_local_media_requires_same_origin_and_no_echoed_credentials(monkeypatch, upstream):
    monkeypatch.setenv("TVBOX_API_URL", "http://192.168.0.10:8000/vod?api_key=private-key")
    requests, replies = upstream
    clip = "http://192.168.0.10:8000/clips/film.webm"
    urls = [
        clip, "https://192.168.0.10:8000/clip.mp4", "http://192.168.0.10:8001/clip.mp4",
        "http://192.168.0.11:8000/clip.mp4", clip + "?auth=private%2Dkey",
        "https://media.test/private-key/film.mp4", "private-key$https://media.test/preview.mp4",
    ]
    replies.append({"list": [{"vod_name": "冰川", "vod_play_url": "#".join(urls)}]})
    result = asyncio.run(providers.search_online(FILM))
    assert [item.url for item in result.items] == [clip]
    assert "private-key" not in result.model_dump_json()
    assert len(requests) == 1


def test_drive_credentials_echoed_by_service_are_never_exposed(monkeypatch, upstream):
    monkeypatch.setenv("PANSOU_URL", PANSOU)
    monkeypatch.setenv("PANSOU_TOKEN", "private-token")
    _, replies = upstream
    replies.append({"merged_by_type": {
        "115": [{"url": SHARE, "note": "冰川 private-token"}],
        "quark": [{"url": "https://pan.quark.cn/s/test?auth=private-token"}],
    }})
    assert asyncio.run(providers.search_drives(FILM)).status == "empty"


def test_many_shares_do_not_hide_other_drives_or_duplicate_tracking_links(monkeypatch, upstream):
    monkeypatch.setenv("PANSOU_URL", PANSOU)
    _, replies = upstream
    replies.append({"merged_by_type": {
        "baidu": [{"url": f"https://pan.baidu.com/s/example{i}", "note": "冰川"} for i in range(80)],
        "115": [{"url": SHARE + "&tracking=first", "note": "冰川"},
                {"url": SHARE, "note": "冰川 2025", "password": "abcd"}],
    }})
    result = asyncio.run(providers.search_drives(FILM))
    assert len(result.items) == 9
    assert result.items[0].url == SHARE and result.items[0].code == "abcd"
