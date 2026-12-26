"""Mount selected transfers for Jellyfin. Mount retries never perform cloud writes."""
import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from . import catalog
from .database import connect
from .jellyfin import IndexChanged, Jellyfin, relay
from .media_types import Selection, Stage, TransferState
from .settings import setting
from .transfer_types import Drive, Outcome, name_key, root_names
from .webdav import WebDAV

router = APIRouter(include_in_schema=False)
DISCOVERY_DELAYS = (0, 2, 4, 8, 15, 20, 20, 30)
SCAN_DELAYS = (1, 2, 4, 8, 10, 15, 20, 30, 30)
PROFILES = {"115": "PAN115_PROFILE", "baidu": "BAIDU_PROFILE", "quark": "QUARK_PROFILE"}


def _origin() -> str:
    raw = os.getenv("CINEMA_STREAM_ORIGIN", "").strip().rstrip("/")
    try:
        url = urlsplit(raw)
        if (url.scheme in ("http", "https") and url.hostname and url.port != 0
                and not (url.path or url.query or url.fragment or url.username or url.password)
                and re.fullmatch(r"[a-zA-Z0-9.:\[\]_-]+", url.netloc)):
            return raw
    except ValueError:
        pass
    return ""


class Mounts:
    def __init__(self, db: Path, jellyfin: Jellyfin):
        self.db = db
        self.jellyfin = jellyfin
        self.dav = WebDAV()
        self.origin = _origin()
        self.root = Path(os.getenv("CINEMA_MOUNT_ROOT", ""))
        self.remote = os.getenv("JELLYFIN_MOUNT_ROOT", "/media/cloud").rstrip("/")
        self.jobs: dict[str, asyncio.Task] = {}
        self.scan_lock = asyncio.Lock()
        self.slots = asyncio.Semaphore(3)

    def identity(self, drive: Drive) -> str:
        if (drive not in self.dav.paths or not self.origin or not self.root.is_absolute()
                or list(self.dav.paths.values()).count(self.dav.paths[drive]) != 1
                or not self.remote.startswith("/") or ".." in self.remote.split("/")
                or not self.jellyfin.client):
            return ""
        profile = setting(PROFILES[drive]).strip() or "home"
        return hashlib.sha256((self.dav.identity(drive) + "\0" + profile).encode()).hexdigest()

    async def before(self, drive: Drive) -> set[str] | None:
        # 115 and Quark already check names at the source. For Baidu asynchronous
        # acknowledgments, exclude files visible before the write.
        if drive == "baidu" and self.identity(drive):
            try:
                async with asyncio.timeout(5):
                    return {name_key(n) for n in await self.dav.top_names(drive)}
            except (OSError, ValueError, httpx2.HTTPError):
                pass
        return None

    def record(self, db, key: str, drive: Drive, film: Selection, outcome: Outcome,
               before: set[str] | None) -> bool:
        identity = self.identity(drive)
        if not identity or outcome.status not in ("saved", "submitted"):
            return False
        roots = root_names(outcome.roots)
        if drive == "baidu" and outcome.status == "submitted" and (
            before is None or any(name_key(n) in before for n in roots)
        ):
            return False
        if not roots:
            return False
        db.execute("""
            INSERT INTO cinema_mounts(fingerprint, drive, identity, selection, roots, stage)
            VALUES (?, ?, ?, ?, ?, 'mounting') ON CONFLICT DO NOTHING
        """, (key, drive, identity, film.model_dump_json(), json.dumps(roots)))
        return True

    def stage(self, db, key: str, film: Selection) -> Stage | None:
        row = db.execute("SELECT * FROM cinema_mounts WHERE fingerprint=?", (key,)).fetchone()
        if not row or row["identity"] != self.identity(row["drive"]):
            return None
        original = Selection.model_validate_json(row["selection"])
        if (original.kind, original.tmdb_id) != (film.kind, film.tmdb_id):
            return None
        return row["stage"]

    def _update(self, key: str, stage: Stage):
        with connect(self.db) as db:
            db.execute("UPDATE cinema_mounts SET stage=? WHERE fingerprint=?", (stage, key))

    def resume(self):
        with connect(self.db) as db:
            rows = db.execute("SELECT * FROM cinema_mounts WHERE stage IN ('mounting','scanning')").fetchall()
        for row in rows:
            if self.identity(row["drive"]) == row["identity"]:
                self.schedule(row["fingerprint"])

    def schedule(self, key: str):
        if key not in self.jobs:
            self._update(key, "mounting")
            self.jobs[key] = asyncio.create_task(self._run(key))

    def _catalog(self, key: str, film: Selection, files: dict):
        urls = {}
        with connect(self.db) as db:
            for path in files:
                db.execute("""
                    INSERT INTO cinema_media(token, fingerprint, relative_path) VALUES (?, ?, ?)
                    ON CONFLICT(fingerprint, relative_path) DO NOTHING
                """, (secrets.token_urlsafe(32), key, path))
                token = db.execute("SELECT token FROM cinema_media WHERE fingerprint=? AND relative_path=?",
                                   (key, path)).fetchone()["token"]
                urls[path] = f"{self.origin}/internal/cinema/{token}{Path(path).suffix.lower()}"
        entries = catalog.entries(film, key, files, urls)
        catalog.publish(self.root, film, key, entries)

    async def _discover(self, row):
        for delay in DISCOVERY_DELAYS:
            if delay:
                await asyncio.sleep(delay)
            try:
                return await self.dav.discover(row["drive"], tuple(json.loads(row["roots"])))
            except FileNotFoundError:
                continue
        raise FileNotFoundError

    async def _choices(self, key: str, film: Selection):
        with connect(self.db) as db:
            files = [r[0] for r in db.execute("SELECT relative_path FROM cinema_media WHERE fingerprint=?", (key,))]
        selected = catalog.select(film, files)
        if not selected:
            return []
        names = catalog.entries(film, key, selected, dict.fromkeys(selected, ""))
        prefix = f"{self.remote}/{catalog.library(film.kind)}/{catalog.folder(film, key)}"
        return await self.jellyfin.mounted(film, {f"{prefix}/{n}" for n in names if n.endswith(".strm")})

    async def _sync(self, key: str):
        with connect(self.db) as db:
            row = db.execute("SELECT * FROM cinema_mounts WHERE fingerprint=?", (key,)).fetchone()
        film = Selection.model_validate_json(row["selection"])
        async with asyncio.timeout(150):
            paths = await self._discover(row)
            files = catalog.select(film, paths)
            if not files:
                return "no_match"
            await asyncio.to_thread(self._catalog, key, film, files)
        self._update(key, "scanning")
        # Serialize scans so Jellyfin cannot discard one while another is running.
        async with self.scan_lock, asyncio.timeout(180):
            location = f"{self.remote}/{catalog.library(film.kind)}"
            await self.jellyfin.refresh(film.kind, location)
            for delay in SCAN_DELAYS:
                await asyncio.sleep(delay)
                try:
                    choices = await self._choices(key, film)
                except (httpx2.TimeoutException, IndexChanged):
                    # Page counts may change during an active Jellyfin scan.
                    continue
                if choices:
                    # A matched STRM path alone doesn't prove Jellyfin can reach the DAV origin.
                    ticket = choices[0].url.rsplit("/", 1)[1]
                    probe = await self.jellyfin.open_stream(ticket, "GET", "bytes=0-0")
                    try:
                        if probe.status_code not in (200, 206):
                            return "scan_failed"
                        mime = probe.headers.get("Content-Type", "").partition(";")[0].lower()
                        if not (mime.startswith("video/") or mime in ("application/octet-stream", "application/mp4")):
                            return "scan_failed"
                        async for chunk in probe.aiter_bytes():
                            if chunk:
                                return "ready"
                        return "scan_failed"
                    finally:
                        await probe.aclose()
        return "timeout"

    async def _run(self, key: str):
        try:
            async with self.slots:
                try:
                    stage = await self._sync(key)
                except TimeoutError:
                    stage = "timeout"
                except Exception:
                    # No raw upstream errors or private paths in the API or logs.
                    with connect(self.db) as db:
                        row = db.execute("SELECT stage FROM cinema_mounts WHERE fingerprint=?", (key,)).fetchone()
                    stage = "scan_failed" if row["stage"] == "scanning" else "mount_failed"
                self._update(key, stage)
        except sqlite3.Error:
            logging.getLogger(__name__).warning("Cannot persist mount state")
        finally:
            self.jobs.pop(key, None)

    async def playback(self, key: str, film: Selection, state: TransferState):
        if state.ingest == "ready":
            try:
                async with asyncio.timeout(6):
                    choices = await self._choices(key, film)
                    if choices:
                        state.playback = choices
                        return
            except (ValueError, OSError, httpx2.HTTPError):
                pass
            state.ingest = "scan_failed"

    async def close(self):
        tasks = list(self.jobs.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.dav.close()


async def _stream(request: Request, resource: str) -> AsyncIterator[httpx2.Response]:
    mounts: Mounts = request.app.state.mounts
    token, _, ext = resource.partition(".")
    with connect(mounts.db) as db:
        row = db.execute("""
            SELECT drive, identity, relative_path FROM cinema_media JOIN cinema_mounts USING(fingerprint)
            WHERE token=?
        """, (token,)).fetchone()
    if (not row or row["identity"] != mounts.identity(row["drive"])
            or Path(row["relative_path"]).suffix.lower() != "." + ext):
        raise HTTPException(404, "无效的挂载文件")
    try:
        response = await mounts.dav.open_stream(
            row["drive"], row["relative_path"], request.method, request.headers.get("range"),
        )
    except (OSError, ValueError, httpx2.HTTPError):
        raise HTTPException(502, "暂时无法读取挂载文件") from None
    try:
        yield response
    finally:
        await response.aclose()


# Intentionally outside /api. Only Jellyfin on the private network needs this route.
@router.get("/internal/cinema/{resource}")
@router.head("/internal/cinema/{resource}")
async def media(request: Request, response: httpx2.Response = Depends(_stream)) -> Response:
    return relay(request, response)
