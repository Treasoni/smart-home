"""Real isolated directories, SQLite, administrator and family boundaries. No network."""
import asyncio
import os
import time

import pytest

from app import fnos_library as library, fnos_library_scan as scan
from app.database import connect
from app.fnos_main import app
from test_fnos_jobs import ADMIN, BASE, home
from test_fnos_quality import wall

ADMIN_PATH = ADMIN + "/folders"
LOCAL = "/api/cinema/local"
PLAY = {"x-cinema-action": "local"}
ROOT = {"kind": "local", "root": "library"}
DOWNLOAD = {"kind": "local", "root": "downloads"}


@pytest.fixture
def media(home, tmp_path, monkeypatch):
    async def idle(self):
        await asyncio.Event().wait()
    monkeypatch.setattr(library.Library, "run", idle)
    folder = tmp_path / "films"
    inbox = tmp_path / "inbox"
    folder.mkdir()
    inbox.mkdir()
    monkeypatch.setenv("FNOS_MEDIA_ROOT", str(folder))
    monkeypatch.setenv("FNOS_DOWNLOAD_ROOT", str(inbox))
    return folder, inbox


def edit(wall, route, **values):
    body = {"revision": app.state.setup.revision, **values}
    return wall.post(ADMIN_PATH + "/" + route, json=body)


def add(wall, folder=ROOT, target=None, titles=None):
    preview = edit(wall, "preview", folder=folder, target=target)
    preview.raise_for_status()
    confirmed = edit(wall, "confirm", ticket=preview.json()["ticket"], titles=titles or {})
    confirmed.raise_for_status()
    return confirmed.json()["entries"][-1]["id"]


def run(sid):
    lib = app.state.library
    lib.refresh(sid, lib.records()[sid], "wall")


def test_existing_scan_browse_grant_preview_no_mutations_and_play(media, wall):
    folder, _ = media
    (folder / "剧集").mkdir()
    (folder / "剧集" / "航线.S02E04.mkv").write_bytes(b"episode")
    film = folder / "蓝海.2025.mp4"
    film.write_bytes(b"0123456789")
    (folder / "VID_20250001.mp4").write_bytes(b"private")
    (folder / "访问.mp4").symlink_to(film)
    assert wall.post(ADMIN_PATH + "/browse", json=ROOT).json()["folders"] == ["剧集"]
    assert wall.post(ADMIN_PATH + "/browse", json={**ROOT, "path": "../"}).status_code == 422
    preview = edit(wall, "preview", folder=ROOT).json()
    assert preview["count"] == 2 and preview["unknown"] == [] and preview["review"] == 1
    assert wall.get(LOCAL).json()["items"] == []
    assert edit(wall, "confirm", ticket="0"*32).status_code == 409
    consent = edit(wall, "confirm", ticket=preview["ticket"])
    sid = consent.json()["entries"][0]["id"]
    assert edit(wall, "confirm", ticket=preview["ticket"]).status_code == 409
    run(sid)
    run(sid)
    response = wall.get(LOCAL)
    assert str(folder) not in response.text and ".mp4" not in response.text and "VID" not in response.text
    movies = response.json()["items"]
    assert len(movies) == 2
    assert next(v for v in movies if v["title"] == "航线")["episode"] == 4
    key = next(v for v in movies if v["title"] == "蓝海")["id"]
    linked = wall.post("/api/cinema/fnos/availability", json={"targets": [
        {"id": "movie-381", "kind": "movie", "title": "蓝海", "year": "2025"}]}).json()
    assert linked["results"][0]["local"] == key
    assert wall.post(LOCAL + "/play", json={"id": key}).status_code == 403
    assert wall.post(LOCAL + "/play", headers=PLAY, json={"id": key, "path": str(film)}).status_code == 422
    ticket = wall.post(LOCAL + "/play", headers=PLAY, json={"id": key}).json()["token"]
    url = LOCAL + "/video/" + ticket
    assert wall.head(url).headers["content-length"] == "10"
    response = wall.get(url, headers={"range": "bytes=2-5"})
    assert response.content == b"2345" and response.status_code == 206
    assert response.headers["content-range"] == "bytes 2-5/10"
    assert wall.get(url, headers={"range": "bytes=-2"}).content == b"89"
    assert wall.get(url, headers={"range": "bytes=10-"}).status_code == 416
    assert wall.get(url).content == b"0123456789"
    assert wall.get(url + "0").status_code == 403
    folder.rename(folder.parent / "offline")
    run(sid)
    assert len(wall.get(LOCAL).json()["items"]) == 2
    assert wall.get(url).status_code == 503
    (folder.parent / "offline").rename(folder)
    film.write_bytes(b"replacement")
    assert wall.get(url).status_code == 503
    assert edit(wall, "action", id=sid, action="pause").is_success
    assert wall.get(url).status_code == 404
    assert wall.get(LOCAL).json()["items"] == []
    assert edit(wall, "action", id=sid, action="resume").is_success
    assert edit(wall, "action", id=sid, action="remove").is_success
    assert film.read_bytes() == b"replacement"
    wall.cookies.clear()
    assert wall.get(LOCAL).status_code in (401, 403, 404)
    assert wall.get(ADMIN_PATH).status_code in (401, 403)


