"""No live WebDAV traffic. Only the in-memory transport may see test credentials."""
import asyncio
from urllib.parse import quote
from xml.sax.saxutils import escape

import httpx2
import pytest

from app import fnos_cloud_files as cloud

BASE = "/dav/家庭"
INBOX, LIBRARY = BASE + "/待整理", BASE + "/影视库"
CONFIG = {"url": "http://192.168.1.2:5244" + BASE, "user": "viewer", "password": "private-token"}
SOURCE = cloud.Remote("影片 (2025) 1080p.mkv", 123, '"rev-1"')
TARGET = ("Movies", "影片 (2025)", "影片 (2025).mkv")
SRC = INBOX + "/" + SOURCE.name
DST = LIBRARY + "/" + "/".join(TARGET)


def resource(path, media=None):
    if media is None:
        fields = "<resourcetype><collection/></resourcetype>"
    else:
        fields = (f"<resourcetype/><getcontentlength>{media.size}</getcontentlength>"
                  f"<getetag>{escape(media.etag)}</getetag>")
    return (f"<response><href>{quote(path)}</href><propstat><prop>{fields}</prop>"
            "<status>HTTP/1.1 200 OK</status></propstat></response>")


def multi(rows):
    return httpx2.Response(207, content='<multistatus xmlns="DAV:">' + rows + "</multistatus>",
                           headers={"Set-Cookie": "untrusted=test; Path=/"})


@pytest.fixture
def server(monkeypatch):
    class DAV:
        calls = []
        files = {LIBRARY: None, INBOX: None, SRC: SOURCE}
        extra = ""
        failure = None
        saved = SOURCE

        def handle(self, request):
            self.calls.append(request)
            path = request.url.path
            assert request.headers["Authorization"].startswith("Basic ")
            assert "Cookie" not in request.headers
            if request.method == "PROPFIND":
                if path not in self.files:
                    return httpx2.Response(404)
                rows = resource(path, self.files[path])
                if path == INBOX and request.headers["Depth"] == "1":
                    rows += resource(SRC, self.files[SRC]) + self.extra
                elif request.headers["Depth"] == "1":
                    rows += "".join(resource(p, media) for p, media in self.files.items()
                                    if p.rpartition("/")[0] == path)
                else:
                    assert request.headers["Depth"] == "0"
                return multi(rows)
            if request.method == "MKCOL":
                assert path.startswith(LIBRARY + "/") and path not in self.files
                self.files[path] = None
                return httpx2.Response(201)
            assert request.method == "COPY" and path == SRC
            assert request.headers["Destination"] == "http://192.168.1.2:5244" + quote(DST)
            assert request.headers["Overwrite"] == "F" and request.headers["If-Match"] == SOURCE.etag
            if self.failure:
                if self.failure == "timeout":
                    raise httpx2.ReadTimeout("private-token")
                return httpx2.Response(self.failure, text="private-token", headers={"Location": "https://elsewhere.test"})
            self.files[DST] = self.saved
            return httpx2.Response(201)

    dav = DAV()
    real = httpx2.AsyncClient

    def client(**kwargs):
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        return real(transport=httpx2.MockTransport(dav.handle), **kwargs)

    monkeypatch.setattr(cloud.httpx2, "AsyncClient", client)
    return dav


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/test", "http://169.254.169.254/test", "http://10.0.0.1/",
    "http://10.0.0.1/dav/", "http://0.0.0.0/test", "https://localhost/test", "https://[::1]/test",
    "http://example.org/test", "https://name:password@files.example/test", "http://224.1.1.1/test",
    "http://10.0.0.1/a/../b", "http://10.0.0.1/a/%252E%252e/b", "http://10.0.0.1/a%2Fb",
    "http://10.0.0.1/test?key=abc", "http://10.0.0.1/test#item", "http://10.0.0.1:0/test",
])
def test_invalid_config(server, url):
    with pytest.raises(ValueError):
        cloud.validate(CONFIG | {"url": url})
    assert not server.calls


def test_https_pin_and_listing(server, monkeypatch):
    async def resolve(host):
        assert host == "files.example"
        return "93.184.216.34"

    monkeypatch.setattr(cloud.fnos_sites, "_resolve", resolve)
    config = CONFIG | {"url": "https://files.example:8443" + BASE}
    cloud.validate(config)
    server.extra = (resource(INBOX + "/sub") + resource(INBOX + "/note.txt", SOURCE)
                    + resource(INBOX + "/weak.mp4", cloud.Remote("weak.mp4", 123, 'W/"weak"')))
    assert asyncio.run(cloud.listing(config)) == [SOURCE]
    for req in server.calls:
        assert req.method == "PROPFIND" and req.url.host == "93.184.216.34"
        assert req.headers["Host"] == "files.example:8443"
        assert req.extensions["sni_hostname"] == "files.example"


