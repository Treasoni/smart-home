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
    "<movie><title>同年错名</title><year>2022</year><tmdbid>123</tmdbid></movie>",
    "<movie><title>蓝海</title><tmdbid>123</tmdbid><uniqueid type='tmdb'>456</uniqueid></movie>",
    "<movie><title>蓝海</title><uniqueid type='tmdb'>-1</uniqueid></movie>",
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


def test_same_year_conflict_requires_full_review_and_season_folder_can_supply_markers():
    path = "回声 (2024)/错片名.2024.2160p.mkv"
    assert scan.identify(path, {}) is None
    assert scan.identify(path, {}, "覆盖片名") is None
    assert scan.correction(path, title="回声", year="2024", tmdb=123) == scan.Film("回声", "2024", tmdb=123)
    assert scan.correction("相机/错片名.mp4", title="回声") is None
    assert scan.correction(path, title="回声", tmdb=True) is None
    assert scan.correction(path, title="回声", season=1) is None
    assert scan.identify("回声 (2024)/第二季/第3集.1080p.mp4", {}) == scan.Film("回声", "2024", 2, 3)
    assert scan.identify("回声 (2024) S02/EP04.mp4", {}) == scan.Film("回声", "2024", 2, 4)
    assert scan.identify("回声 (2024)/Season 02/别名.S02E04.mp4", {}) is None
    assert scan.identify("待整理/S01E02.mp4", {}) is None


def test_copy_matching_subtitles_versions_and_skip_identical_bytes(media):
    store, inbox, library = media
    title = "归途.2024.1080p"
    for parent, data in [("A", b"main"), ("B", b"edit"), ("C", b"main"), ("F", b"edit")]:
        write(inbox / parent / (title + ".mkv"), data)
    write(inbox / "A" / (title + ".zh-Hans.srt"), b"captions")
    write(inbox / "A" / (title + ".en.ass"), b"later")
    write(inbox / "A" / (title + ".en.ass.aria2"))
    write(inbox / "A" / "别人的字幕.srt")
    write(inbox / "D" / "归途.2024.4K.mkv", b"4k")
    observe(store, CONFIG)
    result = organize(store, CONFIG)
    assert "已复制 3 部" in result and "字幕 1 个" in result and "重复跳过 2 部" in result
    assert {p.read_bytes() for p in library.rglob("*.mkv")} == {b"main", b"edit", b"4k"}
    caption, = library.rglob("*.srt")
    assert caption.read_bytes() == b"captions"
    assert caption.with_name(caption.name.replace(".zh-Hans.srt", ".mkv")).read_bytes() == b"main"
    assert not list(library.rglob("*.ass"))
    (inbox / "A" / (title + ".en.ass.aria2")).unlink()
    observe(store, CONFIG)
    assert "字幕 1 个" in organize(store, CONFIG)
    assert "已复制 0 部" in organize(store, CONFIG)
    assert len(list(library.rglob("*.mkv"))) == 3
    assert len(list(inbox.rglob("*.mkv"))) == 5
    assert next(library.rglob("*.ass")).read_bytes() == b"later"
    assert titles(store, CONFIG) == {"归途"}


def test_paged_preview_and_filter_never_expose_excluded_files(media, monkeypatch):
    _, inbox, _ = media
    monkeypatch.setattr(scan, "PAGE", 2)
    for name in ["一.2020.mkv", "二.2021.mp4", "片名不明.mp4", "VID_20200909.mp4"]:
        write(inbox / name)
    first = scan.show_preview(CONFIG)
    second = scan.show_preview(CONFIG, 1)
    assert first["more"] and not second["more"] and first["total"] == 3
    assert len({row["path"] for row in first["rows"] + second["rows"]}) == 3
    assert scan.show_preview(CONFIG, unresolved=True)["rows"][0]["path"] == "片名不明.mp4"
    assert scan.show_preview(CONFIG, query="2021")["total"] == 1


def test_nfo_originaltitle_and_tvshow_ids_do_not_consume_episode_ids(media):
    _, inbox, _ = media
    write(inbox / "Blue.Sea.2025.mkv")
    (inbox / "Blue.Sea.2025.nfo").write_text(
        "<movie><title>蓝海</title><originaltitle>Blue Sea</originaltitle><year>2025</year>"
        "<uniqueid type='imdb'>tt0001</uniqueid><uniqueid type='tmdb'>123</uniqueid></movie>")
    show = inbox / "轨道 (2024) {tmdb-1999}"
    episode = show / "Season 02" / "E01.mkv"
    write(episode)
    (show / "tvshow.nfo").write_text(
        "<tvshow><title>轨道</title><year>2024</year><tmdbid>1999</tmdbid>"
        "<uniqueid type='tmdb'>1999</uniqueid></tvshow>")
    episode.with_suffix(".nfo").write_text(
        "<episodedetails><title>引子</title><showtitle>轨道</showtitle><year>2026</year>"
        "<season>2</season><episode>1</episode><uniqueid type='tmdb'>777</uniqueid></episodedetails>")
    result = scan.show_preview(CONFIG)
    assert {(f["title"], f["year"], f["tmdb"]) for f in result["sample"]} == {
        ("蓝海", "2025", 123), ("轨道", "2024", 1999)}
    assert scan.identify("蓝海 (2025) {tmdb-999}/蓝海.2025.mkv", {"tmdb": 123}) is None
    assert scan.identify("蓝海.2025.[tmdb-1999].mkv", {}) == scan.Film("蓝海", "2025", tmdb=1999)
    assert scan.Film("蓝海", "2025", tmdb=123).destination("f.mkv") != (
        scan.Film("蓝海", "2025", tmdb=987).destination("f.mkv"))
