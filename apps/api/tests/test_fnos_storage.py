"""No user mounts, network services, NAS accounts or actual media required."""
import os
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, unquote, urlsplit

import httpx2
import pytest

from app import fnos_storage as storage
from app import fnos_storage_dav as dav
from app import fnos_storage_smb as smb

LOCAL = {"kind": "local", "root": "library"}
DOWNLOAD = {"kind": "local", "root": "downloads"}
DAV = {"kind": "webdav", "url": "https://nas.test:5006/共享", "user": "test", "password": "private-test"}
SMB = dict(DAV, kind="smb", url="smb://192.168.0.15/共享")
BLOCK = storage.BLOCK


@pytest.fixture
def roots(tmp_path, monkeypatch):
    library, inbox = tmp_path / "library", tmp_path / "inbox"
    library.mkdir()
    inbox.mkdir()
    monkeypatch.setenv("FNOS_MEDIA_ROOT", str(library))
    monkeypatch.setenv("FNOS_DOWNLOAD_ROOT", str(inbox))
    monkeypatch.delenv("FNOS_STORAGE_ROOTS", raising=False)
    return library, inbox


def test_scoped_roots_copy_read_and_no_overwrite(roots, monkeypatch):
    library, inbox = roots
    monkeypatch.setenv("FNOS_STORAGE_ROOTS", '{"其他": "' + str(inbox) + '"}')
    assert storage.local_roots() == {"library": "本机片库", "downloads": "本机下载", "其他": "其他"}
    assert storage.overlap(dict(DOWNLOAD, path="a"), dict(LOCAL, root="其他", path="a/b"))
    assert not storage.overlap(LOCAL, DOWNLOAD)
    (inbox / "source.mp4").write_bytes(b"a" * BLOCK + b"finished")
    with storage.connect(DOWNLOAD) as src, storage.connect(LOCAL) as dest:
        assert dest.check(write=True) > 0
        assert not list(library.iterdir())
        source, = src.list()
        output = "电影/新片 (2020)/新片.mp4"
        result = storage.copy(src, source.name, dest, output, expected=source)
        assert result.size == source.size and dest.list()[0].is_dir
        assert (inbox / source.name).read_bytes() == (library / output).read_bytes()
        with dest.open(output) as stream:
            assert stream.read(1) == b"a"
            assert stream.seek(-8, 2) == BLOCK
            assert stream.read() == b"finished"
            assert stream.seek(0) == 0 and stream.read(5) == b"aaaaa"
        with pytest.raises(storage.Conflict):
            dest.write(output, b"collision")
        (inbox / source.name).write_bytes(b"changed")
        with pytest.raises(storage.Conflict):
            src.open(source.name, expected=source.version)
        with pytest.raises(storage.Conflict):
            storage.copy(src, source.name, dest, "new.mp4", expected=source)
        assert not list(library.rglob("*.part")) and not (library / "new.mp4").exists()
        assert (library / output).stat().st_size == result.size


def test_scope_validation_and_links(roots):
    library, inbox = roots
    (inbox / "outside").write_bytes(b"private")
    (library / "dir").symlink_to(inbox, target_is_directory=True)
    (library / "file").symlink_to(inbox / "outside")
    os.link(inbox / "outside", library / "hard")
    with storage.connect(LOCAL) as fs:
        assert not fs.list()
        for path in ("dir/outside", "file", "hard", "../inbox/outside", "/etc/passwd", "..\\inbox",
                     "foo//bar", "X:secret", "%252e%252e/x", "／x", "abc/..", "a/./b"):
            with pytest.raises(storage.StorageError):
                fs.open(path)
        with pytest.raises(storage.StorageError):
            fs.write("dir/escape", b"bad")
        assert not (inbox / "escape").exists()
    with pytest.raises(storage.StorageError):
        storage.validate(dict(LOCAL, root="/tmp"))


