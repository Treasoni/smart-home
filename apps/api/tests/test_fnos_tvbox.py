"""Subscription import and playback diagnostics, with no third-party requests."""
import asyncio
import base64
import json
import re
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


def test_http_subscription_saved_and_used_for_search(wall, network):
    seen, _, requests, responses = network
    rev = wall.get(EDIT).json()["revision"]
    address = "http://中文.test:81/目录"
    payload = dict(revision=rev, urls=["“单仓：", "", "# 说明", "多仓:", f"[地址]({address}) # 示例"])
    assert not wall.post(PREVIEW, json=payload).json()["options"]
    payload["allow_http"] = True
    assert wall.post(PREVIEW, json=payload | {"upgrade": True}).status_code == 422
    assert not seen
    responses.extend([
        httpx2.Response(301, headers={"location": "/store/"}),
        {"urls": [{"url": "./child"}]},
        {"sites": [{"api": "./api", "type": 1}]},
        {"list": []},
        {"list": [{"vod_name": "蓝海", "vod_id": 2}]},
        {"list": [{"vod_id": 2, "vod_play_url": f"正片${VIDEO}#旧线$http://video.example.org/x.mp4"}]},
    ])
    result = wall.post(PREVIEW, json=payload).json()
    assert result["reports"] == [{"line": 5, "count": 1, "notes": []}]
    assert "test" not in json.dumps(result["options"])
    assert save(wall, result, [0]).json()["count"] == 1
    items = search(wall).json()["items"]
    assert len(items) == 2 and items[0]["url"] == VIDEO
    assert re.fullmatch(r"/api/cinema/relay/[a-f0-9]{32}\.mp4", items[1]["url"])
    assert "http://" not in str(items)
    host = "中文.test".encode("idna").decode()
    assert seen == [(host, 81)] * 6
    assert [r.url.path for r in requests] == ["/目录", "/store/", "/store/child"] + ["/store/api"] * 3
    assert requests[4].url.params["wd"] == "蓝海" and requests[5].url.params["ids"] == "2"
    for request in requests:
        assert request.url.scheme == "http" and request.url.host == "8.8.8.8" and request.url.port == 81
        assert request.headers["host"] == host + ":81" and request.method == "GET"
        assert "authorization" not in request.headers and "cookie" not in request.headers


def test_http_is_an_explicit_limited_public_read(network):
    seen, answers, requests, responses = network
    origin = "http://box.example.org:80/box"
    for args in ({}, {"tvbox_http": True, "token": "test"}, {"tvbox_http": True, "payload": {}}):
        with pytest.raises(ValueError):
            asyncio.run(fnos_sites.fetch(origin, **args))
    for url in ["http://box.test:8888", "http://box.test:443", "https://box.test:81",
                "http://localhost/", "http://192.168.1.1", "http://box.lan/", "http://name@box.test/",
                "http://box.test:081/", "http://box.test/?token=secret", "http://box.test/ext.jar"]:
        report, = asyncio.run(fnos_tvbox.inspect([url], allow_http=True))
        assert not report.sources and "secret" not in str(report.public())
    assert not seen
    answers.append("192.168.0.1")
    report, = asyncio.run(fnos_tvbox.inspect([origin], allow_http=True))
    assert "DNS" in str(report.public()) and not requests
    answers.pop()
    responses.extend([httpx2.Response(302, headers={"location": "https://box.example.org/site"}),
                      httpx2.Response(302, headers={"location": origin})])
    report, = asyncio.run(fnos_tvbox.inspect([origin], allow_http=True))
    assert "阻止" in str(report.public()) and not report.sources
    assert seen[-2:] == [("box.example.org", 80), ("box.example.org", 443)]
    assert requests[0].headers["host"] == "box.example.org"
    responses.extend([{"sites": [{"api": "http://child.test/vod"}]}, {"list": []}])
    report, = asyncio.run(fnos_tvbox.inspect([BOX], allow_http=True))
    station, = report.sources
    assert station == fnos_tvbox.Source("http://child.test/vod", allow_http=True)
    assert fnos_tvbox.Source.decode(station.encode()) == station
    assert not fnos_tvbox.Source.decode(station.url).allow_http
    with pytest.raises(ValueError):
        asyncio.run(fnos_tvbox._read(station.url))
    assert seen[-1] == ("child.test", 80)
    assert len(requests) == 4


def test_32_inputs_with_pasted_titles_preserve_line_numbers(wall, network):
    urls = ["单仓：", "# 说明", ""] + ["http://box.test/api"] * 26 + ["多仓："] + ["http://box.test/dc"] * 6
    result = inspect(wall, *urls)
    assert [row["line"] for row in result["reports"]] == [*range(4, 30), *range(31, 37)]
    rev = wall.get(EDIT).json()["revision"]
    assert wall.post(PREVIEW, json={"revision": rev, "urls": urls + [BOX]}).status_code == 422
    assert not network[0]