def test_listing_limit_and_invalid_results(server):
    server.extra = "".join(resource(INBOX + f"/{n}.mp4", SOURCE) for n in range(115))
    assert len(asyncio.run(cloud.listing(CONFIG))) == 100
    for extra in (resource(SRC, SOURCE), resource(BASE + "/outside.mkv", SOURCE),
                  resource(INBOX + "/sub/movie.mp4", SOURCE), "<unexpected/>", "not xml<"):
        server.extra = extra
        with pytest.raises(ValueError):
            asyncio.run(cloud.listing(CONFIG))


def test_copy_one_file(server):
    asyncio.run(cloud.copy(CONFIG, SOURCE, TARGET))
    assert server.files[SRC] == server.files[DST] == SOURCE
    assert [r.method for r in server.calls if r.method != "PROPFIND"] == ["MKCOL", "MKCOL", "COPY"]
    assert server.calls[-1].url.path == DST


@pytest.mark.parametrize("part", ["/tmp", "C:", "..", ".", "a/b", "a\\b", "%2e%2e", "a%252Fb", "a\n", "",
                                 "．．", "a／b"])
def test_target_path(server, part):
    with pytest.raises(ValueError):
        asyncio.run(cloud.copy(CONFIG, SOURCE, (part, "film.mkv")))
    assert not server.calls


@pytest.mark.parametrize("failure", [301, 302, 409, 412, 204, 207, 500, "timeout", "size"])
def test_conflict_or_uncertain_never_retries(server, failure):
    if failure == "size":
        server.saved = cloud.Remote("test", 1, '"v"')
    else:
        server.failure = failure
    with pytest.raises(ValueError) as error:
        asyncio.run(cloud.copy(CONFIG, SOURCE, TARGET))
    assert "private-token" not in str(error.value)
    if failure not in (409, 412):
        assert "不要重复" in str(error.value)
    assert sum(req.method == "COPY" for req in server.calls) == 1
    assert server.files[SRC] == SOURCE


def test_no_copy_for_stale_source_existing_destination_or_missing_library(server):
    server.files[SRC] = cloud.Remote(SOURCE.name, SOURCE.size, '"other"')
    with pytest.raises(ValueError, match="变化"):
        asyncio.run(cloud.copy(CONFIG, SOURCE, TARGET))
    server.files[SRC] = SOURCE
    del server.files[LIBRARY]
    with pytest.raises(ValueError, match="目录"):
        asyncio.run(cloud.copy(CONFIG, SOURCE, TARGET))
    server.files.update({LIBRARY: None, LIBRARY + "/Movies": None,
                         LIBRARY + "/Movies/影片 (2025)": None, DST: SOURCE})
    with pytest.raises(ValueError, match="已存在"):
        asyncio.run(cloud.copy(CONFIG, SOURCE, TARGET))
    server.files[DST[:-4] + ".MP4"] = server.files.pop(DST)
    with pytest.raises(ValueError, match="同名"):
        asyncio.run(cloud.copy(CONFIG, SOURCE, TARGET))
    assert all(req.method == "PROPFIND" for req in server.calls)


def test_mixed_dns_refused_without_sending_credentials(server, monkeypatch):
    async def mixed(*args, **kwargs):
        return [(0, 0, 0, "", (host, 443)) for host in ("93.184.216.34", "127.0.0.1")]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", mixed)
    with pytest.raises(ValueError):
        asyncio.run(cloud.listing(CONFIG | {"url": "https://files.example/folder"}))
    assert not server.calls


def test_untrusted_href_is_never_followed(server):
    server.extra = resource(INBOX + "/another.mkv", SOURCE).replace("<href>", "<href>https://elsewhere.test")
    with pytest.raises(ValueError):
        asyncio.run(cloud.listing(CONFIG))
    assert all(r.url.host == "192.168.1.2" for r in server.calls)


@pytest.mark.parametrize("status", [301, 302, 307, 308, 401, 403, 500])
def test_read_failure_is_terminal_and_redacted(server, status):
    def unexpected(request):
        server.calls.append(request)
        return httpx2.Response(status, text="private-token", headers={"Location": "https://elsewhere.test"})

    server.handle = unexpected
    with pytest.raises(ValueError) as error:
        asyncio.run(cloud.listing(CONFIG))
    assert "private-token" not in str(error.value)
    assert len(server.calls) == 1
    assert server.calls[0].url.host == "192.168.1.2"


def test_no_file_types_or_extension_changes_outside_video_scope(server):
    for name in ("no-extension", "mkv", "hidden.mp4", ".hidden.mkv", "bad.xml"):
        with pytest.raises(ValueError):
            asyncio.run(cloud.copy(CONFIG, SOURCE, ("Movies", name)))
    assert not server.calls


def test_weak_source_tag_is_not_accepted_for_copy(server):
    weak = cloud.Remote(SOURCE.name, SOURCE.size, 'W/"rev-1"')
    server.files[SRC] = weak
    with pytest.raises(ValueError, match="强 ETag"):
        asyncio.run(cloud.listing(CONFIG))
    with pytest.raises(ValueError):
        asyncio.run(cloud.copy(CONFIG, weak, TARGET))
    assert all(req.method == "PROPFIND" for req in server.calls)
