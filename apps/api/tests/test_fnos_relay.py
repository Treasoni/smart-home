"""The real wall and relay, with offline, address-pinned mock media origins."""
import asyncio
import re

import httpx2 as httpx
from fastapi.testclient import TestClient

from app import fnos_relay, native
from app.fnos_main import app
from test_fnos_jobs import home
from test_fnos_online import EDIT, SOURCE, configure, search
from test_fnos_quality import wall
from test_fnos_sites import network
from test_setup import ADMIN_TOKEN, MEMBER_TOKEN, PWD, bridge

HTTP = "http://media.test:81/api"
FILE = "https://cdn.test/film.mp4?sig=temporary"
HLS = "https://cdn.test/index.m3u8"
PATH = r"/api/cinema/relay/[0-9a-f]{32}\.[a-z0-9]+"
MP4 = b"\0\0\0\x18ftypisom\0\0\0\0isomiso2"


def offer(client, network, *links, http=False):
    replies = network[3]
    replies.extend([{"list": []}, {"list": [{"vod_name": "蓝海", "vod_play_url": "#".join(links)}]}])
    result = client.post(EDIT, json=dict(
        enabled=True, revision=client.get(EDIT).json()["revision"], urls=[HTTP if http else SOURCE],
        allow_http=http,
    ))
    result.raise_for_status()
    found = search(client)
    assert found.json()["status"] == "found"
    assert len(network[2]) == 2  # During search neither video nor manifest is requested.
    network[0].clear()
    network[2].clear()
    return found.json()["items"]


def test_http_opt_in_and_https_fallback_stream_only_the_exact_grant(wall, network):
    seen, _, requests, replies = network
    src = "http://cdn.test:81/蓝海.mp4?t=unlisted"
    direct, fallback = offer(wall, network, src, FILE, http=True)
    path = direct["url"]
    assert re.fullmatch(PATH, path) and path.endswith(".mp4")
    assert "unlisted" not in str(direct) and "relay" not in direct
    assert fallback["url"] == FILE and re.fullmatch(PATH, fallback["relay"])
    replies.extend([
        httpx.Response(206, content=MP4[12:16], headers={
            "Content-Range": "bytes 12-15/24", "Set-Cookie": "session=untrusted", "X-Private": "hidden",
        }),
        httpx.Response(200, content=MP4),
    ])
    part = wall.get(path, headers={"Range": "bytes=12-15", "Authorization": "Basic hidden"})
    assert part.status_code == 206 and part.content == MP4[12:16]
    assert part.headers["content-range"] == "bytes 12-15/24"
    assert part.headers["content-length"] == "4" and part.headers["content-type"] == "video/mp4"
    assert part.headers["accept-ranges"] == "bytes" and part.headers["x-content-type-options"] == "nosniff"
    assert "no-store" in part.headers["cache-control"]
    assert "set-cookie" not in part.headers and "x-private" not in part.headers
    assert wall.get(fallback["relay"]).content == MP4
    assert seen == [("cdn.test", 81), ("cdn.test", 443)]
    assert requests[0].url.host == "8.8.8.8" and requests[0].url.query == b"t=unlisted"
    assert requests[0].headers["host"] == "cdn.test:81" and requests[0].headers["range"] == "bytes=12-15"
    assert requests[1].url.host == "8.8.8.8" and requests[1].extensions["sni_hostname"] == "cdn.test"
    assert requests[1].url.query == b"sig=temporary"
    for req in requests:
        assert req.method == "GET"
        assert all(k not in req.headers for k in ("cookie", "authorization", "referer", "origin", "x-cinema-action"))


