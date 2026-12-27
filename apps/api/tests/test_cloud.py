"""Cloud viewing is independent of both transfer accounts and the Jellyfin catalog."""
import asyncio
import base64
import re
from types import SimpleNamespace
from urllib.parse import quote

import httpx2
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app import cloud, webdav
from app.settings import using

ROOT = "/api/cinema/cloud"
LIST = ROOT + "/list"
PLAY = ROOT + "/play/"
HEADERS = {"X-Smart-Home": "1", "Origin": "http://testserver"}
BASE = "/mount/dav/共享目录/"
FILE = "片名 + #100%?.MP4"
PASSWORD = "server-secret"


def account(drive):
    return {f"CLOUD_{drive.upper()}_{key}": value for key, value in {
        "URL": f"https://dav-{drive}.test/mount/dav", "USER": f"reader-{drive}",
        "PASSWORD": PASSWORD, "PATH": "/共享目录",
    }.items()}


def listing(*items, parent=BASE):
    rows = []
    for name in ("", *items):
        href = quote(parent + name)
        collection = "<collection/>" if href.endswith("/") else ""
        rows.append(f"<response><href>{href}</href><propstat><prop><resourcetype>{collection}"
                    "</resourcetype></prop><status>HTTP/1.1 200 OK</status></propstat></response>")
    return httpx2.Response(207, content=('<multistatus xmlns="DAV:">' + "".join(rows) + "</multistatus>").encode())


@pytest.fixture
def local(monkeypatch):
    # An existing transfer mount never grants permission to browse it.
    for drive, path in webdav.PATHS.items():
        monkeypatch.setenv(path, "/legacy")
        for key in account(drive):
            monkeypatch.delenv(key, raising=False)
    for key, value in {"URL": "https://legacy.test/dav", "USER": "old", "PASSWORD": "private"}.items():
        monkeypatch.setenv("CINEMA_DAV_" + key, value)
    calls = []

    def connect(*replies, drives=("115",)):
        for drive in drives:
            for key, value in account(drive).items():
                monkeypatch.setenv(key, value)
        pending = iter(replies)

        def respond(request):
            calls.append(request)
            assert request.method in ("PROPFIND", "GET", "HEAD")
            assert request.url.host in {f"dav-{drive}.test" for drive in drives}
            drive = request.url.host.split("-")[1].split(".")[0]
            auth = base64.b64encode(f"reader-{drive}:{PASSWORD}".encode()).decode()
            assert request.headers["Authorization"] == "Basic " + auth
            assert "cookie" not in request.headers and request.headers["accept-encoding"] == "identity"
            if request.method == "PROPFIND":
                assert request.headers["Depth"] == "1"
            answer = next(pending)
            if isinstance(answer, Exception):
                raise answer
            return answer() if callable(answer) else answer

        app = FastAPI()
        app.state.cloud = cloud.Cloud(transport=httpx2.MockTransport(respond))
        app.state.setup = SimpleNamespace(revision=1)
        app.include_router(cloud.router)
        return TestClient(app)

    return connect, calls


def browse(client, drive="115", folder=None):
    data = {"drive": drive}
    if folder is not None:
        data["folder"] = folder
    return client.post(LIST, headers=HEADERS, json=data)


def test_existing_transfers_never_enable_viewing(local):
    connect, calls = local
    with connect(drives=()) as client:
        assert client.get(ROOT).json() == {"drives": []}
        assert browse(client).status_code == 404
        assert not calls
    with using(account("quark")):
        assert cloud.enabled("quark") and not cloud.enabled("115")
        assert cloud.dav_values("quark") == {
            "CINEMA_DAV_URL": "https://dav-quark.test/mount/dav", "CINEMA_DAV_USER": "reader-quark",
            "CINEMA_DAV_PASSWORD": PASSWORD, "QUARK_DAV_PATH": "/共享目录",
            "PAN115_DAV_PATH": "", "BAIDU_DAV_PATH": "",
        }


@pytest.mark.parametrize(("key", "bad"), [
    ("URL", "https://u:p@example.test/dav"), ("URL", "https://example.test/dav?token=x"),
    ("PATH", ""), ("PATH", "relative"), ("PATH", "/a/.."), ("USER", ""), ("PASSWORD", ""),
])
def test_invalid_per_drive_settings_disable_only_that_drive(local, monkeypatch, key, bad):
    connect, calls = local
    with connect(drives=("115", "baidu", "quark")) as client:
        response = client.get(ROOT)
        assert response.json() == {"drives": ["115", "quark", "baidu"]}
        assert response.headers["cache-control"] == "private, no-store"
        monkeypatch.setenv("CLOUD_QUARK_" + key, bad)
        assert client.get(ROOT).json() == {"drives": ["115", "baidu"]}
        assert browse(client, "quark").status_code == 404
        assert not calls