def test_subscription_data_variants_and_opaque_content(network):
    data = {"urls": [{"url": "./child", "name": "站点#1\n备用"}]}
    body = json.dumps(data, ensure_ascii=False).encode()
    assert fnos_tvbox._decode(b"\xff\xd8\xfe**picture\xff\xd9box**" + base64.b64encode(body)) == data
    assert fnos_tvbox._decode(body + b'\r\n<div title="footer">ignore</div>') == data
    assert fnos_tvbox._decode(body.replace(b'"urls"', b'\n  ## name\n"urls"').replace(b'\\n', b'\n')) == data
    for bad in [b"\xff\xd8**bad", b"{}\n{}", b'{} window.location="bad"', b'\xff\xd8\xff\xd9abc**not-data']:
        with pytest.raises(ValueError):
            fnos_tvbox._decode(bad)
    _, _, requests, responses = network
    responses.extend(["<!doctype html><html></html>", httpx2.Response(404), "unknown", "unknown"])
    reports = asyncio.run(fnos_tvbox.inspect([BOX, BOX + "x", "https:/invalid.test/", BOX + "y"]))
    assert "网页" in str(reports[0].notes)
    assert "404" in str(reports[1].notes)
    assert "缺少斜杠" in str(reports[2].notes)
    assert "无法识别配置" in str(reports[3].notes) and len(requests) == 4


def test_https_subscription_with_http_channels_requires_saved_opt_in(wall, monkeypatch):
    async def fetch(url):
        assert url == BOX
        return "#EXTM3U\n#EXTINF:-1,蓝海\nhttp://中文.test:81/高清.m3u8\n".encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    preview = inspect(wall, BOX)
    assert not preview["options"] and "频道使用 HTTP" in str(preview)
    rev = wall.get(EDIT).json()["revision"]
    preview = wall.post(PREVIEW, json=dict(revision=rev, urls=[BOX], allow_http=True)).json()
    assert save(wall, preview, [0]).json()["count"] == 1
    result = search(wall).json()
    assert result["status"] == "found" and "http:" not in str(result)
    assert re.fullmatch(r"/api/cinema/relay/[0-9a-f]{32}\.m3u8", result["items"][0]["url"])


def test_standard_cms_relative_formats_and_http_results(wall, monkeypatch):
    async def fetch(url):
        if "ac=list" not in url:
            return b"<html>Landing page</html>"
        if "wd=" not in url:
            return b'{"list":[]}'
        links = ["./sample.mkv", "/media/movie.m4v", "https://video.test/a.mov", "http://media.test/b.ts",
                 "javascript:bad", "//other.test/deny.mp4", "//127.0.0.1/f.mp4", "//abc.test@bad.test/x.mp4"]
        return json.dumps({"list": [{"vod_name": "蓝海", "vod_play_url": "#".join(links)}]}).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    rev = wall.get(EDIT).json()["revision"]
    preview = wall.post(PREVIEW, json=dict(revision=rev, urls=["https://src.test/api.php/provide/vod/"],
                                         allow_http=True)).json()
    assert save(wall, preview, [0]).json()["count"] == 1
    result = search(wall).json()["items"]
    assert [r["url"] for r in result[:3]] == [
        "https://src.test/api.php/provide/vod/sample.mkv", "https://src.test/media/movie.m4v", "https://video.test/a.mov",
    ]
    assert len(result) == 4 and re.fullmatch(r"/api/cinema/relay/[0-9a-f]{32}\.ts", result[3]["url"])


def test_invalid_controls_never_become_public_after_join(monkeypatch):
    async def fetch(url):
        assert url == BOX
        return json.dumps({"sites": [{"api": "./child\n/one"}, {"api": "./bad\tvalue"}]}).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    report, = asyncio.run(fnos_tvbox.inspect([BOX]))
    assert not report.sources and report.visited == {BOX}


def doh(host, *ips):
    return {"Status": 0, "Question": [{"name": host + ".", "type": 1}], "Answer": [
        {"name": host + ".", "type": 5, "data": "alias.test.", "TTL": 1},
        *[{"name": "alias.test.", "type": 1, "TTL": 60, "data": ip} for ip in ips],
    ]}


