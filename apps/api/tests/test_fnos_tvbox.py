"""Subscription import and playback diagnostics, with no third-party requests."""
import asyncio
import base64
import json
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

from app import fnos_online, fnos_sites, fnos_tvbox
from test_fnos_jobs import home
from test_fnos_online import ACTION, BOX, EDIT, SEARCH, SOURCE, VIDEO, configure, search
from test_fnos_quality import wall
from test_fnos_sites import network

PREVIEW = EDIT + "/preview"


def inspect(client, *lines, upgrade=False):
    revision = client.get(EDIT).json()["revision"]
    response = client.post(PREVIEW, json=dict(revision=revision, urls=lines, upgrade=upgrade))
    response.raise_for_status()
    return response.json()


def save(client, preview, selected, keep=None):
    revision = client.get(EDIT).json()["revision"]
    return client.post(EDIT, json=dict(revision=revision, enabled=True, urls=[], ticket=preview["ticket"],
                                       keep=keep, selected=selected))


def test_paste_many_with_annotations_partial_success_and_explicit_selection(wall, monkeypatch):
    calls = []

    async def fetch(url):
        calls.append(url)
        if url == BOX:
            return (b'{"urls":[{"url":"./A.json"}, {"url":"./B.json"},'
                    b'{"url":"./tv.json"}, {"url":"http://ignored.test/rss"}]}')
        if url.endswith("A.json"):
            return b'{"sites":[{"type":3,"api":"csp_unknown","ext":"https://ignore.test/run.jar"}]}'
        if url.endswith("B.json"):
            return '''{"spider":"https://ignore.test/run.jar", // ignored
                "sites":[{"type":3,"key":测试V2,"api":"csp_app"},
                {"type":1,"api":"./one"},{"type":1,"api":"./two"}, /* comment */
                {"type":1,"api":"./three"},{"type":1,"api":"./four"},
                {"type":1,"api":"./five?key=private-credential"},],
                "name":"https://ignore.test/**/a//b",}'''.encode()
        if urlsplit(url).path == "/five":
            assert parse_qs(urlsplit(url).query)["key"] == ["private-credential"]
            return b'{"list":[]}'
        if url.startswith("https://xn--"):
            return b'{"list":[]}'
        if url.startswith(SOURCE):
            return b'{"list":[]}'
        assert urlsplit(url).path in {"/one", "/two", "/three", "/four"}
        raise ValueError

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    configure(wall, SOURCE).raise_for_status()
    old = wall.get(EDIT).json()
    preview = inspect(wall, "", "示例订阅：" + BOX + "\t# 附注", "https:/invalid.test/",
                      "https://中文.test/cms # 第二站", "http://ignored.test/list", SOURCE)
    assert wall.get(EDIT).json() == old
    assert [(item["line"], item["count"]) for item in preview["reports"]] == [
        (2, 1), (3, 0), (4, 1), (5, 0), (6, 1)]
    assert [item["line"] for item in preview["options"]] == [2, 4]
    assert "插件" in str(preview) and "HTTP" in str(preview) and "地址" in str(preview)
    assert "credential" not in str(preview) and ".test" not in str(preview)
    assert not any("ignore" in url for url in calls)
    assert calls.count(BOX) == 1
    calls.clear()
    assert save(wall, preview, [-1]).status_code == 422
    assert save(wall, preview, [1, 1]).status_code == 422
    assert save(wall, preview, [0], [42]).status_code == 422
    assert save(wall, preview, []).status_code == 422
    assert save(wall, preview, [0, 1]).json()["count"] == 3
    assert save(wall, preview, [1]).status_code == 422
    assert not calls  # saving does not re-resolve the subscription
    assert search(wall).json() == {"status": "empty", "items": []}
    assert any(url.startswith(SOURCE) for url in calls)


def test_capacity_is_explicit_and_failed_import_does_not_remove_stations(wall, monkeypatch):
    async def fetch(url):
        if url == BOX:
            return b'{"sites":[{"type":3,"api":"https://ignored.test/plug.js"}]}'
        return b'{"list":[]}'

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    configure(wall, *[SOURCE + str(i) for i in range(4)]).raise_for_status()
    old = wall.get(EDIT).json()
    failed = inspect(wall, BOX)
    assert failed["options"] == [] and not failed["ticket"]
    preview = inspect(wall, SOURCE)
    assert save(wall, preview, [0]).status_code == 422
    assert wall.get(EDIT).json() == old
    assert save(wall, preview, [0], [1, 2, 3]).json()["count"] == 4
    assert inspect(wall, SOURCE)["options"] == []
    assert len(inspect(wall, SOURCE + "0")["options"]) == 1
    assert len(inspect(wall, SOURCE + "1")["options"]) == 0


