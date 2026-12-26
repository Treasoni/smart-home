"""Turn trusted search results into user-triggered, deduplicated drive saves."""
import asyncio
import hashlib
import logging
import re
import secrets
import sqlite3
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qs

import httpx2
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import providers, transfer_115, transfer_baidu, transfer_quark
from .database import connect
from .ingest import Mounts
from .media_types import Choice, Selection, Source, TransferOffer, TransferState
from .settings import setting
from .transfer_types import Account, Drive, Outcome, Share

DRIVERS = {"115": transfer_115, "quark": transfer_quark, "baidu": transfer_baidu}
CONFIG = {
    "115": ("PAN115_COOKIE", "PAN115_FOLDER_ID", r"(?:0|[1-9][0-9]{0,19})"),
    "quark": ("QUARK_COOKIE", "QUARK_FOLDER_ID", r"(?:0|[0-9a-fA-F]{32})"),
    "baidu": ("BAIDU_COOKIE", "BAIDU_FOLDER_PATH", r"/[^\\\x00-\x1f\x7f]{0,511}"),
}
OFFER_SECONDS = 15 * 60
MAX_OFFERS = 4096


def _accounts() -> dict[Drive, Account]:
    accounts = {}
    for drive, (cookie_name, folder_name, pattern) in CONFIG.items():
        cookie = setting(cookie_name).strip()
        folder = setting(folder_name).strip()
        if not re.fullmatch(r"[\x21-\x7e]+=[\x20-\x7e]*", cookie) or not re.fullmatch(pattern, folder):
            continue
        if drive == "baidu":
            if "//" in folder or {".", ".."}.intersection(folder.split("/")):
                continue
            folder = folder.rstrip("/") or "/"
        accounts[drive] = Account(cookie, folder)
    return accounts


@dataclass(frozen=True)
class Target:
    drive: Drive
    share: Share
    fingerprint: str
    expires: float
    film: Selection


def _share(item: Choice, drive: Drive) -> Share | None:
    link = providers.share_link(item.url, drive)
    if not link or item.provider != providers.DRIVES[drive][0]:
        return None
    code = item.code
    if not code:
        try:
            query = parse_qs(link.query, max_num_fields=48)
        except ValueError:
            return None
        for name in ("password", "pwd", "passcode", "receive_code"):
            if name in query:
                code = query[name][0]
                break
    if not re.fullmatch("[a-zA-Z0-9]{0,16}", code):
        return None
    return Share(link.path.split("/")[2], code)


