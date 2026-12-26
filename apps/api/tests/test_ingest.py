"""Exercise the transfer -> mount -> library boundary without contacting real services."""
import time
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient

from app import ingest, jellyfin, providers, transfers
from app.database import connect
from app.main import app
from app.media_types import Choice, Selection, Source
from app.transfer_types import Outcome

HEADERS = {"X-Cinema-Action": "transfer", "Origin": "http://testserver"}
FILM = {"title": "测试影片", "kind": "movie", "tmdb_id": 78, "year": "2025", "external_only": True}
VIDEO = "测试影片 (2025).mp4"
BASE = "/api/cinema/transfers/"
ITEM = "2" * 32
USER = "3" * 32


def pick(client, index=0, film=FILM):
    result = client.post("/api/cinema/resolve", json=film)
    return {"ticket": result.json()["drives"]["items"][index]["transfer"]["ticket"]}


def action(client, ticket, path="status"):
    response = client.post(BASE + path, json=ticket, headers=HEADERS)
    assert response.status_code == 200
    assert all(secret not in response.text for secret in ("demo-cookie", "private-dav", "dav.test", ITEM, VIDEO))
    return response.json()


def finish(client, ticket):
    for _ in range(150):
        result = action(client, ticket)
        if result["status"] != "running" and result.get("ingest") not in ("mounting", "scanning"):
            return result
        time.sleep(0.01)
    pytest.fail("mount worker did not finish")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    env = dict(
        SMART_HOME_DB=str(tmp_path / "api.db"), JELLYFIN_URL="http://jelly.test/base",
        JELLYFIN_API_KEY="private-key", JELLYFIN_USER_ID=USER, JELLYFIN_CREATE_LIBRARIES="false",
        JELLYFIN_MOUNT_ROOT="/jelly", CINEMA_MOUNT_ROOT=str(tmp_path / "catalog"),
        CINEMA_STREAM_ORIGIN="http://api:8000", CINEMA_DAV_URL="https://dav.test/dav",
        CINEMA_DAV_USER="reader", CINEMA_DAV_PASSWORD="private-dav", PAN115_DAV_PATH="/115",
        QUARK_DAV_PATH="/quark", BAIDU_DAV_PATH="/baidu",
        PAN115_COOKIE="session=demo-cookie", PAN115_FOLDER_ID="20", QUARK_COOKIE="session=demo-cookie",
        QUARK_FOLDER_ID="0", BAIDU_COOKIE="BDUSS=demo-cookie", BAIDU_FOLDER_PATH="/影视",
    )
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(ingest, "SCAN_DELAYS", (0, 0))
    monkeypatch.setattr(ingest, "DISCOVERY_DELAYS", (0, 0))
    driver = AsyncMock(return_value=Outcome("saved", roots=(VIDEO,)))
    for module in transfers.DRIVERS.values():
        monkeypatch.setattr(module, "transfer", driver)
    rows = [("115 网盘", "115.com"), ("夸克网盘", "pan.quark.cn"), ("百度网盘", "pan.baidu.com")]

    async def search(film):
        return Source(status="found", items=[Choice(label=film.title, provider=name,
                      url=f"https://{host}/s/1mock?pwd=1234") for name, host in rows])
    monkeypatch.setattr(providers, "search_drives", search)
    monkeypatch.setattr(providers, "search_online", AsyncMock(return_value=Source(status="empty")))
    inspect = AsyncMock(return_value=[VIDEO])
    snapshot = AsyncMock(return_value=set())
    monkeypatch.setattr(ingest.WebDAV, "discover", inspect)
    monkeypatch.setattr(ingest.WebDAV, "top_names", snapshot)
    requests = []
    flags = set()
    files = tmp_path / "catalog"

    def respond(req):
        requests.append(req)
        assert req.url.host == "jelly.test" and "private-key" in req.headers["Authorization"]
        if req.url.path == "/base/Library/VirtualFolders":
            if req.method == "GET":
                return httpx2.Response(200, json=[])
            assert req.url.params["paths"] == "/jelly/Movies"
            assert req.url.params["collectionType"] == "movies"
            return httpx2.Response(204)
        if req.url.path == "/base/Library/Refresh":
            assert req.method == "POST" and list(files.rglob("*.strm"))
            return httpx2.Response(403 if "denied" in flags else 204)
        if req.url.path == "/base/Items":
            assert req.url.params["userId"] == USER
            rows = []
            if "empty" not in flags:
                for entry in files.rglob("*.strm"):
                    path = "/jelly/" + entry.relative_to(files).as_posix()
                    rows.append({"Id": ITEM, "Type": "Movie", "ProviderIds": {"Tmdb": "78"},
                                 "Path": "/another.strm" if "different" in flags else path})
            return httpx2.Response(200, json={"Items": rows, "TotalRecordCount": len(rows)})
        assert req.url.path == f"/base/Videos/{ITEM}/stream"
        if "offline" in flags:
            return httpx2.Response(502)
        return httpx2.Response(206, content=b"x", headers={"Content-Type": "video/mp4", "Content-Range": "bytes 0-0/8"})

    real = jellyfin.Jellyfin
    monkeypatch.setattr(jellyfin, "Jellyfin", lambda: real(transport=httpx2.MockTransport(respond)))
    return driver, inspect, snapshot, requests, flags, files