@pytest.mark.parametrize("drive", ["115", "quark", "baidu"])
def test_one_level_opaque_names_and_stream(local, drive):
    connect, calls = local
    nested = BASE + "剧集 第一季/"
    headers = {"Content-Type": "video/mp4", "Accept-Ranges": "bytes",
               "Set-Cookie": "session=private", "Content-Disposition": "attachment; filename=private"}
    with connect(
        listing("忽略.srt", "跳转.strm", "列表.m3u8", "预告.mkv", "剧集 第一季/"),
        listing(FILE, parent=nested),
        httpx2.Response(200, headers={**headers, "Content-Length": "12"}),
        httpx2.Response(206, content=b"345", headers={**headers, "Content-Range": "bytes 3-5/12"}),
        httpx2.Response(416, headers={"Content-Range": "bytes */12"}),
        drives=(drive,),
    ) as client:
        client.cookies.set("browser", "private")
        client.headers["Authorization"] = "Basic browser"
        response = browse(client, drive)
        assert response.status_code == 200 and len(calls) == 1
        assert response.headers["cache-control"] == "private, no-store"
        assert not any(s in response.text for s in ("dav-", "reader-", "共享目录", PASSWORD, "mount", "private"))
        folder, video = response.json()["items"]
        assert folder["name"] == "剧集 第一季" and folder["kind"] == "folder"
        assert video["name"] == "预告.mkv" and video["kind"] == "video"
        assert all(re.fullmatch(r"[\w-]{32}", row["id"], re.ASCII) for row in (folder, video))
        clip, = browse(client, drive, folder["id"]).json()["items"]
        assert clip["name"] == FILE and clip["kind"] == "video" and len(calls) == 2
        url = PLAY + clip["id"]
        head = client.head(url)
        assert head.status_code == 200 and not head.content and head.headers["content-length"] == "12"
        segment = client.get(url, headers={"Range": "bytes=3-5"})
        assert segment.status_code == 206 and segment.content == b"345"
        assert segment.headers["content-range"] == "bytes 3-5/12"
        assert segment.headers["accept-ranges"] == "bytes"
        assert segment.headers["cache-control"] == "private, no-store"
        assert not {"content-disposition", "set-cookie"}.intersection(segment.headers)
        assert calls[-1].headers["Range"] == "bytes=3-5"
        error = client.get(url, headers={"Range": "bytes=12-"})
        assert error.status_code == 416 and error.headers["content-range"] == "bytes */12"
        assert [(r.method, r.url.raw_path) for r in calls] == [
            (method, quote(path).encode()) for method, path in [
                ("PROPFIND", BASE), ("PROPFIND", nested),
                ("HEAD", nested + FILE), ("GET", nested + FILE), ("GET", nested + FILE),
            ]
        ]


def test_no_client_paths_or_foreign_or_mistyped_tickets(local):
    connect, calls = local
    with connect(listing("剧集/", "预告.mkV"), drives=("115", "baidu")) as client:
        folder, video = browse(client).json()["items"]
        for data in ({"folder": "../private"}, {"url": "https://private.test"}, {"path": "/private"},
                     {"drive": "unknown"}, {"folder": "/private"}, {"folder": 1}):
            response = client.post(LIST, headers=HEADERS, json={"drive": "115", **data})
            assert response.status_code == 422 and "private" not in response.text
            assert response.headers["cache-control"] == "private, no-store"
        assert browse(client, "baidu", folder["id"]).status_code == 410
        assert browse(client, folder=video["id"]).status_code == 410
        assert client.get(PLAY + folder["id"]).status_code == 410
        assert client.get(PLAY + "private").status_code == 410
        for ranges in ({"Range": "bytes=0-1,3-4"}, [("Range", "bytes=0-"), ("Range", "bytes=-2")]):
            assert client.get(PLAY + video["id"], headers=ranges).status_code == 416
        assert len(calls) == 1


@pytest.mark.parametrize(("headers", "status"), [
    ({}, 403), ({**HEADERS, "Origin": "https://other.test"}, 403),
    ({**HEADERS, "Sec-Fetch-Site": "same-site"}, 403), ({**HEADERS, "Content-Type": "text/plain"}, 415),
])
def test_browser_boundary(local, headers, status):
    connect, calls = local
    with connect() as client:
        response = client.post(LIST, json={"drive": "115"}, headers=headers)
        assert response.status_code == status and "no-store" in response.headers["cache-control"]
        assert not calls


