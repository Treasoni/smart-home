"""Offline tests. The production paths, cloud accounts and NAS are never read."""
import json
import os
from types import SimpleNamespace
from xml.etree import ElementTree as XML

import pytest
from cryptography.fernet import Fernet

from app import fnos_organize as organize
from app.database import connect
from app.fnos_catalog import Card
from app.fnos_jobs import Jobs

MOVIE = dict(id="movie-354", title="春天 & 夏天", year="2024", kind="movie")
TITLE = "春天 & 夏天 (2024) 2160p.mkv"
SHOW = dict(id="tv-275", title="星星", year="2025", kind="tv", season=1, episode=2)
DATA = b"offline test"


@pytest.fixture
def wall(tmp_path, monkeypatch):
    inbox = tmp_path / "inbox"
    media = tmp_path / "library"
    inbox.mkdir()
    media.mkdir()
    monkeypatch.setenv("FNOS_ORGANIZE_INBOX", str(inbox))
    monkeypatch.setenv("FNOS_ORGANIZE_MEDIA", str(media))
    jobs = Jobs(SimpleNamespace(database=tmp_path / "fn.db", values={}, revision=0,
                                box=Fernet(Fernet.generate_key())))
    return organize.Organizer(jobs)


def request_job(wall, target=MOVIE, status="review"):
    card = Card.model_validate(target)
    wall.jobs.seen[card.id] = card.title, card.year
    created, _ = wall.jobs.subscribe(card)
    with connect(wall.database) as db:
        db.execute("UPDATE fn_jobs SET status=? WHERE id=?", (status, created["id"]))
    return created["id"]


def deliver(wall, job, name=TITLE):
    folder = wall.inbox / job
    folder.mkdir()
    path = folder / name
    path.write_bytes(DATA)
    return path


def movie(wall):
    return wall.media / "Movies" / "春天 夏天 (2024) {tmdb-354}"


def test_authorized_movie_idempotent_after_restart(wall):
    job = request_job(wall, dict(MOVIE, quality="4k"))
    source = deliver(wall, job)
    wall.scan()
    assert not list(wall.media.iterdir())
    wall.scan()
    expected = movie(wall)
    video = expected / (expected.name + ".mkv")
    assert video.read_bytes() == source.read_bytes() == DATA
    assert not video.samefile(source)
    assert not list(wall.media.glob("*.part"))
    nfo = XML.parse(expected / "movie.nfo")
    assert nfo.findtext("title") == MOVIE["title"] and nfo.findtext("year") == "2024"
    assert nfo.findtext("tmdbid") == nfo.findtext("uniqueid[@type='tmdb']") == "354"
    assert wall.jobs.get(job)["status"] == "submitted"
    assert wall.jobs.get(job)["next_run"] is None
    assert wall.status()["jobs"][0]["state"] == "published"
    assert str(wall.inbox) not in json.dumps(wall.status())
    video.write_bytes(b"existing")
    restarted = organize.Organizer(wall.jobs)
    restarted.scan()
    restarted.scan()
    assert video.read_bytes() == b"existing"


def test_flat_inbox_only_unambiguous_matching_episodes(wall):
    for episode in (2, 3):
        request_job(wall, dict(SHOW, episode=episode))
        (wall.inbox / f"星星.2025.S01E{episode:02}.1080p.mkv").write_bytes(DATA)
    (wall.inbox / "私人视频.mp4").write_bytes(b"private")
    wall.scan()
    wall.scan()
    folder = wall.media / "Shows" / "星星 (2025) {tmdb-275}"
    assert XML.parse(folder / "tvshow.nfo").findtext("tmdbid") == "275"
    for episode in (2, 3):
        video = next((folder / "Season 01").glob(f"*S01E{episode:02}.mkv"))
        assert video.read_bytes() == DATA
        nfo = XML.parse(video.with_suffix(".nfo"))
        assert nfo.findtext("season") == "1" and nfo.findtext("episode") == str(episode)
    assert len(list(wall.media.rglob("*.mkv"))) == 2
    assert not list(wall.media.rglob("*.mp4"))