def test_overlapping_bind_mounts(roots, monkeypatch):
    library, inbox = roots
    mounts = f"2 1 0:80 /Media {library} rw - x y z\n3 1 0:80 /Media/Downloads {inbox} rw - x y z"
    monkeypatch.setattr(Path, "read_text", lambda self: mounts)
    assert storage.overlap(LOCAL, DOWNLOAD)
    assert storage.overlap(DOWNLOAD, dict(LOCAL, path="Downloads/Season 1"))
    assert not storage.overlap(dict(LOCAL, path="Done"), DOWNLOAD)
    assert storage.overlap(DAV, dict(DAV, url="https://nas.test:5006/共享/电影"))
    assert storage.overlap(SMB, dict(SMB, path="season 1"))
    assert storage.overlap(SMB, dict(DAV, url="https://192.168.0.15/共享/电影"))
    assert not storage.overlap(SMB, dict(SMB, url="smb://192.168.0.15/其他"))


def test_local_stops_if_replaced_during_copy_or_out_of_space(roots, monkeypatch):
    library, inbox = roots
    (inbox / "movie").write_bytes(b"original")
    with storage.connect(DOWNLOAD) as src, storage.connect(LOCAL) as dst:
        before = src.stat("movie")
        read = src.open

        def modified(path, expected):
            handle = read(path, expected=expected)
            (inbox / path).write_bytes(b"other version")
            return handle

        monkeypatch.setattr(src, "open", modified)
        with pytest.raises(storage.Conflict):
            storage.copy(src, "movie", dst, "movie", before)
        monkeypatch.setattr(dst, "_free", lambda path: 1)
        with pytest.raises(storage.StorageError, match="空间不足"):
            dst.write("movie", b"additional data")
        assert not list(library.iterdir())


@pytest.mark.parametrize("url", ["https://localhost:9911/a", "http://169.254.169.254/x",
                                 "https://[::1]/x", "https://0.0.0.0/h", "https://1.2.3.4/test",
                                 "http://admin:secret@nas.test/x", "smb://192.168.0.1/IPC$",
                                 "smb://192.168.0.1/share/../folder", "smb://192.168.0.1",
                                 "https://nas.test/%252e%252e", "https://nas.test/a%2Fb", "file:///tmp"])
def test_lan_and_folder_limits(url, monkeypatch):
    monkeypatch.setattr(storage.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("127.0.0.1", 0))])
    config = dict(SMB if url.startswith("smb:") else DAV, url=url)
    with pytest.raises(storage.StorageError) as error, storage.connect(config):
        pytest.fail("unexpected connection")
    assert "private-test" not in str(error.value)