def test_legacy_import_keeps_available_sites_when_other_urls_fail(wall, monkeypatch):
    async def fetch(url):
        if url.startswith(BOX):
            raise TimeoutError
        return b'{"list":[]}'

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    assert configure(wall, BOX, SOURCE).json()["count"] == 1
    assert configure(wall, SOURCE + "new", BOX).json()["count"] == 2
    assert configure(wall, BOX).status_code == 422
    assert wall.get(EDIT).json()["count"] == 2


def test_mixed_subscription_can_time_out_without_losing_good_result(wall, monkeypatch):
    async def fetch(url):
        if url == BOX:
            return b'{"sites":[{"api":"./wait"},{"api":"./ok"}]}'
        if "wait" in url:
            await asyncio.Event().wait()
        return b'{"list":[]}'

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    monkeypatch.setattr(fnos_tvbox, "_IMPORT_SECONDS", 0.1)
    result = inspect(wall, BOX)
    assert "超时" in str(result) and len(result["options"]) == 1
    monkeypatch.setattr(fnos_online, "_PREVIEW_TTL", -1)
    expired = inspect(wall, BOX)
    assert save(wall, expired, [0]).status_code == 422
    assert save(wall, result, [0]).json()["count"] == 1


def test_trusted_data_adapter_for_wrapped_cms_and_t4_opaque_content_ids(wall, monkeypatch):
    async def fetch(url):
        if url == BOX:
            sites = [
                {"type": 3, "api": "csp_mac", "ext": {"api": "https://movie.test/api.php/provide/vod/"}},
                {"type": 3, "api": "csp_other", "ext": "https://ignored.test/rule.js"},
                {"type": 4, "api": "https://series.test/vod"},
            ]
            return b"prefix**" + base64.b64encode(json.dumps({"sites": sites}).encode())
        args = parse_qs(urlsplit(url).query)
        assert urlsplit(url).hostname in ("movie.test", "series.test")
        if "ids" in args:
            assert args["ids"] == ["vod:123"] and args["ac"] == ["detail"]
            return json.dumps({"list": [{"vod_id": "vod:123", "vod_play_url": "第1集$" + VIDEO}]}).encode()
        if "wd" not in args:
            return b'{"list":[]}'
        if url.startswith("https://movie.test"):
            assert args["ac"] == ["list"]
            return json.dumps({"list": [{"vod_name": "蓝海", "vod_play_url": VIDEO + "?a=1"}]}).encode()
        assert "ac" not in args
        return json.dumps({"list": [{"vod_name": "蓝海", "vod_id": "vod:123"}]}).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    assert configure(wall, BOX).json()["count"] == 2
    assert {item["url"] for item in search(wall).json()["items"]} == {VIDEO, VIDEO + "?a=1"}


def test_cms_xml_search_and_details_no_declarations(wall, monkeypatch):
    async def fetch(url):
        if url == BOX:
            return b'{"sites":[{"type":0,"api":"./xml"}]}'
        if "ac=videolist" in url:
            assert "ids=1" in url
            details = f'<dl><dd flag="hd"><![CDATA[1${VIDEO}]]></dd></dl>'
        else:
            details = ""
        return f'<rss><list><video><id>1</id><name>蓝海</name>{details}</video></list></rss>'.encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    assert configure(wall, BOX).json()["count"] == 1
    assert search(wall).json()["items"][0]["url"] == VIDEO
    with pytest.raises(ValueError):
        fnos_tvbox._decode(b'<!DOCTYPE rss [<!ENTITY data "no">]><rss><list/></rss>')


@pytest.mark.parametrize("payload", [
    "#EXTM3U\n#EXTINF:-1 tvg-id=\"a\",蓝海\n" + VIDEO,
    "风景,#genre#\n蓝海," + VIDEO,
    json.dumps({"lives": [{"channels": [{"name": "蓝海", "urls": [VIDEO]}]}]}),
])
def test_channel_playlists_are_searched_locally_without_requesting_videos(wall, monkeypatch, payload):
    async def fetch(url):
        assert url == BOX
        return payload.encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    assert configure(wall, BOX).json()["count"] == 1
    assert search(wall).json()["items"][0]["url"] == VIDEO
    listing = wall.post(SEARCH, headers=ACTION, json={"title": "直播"})
    assert listing.json()["items"][0]["label"] == "蓝海 · 直播"
    assert wall.post(SEARCH, headers=ACTION, json={"title": "电影"}).json()["status"] == "empty"