def test_no_wishlist_downloads_recheck_before_copy_and_skip_existing(media, wall):
    folder, inbox = media
    timeline = []
    for name in ["蓝海.2025.mp4", "海边.S01E01.mkv", "海边.S01E02.mkv", "IMG_20240601.mp4",
                 "样本.2026.mkv", "仍在下载.2025.mp4", "暂停.2026.mkv", "重名.2025.mkv"]:
        movie = inbox / name
        movie.write_bytes(b"complete")
        os.utime(movie, (time.time()-180, time.time()-180))
        timeline.append(movie)
    (inbox / "仍在下载.2025.mp4.aria2").touch()
    collision = folder / "Movies" / "重名 (2025)" / "重名 (2025).mkv"
    collision.parent.mkdir(parents=True)
    collision.write_bytes(b"existing")
    assert edit(wall, "preview", folder=ROOT, target=ROOT).status_code == 422
    sid = add(wall, DOWNLOAD, ROOT)
    run(sid)
    assert not (folder / "Shows").exists()
    assert wall.get(BASE).json()["items"] == []
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_local_inbox SET observed=0")
    (inbox / "暂停.2026.mkv").write_bytes(b"still writing")
    run(sid)
    run(sid)
    assert all(item.exists() for item in timeline)
    assert collision.read_bytes() == b"existing"
    assert (folder / "Movies" / "蓝海 (2025)" / "蓝海 (2025).mp4").read_bytes() == b"complete"
    assert [v["title"] for v in wall.get(LOCAL).json()["items"]] == sorted(["蓝海", "海边", "海边", "重名"])
    assert wall.get(BASE).json()["items"] == []
    assert len(list(folder.rglob("*.mkv"))) == 3


def test_manual_title_and_local_nfo(media, wall):
    folder, _ = media
    (folder / "clip.mp4").write_bytes(b"film")
    (folder / "film.webm").write_bytes(b"film2")
    (folder / "film.nfo").write_text("<movie><title>好片</title><year>2024</year></movie>")
    sid = add(wall, titles={"clip.mp4": "雨季"})
    run(sid)
    assert {row["title"] for row in wall.get(LOCAL).json()["items"]} == {"好片", "雨季"}
    assert scan.identify("剧名/Season 02/03.mkv", {}) == scan.Film("剧名", "", 2, 3)
    assert scan.identify("影片 2011.mp4", {"year": "2012"}) is None
    (folder / "clip.mp4").write_bytes(b"unreviewed")
    run(sid)
    assert len(wall.get(LOCAL).json()["items"]) == 1