@pytest.fixture
def share(monkeypatch):
    """Model one NAS share, using real smbprotocol query and rename structures."""
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    state = SimpleNamespace(files={"": None, "library": None, "library\\film.mp4": b"movie"},
                            race=False, offline=False, closed=False, reparse=set(), active=set())

    class Connection:
        max_read_size = max_write_size = 3
        supports_encryption = False
        transport = True

        def __init__(self, guid, address, port, require_signing):
            assert address == "192.168.0.15" and port == 445 and require_signing

        def connect(self, timeout):
            assert timeout
            if state.offline:
                raise smb.smb.SMBConnectionClosed("private-test")

        def disconnect(self, close, timeout):
            state.closed = True

        def send(self, message, session, tree):
            assert session == 1 and tree == 2
            message.pack()
            return message

        def receive(self, message):
            if isinstance(message, smb.SMB2QueryInfoRequest):
                full = smb.FileFsFullSizeInformation()
                full["caller_available_units"] = 23
                full["sectors_per_unit"] = 2
                full["bytes_per_sector"] = 4096
                reply = smb.SMB2QueryInfoResponse()
                reply["buffer"] = full.pack()
                return {"data": SimpleNamespace(get_value=reply.pack)}
            assert isinstance(message, smb.SMB2SetInfoRequest)
            data = message["buffer"].get_value()
            handle = state.handle
            if message["file_info_class"].get_value() == smb.FileRenameInformation.INFO_CLASS:
                rename = smb.FileRenameInformation()
                rename.unpack(data)
                assert not rename["replace_if_exists"].get_value()
                target = rename["file_name"].get_value()
                if state.race:
                    state.files[target] = b"other"
                if target in state.files:
                    raise smb.smb.ObjectNameCollision()
                state.files[target] = state.files.pop(handle.name)
                handle.name = target
            else:
                delete = smb.FileDispositionInformation()
                delete.unpack(data)
                assert delete["delete_pending"].get_value() and handle.name.endswith(".part")
                del state.files[handle.name]

    class Session:
        session_id = 1

        def __init__(self, connection, user, password, auth_protocol, require_encryption):
            assert user == SMB["user"] and password == SMB["password"] and auth_protocol == "ntlm"
            self.connection = connection

        def connect(self):
            pass

    class Tree:
        tree_connect_id = 2

        def __init__(self, session, name):
            assert name == "\\\\192.168.0.15\\共享"
            self.session = session

        def connect(self, use_dfs):
            assert not use_dfs

    class Handle:
        last_write_time = now
        file_id = b"x" * 16

        def __init__(self, tree, name):
            self.tree_connect, self.connection, self.name = tree, tree.session.connection, name

        def create(self, level, access, attributes, share, disposition, flags):
            assert flags & smb.CreateOptions.FILE_OPEN_REPARSE_POINT
            if disposition == smb.CreateDisposition.FILE_CREATE:
                assert self.name.endswith(".part") and self.name not in state.files
                assert not share & (smb.ShareAccess.FILE_SHARE_WRITE | smb.ShareAccess.FILE_SHARE_DELETE)
                state.files[self.name] = b""
                state.handle = self
            elif disposition == smb.CreateDisposition.FILE_OPEN_IF:
                state.files.setdefault(self.name, None)
            elif self.name not in state.files:
                raise smb.smb.ObjectNameNotFound()
            else:
                assert not (access & smb.Access.FILE_WRITE_DATA)
            item = state.files[self.name]
            self.file_attributes = smb._DIRECTORY if item is None else 0
            if self.name in state.reparse:
                self.file_attributes |= smb._REPARSE
            self.opened = self.name
            state.active.add(self.opened)
            self.end_of_file = len(item or b"")

        def read(self, offset, length):
            assert length <= 3
            return state.files[self.name][offset:offset + length]

        def write(self, block, offset):
            assert offset == len(state.files[self.name]) and len(block) <= 3
            state.files[self.name] += block
            return len(block)

        def query_directory(self, pattern, kind, flags):
            if not flags:
                raise smb.smb.NoMoreFiles()
            entry = smb.FileDirectoryInformation()
            entry["file_name"] = "film.mp4".encode("utf-16-le")
            entry["last_write_time"] = now
            entry["end_of_file"] = 5
            return [entry]

        def flush(self):
            pass

        def close(self):
            state.active.discard(self.opened)

    monkeypatch.setattr(smb, "_Connection", Connection)
    monkeypatch.setattr(smb, "Session", Session)
    monkeypatch.setattr(smb, "TreeConnect", Tree)
    monkeypatch.setattr(smb, "Open", Handle)
    return state


def test_smb_access_in_one_share_and_no_overwrite(share, roots):
    with storage.connect(dict(SMB, path="library")) as fs, storage.connect(LOCAL) as other:
        assert fs.check() == 23 * 2 * 4096
        movie, = fs.list()
        assert fs.stat("film.mp4") == movie
        with fs.open(movie.name) as file:
            assert file.seek(1) == 1 and file.read() == b"ovie"
        storage.copy(fs, movie.name, other, "local.mp4", movie)
        assert (roots[0] / "local.mp4").read_bytes() == b"movie"
        fs.check(write=True)
        storage.copy(other, "local.mp4", fs, "second/copy.mp4")
        assert share.files["library\\second\\copy.mp4"] == b"movie"
        share.race = True
        with pytest.raises(storage.Conflict):
            fs.write("existing.mp4", b"new data")
        assert share.files["library\\existing.mp4"] == b"other"
        assert not any(p.endswith(".part") for p in share.files)
    assert share.closed