@pytest.mark.parametrize("name", [
    "春天 & 夏天 2023.mp4", "春天 & 夏天 2024 1080p.mp4", "春天 & 夏天 2024.mp4",
    "春天 & 夏天 2024 4K 1080p.mp4", "春天 & 夏天 2024 4K [tmdb-123].mp4",
    "春天 & 夏天 2024 4K S01E02.mp4", "春天 & 夏天 2024 4K 花絮.mp4", "下载中.mp4.part",
])
def test_reject_other_editions_and_lower_or_ambiguous_quality(wall, name):
    job = request_job(wall, dict(MOVIE, quality="4k"))
    source = deliver(wall, job, name)
    wall.scan()
    wall.scan()
    assert source.read_bytes() == DATA and not list(wall.media.iterdir())
    assert wall.status()["jobs"][0]["state"] == "blocked"


@pytest.mark.parametrize("kind", ["collision", "multiple", "private", "wrong_number", "symlink", "cancelled"])
def test_skip_ambiguous_or_unrequested_flat_files(wall, kind):
    request_job(wall, status="cancelled" if kind == "cancelled" else "review")
    source = wall.inbox / TITLE
    if kind == "collision":
        request_job(wall, dict(MOVIE, id="movie-345"))
    elif kind == "multiple":
        (wall.inbox / TITLE.replace("2160p", "1080p")).write_bytes(DATA)
    elif kind == "private":
        source = wall.inbox / "春天 & 夏天 2024 家庭记录.mp4"
    elif kind == "wrong_number":
        source = wall.inbox / "春天 & 夏天 2024 tmdb-321.mp4"
    elif kind == "symlink":
        source.symlink_to(wall.inbox / "私人文件")
    source.write_bytes(DATA)
    wall.scan()
    wall.scan()
    assert not list(wall.media.iterdir())


@pytest.mark.parametrize("link", ["input", "output", "hardlink", "source"])
def test_never_follow_links(wall, link, tmp_path):
    job = request_job(wall)
    private = tmp_path / "private"
    private.mkdir()
    data = private / TITLE
    data.write_bytes(DATA)
    if link == "input":
        (wall.inbox / job).symlink_to(private, target_is_directory=True)
    elif link == "output":
        deliver(wall, job)
        (wall.media / "Movies").symlink_to(private, target_is_directory=True)
    else:
        (wall.inbox / job).mkdir()
        if link == "hardlink":
            os.link(data, wall.inbox / job / TITLE)
        else:
            (wall.inbox / job / TITLE).symlink_to(data)
    wall.scan()
    wall.scan()
    assert list(private.iterdir()) == [data] and data.read_bytes() == DATA
    assert not list(wall.media.rglob("*.nfo"))


@pytest.mark.parametrize("existing", ["movie.nfo", "earlier.mp4", "movie.strm"])
def test_collision_preserves_old_files(wall, existing):
    source = deliver(wall, request_job(wall))
    directory = movie(wall)
    directory.mkdir(parents=True)
    previous = directory / existing
    previous.write_bytes(b"old")
    for _ in range(3):
        wall.scan()
    assert source.read_bytes() == DATA and previous.read_bytes() == b"old"
    assert list(directory.iterdir()) == [previous]
    assert wall.status()["jobs"][0]["state"] == "blocked"


@pytest.mark.parametrize("change", ["cancel", "rewrite", "move"])
def test_change_during_copy_must_prevent_publication(wall, monkeypatch, change):
    job = request_job(wall)
    source = deliver(wall, job)
    copy = organize._copy

    def changed(*args):
        copy(*args)
        if change == "cancel":
            with connect(wall.database) as db:
                db.execute("UPDATE fn_jobs SET status='cancelled' WHERE id=?", (job,))
        elif change == "rewrite":
            source.write_bytes(b"changed")
        else:
            source.rename(source.with_suffix(".part"))

    monkeypatch.setattr(organize, "_copy", changed)
    wall.scan()
    wall.scan()
    assert not any(path.is_file() for path in wall.media.rglob("*"))