class Transfers:
    """One worker per API process. No durable copies of credentials or share links."""

    def __init__(self, path: Path, mounts: Mounts):
        # Provider GET endpoints can put a short-lived access code in the query.
        for name in ("httpx2", "httpcore2"):
            logging.getLogger(name).setLevel(logging.WARNING)
        self.path = path
        self.mounts = mounts
        self.accounts = _accounts()
        self.profiles = {drive: setting(cookie.replace("_COOKIE", "_PROFILE")).strip() or "home"
                         for drive, (cookie, _, _) in CONFIG.items()}
        self.offers: OrderedDict[str, Target] = OrderedDict()
        self.jobs: dict[Drive, tuple[str, asyncio.Task]] = {}
        with connect(path) as db:
            # A write may have reached the drive before the previous process stopped.
            db.execute("UPDATE cinema_transfers SET status='unknown' WHERE status='running'")
            db.execute("DELETE FROM cinema_transfers WHERE status='failed' AND updated < unixepoch() - 30 * 86400")

    def attach(self, source: Source, film: Selection) -> None:
        if not self.accounts or source.status != "found":
            return
        now = monotonic()
        while self.offers and next(iter(self.offers.values())).expires <= now:
            self.offers.popitem(last=False)
        with connect(self.path) as db:
            for item in source.items:
                for drive, account in self.accounts.items():
                    share = _share(item, drive)
                    if not share:
                        continue
                    item.code = share.code
                    raw = "\0".join((self.profiles[drive], drive, account.destination, share.share_id))
                    key = hashlib.sha256(raw.encode()).hexdigest()
                    ticket = secrets.token_urlsafe(24)
                    self.offers[ticket] = Target(drive, share, key, now + OFFER_SECONDS, film)
                    if len(self.offers) > MAX_OFFERS:
                        self.offers.popitem(last=False)
                    folder = account.destination
                    destination = ("根目录" if folder in ("0", "/") else
                                   folder if drive == "baidu" else f"文件夹 ID {folder}")
                    state = self._state(db, key, film)
                    item.transfer = TransferOffer(ticket=ticket, destination=destination, **state.model_dump())
                    break

    def _state(self, db, fingerprint: str, film: Selection) -> TransferState:
        row = db.execute("SELECT status, reason FROM cinema_transfers WHERE fingerprint=?",
                         (fingerprint,)).fetchone()
        active = any(key == fingerprint for key, _ in self.jobs.values())
        if row and row["status"] == "running" and not active:
            return TransferState(status="unknown")
        state = TransferState(**dict(row)) if row else TransferState(status="ready")
        if state.status in ("saved", "submitted"):
            state.ingest = self.mounts.stage(db, fingerprint, film)
            # The worker thread may have committed just before the event loop
            # hands off the receipt to the mount task.
            if state.ingest in ("mounting", "scanning") and not active and fingerprint not in self.mounts.jobs:
                state.ingest = "mount_failed"
        return state

    def handle(self, ticket: str, *, start: bool, retry: bool = False, rescan: bool = False) -> TransferState:
        target = self.offers.get(ticket)
        if not target or target.expires <= monotonic():
            raise HTTPException(410, "转存入口已过期，请重新打开影片详情")
        with connect(self.path) as db:
            current = self._state(db, target.fingerprint, target.film)
            if rescan:
                if current.ingest and current.ingest not in ("mounting", "scanning"):
                    self.mounts.schedule(target.fingerprint)
                    current.ingest = "mounting"
                return current
            if not start or current.status != ("failed" if retry else "ready"):
                return current
            if target.drive in self.jobs:
                raise HTTPException(429, "该网盘正在转存其他分享，请稍后再试")
            # Claim before scheduling. Aliases, multiple tabs and repeated requests share a row.
            claim = db.execute("""
                INSERT INTO cinema_transfers(fingerprint, status, reason, updated)
                VALUES (?, 'running', 'other', unixepoch())
                ON CONFLICT(fingerprint) DO UPDATE SET status='running', reason='other', updated=unixepoch()
                WHERE status='failed' AND ?
            """, (target.fingerprint, retry))
            if not claim.rowcount:
                return self._state(db, target.fingerprint, target.film)
        self.jobs[target.drive] = (target.fingerprint, asyncio.create_task(self._run(target)))
        return TransferState(status="running")

    def _receipt(self, target: Target, outcome: Outcome, before: set[str] | None):
        with connect(self.path) as db:
            db.execute("""
                UPDATE cinema_transfers SET status=?, reason=?, updated=unixepoch() WHERE fingerprint=?
            """, (outcome.status, outcome.reason, target.fingerprint))
            return self.mounts.record(db, target.fingerprint, target.drive, target.film, outcome, before)

    async def _run(self, target: Target):
        outcome = Outcome("unknown")
        before = None
        try:
            before = await self.mounts.before(target.drive)
            async with asyncio.timeout(75), httpx2.AsyncClient(
                timeout=httpx2.Timeout(8, connect=4), follow_redirects=False, trust_env=False,
                headers={"Accept-Encoding": "identity"},
            ) as client:
                outcome = await DRIVERS[target.drive].transfer(client, target.share, self.accounts[target.drive])
        except Exception:
            # A disconnect or unexpected response does not prove the write failed.
            outcome = Outcome("unknown", "network")
        finally:
            try:
                # Only retry the local receipt. Never replay an ambiguous cloud write.
                mount = False
                for attempt in range(2):
                    try:
                        mount = await asyncio.to_thread(self._receipt, target, outcome, before)
                        break
                    except sqlite3.Error:
                        if attempt:
                            logging.getLogger(__name__).warning("Failed to persist a drive receipt")
                        else:
                            await asyncio.sleep(0.2)
                if mount:
                    self.mounts.schedule(target.fingerprint)
            finally:
                self.jobs.pop(target.drive, None)

    async def close(self):
        if self.jobs:
            _, pending = await asyncio.wait([job for _, job in self.jobs.values()], timeout=3)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        self.offers.clear()


class Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    ticket: str = Field(pattern=r"^[A-Za-z0-9_-]{32}$")


class Start(Ticket):
    retry: bool = False


async def _local(request: Request, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    origin = request.headers.get("origin")
    host = request.headers.get("host", "").lower()
    if (request.headers.get("x-cinema-action") != "transfer"
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
            or (origin and origin.lower() not in (f"http://{host}", f"https://{host}"))):
        raise HTTPException(403, "请从本机影视墙发起转存")


router = APIRouter(prefix="/api/cinema/transfers", tags=["cinema"], dependencies=[Depends(_local)])


@router.post("/start")
async def start(body: Start, request: Request) -> TransferState:
    return request.app.state.transfers.handle(body.ticket, start=True, retry=body.retry)


@router.post("/status")
async def status(body: Ticket, request: Request) -> TransferState:
    service = request.app.state.transfers
    state = service.handle(body.ticket, start=False)
    target = service.offers[body.ticket]
    await service.mounts.playback(target.fingerprint, target.film, state)
    return state


@router.post("/rescan")
async def rescan(body: Ticket, request: Request) -> TransferState:
    return request.app.state.transfers.handle(body.ticket, start=False, rescan=True)
