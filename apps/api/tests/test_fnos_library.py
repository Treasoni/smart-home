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


def test_review_existing_folder_only_corrects_displayed_unchanged_versions(media, wall):
    folder, _ = media
    part = folder / "长夜 (2023)" / "第二季"
    part.mkdir(parents=True)
    one, two = part / "错片名.S02E01.mkv", part / "第02集.mkv"
    one.write_bytes(b"one")
    two.write_bytes(b"two")
    (folder / "DCIM_20241103.mp4").write_bytes(b"private")
    sid = add(wall)
    run(sid)
    preview = edit(wall, "review", id=sid).json()
    assert preview["count"] == 1 and preview["review"] == 2 and preview["skipped"] == 1
    assert len(preview["rows"]) == 2 and all("version" not in x for x in preview["rows"])
    assert "DCIM" not in str(preview)
    paths = [str(file.relative_to(folder)) for file in (one, two)]
    changes = {path: dict(title="夜航", year="2024", season=3, episode=i, tmdb=888)
               for i, path in enumerate(paths, 1)}

    def save(ticket, edits):
        return edit(wall, "confirm", ticket=ticket, edits=edits)

    assert save(preview["ticket"], {"DCIM_20241103.mp4": {"title": "测试"}}).status_code == 422
    assert save(preview["ticket"], {paths[1]: {"title": "密码=test"}}).status_code == 422
    assert save(preview["ticket"], {paths[1]: {"title": "夜航", "tmdb": -1}}).status_code == 422
    two.write_bytes(b"changed")
    assert save(preview["ticket"], changes).status_code == 422
    assert not app.state.library.records()[sid]["overrides"]
    filtered = edit(wall, "review", id=sid, unresolved=True).json()
    assert [row["path"] for row in filtered["rows"]] == [paths[0]]
    assert save(filtered["ticket"], changes).status_code == 422
    preview = edit(wall, "review", id=sid).json()
    assert save(preview["ticket"], changes).is_success
    assert save(preview["ticket"], changes).status_code == 409
    run(sid)
    assert len(app.state.library.records()) == 1
    items = wall.get(LOCAL).json()["items"]
    assert [(i["title"], i["year"], i["season"], i["episode"], i["tmdb"]) for i in items] == [
        ("夜航", "2024", 3, 1, 888), ("夜航", "2024", 3, 2, 888)]
    assert "mkv" not in str(items)
    data = wall.post("/api/cinema/fnos/availability", json={"targets": [
        {"id": "tv-888", "kind": "tv", "title": "Alternate", "year": "2024"}]}).json()["results"][0]
    assert data["local"] == items[0]["id"]
    assert data["episodes"] == [{"season": 3, "episode": 1}, {"season": 3, "episode": 2}]
    one.write_bytes(b"unreviewed")
    run(sid)
    assert wall.get(LOCAL).json()["items"] == items[1:]
    assert two.read_bytes() == b"changed"


def test_review_source_and_copy_do_not_rename_or_recopy(media, wall):
    folder, inbox = media
    path = inbox / "误名.2024.1080p.mp4"
    path.write_bytes(b"original")
    os.utime(path, (time.time()-180, time.time()-180))
    sid = add(wall, DOWNLOAD, ROOT)
    run(sid)
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_local_inbox SET observed=0")
    run(sid)
    copy, = folder.rglob("*.mp4")
    for target, before, after in [(False, "误名", "秋分"), (True, "秋分", "秋分之夜")]:
        if target:
            path.unlink()
        data = edit(wall, "review", id=sid, target=target).json()
        row, = data["rows"]
        assert row["match"]["title"] == before
        assert edit(wall, "confirm", ticket=data["ticket"], edits={row["path"]: {"title": after}}).is_success
        run(sid)
        movie, = wall.get(LOCAL).json()["items"]
        assert movie["title"] == after and movie["quality"] == "1080p"
        assert list(folder.rglob("*.mp4")) == [copy]
        assert copy.read_bytes() == b"original"