def test_virtual_dns_opt_in_follows_preview_to_saved_search_and_relay(wall, network, monkeypatch):
    _, answers, requests, responses = network
    monkeypatch.setattr(fnos_sites, "_dns_cache", {})
    answers[:] = ["198.18.1.5", "198.19.1.6", "2001:2::3a"]
    url = "https://example.test/list?key=never-in-dns"
    assert "代理虚拟地址" in str(inspect(wall, url)) and not requests
    rev = wall.get(EDIT).json()["revision"]
    responses.extend([
        doh("example.test", "8.8.4.4"), {"list": []},
        {"list": [{"vod_name": "蓝海", "vod_play_url": "https://cdn.test/a.m3u8"}]},
        doh("cdn.test", "8.8.4.4"), "#EXTM3U\n#EXTINF:2,\n/clip.ts\n#EXT-X-ENDLIST\n",
    ])
    preview = wall.post(PREVIEW, json=dict(revision=rev, urls=[url], public_dns=True)).json()
    assert save(wall, preview, [0]).json()["count"] == 1
    line, = search(wall).json()["items"]
    playlist = wall.get(line["relay"])
    assert playlist.status_code == 200 and "/api/cinema/relay/" in playlist.text
    assert [r.url.host for r in requests] == ["1.1.1.1", "8.8.4.4", "8.8.4.4", "1.1.1.1", "8.8.4.4"]
    for request in (requests[0], requests[3]):
        assert request.url.scheme == "https" and set(request.url.params) == {"type", "name"}
        assert "cookie" not in request.headers and "authorization" not in request.headers
        assert "never-in-dns" not in str(request.url)
    # No opt-in for a different source even when the hostname is cached.
    assert not asyncio.run(fnos_tvbox.inspect([url]))[0].sources
    answers[:] = ["198.18.0.1", "127.0.0.1"]
    assert not asyncio.run(fnos_tvbox.inspect([url], public_dns=True))[0].sources
    assert len(requests) == 5


def test_non_public_dns_error_explains_safe_recovery(monkeypatch):
    async def blocked(*_args, **_kwargs):
        raise fnos_sites.NonPublicHost("blocked")

    monkeypatch.setattr(fnos_sites, "fetch", blocked)
    report, = asyncio.run(fnos_tvbox.inspect(["https://example.test/tvbox.json"]))
    assert report.public()["notes"] == ["域名解析到非公网地址，出于安全原因已拦截。请检查部署机或容器 DNS；备用 DNS 仅适用于代理虚拟地址"]


@pytest.mark.parametrize("reply", [
    doh("unrelated.test", "8.8.8.8"), doh("box.test", "8.8.8.8", "192.168.1.10"),
    doh("box.test", "127.0.0.1"), doh("box.test", "198.18.0.2"), {"Status": 2}, {"Answer": None},
    httpx2.Response(302, headers={"location": "https://ignored.test"}),
])
def test_backup_dns_rejects_mixed_private_or_invalid_results(network, monkeypatch, reply):
    monkeypatch.setattr(fnos_sites, "_dns_cache", {})
    _, answers, requests, responses = network
    answers[:] = ["198.18.0.1"]
    responses.append(reply)
    report, = asyncio.run(fnos_tvbox.inspect(["https://box.test/"], public_dns=True))
    assert not report.sources and len(requests) == 1 and requests[0].url.host == "1.1.1.1"


def test_reinspect_can_explicitly_replace_permissions_without_losing_slots(wall, network):
    network[3].extend([{"list": []}] * 6)
    assert configure(wall, *[BOX + str(i) for i in range(4)]).json()["count"] == 4
    before = wall.get(EDIT).json()
    payload = dict(revision=before["revision"], urls=[BOX + "2"], public_dns=True, allow_http=True)
    result = wall.post(PREVIEW, json=payload).json()
    assert result["options"][0]["replace"] == 2
    assert wall.get(EDIT).json() == before
    changed = save(wall, result, [0], [0, 1, 2, 3]).json()
    assert changed["count"] == 4
    assert changed["modes"] == [{"http": i == 2, "dns": i == 2} for i in range(4)]
    assert save(wall, inspect(wall, BOX + "2"), [0]).json()["modes"] == before["modes"]


def test_legacy_chinese_plain_store_and_media_hosts(wall, monkeypatch):
    async def fetch(url):
        if url == BOX:
            return "子仓,https://例子.test/sub.txt".encode("gb18030")
        if url.endswith("/sub.txt"):
            return b'{"urls":[{"url":"feed.json"}]}'
        assert "/feed.json" in url
        return json.dumps({"list": [{"vod_name": "蓝海", "vod_play_url": "首集$https://视频.test/蓝海.mp4"}]}).encode()

    monkeypatch.setattr(fnos_sites, "fetch", fetch)
    assert configure(wall, BOX).json()["count"] == 1
    result, = search(wall).json()["items"]
    assert result["url"] == "https://" + "视频.test".encode("idna").decode() + "/蓝海.mp4"