def test_no_match_incompatible_and_partial_connection_are_not_confused(wall, monkeypatch):
    async def fetch(url):
        if "wd=" in url:
            if url.startswith(BOX):
                raise TimeoutError
            return json.dumps({"list": [{"vod_name": "蓝海", "vod_play_url": "第1集$https://bad.test/play"}]}).encode()
        return b'{"list":[]}'

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    configure(wall, SOURCE).raise_for_status()
    assert search(wall).json() == {"status": "incompatible", "items": []}
    assert wall.post(SEARCH, headers=ACTION, json={"title": "电影"}).json()["status"] == "empty"
    configure(wall, BOX).raise_for_status()
    assert wall.post(SEARCH, headers=ACTION, json={"title": "电影"}).json()["status"] == "partial"


def test_https_opt_in_and_revalidated_redirects(network):
    _, _, requests, replies = network
    replies.extend([httpx2.Response(302, headers={"location": "https://new.test/box/list"}),
                    {"sites": [{"api": "./x"}]}, {"list": []}])
    origin = "http://old.test/"
    assert not asyncio.run(fnos_tvbox.inspect([origin]))[0].sources
    assert not requests
    reports = asyncio.run(fnos_tvbox.inspect([origin], upgrade=True))
    assert reports[0].sources == [fnos_tvbox.Source("https://new.test/box/x")]
    assert len(requests) == 3 and all(r.url.scheme == "https" for r in requests)
    assert requests[-1].headers["host"] == "new.test" and requests[-1].url.path == "/box/x"
    for location in ["http://new.test", "https://127.0.0.1/", "https://bad.test/plugin.js", "//new.test/x"]:
        replies.append(httpx2.Response(302, headers={"location": location}))
        assert not asyncio.run(fnos_tvbox.inspect([BOX]))[0].sources
    assert len(requests) == 7


def test_check_budget_and_private_sources(monkeypatch):
    calls = []

    async def fetch(url):
        calls.append(url)
        if url == BOX:
            return json.dumps({"sites": [{"api": "./" + str(i)} for i in range(200)]}).encode()
        return b'{"list":[]}'

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    reports = asyncio.run(fnos_tvbox.inspect([BOX, "https://中文.test@127.0.0.1/", "https://a.lan/", "https://x.test/app.jar"]))
    assert len(calls) <= fnos_tvbox._MAX_PER_SOURCE
    assert "上限" in str(reports[0].notes)
    assert all(not row.sources for row in reports[1:])


def test_blocked_dns_is_diagnosed_and_never_contacted(network):
    seen, answers, requests, _ = network
    answers[:] = ["192.168.10.31"]
    reports = asyncio.run(fnos_tvbox.inspect([BOX]))
    assert "DNS" in str(reports[0].public())
    assert seen == [("box.example.org", 443)] and not requests


def test_declarative_mac_and_app_plugin_adapters_only_use_builtin_requests(wall, monkeypatch):
    async def fetch(url):
        if url == BOX:
            return json.dumps({"spider": "https://invalid.test/loader.jar", "sites": [
                {"type": 3, "api": "csp_MacCMS", "ext": {"site": ["https://box.test/"]}},
                {"type": 3, "api": "csp_AppYsV2", "ext": "https://app.test/api.php/app/"},
            ]}).encode()
        path = urlsplit(url).path
        params = parse_qs(urlsplit(url).query)
        if path == "/api.php/provide/vod/":
            return b'{"list":[]}'
        if path == "/api.php/app/nav":
            return b'{"list":[{"type_id":2}]}'
        if path == "/api.php/app/search":
            assert params == {"text": ["蓝海"], "pg": ["1"]}
            return json.dumps({"list": [{"vod_name": "蓝海", "vod_id": i} for i in range(1, 12)]}).encode()
        assert path == "/api.php/app/video_detail" and params["id"][0] in ("1", "2", "3")
        if params["id"] != ["1"]:
            raise TimeoutError
        return json.dumps({"data": {"vod_id": "1", "vod_play_list": [
            {"urls": [{"name": "第1集", "url": VIDEO}, {"name": "未知", "url": "https://localhost/x.mp4"}]},
        ]}}).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    assert configure(wall, BOX).json()["count"] == 2
    items = search(wall).json()["items"]
    assert len(items) == 1 and items[0]["url"] == VIDEO and items[0]["label"] == "蓝海 · 第1集"

def test_subscription_query_never_reaches_child_search_or_viewer(wall, monkeypatch):
    source = BOX + "?token=secret-outer"

    async def fetch(url):
        if url == source:
            return b'// leading comment\n{"sites":[{"api":"./child"}]}'
        assert "secret-outer" not in url
        if "wd=" not in url:
            return b'{"list":[]}'
        return json.dumps({"list": [
            {"vod_name": "蓝海", "vod_play_url": VIDEO + "?leak=secret%2Douter"},
            {"vod_name": "蓝海 secret-outer", "vod_play_url": VIDEO},
        ]}).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    result = inspect(wall, source)
    assert "secret-outer" not in str(result)
    assert save(wall, result, [0]).json()["count"] == 1
    assert search(wall).json() == {"status": "incompatible", "items": []}