def test_smb_offline_closes_and_redacts(share):
    share.offline = True
    with pytest.raises(storage.StorageError, match="SMB") as error, storage.connect(SMB):
        pytest.fail("unexpected connection")
    assert share.closed and "private-test" not in str(error.value)


def test_smb_pause_between_blocks_removes_staging_file(roots, share):
    (roots[0] / "source.mp4").write_bytes(b"payload")
    with storage.connect(LOCAL) as src, storage.connect(SMB) as dest:
        with pytest.raises(storage.Cancelled):
            storage.copy(src, "source.mp4", dest, "final.mp4", cancelled=lambda: b"pay" in share.files.values())
        assert "final.mp4" not in share.files and not any(key.endswith(".part") for key in share.files)


def test_smb_rejects_reparse_ancestors_even_for_direct_reads_and_writes(share):
    share.reparse.add("library")
    with storage.connect(SMB) as fs:
        with pytest.raises(storage.StorageError, match="链接"):
            fs.open("library/film.mp4")
        with pytest.raises(storage.StorageError, match="链接"):
            fs.write("library/film2.mp4", b"test")
        assert not share.active and "library\\film2.mp4" not in share.files
        share.reparse.clear()
        with fs.open("library/film.mp4") as stream:
            assert share.active == {"library", "library\\film.mp4"}
            assert stream.read() == b"movie"
        assert not share.active


@pytest.fixture
def server(monkeypatch):
    files = {"/共享": None, "/共享/目录": None, "/共享/目录/电影.mp4": b"a" * BLOCK + b"end"}
    state = SimpleNamespace(files=files, requests=[], fail=None, race=False, ranges=True, extra="", etag='"etag"')

    def resource(path):
        data = files[path]
        props = ('<resourcetype><collection/></resourcetype><quota-available-bytes>9999999</quota-available-bytes>'
                 if data is None else f'<resourcetype/><getcontentlength>{len(data)}</getcontentlength>'
                 f'<getetag>{state.etag}</getetag><getlastmodified>Wed, 30 Dec 2026 08:09:00 GMT</getlastmodified>')
        return (f"<response><href>{quote(path)}</href><propstat><prop>{props}</prop>"
                "<status>HTTP/1.1 200 OK</status></propstat></response>")

    def handle(request):
        state.requests.append(request.method)
        assert request.url.host == "192.168.0.10"
        assert request.headers["Host"] == "nas.test:5006" and request.extensions["sni_hostname"] == "nas.test"
        assert request.headers["Authorization"].startswith("Basic ") and "cookie" not in request.headers
        path = request.url.path.rstrip("/")
        if state.fail:
            if state.fail == "timeout":
                raise httpx2.ReadTimeout("private-test")
            return httpx2.Response(state.fail, text="private-test", headers={"Location": "https://elsewhere.test"})
        if request.method == "PROPFIND":
            if path not in files:
                return httpx2.Response(404)
            rows = resource(path)
            if request.headers["Depth"] == "1":
                rows += "".join(resource(p) for p in files if p.rpartition("/")[0] == path) + state.extra
            return httpx2.Response(207, content='<multistatus xmlns="DAV:">' + rows + "</multistatus>",
                                   headers={"Set-Cookie": "test=aaa; Path=/"})
        if request.method == "GET":
            data = files[path]
            if not state.ranges:
                return httpx2.Response(200, content=data)
            start = int(request.headers["Range"].split("=")[1][:-1])
            assert request.headers["If-Match"] == '"etag"'
            return httpx2.Response(206, content=data[start:], headers={
                "Content-Range": f"bytes {start}-{len(data) - 1}/{len(data)}"})
        if request.method == "MKCOL":
            if path in files:
                return httpx2.Response(405)
            files[path] = None
            return httpx2.Response(201)
        if request.method == "PUT":
            assert path not in files and path.endswith(".part") and request.headers["If-None-Match"] == "*"
            files[path] = request.content
            assert len(files[path]) == int(request.headers["Content-Length"])
            return httpx2.Response(201, headers={"ETag": '"etag"'})
        assert request.headers["If-Match"] == '"etag"'
        if request.method == "DELETE":
            assert path.endswith(".part")
            del files[path]
            return httpx2.Response(204)
        assert request.method == "MOVE" and request.headers["Overwrite"] == "F"
        target = unquote(urlsplit(request.headers["Destination"]).path)
        if state.race:
            files[target] = b"other"
            return httpx2.Response(412)
        assert target not in files
        files[target] = files.pop(path)
        return httpx2.Response(201)

    client = httpx2.Client
    monkeypatch.setattr(storage.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("192.168.0.10", 0))])
    monkeypatch.setattr(dav.httpx2, "Client", lambda **kw: client(transport=httpx2.MockTransport(handle), **kw))
    return state


