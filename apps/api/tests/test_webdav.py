import asyncio
import base64
from urllib.parse import quote
from xml.sax.saxutils import escape

import httpx2
import pytest

from app import webdav

URL = "https://files.test:8443/mount/dav"
BASE = "/mount/dav/115/影视/"


@pytest.fixture
def make(monkeypatch):
    monkeypatch.setenv("CINEMA_DAV_URL", URL + "/")
    monkeypatch.setenv("CINEMA_DAV_USER", "viewer")
    monkeypatch.setenv("CINEMA_DAV_PASSWORD", "test-password")
    monkeypatch.setenv("PAN115_DAV_PATH", "/115/影视/")
    monkeypatch.setenv("QUARK_DAV_PATH", "/")
    monkeypatch.delenv("BAIDU_DAV_PATH", raising=False)
    clients = []

    def create(handler=None):
        def reject(request):
            pytest.fail("Unexpected WebDAV request")
        dav = webdav.WebDAV(transport=httpx2.MockTransport(handler or reject))
        clients.append(dav)
        return dav

    yield create
    for client in clients:
        asyncio.run(client.close())


def listing(*hrefs):
    rows = []
    for href in hrefs:
        kind = "<D:collection/>" if href.endswith("/") else ""
        rows.append(
            f"<D:response><D:href>{escape(href)}</D:href><D:propstat>"
            f"<D:prop><D:resourcetype>{kind}</D:resourcetype></D:prop>"
            "<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
        )
    return ('<D:multistatus xmlns:D="DAV:">' + "".join(rows) + "</D:multistatus>").encode()


def test_identity_scopes_and_password_rotation(make, monkeypatch):
    dav = make()
    assert dav.paths == {"115": "/115/影视", "quark": "/"}
    original = dav.identity("115")
    assert len(original) == 64 and int(original, 16) and not dav.identity("baidu")
    monkeypatch.setenv("CINEMA_DAV_PASSWORD", "new-password")
    monkeypatch.setenv("QUARK_DAV_PATH", "/新目录")
    assert make().identity("115") == original
    assert make().identity("quark") != dav.identity("quark")
    for key, value in [("PAN115_DAV_PATH", "/new"), ("CINEMA_DAV_URL", URL + "/sub"),
                       ("CINEMA_DAV_USER", "viewer-2")]:
        with monkeypatch.context() as edit:
            edit.setenv(key, value)
            assert make().identity("115") != original