def test_resume_if_process_lost_sqlite_commit(wall, monkeypatch):
    job = request_job(wall)
    source = wall.inbox / TITLE
    source.write_bytes(DATA)
    link = organize._link

    def interrupted(*args):
        link(*args)
        if args[3].endswith(".mkv"):
            raise InterruptedError

    monkeypatch.setattr(organize, "_link", interrupted)
    wall.scan()
    wall.scan()
    assert wall.jobs.get(job)["status"] == "review"
    video = next(wall.media.rglob("*.mkv"))
    inode = video.stat().st_ino
    restarted = organize.Organizer(wall.jobs)
    restarted.scan()
    restarted.scan()
    assert restarted.jobs.get(job)["status"] == "submitted"
    assert video.stat().st_ino == inode and video.read_bytes() == DATA


def test_real_library_delegates_indexing_to_existing_watcher(wall):
    wall.jobs.store.values.update(FNOS_LIBRARY="{}", FNOS_LIVE=json.dumps(
        dict(url="https://fn.test", token="fixture", library_id="test")))
    job = request_job(wall)
    deliver(wall, job)
    wall.scan()
    wall.scan()
    assert wall.jobs.get(job)["next_run"] is not None
    with connect(wall.database) as db:
        assert db.execute("SELECT count(*) FROM fn_watches WHERE job=?", (job,)).fetchone()[0] == 1


def test_disabled_without_two_distinct_roots(wall, monkeypatch):
    for directory in ("", str(wall.inbox), str(wall.inbox / "nested"), "../relative"):
        monkeypatch.setenv("FNOS_ORGANIZE_MEDIA", directory)
        worker = organize.Organizer(wall.jobs)
        assert worker.status() == {"enabled": False, "jobs": []}


@pytest.mark.parametrize("change", ["another_request", "another_edition", "destination", "other_library"])
def test_changes_during_flat_copy_are_rejected(wall, monkeypatch, change):
    request_job(wall)
    (wall.inbox / TITLE).write_bytes(DATA)
    copy = organize._copy

    def changed(*args):
        copy(*args)
        if change == "another_request":
            request_job(wall, dict(MOVIE, id="movie-123"), "searching")
        elif change == "another_edition":
            (wall.inbox / TITLE.replace("2160p", "1080p")).write_bytes(b"another edition")
        elif change == "other_library":
            wall.jobs.store.values.update(FNOS_LIBRARY="{}", FNOS_LIVE=json.dumps(
                dict(url="https://fn.test", token="fixture", library_id="test")))
        else:
            directory = movie(wall)
            directory.rename(directory.parent / "moved")
            directory.mkdir()

    monkeypatch.setattr(organize, "_copy", changed)
    wall.scan()
    wall.scan()
    assert not any(path.is_file() for path in wall.media.rglob("*"))


def test_existing_nfo_prevents_repeated_expensive_video_copies(wall, monkeypatch):
    deliver(wall, request_job(wall))
    directory = movie(wall)
    directory.mkdir(parents=True)
    nfo = directory / "movie.nfo"
    nfo.write_bytes(organize._layout(Card.model_validate(MOVIE))[2]["movie.nfo"])
    monkeypatch.setattr(organize, "_copy", lambda *args: pytest.fail("colliding video was copied"))
    for _ in range(4):
        wall.scan()
    assert list(directory.iterdir()) == [nfo]


def test_changes_between_polls_require_two_new_observations(wall):
    job = request_job(wall)
    source = deliver(wall, job)
    wall.scan()
    source.write_bytes(b"longer complete video")
    wall.scan()
    assert not list(wall.media.iterdir())
    wall.scan()
    assert next(movie(wall).glob("*.mkv")).read_bytes() == b"longer complete video"