def test_no_custom_url_or_foreign_viewer_and_revoke_on_source_change(wall, network, monkeypatch):
    direct, = offer(wall, network, FILE, "http://cdn.test/b.mp4")
    path = direct["relay"]
    assert wall.get(path + "?url=https://other.test/film.mp4").status_code == 403
    assert wall.get(path, headers={"origin": "https://other.test"}).status_code == 403
    assert wall.get(path, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert wall.get(path.replace(".mp4", ".ts")).status_code == 410
    with monkeypatch.context() as other:
        other.setattr(native, "audience", lambda request: b"other")
        assert wall.get(path).status_code == 410
    with monkeypatch.context() as expired:
        expired.setattr(fnos_relay, "monotonic", lambda: float("inf"))
        assert wall.get(path).status_code == 410
    configure(wall).raise_for_status()
    assert wall.get(path).status_code == 410
    wall.cookies.clear()
    assert wall.get(path).status_code in (401, 403)
    assert not network[0]


def test_hls_redirect_renditions_maps_segments_and_credentials(wall, network):
    seen, answers, requests, replies = network
    item, = offer(wall, network, "http://cdn.test/index.m3u8", http=True)
    segment = b"\x47" + b"X" * 187
    replies.extend([
        httpx.Response(302, headers={"location": "https://video.test/master/play", "set-cookie": "id=ignored"}),
        "#EXTM3U\n# Ignore https://leak.test\n"
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="stereo",NAME="音频",URI="../audio.m3u8"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=3000,CODECS="avc1.42e00a,mp4a.40.2",AUDIO="stereo"\n'
        "high?secret=private\n",
        '#EXTM3U\n#EXT-X-MAP:URI="../init.mp4"\n#EXT-X-TARGETDURATION:10\n'
        '#EXTINF:10,https://leak.test\nhttp://segments.test/segment?sig=temporary\n#EXT-X-ENDLIST\n',
        httpx.Response(200, content=MP4),
        httpx.Response(200, headers={"content-type": "video/MP2T"}, content=segment),
    ])
    master = wall.get(item["url"])
    assert master.status_code == 200 and master.headers["content-type"] == "application/vnd.apple.mpegurl"
    assert "private" not in master.text and "http" not in master.text
    audio, high = re.findall(PATH, master.text)
    assert audio.endswith(".m3u8") and high.endswith(".m3u8")
    playlist = wall.get(high)
    assert "temporary" not in playlist.text and "http" not in playlist.text
    init, part = re.findall(PATH, playlist.text)
    assert init.endswith(".m4s") and part.endswith(".ts")
    assert wall.get(init).content == MP4
    assert wall.get(part).content == segment
    assert [req.url.path for req in requests] == [
        "/index.m3u8", "/master/play", "/master/high", "/init.mp4", "/segment",
    ]
    assert all("cookie" not in req.headers for req in requests)
    assert seen == [("cdn.test", 80), ("video.test", 443), ("video.test", 443),
                    ("video.test", 443), ("segments.test", 80)]
    assert requests[2].url.query == b"secret=private"
    answers.append("192.168.0.2")
    assert wall.get(part).status_code == 502 and len(requests) == 5
    assert wall.app.state.setup.online_relay.active == 0


def test_reject_invalid_ranges_and_conflicting_responses(wall, network):
    item, = offer(wall, network, FILE)
    path = item["relay"]
    for value in ["bad", "bytes=5-3", "bytes=1-2,3-4", "bytes=-0", "bytes=-", "bytes=" + "2" * 200 + "-"]:
        assert wall.get(path, headers={"range": value}).status_code == 416
    assert not network[0]
    for cr in ["bytes 4-5/6", "bytes 1-2/1", "bytes 1-4/6", "bytes 1-3/*", "bad"]:
        network[3].append(httpx.Response(206, content=b"xx", headers={"content-range": cr}))
        assert wall.get(path, headers={"range": "bytes=1-2"}).status_code == 502
    network[3].append(httpx.Response(206, content=b"xx", headers={"content-range": "bytes 4-5/6"}))
    assert wall.get(path, headers={"Range": "bytes=-2"}).status_code == 206


def test_no_active_content_redirect_downgrade_or_proxy_to_private_hosts(wall, network):
    seen, answers, requests, replies = network
    item, = offer(wall, network, FILE)
    path = item["relay"]
    for reply in [
        httpx.Response(200, text="<html>temporary</html>", headers={"content-type": "video/mp4"}),
        httpx.Response(200, content=MP4, headers={"content-type": "application/javascript"}),
        httpx.Response(200, content=MP4, headers={"content-length": str(2**41)}),
        httpx.Response(301, headers={"location": "http://cdn.test/movie.mp4"}),
        httpx.Response(302, headers={"location": "https://localhost/movie.mp4"}),
        httpx.Response(307, headers={"location": "https://user@example.test/movie.mp4"}),
        httpx.Response(308, headers={"location": "https://cdn.test/v.mp4?k=fixture-query-credential"}),
        httpx.ReadTimeout("temporary upstream failure"),
    ]:
        replies.append(reply)
        error = wall.get(path)
        assert error.status_code == 502 and "temporary" not in error.text
    replies.extend([httpx.Response(302, headers={"location": "/movie.mp4"}) for _ in range(4)])
    assert wall.get(path).status_code == 502 and not replies
    answers.append("::1")
    assert wall.get(path).status_code == 502
    assert seen == [("cdn.test", 443)] * 13 and len(requests) == 12
    assert wall.app.state.setup.online_relay.active == 0


def test_playlist_rejects_unknown_fetches_without_saving_partial_grants(wall, network):
    item, = offer(wall, network, HLS)
    path = item["relay"]
    for invalid in [
        "http://video.test/movie.ts", "https://localhost/movie.ts", "data:video/mp4;base64,ABC",
        "#EXT-X-KEY:METHOD=AES-128,URI=\"./key\"", "#EXT-X-MAP:URI=./file.mp4",
        '#EXT-X-MEDIA:TYPE=AUDIO,URI="./a",URI="./b"', '#EXT-X-DEFINE:NAME="path",VALUE="other"',
        "#EXT-X-STREAM-INF:BANDWIDTH=130", "#EXT-X-UNKNOWN:URI=\"./source\"",
        "#EXT-X-SESSION-DATA:DATA-ID=\"x\",URI=\"./data.json\"",
        "seg.ts?value=fixture-query-credential", "{$path}.ts",
    ]:
        network[3].append("#EXTM3U\n#EXTINF:10,\nfirst.ts\n" + invalid)
        error = wall.get(path)
        assert error.status_code == 502 and "credential" not in error.text
        assert len(wall.app.state.setup.online_relay.entries) == 1
    network[3].append("#EXTM3U\n" + "#" * fnos_relay._MAX_PLAYLIST)
    assert wall.get(path).status_code == 502


def test_player_disconnect_closes_upstream_and_releases_slot(wall, network):
    class SlowBody(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield MP4
            await asyncio.Event().wait()

        async def aclose(self):
            self.closed = True

    item, = offer(wall, network, FILE)
    path = item["relay"]
    body = SlowBody()
    network[3].append(httpx.Response(200, stream=body))

    async def disconnect():
        ready = asyncio.Event()
        req = wall.build_request("GET", path)
        scope = {
            "type": "http", "method": "GET", "path": path, "scheme": "https",
            "headers": [(k.lower(), v) for k, v in req.headers.raw],
            "query_string": b"", "asgi": {"version": "3.0", "spec_version": "2.3"},
        }

        async def receive():
            await ready.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body":
                assert message["body"] == MP4 and message["more_body"]
                assert wall.app.state.setup.online_relay.active == 1
                ready.set()

        async with asyncio.timeout(2):
            await wall.app(scope, receive, send)
        assert ready.is_set()

    wall.portal.call(disconnect)
    assert body.closed
    assert wall.app.state.setup.online_relay.active == 0


def test_live_playlist_renews_search_with_bounds_and_rechecks_source(wall, network, monkeypatch):
    clock = [10]
    monkeypatch.setattr(fnos_relay, "monotonic", lambda: clock[0])
    item, = offer(wall, network, HLS)
    path = item["relay"]
    clock[0] += fnos_relay._IDLE - 10
    network[3].append("#EXTM3U\n#EXTINF:10,\nsegment.ts\n")
    part, = re.findall(PATH, wall.get(path).text)
    clock[0] += 11
    network[3].append(httpx.Response(200, content=b"\x47" + b"X" * 187))
    assert wall.get(part).status_code == 200
    with monkeypatch.context() as busy:
        busy.setattr(fnos_relay, "_MAX_ACTIVE", 0)
        assert wall.get(path).status_code == 429
    with monkeypatch.context() as changed:
        changed.setitem(wall.app.state.setup.values, "FNOS_ONLINE_CMS", "[]")
        assert wall.get(part).status_code == 410
    clock[0] += fnos_relay._IDLE + 1
    assert wall.get(path).status_code == 410
    assert wall.get(part).status_code == 410
    assert len(network[2]) == 2


def test_combined_auto_lan_relay_checks_each_home_session_and_entry(home, bridge, request, monkeypatch):
    monkeypatch.setenv("SMART_HOME_AUTO_LAN", "1")
    admin, family = "https://192.168.1.20:18621", "https://192.168.1.20:18622"
    headers = {"origin": admin, "x-forwarded-proto": "https", "x-smart-home": "1"}
    with TestClient(app, base_url=admin, headers=headers) as client:
        # Install the media fixture after the separate hub bridge is up.
        media = request.getfixturevalue("network")
        client.cookies.set("smart_home_session", ADMIN_TOKEN)
        client.post("/api/admin/claim", json={"password": PWD}).raise_for_status()
        item, = offer(client, media, FILE)
        media[3].append(httpx.Response(200, content=MP4))
        assert client.get(item["relay"]).content == MP4

        client.cookies.clear()
        client.cookies.set("smart_home_session", MEMBER_TOKEN)
        assert client.get(item["relay"]).status_code == 403
        client.headers["origin"] = family
        assert client.get(family + item["relay"]).status_code == 410
        media[3].extend([
            {"list": [{"vod_name": "蓝海", "vod_play_url": FILE}]},
            httpx.Response(200, content=MP4),
        ])
        result = client.post(family + "/api/cinema/online", headers={"x-cinema-action": "online"},
                             json={"title": "蓝海"})
        path = family + result.json()["items"][0]["relay"]
        assert client.get(path).content == MP4
        bridge[MEMBER_TOKEN].clear()
        assert client.get(path).status_code == 403
        assert len(media[2]) == 3


def test_hls_byterange_reuses_media_uri_and_bounds_transfer_separately(wall, network):
    item, = offer(wall, network, HLS)
    _, _, requests, replies = network
    offset, total = 512 * 1024**2, 2 * 1024**3
    replies.append(
        "#EXTM3U\n#EXT-X-VERSION:4\n#EXT-X-TARGETDURATION:10\n"
        f"#EXTINF:10,\n#EXT-X-BYTERANGE:4@{offset}\nmovie.ts\n"
        "#EXTINF:10,\n#EXT-X-BYTERANGE:4\nmovie.ts\n#EXT-X-ENDLIST\n"
    )
    playlist = wall.get(item["relay"])
    first, second = re.findall(PATH, playlist.text)
    assert first == second and f"#EXT-X-BYTERANGE:4@{offset}" in playlist.text
    for pos in (offset, offset + 4):
        cr = f"bytes {pos}-{pos + 3}/{total}"
        replies.append(httpx.Response(206, content=b"part", headers={"content-range": cr}))
        value = f"bytes={pos}-{pos + 3}"
        part = wall.get(first, headers={"range": value})
        assert part.status_code == 206 and part.content == b"part" and part.headers["content-range"] == cr
        assert requests[-1].headers["range"] == value

    limit = fnos_relay._MAX_SEGMENT
    for value in (f"bytes={offset}-{offset + limit}", f"bytes=-{limit + 1}", f"bytes={fnos_relay._MAX_VIDEO}-"):
        assert wall.get(first, headers={"range": value}).status_code == 416
    assert len(requests) == 3

    replies.append(httpx.Response(206, content=b"tail", headers={"content-range": f"bytes {total-4}-{total-1}/{total}"}))
    assert wall.get(first, headers={"range": "bytes=-4"}).content == b"tail"

    # Check open-ended ranges even if a chunked origin omits Content-Length.
    for end, size in ((offset + limit, total), (offset + 3, fnos_relay._MAX_VIDEO + 1)):
        replies.append(httpx.Response(206, headers={"content-range": f"bytes {offset}-{end}/{size}"}))
        assert wall.get(first, headers={"range": f"bytes={offset}-"}).status_code == 502