def test_same_poster_versions_have_distinct_opaque_playback_ids(media, wall):
    folder, _ = media
    for grade in ["720p", "4k", "1080p"]:
        (folder / f"同一部.2024.{grade}.mp4").write_bytes(grade.encode())
    run(add(wall))
    movies = wall.get(LOCAL).json()["items"]
    assert [movie["quality"] for movie in movies] == ["4k", "1080p", "720p"]
    assert "path" not in str(movies) and "version" not in str(movies)
    for item in movies:
        ticket = wall.post(LOCAL + "/play", headers=PLAY, json={"id": item["id"]}).json()["token"]
        assert wall.get(LOCAL + "/video/" + ticket).content == item["quality"].encode()


def test_known_ids_disambiguate_same_year_and_title_without_claiming_unknown_versions(media, wall):
    folder, _ = media
    for grade in ["4k", "1080p", "720p"]:
        (folder / f"夜曲.2024.{grade}.mp4").write_bytes(grade.encode())
    (folder / "夜曲.2024.1080p.nfo").write_text("<movie><title>夜曲</title><tmdbid>123</tmdbid></movie>")
    sid = add(wall)
    run(sid)
    movies = wall.get(LOCAL).json()["items"]
    assert {i["tmdb"] or i["group"] for i in movies} == {123}
    (folder / "夜曲.2024.720p.nfo").write_text(
        "<movie><title>夜曲</title><uniqueid type='tmdb'>456</uniqueid></movie>")
    run(sid)
    movies = wall.get(LOCAL).json()["items"]
    assert all(i.get("ambiguous") and not i.get("group") for i in movies)
    assert [i["tmdb"] for i in movies] == [None, 123, 456]
    results = wall.post("/api/cinema/fnos/availability", json={"targets": [
        {"id": "movie-" + code, "kind": "movie", "title": "夜曲", "year": "2024"}
        for code in ("123", "456", "999")]}).json()["results"]
    assert results[0]["local"] == movies[1]["id"]
    assert results[1]["local"] == movies[2]["id"]
    assert "local" not in results[2]


def test_ignore_and_restore_are_version_bound_and_preserve_reviewed_metadata(media, wall):
    folder, _ = media
    path = folder / "误名.2024.mkv"
    path.write_bytes(b"first")
    before = edit(wall, "preview", folder=ROOT).json()
    assert edit(wall, "confirm", ticket=before["ticket"], ignored={"other.mkv": True}).status_code == 422
    added = edit(wall, "confirm", ticket=before["ticket"], ignored={path.name: True},
                 edits={path.name: {"title": "夏至", "year": "2024"}})
    sid = added.json()["entries"][0]["id"]
    run(sid)
    assert wall.get(LOCAL).json()["items"] == []
    for ignored in (False, True):
        data = edit(wall, "review", id=sid).json()
        assert data["rows"][0]["ignored"] is not ignored
        assert edit(wall, "confirm", ticket=data["ticket"], ignored={path.name: ignored}).is_success
        run(sid)
        assert [film["title"] for film in wall.get(LOCAL).json()["items"]] == ([] if ignored else ["夏至"])
    assert path.read_bytes() == b"first"
    path.write_bytes(b"replacement")
    run(sid)
    assert wall.get(LOCAL).json()["items"][0]["title"] == "误名"


def test_cautious_copy_requires_fresh_one_time_confirmation(media, wall):
    from app import fnos_steward
    folder, inbox = media
    app.state.setup.save({fnos_steward.MODE: "cautious"})
    for name in ("蓝海.2025.mp4", "蓝海.2025.chs.srt"):
        path = inbox / name
        path.write_bytes(b"complete")
        os.utime(path, (time.time() - 180, time.time() - 180))
    sid = add(wall, DOWNLOAD, ROOT)
    run(sid)
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_local_inbox SET observed=0")
    run(sid)
    assert not list(folder.rglob("*.mp4"))
    assert edit(wall, "action", id=sid, action="copy_once").status_code == 409
    request = dict(id=sid, action="copy_once", confirmed=True)
    edit(wall, "action", **request).raise_for_status()
    assert edit(wall, "action", **request).status_code == 409
    run(sid)
    assert len(list(folder.rglob("*.mp4"))) == len(list(folder.rglob("*.srt"))) == 1
    new = inbox / "海风.2025.mp4"
    new.write_bytes(b"new")
    os.utime(new, (time.time() - 180, time.time() - 180))
    run(sid)
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_local_inbox SET observed=0")
    run(sid)
    assert len(list(folder.rglob("*.mp4"))) == 1 and new.read_bytes() == b"new"
