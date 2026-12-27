"""Opt-in local handoff. Only the producer writes to the dedicated inbox.

The producer must finish a download before renaming it to its final extension.
This worker never downloads from a share, edits the source, or calls a scraper.
"""
import asyncio
import errno
import json
import logging
import os
import re
import sqlite3
import stat
import threading
import time
from collections import defaultdict
from contextlib import ExitStack, contextmanager, suppress
from itertools import islice
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

from . import catalog, fnos_acquire, fnos_quality
from .database import connect
from .fnos_catalog import Card, EXAMPLES
from .fnos_drive import File
from .fnos_sources import _VIDEO
from .media_types import Selection

POLL = 5
PUBLISHED = "视频和 NFO 已整理，等待飞牛影视自动收录"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_organized (
    job TEXT PRIMARY KEY REFERENCES fn_jobs(id), state TEXT NOT NULL, message TEXT NOT NULL,
    receipt TEXT
);
"""
_PENDING = """SELECT j.*, o.receipt FROM fn_jobs j LEFT JOIN fn_organized o ON j.id=o.job
              WHERE j.library=? AND j.status IN ('review','submitted','waiting')
              AND j.film NOT LIKE 'sample-%' AND coalesce(o.state,'')!='published'
              AND NOT EXISTS (SELECT 1 FROM fn_operations WHERE job=j.id)"""
if os.name == "posix":
    import fcntl
    _DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    _READ = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
_TAG = re.compile(r"s\d+e\d+|第\d+季第\d+集|4k|2160p|1080p|720p|uhd|fhd|web|dl|"
                  r"bluray|remux|hevc|x26[45]|h26[45]|hdr10?|hdr|dv|aac|atmos")


class Refused(Exception):
    """Messages must never contain user-supplied paths or file names."""


@contextmanager
def _directory(path, *, parent=None, create=False):
    """Pin each component with openat, including ancestors of the two mounts."""
    fd = os.open("/", _DIR) if parent is None else os.dup(parent)
    try:
        for part in Path(path).parts:
            if part == "/" and parent is None:
                continue
            if part in ("..", "/", "//"):
                raise Refused("目录配置无效")
            if create:
                with suppress(FileExistsError):
                    os.mkdir(part, 0o755, dir_fd=fd)
            new = os.open(part, _DIR, dir_fd=fd)
            os.close(fd)
            fd = new
        yield fd
    finally:
        os.close(fd)


def _fingerprint(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def _sources(inbox, cards):
    # The flat inbox is deliberately stricter than a job-specific handoff.
    # Only an exact title/year prefix followed by release tags is eligible.
    sources = defaultdict(list)
    by_prefix = defaultdict(list)
    for job, card in cards.items():
        by_prefix[f"{catalog._text(card.title)} {card.year}"].append(job)
    with os.scandir(inbox) as entries:
        for entry in entries:
            if entry.name in cards:
                sources[entry.name].append(None)
                continue
            file = Path(entry.name)
            if (entry.name.startswith(".") or file.suffix.lower() not in _VIDEO
                    or not entry.is_file(follow_symlinks=False)):
                continue
            words = catalog._text(file.stem).split()
            matches = []
            for index, word in enumerate(words, start=1):
                if not re.fullmatch(r"\d{4}", word):
                    continue
                for job in by_prefix.get(" ".join(words[:index]), ()):
                    card = cards[job]
                    tags = re.sub(rf"\btmdb(?:id)? {card.number}\b", "", " ".join(words[index:]))
                    if (all(_TAG.fullmatch(tag) for tag in tags.split())
                            and fnos_acquire.match(card, File("", entry.name, 1))):
                        matches.append(job)
            if len(matches) == 1:
                sources[matches[0]].append(entry.name)
    return sources


def _inspect(directory, card, name):
    if name is None:
        with os.scandir(directory) as files:
            names = [entry.name for entry in islice(files, 2)]
        if len(names) != 1 or names[0].startswith("."):
            raise Refused("每个收件子目录只放一份已下载完成的视频")
        name = names[0]
    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
        raise Refused("只接受非空的普通视频文件，不接受链接")
    ids = re.findall(r"(?i)tmdb(?:id)?\W*(\d+)", name)
    if any(i != str(card.number) for i in ids) or not fnos_acquire.match(card, File("", name, info.st_size)):
        raise Refused("请核对片名、年份和季集，只接收对应正片")
    if not fnos_quality.accepts(card.quality, fnos_quality.resolution(name.replace(card.title, ""))):
        raise Refused("画质标记不明或低于家人的要求，未整理")
    return name, _fingerprint(info) + [info.st_ctime_ns]


def _layout(card):
    # Avoid control characters, reserved separators and identifiers in the title.
    clean = " ".join(re.sub(r"[^\w .-]", " ", card.title).split())[:45].strip(" .-") or "Video"
    folder = f"{clean} ({card.year}) {{tmdb-{card.number}}}"
    film = Selection(kind=card.kind, tmdb_id=card.number, title=card.title, year=card.year)
    nfo = catalog._nfo(film).encode()
    if card.kind == "movie":
        return Path("Movies", folder), folder, {"movie.nfo": nfo}
    episode = f"{folder} S{card.season:02d}E{card.episode:02d}"
    season = f"Season {card.season:02d}"
    episode_nfo = (f"<episodedetails><title>第 {card.episode} 集</title><season>{card.season}</season>"
                   f"<episode>{card.episode}</episode></episodedetails>").encode()
    return Path("Shows", folder), f"{season}/{episode}", {
        "tvshow.nfo": nfo, f"{season}/{episode}.nfo": episode_nfo,
    }


def _unlink_part(media, part, identity):
    # Never remove source files, completed files, or another writer's staging file.
    if not re.fullmatch(r"\.fnos-[a-f0-9]{32}\.part", part):
        return
    with suppress(FileNotFoundError):
        current = os.stat(part, dir_fd=media, follow_symlinks=False)
        if stat.S_ISREG(current.st_mode) and _fingerprint(current)[:2] == identity[:2]:
            os.unlink(part, dir_fd=media)


@contextmanager
def _stage(media):
    part = f".fnos-{uuid4().hex}.part"
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=media)
    with os.fdopen(fd, "wb") as stream:
        identity = _fingerprint(os.fstat(fd))
        try:
            yield part, stream
        finally:
            _unlink_part(media, part, identity)


def _link(media, part, directory, name, identity):
    # linkat publishes a complete file only if the destination is absent.
    info = os.stat(part, dir_fd=media, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or _fingerprint(info) != identity or info.st_nlink != 1:
        raise Refused("整理暂存文件已变化，已停止发布")
    os.link(part, name, src_dir_fd=media, dst_dir_fd=directory, follow_symlinks=False)
    os.fsync(directory)


def _sidecar(media, directory, name, content, *, reuse, write):
    try:
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        if not write:
            return False
        with _stage(media) as (part, stream):
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            _link(media, part, directory, name, _fingerprint(os.fstat(stream.fileno())))
        return True
    if reuse and stat.S_ISREG(current.st_mode) and current.st_size == len(content) and current.st_nlink == 1:
        with os.fdopen(os.open(name, _READ, dir_fd=directory), "rb") as stream:
            if stream.read(len(content) + 1) == content:
                return True
    raise FileExistsError


def _copy(source, name, fingerprint, stream, stop):
    with os.fdopen(os.open(name, _READ, dir_fd=source), "rb") as video:
        info = os.fstat(video.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or _fingerprint(info) + [info.st_ctime_ns] != fingerprint):
            raise Refused("收件文件发生变化，请等待下载完成")
        # On Linux let the filesystem accelerate this (e.g. reflink on btrfs).
        # Different mount points can require a bounded streaming fallback.
        fast = hasattr(os, "copy_file_range")
        remaining = info.st_size
        while remaining:
            if stop.is_set():
                raise InterruptedError
            if fast:
                try:
                    count = os.copy_file_range(video.fileno(), stream.fileno(), min(32 * 1024 * 1024, remaining))
                except OSError as exc:
                    if exc.errno not in (errno.EXDEV, errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP, errno.EPERM):
                        raise
                    count = 0
                if count:
                    remaining -= count
                    continue
                fast = False
            data = video.read(min(2 * 1024 * 1024, remaining))
            if not data:
                raise Refused("视频大小有变化，请等待下载完成")
            remaining -= stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
        if stream.tell() != info.st_size:
            raise Refused("视频大小有变化，请等待下载完成")


def _existing(folder, base, ext, card, receipt, fingerprint):
    recovered = False
    with os.scandir(folder) as entries:
        for entry in entries:
            file = Path(entry.name)
            if file.suffix.lower() not in _VIDEO | {".strm"}:
                continue
            if card.kind == "tv" and file.stem.casefold() != base.casefold():
                markers = catalog.EPISODE.findall(file.stem) + catalog.CHINESE_EPISODE.findall(file.stem)
                if (card.season, card.episode) not in {(int(s), int(e)) for s, e in markers}:
                    continue
            # Crash between linkat and the SQLite commit. Recognize only the
            # inode published for this request. Do not adopt existing videos.
            if (entry.name == base + ext and receipt and receipt["source"] == fingerprint
                    and _fingerprint(entry.stat(follow_symlinks=False)) == receipt["identity"]):
                recovered = True
                continue
            raise FileExistsError
    return recovered


def _cards(db, scope):
    # Even a different job which is still searching may make a flat file ambiguous.
    cards = {}
    for row in db.execute("SELECT * FROM fn_jobs WHERE library=? AND status!='cancelled'", (scope,)):
        if not re.fullmatch("[a-f0-9]{32}", row["id"]):
            continue
        try:
            card = Card.model_validate_json(row["target"])
        except ValueError:
            continue
        if (not card.year or card.id in EXAMPLES or card.id != row["film"]
                or card.kind == "tv" and card.episode is None):
            continue
        cards[row["id"]] = card
    return cards


class Organizer:
    def __init__(self, jobs):
        self.jobs = jobs
        self.database = jobs.store.database
        self.inbox = Path(os.getenv("FNOS_ORGANIZE_INBOX", ""))
        self.media = Path(os.getenv("FNOS_ORGANIZE_MEDIA", ""))
        self.enabled = (os.name == "posix" and self.inbox.is_absolute() and self.media.is_absolute()
                        and not self.inbox.is_relative_to(self.media) and not self.media.is_relative_to(self.inbox)
                        and ".." not in self.inbox.parts + self.media.parts)
        self.observed = {}
        self.stop = threading.Event()
        if self.enabled:
            with connect(self.database) as db:
                db.executescript(_SCHEMA)

    def status(self):
        result = {"enabled": self.enabled, "jobs": []}
        if self.enabled:
            with connect(self.database) as db:
                result["jobs"] = [dict(row) for row in db.execute(
                    """SELECT j.id,o.state,o.message FROM fn_organized o JOIN fn_jobs j ON j.id=o.job
                       WHERE j.library=? AND j.status!='cancelled' ORDER BY j.updated_at DESC LIMIT 250""",
                    (self.jobs.scope,))]
        return result

    def _record(self, job, state, message, receipt=None):
        with connect(self.database) as db:
            db.execute("""INSERT INTO fn_organized VALUES(?,?,?,?)
                          ON CONFLICT(job) DO UPDATE SET state=excluded.state,message=excluded.message,
                          receipt=coalesce(excluded.receipt,fn_organized.receipt)
                          WHERE state!='published' AND (state!=excluded.state OR message!=excluded.message
                          OR excluded.receipt IS NOT NULL)""", (job, state, message, receipt))

    @contextmanager
    def _pause_search(self, row):
        # Reuse the scheduler lease so a new search cannot invalidate a long copy.
        # No DB lock while transferring bytes. Restarts can reclaim pending rows.
        job = row["id"]
        now = int(time.time())
        with connect(self.database) as db:
            held = db.execute("""UPDATE fn_jobs SET lease_until=?
                                 WHERE id=? AND library=? AND generation=? AND status=? AND lease_until<=?""",
                              (now + 1800, job, self.jobs.scope, row["generation"], row["status"], now))
            if not held.rowcount:
                raise Refused("想看记录有变化，已暂停整理")
        try:
            yield
        finally:
            with connect(self.database) as db:
                db.execute("UPDATE fn_jobs SET lease_until=0 WHERE id=? AND generation=? AND lease_until=?",
                           (job, row["generation"], now + 1800))

    def _publish(self, row, publish):
        # Do the lengthy copy before this short commit. Cancellation, a library
        # switch, or a new quality choice while copying must prevent publication.
        job = row["id"]
        with connect(self.database) as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(_PENDING + " AND j.id=?", (self.jobs.scope, job)).fetchone()
            if (self.stop.is_set() or not self._selected() or not current or current["generation"] != row["generation"]
                    or current["target"] != row["target"]):
                raise Refused("想看记录有变化，已停止发布")
            publish()
            now = int(time.time())
            live = not self.jobs.wall_only and fnos_acquire.live(self.jobs.store)
            if live:
                db.execute("INSERT OR IGNORE INTO fn_watches(job,offer) VALUES (?,?)", (job, "local-" + job))
            db.execute("""UPDATE fn_jobs SET status='submitted',message=?,generation=generation+1,
                          lease_until=0,updated_at=?,next_run=? WHERE id=?""",
                       (PUBLISHED, now, now + 5 if live else None, job))
            db.execute("UPDATE fn_organized SET state='published',message=?,receipt=NULL WHERE job=?",
                       (PUBLISHED, job))

    def _process(self, row, inbox, media, source, card, flat):
        job = row["id"]
        name, fingerprint = _inspect(source, card, flat)
        previous = self.observed.get(job)
        self.observed[job] = (name, fingerprint)
        if previous != (name, fingerprint):
            self._record(job, "waiting", "等待视频写入完成")
            return
        path, stem, sidecars = _layout(card)
        ext = Path(name).suffix.lower()
        receipt = json.loads(row["receipt"]) if row["receipt"] else None
        if receipt:
            _unlink_part(media, receipt["part"], receipt["identity"])
        with ExitStack() as stack:
            root = stack.enter_context(_directory(path, parent=media, create=True))
            folder = stack.enter_context(_directory(Path(stem).parent, parent=root, create=True))
            base = Path(stem).name
            if os.fstat(media).st_dev != os.fstat(folder).st_dev:
                raise Refused("请将专用媒体目录放在同一文件系统内")
            recovered = _existing(folder, base, ext, card, receipt, fingerprint)
            for relative, content in sidecars.items():
                target = root if "/" not in relative else folder
                found = _sidecar(media, target, Path(relative).name, content,
                                 reuse=bool(receipt) or relative == "tvshow.nfo", write=False)
                if recovered and not found:
                    raise Refused("视频已存在但 NFO 丢失，请先核对片库")
            if recovered:
                self._publish(row, lambda: None)
                return
            with self._pause_search(row), _stage(media) as (part, stream):
                identity = _fingerprint(os.fstat(stream.fileno()))
                record = {"part": part, "identity": identity, "source": fingerprint}
                self._record(job, "copying", "正在整理视频", json.dumps(record))
                _copy(source, name, fingerprint, stream, self.stop)
                with connect(self.database) as db:
                    cards = _cards(db, self.jobs.scope)
                if _sources(inbox, cards).get(job) != [flat]:
                    raise Refused("想看或收件内容有变化，已停止发布")
                with _directory(job if flat is None else ".", parent=inbox) as current:
                    if _inspect(current, card, flat) != (name, fingerprint):
                        raise Refused("收件文件发生变化，未发布视频")
                record["identity"] = _fingerprint(os.fstat(stream.fileno()))
                self._record(job, "copying", "正在写入 NFO", json.dumps(record))

                def publish():
                    with _directory(path / Path(stem).parent, parent=media) as current:
                        if not os.path.samestat(os.fstat(current), os.fstat(folder)):
                            raise Refused("片库目录有变化，已停止发布")
                    _existing(folder, base, ext, card, None, fingerprint)
                    for relative, content in sidecars.items():
                        target = root if "/" not in relative else folder
                        _sidecar(media, target, Path(relative).name, content,
                                 reuse=bool(receipt) or relative == "tvshow.nfo", write=True)
                    _link(media, part, folder, base + ext, record["identity"])

                self._publish(row, publish)

    def _selected(self):
        return self.jobs.store.values.get("FNOS_PLAYER", "fnos") == "fnos"

    def scan(self):
        if not self._selected():
            self.observed.clear()
            return
        if not self.enabled or (not self.jobs.wall_only and not fnos_acquire.live(self.jobs.store)):
            return
        with connect(self.database) as db:
            pending = db.execute(_PENDING, (self.jobs.scope,)).fetchall()
            if not pending:
                self.observed.clear()
                return
            cards = _cards(db, self.jobs.scope)
        with _directory(self.inbox) as inbox, _directory(self.media) as media:
            if os.path.samestat(os.fstat(inbox), os.fstat(media)):
                raise Refused("收件目录与片库不能相同")
            fcntl.flock(media, fcntl.LOCK_EX | fcntl.LOCK_NB)
            sources = _sources(inbox, cards)
            for row in pending:
                job = row["id"]
                if self.stop.is_set() or not self._selected():
                    break
                if job not in sources:
                    continue
                try:
                    if len(sources[job]) != 1:
                        raise Refused("同一想看任务有多个文件，请只保留目标版本")
                    flat, = sources[job]
                    with _directory(job if flat is None else ".", parent=inbox) as source:
                        self._process(row, inbox, media, source, cards[job], flat)
                except FileNotFoundError:
                    self.observed.pop(job, None)
                except Refused as reason:
                    self.observed.pop(job, None)
                    self._record(job, "blocked", str(reason))
                except FileExistsError:
                    self._record(job, "blocked", "片库已有视频或 NFO，已保留原文件")
                except (OSError, ValueError):
                    self._record(job, "blocked", "请检查目录权限、空间、硬链接支持和文件类型")
            self.observed = {job: value for job, value in self.observed.items() if job in sources}

    async def run(self):
        try:
            while self.enabled:
                try:
                    await asyncio.to_thread(self.scan)
                except (OSError, sqlite3.Error, HTTPException, Refused):
                    logging.getLogger(__name__).warning("暂时无法整理视频，请检查片库和独立目录挂载")
                await asyncio.sleep(POLL)
        finally:
            self.stop.set()