@pytest.mark.parametrize("index", [0, 1, 2])
def test_accepted_transfer_discovers_and_refreshes_without_exposing_paths(setup, index):
    driver, inspect, snapshot, requests, flags, files = setup
    driver.return_value = Outcome("submitted", roots=(VIDEO,))
    inspect.side_effect = [FileNotFoundError(), [VIDEO]]
    with TestClient(app) as client:
        ticket = pick(client, index)
        assert not inspect.called and not requests
        action(client, ticket, "start")
        result = finish(client, ticket)
        assert result["status"] == "submitted" and result["ingest"] == "ready"
        assert inspect.await_count == 2 and snapshot.await_count == int(index == 2)
        video = result["playback"][0]["url"]
        assert video.startswith("/api/cinema/play/") and client.get(video).content == b"x"
        links = list(files.rglob("*.strm"))
        assert len(links) == 1 and not list(files.rglob("*.mp4"))
        link = links[0].read_text()
        assert link.startswith("http://api:8000/internal/cinema/") and link.endswith(".mp4")
        assert "private" not in link and "测试影片" not in link
        assert not any("VirtualFolders" in r.url.path for r in requests)
        action(client, ticket, "start")
        assert "ingest" not in action(client, pick(client, index, {**FILM, "tmdb_id": 56}))
    with TestClient(app) as client:
        fresh = action(client, pick(client, index))
        assert fresh["ingest"] == "ready" and fresh["playback"][0]["url"] != video
        assert client.get(video).status_code == 404
        driver.assert_awaited_once()
        assert inspect.await_count == 2


@pytest.mark.parametrize(("flag", "stage"), [
    ("empty", "timeout"), ("different", "timeout"), ("offline", "scan_failed"), ("denied", "scan_failed"),
    ("unmounted", "mount_failed"), ("unrelated", "no_match"),
])
def test_rescan_reuses_stable_mount_and_never_resubmits(setup, flag, stage):
    driver, inspect, _, requests, flags, files = setup
    flags.add(flag)
    if flag == "unmounted":
        inspect.side_effect = FileNotFoundError()
    if flag == "unrelated":
        inspect.return_value = ["其他影片.mp4"]
    with TestClient(app) as client:
        ticket = pick(client)
        assert action(client, ticket, "rescan")["status"] == "ready"
        assert not driver.called
        action(client, ticket, "start")
        failed = finish(client, ticket)
        assert failed["status"] == "saved" and failed["ingest"] == stage and "playback" not in failed
        if stage in ("mount_failed", "no_match"):
            assert not requests
        first = [f.read_text() for f in files.rglob("*.strm")]
        assert client.post(BASE + "rescan", json=ticket).status_code == 403
        flags.clear()
        inspect.side_effect = None
        inspect.return_value = [VIDEO]
        assert action(client, ticket, "rescan")["ingest"] == "mounting"
        assert finish(client, ticket)["ingest"] == "ready"
        if first:
            assert first == [f.read_text() for f in files.rglob("*.strm")]
        driver.assert_awaited_once()