@pytest.mark.parametrize("change", ["URL", "USER", "PASSWORD", "PATH", "revoked", "expired", "evicted"])
def test_ticket_revocation_without_new_requests(local, monkeypatch, change):
    connect, calls = local
    with connect(listing("剧集/", "预告.mp4"), listing("新目录/", "新片.mkv")) as client:
        monkeypatch.setattr(cloud, "MAX_TICKETS", 2)
        folder, video = browse(client).json()["items"]
        if change == "revoked":
            client.app.state.cloud.revoke("115")
        elif change == "expired":
            monkeypatch.setattr(cloud, "monotonic", lambda: float("inf"))
        elif change == "evicted":
            assert browse(client).status_code == 200
        else:
            monkeypatch.setenv("CLOUD_115_" + change, "changed")
        assert browse(client, folder=folder["id"]).status_code == 410
        assert client.get(PLAY + video["id"]).status_code == 410
        assert len(calls) == (2 if change == "evicted" else 1)


def test_other_drive_or_service_changes_keep_playback_working(local):
    connect, calls = local
    with connect(listing(FILE), listing(FILE), httpx2.Response(200, content=b"video",
                 headers={"Content-Type": "video/mp4"}), drives=("115", "quark")) as client:
        first, = browse(client).json()["items"]
        second, = browse(client, "quark").json()["items"]
        client.app.state.setup.revision += 1
        client.app.state.cloud.revoke("quark")
        assert client.get(PLAY + second["id"]).status_code == 410
        assert client.get(PLAY + first["id"]).content == b"video"
        assert len(calls) == 3


def test_share_withdrawn_during_upstream_access_does_not_return_names_or_media(local):
    connect, _ = local
    media = httpx2.Response(200, content=b"private", headers={"Content-Type": "video/mp4"})

    def revoke(response):
        client.app.state.cloud.revoke("115")
        return response

    with connect(lambda: revoke(listing(FILE)), listing(FILE), lambda: revoke(media)) as client:
        first = browse(client)
        assert first.status_code == 410 and FILE not in first.text
        clip, = browse(client).json()["items"]
        second = client.get(PLAY + clip["id"])
        assert second.status_code == 410 and "private" not in second.text and media.is_closed


@pytest.mark.parametrize(("upstream", "expected"), [
    (401, 502), (403, 502), (404, 404), (302, 502), (503, 502), (200, 502),
])
def test_rejected_listings_and_video_never_relay_upstream_details(local, upstream, expected):
    connect, calls = local

    def failure():
        return httpx2.Response(upstream, content=b"private details", headers={
            "Content-Type": "text/html", "Location": "https://private.test/token", "Set-Cookie": "private",
        })

    with connect(failure(), listing(FILE), failure()) as client:
        first = browse(client)
        clip, = browse(client).json()["items"]
        for result in (first, client.get(PLAY + clip["id"])):
            assert result.status_code == expected and "private" not in result.text
            assert "location" not in result.headers and "set-cookie" not in result.headers
            assert "no-store" in result.headers["cache-control"]
            if upstream in (401, 403):
                assert "授权" in result.text
        assert len(calls) == 3


def test_scope_escape_and_timeout_do_not_poison_next_request(local):
    connect, calls = local
    with connect(listing("../private.mp4"), httpx2.ReadTimeout("private"), listing("字幕.srt")) as client:
        for _ in range(2):
            response = browse(client)
            assert response.status_code == 502 and "private" not in response.text
        assert browse(client).json() == {"items": []} and len(calls) == 3


def test_cancelled_playback_closes_upstream_without_buffering(local):
    connect, _ = local

    class Stream(httpx2.AsyncByteStream):
        closed = started = False

        async def __aiter__(self):
            self.started = True
            yield b"first"
            pytest.fail("Read after disconnect")

        async def aclose(self):
            self.closed = True

    body = Stream()

    async def disconnect(app, token):
        request = Request({"type": "http", "method": "GET", "app": app, "headers": []})
        source = cloud._stream(request, token)
        upstream = await anext(source)
        assert not body.started
        assert await anext(upstream.aiter_bytes()) == b"first"
        await source.aclose()
        assert body.closed and upstream.is_closed

    with connect(listing(FILE), httpx2.Response(200, stream=body)) as client:
        clip, = browse(client).json()["items"]
        asyncio.run(disconnect(client.app, clip["id"]))