def test_dav_read_only_stream_and_cross_backend_copy(roots, server):
    library, _ = roots
    with storage.connect(DAV) as fs, storage.connect(LOCAL) as local:
        folder, = fs.list()
        assert folder.is_dir and folder.name == "目录"
        movie, = fs.list("目录")
        assert movie.size == BLOCK + 3 and movie.mtime and fs.check() == 9999999
        name = "目录/电影.mp4"
        with fs.open(name) as handle:
            assert handle.seek(BLOCK) == BLOCK and handle.read() == b"end"
            handle.seek(0)
            assert handle.read(2) == b"aa"
        storage.copy(fs, name, local, "video.mp4", movie)
        assert (library / "video.mp4").read_bytes() == server.files["/共享/" + name]
        assert set(server.requests) == {"PROPFIND", "GET"}
        fs.check(write=True)
        storage.copy(local, "video.mp4", fs, "新建/影片.mp4")
        with pytest.raises(storage.Conflict):
            fs.write("新建/影片.mp4", b"collision")
        assert server.files["/共享/新建/影片.mp4"] == (library / "video.mp4").read_bytes()
        assert not any(path.endswith(".part") for path in server.files)


def test_dav_accepts_unquoted_property_only_if_backed_by_matching_strong_put_tag(server):
    with storage.connect(DAV) as fs:
        server.etag = 'etag'
        fs.check(write=True)
        fs.write("dst.mp4", b"my data")
        assert server.files["/共享/dst.mp4"] == b"my data"
        for invalid in ('other', '"changed"', 'W/"etag"', ''):
            server.etag = invalid
            with pytest.raises(storage.StorageError, match="无法验证"):
                fs.write("second.mp4", b"other data")
        assert "/共享/second.mp4" not in server.files
        assert not any(p.endswith(".part") for p in server.files)


def test_dav_never_overwrites_concurrent_file_and_rejects_escaped_response(server):
    with storage.connect(DAV) as fs:
        server.race = True
        with pytest.raises(storage.Conflict):
            fs.write("dst.mp4", b"my data")
        assert server.files["/共享/dst.mp4"] == b"other"
        assert not any(p.endswith(".part") for p in server.files)
        server.extra = "<response><href>/elsewhere/file</href></response>"
        with pytest.raises(storage.StorageError):
            fs.list()
        server.ranges = False
        with fs.open("目录/电影.mp4") as stream, pytest.raises(storage.StorageError, match="拖动"):
            stream.seek(43)
            stream.read(3)


def test_dav_pause_after_upload_does_not_publish_the_file(roots, server):
    (roots[0] / "source.mp4").write_bytes(b"payload")
    with storage.connect(LOCAL) as src, storage.connect(DAV) as dest:
        with pytest.raises(storage.Cancelled):
            storage.copy(src, "source.mp4", dest, "final.mp4", cancelled=lambda: "PUT" in server.requests)
        assert "MOVE" not in server.requests and server.requests[-1] == "DELETE"
        assert not any(path.endswith(".part") for path in server.files)


@pytest.mark.parametrize("failure", [302, 401, 403, 500, "timeout"])
def test_dav_errors_do_not_disclose_secrets_or_follow_redirects(server, failure):
    server.fail = failure
    with storage.connect(DAV) as fs, pytest.raises(storage.StorageError) as error:
        fs.list()
    assert server.requests == ["PROPFIND"]
    assert "private-test" not in str(error.value)