@pytest.mark.parametrize(("key", "value"), [
    ("CINEMA_DAV_URL", ""), ("CINEMA_DAV_USER", ""), ("CINEMA_DAV_PASSWORD", ""),
    ("CINEMA_DAV_USER", "one:two"), ("CINEMA_DAV_URL", "file:///dav"),
    ("CINEMA_DAV_URL", "https://user:pass@files.test/dav"), ("CINEMA_DAV_URL", URL + "?token=x"),
    ("CINEMA_DAV_URL", URL + "#frag"), ("CINEMA_DAV_URL", URL + "/../secret"),
    ("CINEMA_DAV_URL", "https://files.test:bad/dav"),
    ("CINEMA_DAV_URL", "https://invalid host/dav"), ("CINEMA_DAV_URL", "http://host:0/dav"),
])
def test_invalid_account_disables_all_drives(make, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    dav = make()
    assert not dav.paths
    with pytest.raises(ValueError):
        asyncio.run(dav.top_names("115"))


@pytest.mark.parametrize("path", ["relative", "//other", "/a/../b", "/./data", "/%2e%2e", "/a\\b", "/a//b"])
def test_bad_path_only_disables_one_drive(make, monkeypatch, path):
    monkeypatch.setenv("PAN115_DAV_PATH", path)
    assert make().paths == {"quark": "/"}


def test_only_traverses_exact_selected_roots(make):
    requests = []
    movie = "电影 #1 & 100%?.MP4"
    tree = {
        BASE: [movie, "剧集/", "无关/", "旧片.mp4", "海报.jpg"],
        BASE + "剧集/": ["第一季/", "跳转.strm", "播放列表.m3u8", "外部.url"],
        BASE + "剧集/第一季/": ["E01.mkv", "E01.srt"],
    }

    def handle(request):
        path = request.url.path
        requests.append(path)
        assert request.method == "PROPFIND" and request.headers["Depth"] == "1"
        assert request.headers["Accept-Encoding"] == "identity"
        assert b"resourcetype" in request.content and request.headers["Authorization"].startswith("Basic ")
        assert request.url.raw_path == quote(path).encode()
        hrefs = [quote(path + name) for name in tree[path]]
        return httpx2.Response(207, content=listing("https://files.test:8443" + quote(path), *hrefs))

    dav = make(handle)
    assert asyncio.run(dav.top_names("115")) == {movie, "剧集", "无关", "旧片.mp4", "海报.jpg"}
    assert requests == [BASE]
    assert asyncio.run(dav.discover("115", ("剧集", movie, "海报.jpg"))) == ["剧集/第一季/E01.mkv", movie]
    assert requests[1:] == list(tree)


def test_empty_and_missing_are_distinct_from_errors(make):
    path = "/mount/dav/"
    dav = make(lambda _: httpx2.Response(207, content=listing(path)))
    assert asyncio.run(dav.top_names("quark")) == set()
    with pytest.raises(FileNotFoundError):
        asyncio.run(dav.discover("quark", ("未到达.mp4",)))
    dav = make(lambda _: httpx2.Response(404))
    with pytest.raises(FileNotFoundError):
        asyncio.run(dav.top_names("quark"))
    dav = make(lambda _: httpx2.Response(401))
    with pytest.raises(ValueError):
        asyncio.run(dav.top_names("quark"))

    def down(request):
        raise httpx2.ReadTimeout("offline")
    with pytest.raises(httpx2.ReadTimeout):
        asyncio.run(make(down).top_names("quark"))


@pytest.mark.parametrize("roots", [("old.mp4", "new.mp4"), ("old.MP4",), ("empty",)])
def test_never_returns_partial_or_unrelated_files(make, roots):
    def handle(request):
        if request.url.path == BASE:
            return httpx2.Response(207, content=listing(BASE, BASE + "old.mp4", BASE + "empty/"))
        return httpx2.Response(207, content=listing(BASE + "empty/", BASE + "empty/a.srt"))
    with pytest.raises(FileNotFoundError):
        asyncio.run(make(handle).discover("115", roots))


@pytest.mark.parametrize("roots", [(), (".",), ("..",), ("a/b",), ("A", "a"), ("%2f",)])
def test_bad_root_never_scans(make, roots):
    with pytest.raises(ValueError):
        asyncio.run(make().discover("115", roots))


@pytest.mark.parametrize("href", [
    "https://foreign.test" + BASE + "a/", "//foreign.test" + BASE + "a/",
    "http://files.test:8443" + BASE + "a/", BASE + "%2e%2E/", BASE + "a%2fb/",
    BASE + "%252e%252e/", BASE + "a/b/", BASE + "a/?x", BASE + "a#frag", BASE + "a%00b",
    "/mount/dav/115/其他/a/", BASE + "A.mp4",
])
def test_ambiguous_or_out_of_scope_listing_is_rejected(make, href):
    body = listing(BASE, BASE + "a.mp4", href)
    with pytest.raises(ValueError):
        asyncio.run(make(lambda _: httpx2.Response(207, content=body)).top_names("115"))


@pytest.mark.parametrize("body", [
    b"<broken", b"<html/>", b"<a>" * 20 + b"</a>" * 20,
    b'<!DOCTYPE a [<!ENTITY test "x">]>' + listing(BASE),
    listing(BASE).replace(b"200 OK", b"403 Forbidden"),
    listing(BASE).replace(b"resourcetype", b"displayname"),
    listing(BASE).replace(b"</D:multistatus>", b"<response/></D:multistatus>"),
    listing(BASE, BASE + "a.mp4").replace(b"a.mp4", b"a.mp4/"),
])
def test_unsafe_or_incomplete_xml(make, body):
    with pytest.raises(ValueError):
        asyncio.run(make(lambda _: httpx2.Response(207, content=body)).top_names("115"))


@pytest.mark.parametrize(("limit", "value"), [
    ("MAX_XML_BYTES", 150), ("MAX_ITEMS", 1), ("MAX_DEPTH", 0), ("MAX_DIRECTORIES", 1),
])
def test_discovery_limits_never_return_a_partial_list(make, monkeypatch, limit, value):
    monkeypatch.setattr(webdav, limit, value)
    body = listing(BASE, BASE + "a.mp4", BASE + "b/")
    with pytest.raises(ValueError):
        asyncio.run(make(lambda _: httpx2.Response(207, content=body)).discover("115", ("a.mp4", "b")))


@pytest.mark.parametrize(("method", "byte_range", "status"), [
    ("HEAD", None, 200), ("GET", "bytes=3-7", 206), ("GET", "bytes=-5", 206), ("HEAD", "bytes=999-", 416),
])
def test_stream_method_encoding_auth_and_range(make, method, byte_range, status):
    path = "第 1 季/第一集+100%?#.mkv"

    def handle(request):
        assert request.method == method
        assert request.url.raw_path == quote(BASE + path).encode()
        assert request.headers.get("Range") == byte_range
        assert request.headers["Authorization"] == "Basic " + base64.b64encode(b"viewer:test-password").decode()
        return httpx2.Response(status)

    response = asyncio.run(make(handle).open_stream("115", path, method, byte_range))
    assert response.status_code == status
    asyncio.run(response.aclose())


@pytest.mark.parametrize(("path", "method", "byte_range"), [
    ("../x.mp4", "GET", None), ("a/%2e%2e/x.mp4", "HEAD", None), ("a\\b.mkv", "GET", None),
    ("//foreign.test/x.mp4", "GET", None), ("a.strm", "GET", None), ("a.m3u8", "GET", None),
    ("movie.mp4", "POST", None), ("movie.mp4", "GET", "bytes=1-5,8-9"),
    ("movie.mp4", "GET", "bytes=0-\r\nX-Test: yes"),
])
def test_invalid_streams_never_send_requests(make, path, method, byte_range):
    with pytest.raises(ValueError):
        asyncio.run(make().open_stream("115", path, method, byte_range))


def test_stream_remains_open_and_unbuffered_for_caller(make):
    class Video(httpx2.AsyncByteStream):
        closed = started = False

        async def __aiter__(self):
            self.started = True
            yield b"chunk"
            pytest.fail("Read beyond the requested chunk")

        async def aclose(self):
            self.closed = True

    async def read_first_chunk():
        body = Video()
        dav = make(lambda _: httpx2.Response(200, stream=body))
        response = await dav.open_stream("115", "title.mp4", "GET", None)
        assert not body.started and not body.closed
        try:
            assert await anext(response.aiter_bytes()) == b"chunk"
        finally:
            await response.aclose()
        assert body.closed

    asyncio.run(read_first_chunk())


def test_redirects_are_not_followed_or_buffered(make):
    class UnexpectedBody(httpx2.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            pytest.fail("Read a rejected response body")
            yield b""

        async def aclose(self):
            self.closed = True

    bodies = []

    def handle(request):
        assert request.url.host == "files.test"
        bodies.append(UnexpectedBody())
        return httpx2.Response(302, headers={"Location": "https://foreign.test/"}, stream=bodies[-1])

    dav = make(handle)
    with pytest.raises(ValueError):
        asyncio.run(dav.top_names("115"))
    with pytest.raises(ValueError):
        asyncio.run(dav.open_stream("115", "video.mp4", "GET", None))
    assert len(bodies) == 2 and all(body.closed for body in bodies)
