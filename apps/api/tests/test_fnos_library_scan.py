"""Local recognition, reviewed titles and pause/resume with isolated, synthetic files."""
import json
import os
import time
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from app import fnos_library_scan as scan, fnos_storage as storage
from app.database import connect

CONFIG = {"folder": {"kind": "local", "root": "downloads"}, "target": {"kind": "local", "root": "library"}}
SOURCE = "test-download"
SCOPE = "home"


@pytest.fixture
def media(tmp_path, monkeypatch):
    store = SimpleNamespace(database=tmp_path / "test.db", box=Fernet(Fernet.generate_key()))
    scan.initialize(store)
    with connect(store.database) as db:
        db.execute("CREATE TABLE fn_jobs(id TEXT, target TEXT, library TEXT, status TEXT)")
    inbox, library = tmp_path / "downloads", tmp_path / "library"
    inbox.mkdir()
    library.mkdir()
    monkeypatch.setenv("FNOS_MEDIA_ROOT", str(library))
    monkeypatch.setenv("FNOS_DOWNLOAD_ROOT", str(inbox))
    return store, inbox, library


def write(path, data=b"complete"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (time.time() - 120, time.time() - 120))


def organize(store, config, cancelled=lambda: False):
    return scan.organize(store, SOURCE, config, cancelled, lambda _: None)


def observe(store, config):
    organize(store, config)
    with connect(store.database) as db:
        db.execute("UPDATE fn_local_inbox SET observed=0")


def titles(store, config):
    scan.scan_folder(store, SOURCE, config, SCOPE, lambda: False)
    with connect(store.database) as db:
        return {json.loads(store.box.decrypt(r["info"]))["title"] for r in db.execute("SELECT info FROM fn_local_media")}


def test_imported_film_uses_encrypted_version_bound_title_after_source_removal(media):
    store, inbox, library = media
    write(inbox / "manual.mp4")
    write(inbox / "named.mkv")
    (inbox / "named.NFO").write_text("<movie><title>纸船</title></movie>")
    entry, = scan.show_preview(CONFIG)["unknown"]
    config = dict(CONFIG, overrides={entry["path"]: {"version": entry["version"], "title": "Harbor Song"}})
    observe(store, config)
    assert "已复制 2 部" in organize(store, config)
    assert titles(store, config) == {"Harbor Song", "纸船"}
    assert (inbox / "manual.mp4").read_bytes() == b"complete"
    with connect(store.database) as db:
        rows = db.execute("SELECT * FROM fn_local_imported").fetchall()
        assert len(rows) == 2
        assert all(b"Harbor Song" not in r["info"] and "mp4" not in r["item"] for r in rows)
    for name in inbox.iterdir():
        name.unlink()
    assert titles(store, config) == {"Harbor Song", "纸船"}
    output = library / "Movies" / "Harbor Song" / "Harbor Song.mp4"
    output.write_bytes(b"another film")
    assert titles(store, config) == {"纸船"}


def test_pause_during_transfer_aborts_temp_file_and_resume_restarts(media, monkeypatch):
    store, inbox, library = media
    payload = b"a" * (storage.BLOCK * 4)
    write(inbox / "孤帆.2025.mp4", payload)
    observe(store, CONFIG)
    reader = storage.Local._reader
    reads = []

    def tracking(self, path):
        stream = reader(self, path)
        original = stream.read_at

        def tracked(offset, size):
            reads.append(offset)
            return original(offset, size)

        stream.read_at = tracked
        return stream

    monkeypatch.setattr(storage.Local, "_reader", tracking)
    assert organize(store, CONFIG, lambda: len(reads) >= 2) is None
    assert reads == [0, storage.BLOCK]
    assert not [path for path in library.rglob("*") if path.is_file()]
    assert titles(store, CONFIG) == set()
    assert "已复制 1 部" in organize(store, CONFIG)
    assert (inbox / "孤帆.2025.mp4").read_bytes() == next(library.rglob("*.mp4")).read_bytes() == payload


def test_dated_folders_and_local_sidecars_without_tmdb(media):
    _, inbox, _ = media
    write(inbox / "蓝海 (2025)" / "movie.mkv")
    write(inbox / "蓝海 (2025)" / "trailer.mkv")
    write(inbox / "潮汐.2020" / "潮汐.1080p.mkv")
    write(inbox / "mixed" / "clip.mp4")
    (inbox / "mixed" / "movie.NFO").write_text(
        "<movie><originaltitle>春雨</originaltitle><premiered>2023-01-01</premiered></movie>")
    write(inbox / "轨道 (2024)" / "Season 01" / "E03.mkv")
    preview = scan.show_preview(CONFIG)
    assert {(v["title"], v["year"], v["episode"]) for v in preview["sample"]} == {
        ("蓝海", "2025", 0), ("潮汐", "2020", 0), ("春雨", "2023", 0), ("轨道", "2024", 3)}
    assert preview["review"] == 1 and preview["unknown"] == []
    write(inbox / "蓝海 (2025)" / "main.mkv")
    assert scan.show_preview(CONFIG)["count"] == 3
    assert scan.identify("轨道.S01E03-1080p.mkv", {}) == scan.Film("轨道", "", 1, 3)


def test_active_downloader_sidecars_ignore_case(media):
    _, inbox, _ = media
    for marker in (".ARIA2", ".!qB", ".CRDOWNLOAD"):
        name = "未完成.2025.mp4"
        write(inbox / name)
        sidecar = inbox / (name + marker)
        sidecar.touch()
        preview = scan.show_preview(CONFIG)
        assert preview["count"] == preview["review"] == 0
        sidecar.unlink()


def test_preview_offers_only_films_that_can_be_fixed_with_a_title(media):
    _, inbox, _ = media
    for name in ["manual.mp4", "VID_20240606.mp4", "海岛.2024.strm.mp4", "样本.2026.mkv",
                 "DCIM/旅行.2023.mp4", "海岸.S01E01-E02.mp4", "浪花.2020.2021.mp4"]:
        write(inbox / name)
    (inbox / "VID_20240606.nfo").write_text("<movie><title>蓝海</title></movie>")
    preview = scan.show_preview(CONFIG)
    assert preview["count"] == 0 and preview["review"] == 7
    assert [item["path"] for item in preview["unknown"]] == ["manual.mp4"]


@pytest.mark.parametrize("xml", [
    "<movie><title>https://nas.test/private</title></movie>",
    "<movie><title>片源密码=private-test</title></movie>",
    "<movie><title>甲</title><title>乙</title></movie>",
    "<movie><year>2022</year><releasedate>2021-05-01</releasedate></movie>",
    "<movie><title>蓝海</title><year>2023</year></movie>",
    "<episodedetails><title>剧集</title></episodedetails>",
])
def test_untrusted_or_conflicting_sidecar_cannot_publish_a_movie(media, xml):
    _, inbox, _ = media
    write(inbox / "蓝海.2022.mkv")
    (inbox / "蓝海.2022.nfo").write_text(xml)
    preview = scan.show_preview(CONFIG)
    assert preview["count"] == 0 and preview["unknown"] == []


@pytest.mark.parametrize("name", ["蓝海 (2025)/movie.2020.mkv", "蓝海 (2025)/蓝海.2021.mp4",
                                  "归途.S01E01E02.mp4", "归途.第1季第1集、第2集.mp4"])
def test_ambiguous_markers_not_overridden_by_administrator_title(name):
    assert scan.identify(name, {}, "指定片名") is None