@pytest.mark.parametrize("reason", ["unknown", "failed", "missing", "cookie", "conflict", "snapshot", "invalid", "duplicate"])
def test_unsafe_or_unconfigured_receipts_do_not_generate_files(setup, reason, monkeypatch):
    driver, inspect, snapshot, requests, _, files = setup
    if reason in ("unknown", "failed"):
        driver.return_value = Outcome(reason, roots=(VIDEO,))
    if reason == "missing":
        driver.return_value = Outcome("saved")
    if reason == "cookie":
        monkeypatch.delenv("CINEMA_DAV_PASSWORD")
    if reason == "duplicate":
        monkeypatch.setenv("QUARK_DAV_PATH", "/baidu/")
    if reason == "invalid":
        monkeypatch.setenv("CINEMA_STREAM_ORIGIN", "http://user:pass@server")
    if reason in ("conflict", "snapshot"):
        driver.return_value = Outcome("submitted", roots=(VIDEO,))
        if reason == "conflict":
            snapshot.return_value = {VIDEO}
        else:
            snapshot.side_effect = OSError()
    with TestClient(app) as client:
        ticket = pick(client, 2)
        action(client, ticket, "start")
        assert "ingest" not in finish(client, ticket)
        assert not requests and not inspect.called and not files.exists()


def test_recover_interrupted_scan_and_invalidate_negative_cache(setup, monkeypatch):
    driver, _, _, requests, flags, files = setup
    monkeypatch.setenv("JELLYFIN_CREATE_LIBRARIES", "true")
    with TestClient(app) as client:
        assert client.portal.call(app.state.jellyfin.lookup, Selection(**FILM)).status == "empty"
        ticket = pick(client)
        action(client, ticket, "start")
        assert finish(client, ticket)["ingest"] == "ready"
        assert client.portal.call(app.state.jellyfin.lookup, Selection(**FILM)).status == "found"
        assert any(r.url.path.endswith("/VirtualFolders") and r.method == "POST" for r in requests)
        with connect(app.state.db_path) as db:
            db.execute("UPDATE cinema_mounts SET stage='scanning'")
    with TestClient(app) as client:
        ticket = pick(client)
        assert finish(client, ticket)["ingest"] == "ready"
        assert len(list(files.rglob("*.strm"))) == 1
        driver.assert_awaited_once()


def test_internal_stream_relay_is_bound_to_the_original_drive_identity(setup, monkeypatch):
    *_, files = setup
    with TestClient(app) as client:
        ticket = pick(client)
        action(client, ticket, "start")
        assert finish(client, ticket)["ingest"] == "ready"
        url = urlsplit(next(files.rglob("*.strm")).read_text()).path
        read = AsyncMock(return_value=httpx2.Response(206, content=b"abcd", headers={
            "Content-Range": "bytes 2-5/9", "Content-Type": "video/mp4", "Set-Cookie": "test=private",
        }))
        monkeypatch.setattr(app.state.mounts.dav, "open_stream", read)
        assert client.get(url + "x").status_code == 404
        assert client.get("/internal/cinema/unknown.mp4").status_code == 404
        response = client.get(url, headers={"Range": "bytes=2-5"})
        assert response.status_code == 206 and response.content == b"abcd"
        assert "Set-Cookie" not in response.headers
        read.assert_awaited_once_with("115", VIDEO, "GET", "bytes=2-5")
    monkeypatch.setenv("PAN115_PROFILE", "switched")
    with TestClient(app) as client:
        assert client.get(url).status_code == 404