@pytest.mark.parametrize("fast", ["full", "partial", "different_filesystems"])
def test_linux_copy_and_fallback(wall, monkeypatch, fast):
    import errno

    def copy_range(src, dst, count):
        if fast == "different_filesystems":
            raise OSError(errno.EXDEV, "fixture")
        if fast == "partial":
            if os.lseek(src, 0, os.SEEK_CUR) > 0:
                return 0
            count = 3
        return os.write(dst, os.read(src, count))

    monkeypatch.setattr(os, "copy_file_range", copy_range, raising=False)
    deliver(wall, request_job(wall))
    wall.scan()
    wall.scan()
    assert next(movie(wall).glob("*.mkv")).read_bytes() == DATA


def test_lifecycle_with_local_mounts_and_private_admin_endpoint(wall, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app.fnos_main import app

    monkeypatch.setenv("CINEMA_SETUP", "1")
    monkeypatch.setenv("CINEMA_SETUP_DIR", str(tmp_path / "setup"))
    monkeypatch.setenv("CINEMA_PAIRING_CODE", "temporary-pairing-code")
    monkeypatch.setenv("SMART_HOME_DB", str(tmp_path / "server.db"))
    origin = "https://fnos.test:18621"
    path = "/api/admin/fnos/organizer"
    with TestClient(app, base_url=origin, headers={"origin": origin, "x-smart-home": "1"}) as browser:
        assert browser.get(path).status_code in (401, 403)
        assert browser.post("/api/admin/claim", json={
            "code": "temporary-pairing-code", "password": "temporary-test-password",
        }).status_code == 200
        assert browser.get(path).json() == {"enabled": True, "jobs": []}
        assert browser.get("/api/admin/fnos/config").json()["organizer_enabled"] is True
    assert app.state.organizer.stop.is_set()


def test_search_cannot_interrupt_copy_and_failure_releases_lease(wall, monkeypatch):
    job = request_job(wall)
    deliver(wall, job)
    with connect(wall.database) as db:
        db.execute("UPDATE fn_jobs SET next_run=1 WHERE id=?", (job,))

    def failed_copy(*args):
        assert wall.jobs.claim() is None
        raise OSError

    monkeypatch.setattr(organize, "_copy", failed_copy)
    wall.scan()
    wall.scan()
    assert wall.jobs.claim()["id"] == job
    assert not any(path.is_file() for path in wall.media.rglob("*"))


def test_no_publication_for_simulated_libraries(wall):
    wall.jobs.store.values.update(FNOS_LIBRARY=json.dumps(
        dict(library_id="family", scenario="normal", imported=False)))
    deliver(wall, request_job(wall))
    wall.scan()
    wall.scan()
    assert not list(wall.media.iterdir())


def test_preserve_existing_episode_with_different_file_name(wall):
    job = request_job(wall, SHOW)
    deliver(wall, job, "星星.2025.S01E02.1080p.mkv")
    folder = wall.media / "Shows" / "星星 (2025) {tmdb-275}" / "Season 01"
    folder.mkdir(parents=True)
    existing = folder / "旧版 S01E02.mp4"
    existing.write_bytes(b"previous")
    wall.scan()
    wall.scan()
    assert list(folder.iterdir()) == [existing] and existing.read_bytes() == b"previous"
    assert wall.status()["jobs"][0]["state"] == "blocked"


def test_non_nas_players_pause_without_discarding_requests(wall):
    job = request_job(wall)
    source = deliver(wall, job)
    for player in ["infuse", "filmly", "none"]:
        wall.jobs.store.values["FNOS_PLAYER"] = player
        wall.scan()
        wall.scan()
        assert not list(wall.media.iterdir()) and source.read_bytes() == DATA
    wall.jobs.store.values["FNOS_PLAYER"] = "fnos"
    wall.scan()
    wall.scan()
    assert (movie(wall) / "movie.nfo").exists()
