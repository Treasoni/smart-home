"""Short-lived, single-process pairing between a television and one controller."""
import hashlib
import math
import secrets
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from time import monotonic
from typing import Annotated, Literal

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from . import providers
from .media_types import Choice

PAIR_SECONDS = 300
SESSION_SECONDS = 6 * 3600
OFFLINE_SECONDS = 12
ONLINE_URL_SECONDS = 15 * 60
MAX_ROOMS = 16
MAX_COMMANDS = 32
MAX_URLS = 4096
Text = Annotated[str, Field(max_length=512, pattern=r"^[^\x00-\x1f\x7f]*$")]
Seconds = Annotated[float, Field(ge=0, le=7 * 86400)]


class Open(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Join(Open):
    code: str = Field(pattern=r"^[0-9]{6}$", repr=False)


class Token(Open):
    token: str = Field(min_length=1, max_length=128, repr=False)


class Playback(Open):
    phase: Literal["idle", "loading", "playing", "paused", "blocked", "ended", "error"]
    title: Text
    label: Text
    position: Seconds
    duration: Seconds


class Sync(Token):
    ack: int = Field(ge=0, le=2_147_483_647)
    state: Playback


class Load(Token):
    action: Literal["load"]
    position: Seconds
    title: Text
    label: Text
    url: str = Field(min_length=1, max_length=4096, repr=False)


class Seek(Token):
    action: Literal["seek"]
    position: Seconds


class Control(Token):
    action: Literal["play", "pause", "stop"]


Command = Annotated[Load | Seek | Control, Body(discriminator="action")]


def _limit(times: deque[float], now: float, count: int, seconds: int = 1):
    while times and times[0] <= now - seconds:
        times.popleft()
    if len(times) >= count:
        raise HTTPException(429, "投屏操作过于频繁，请稍后再试")
    times.append(now)


@dataclass(repr=False)
class _Room:
    code: str
    expires: float
    seen: float
    phone: str | None = None
    state: Playback = field(default_factory=lambda: Playback(
        phase="idle", title="", label="", position=0, duration=0,
    ))
    seq: int = 0
    delivered: int = 0
    acked: int = 0
    commands: deque[dict] = field(default_factory=deque)
    syncs: deque[float] = field(default_factory=deque)
    reads: deque[float] = field(default_factory=deque)
    controls: deque[float] = field(default_factory=deque)

    def online(self, now: float) -> bool:
        return now - self.seen < OFFLINE_SECONDS


class Casting:
    """All operations are synchronous within the API event loop, including code redemption."""

    def __init__(self):
        self._rooms: dict[str, _Room] = {}
        self._codes: dict[str, float] = {}
        self._online: OrderedDict[bytes, float] = OrderedDict()
        self._opens: deque[float] = deque()
        self._joins: deque[float] = deque()

    def _prune(self, now: float):
        for tv, room in list(self._rooms.items()):
            if room.expires <= now or now - room.seen >= PAIR_SECONDS:
                del self._rooms[tv]
            elif not room.online(now):
                room.commands.clear()
        for code, expiry in list(self._codes.items()):
            if expiry <= now:
                del self._codes[code]
        while self._online and next(iter(self._online.values())) <= now:
            self._online.popitem(last=False)

    def allow_online(self, items: list[Choice]):
        now = monotonic()
        self._prune(now)
        for item in items:
            if not providers._link(item.url):
                continue
            key = hashlib.sha256(item.url.encode()).digest()
            self._online[key] = now + ONLINE_URL_SECONDS
            self._online.move_to_end(key)
            if len(self._online) > MAX_URLS:
                self._online.popitem(last=False)

    def open(self) -> dict:
        now = monotonic()
        self._prune(now)
        _limit(self._opens, now, 32, 60)
        if len(self._rooms) >= MAX_ROOMS:
            raise HTTPException(429, "电视连接过多，请稍后再试")
        # Keep redeemed and closed codes reserved until their original expiry.
        for _ in range(16):
            code = f"{secrets.randbelow(1_000_000):06d}"
            if code not in self._codes:
                break
        else:
            raise HTTPException(429, "暂时无法生成配对码，请稍后再试")
        tv = secrets.token_urlsafe(32)
        self._codes[code] = now + PAIR_SECONDS
        self._rooms[tv] = _Room(code, now + PAIR_SECONDS, now)
        return {"token": tv, "code": code, "expires_in": PAIR_SECONDS}

    def join(self, code: str) -> dict:
        now = monotonic()
        self._prune(now)
        _limit(self._joins, now, 12, 60)
        for room in self._rooms.values():
            if room.phone is None and room.code == code:
                self._joins.pop()  # Only incorrect guesses consume the shared budget.
                if not room.online(now):
                    raise HTTPException(409, "电视暂时离线")
                room.phone = secrets.token_urlsafe(32)
                room.expires = now + SESSION_SECONDS
                return {"token": room.phone}
        raise HTTPException(404, "配对码无效或已使用")

    def _room(self, token: str, now: float, *, tv: bool) -> _Room:
        self._prune(now)
        room = self._rooms.get(token) if tv else next((r for r in self._rooms.values() if r.phone == token), None)
        if room is None:
            raise HTTPException(410, "投屏连接已断开，请重新配对")
        return room

    def sync(self, body: Sync) -> dict:
        now = monotonic()
        room = self._room(body.token, now, tv=True)
        _limit(room.syncs, now, 8)
        if body.ack > room.delivered:
            raise HTTPException(422, "无效的投屏确认序号")
        # An older poll may arrive late. Never restore an acknowledged command or older state.
        if body.ack >= room.acked:
            room.acked = body.ack
            room.state = body.state
            room.seen = now
            while room.commands and room.commands[0]["seq"] <= room.acked:
                room.commands.popleft()
        if room.commands:
            room.delivered = room.commands[-1]["seq"]
        return {
            "paired": room.phone is not None, "commands": list(room.commands),
            "expires_in": math.ceil(room.expires - now),
        }

    def state(self, token: str) -> dict:
        now = monotonic()
        room = self._room(token, now, tv=False)
        _limit(room.reads, now, 8)
        return {**room.state.model_dump(), "online": room.online(now)}

    def valid_source(self, url: str, jellyfin) -> bool:
        if url.startswith("/api/cinema/play/"):
            return jellyfin.can_cast(url)
        return self._online.get(hashlib.sha256(url.encode()).digest(), 0) > monotonic()

    def command(self, body: Command, jellyfin) -> dict:
        now = monotonic()
        room = self._room(body.token, now, tv=False)
        _limit(room.controls, now, 20)
        if not room.online(now):
            raise HTTPException(409, "电视暂时离线")
        if isinstance(body, Load) and not self.valid_source(body.url, jellyfin):
            raise HTTPException(422, "播放地址已失效，请重新选片")
        if len(room.commands) >= MAX_COMMANDS:
            raise HTTPException(429, "电视尚未确认操作，请稍后再试")
        room.seq += 1
        room.commands.append({"seq": room.seq, **body.model_dump(exclude={"token"})})
        return {"ok": True}

    def close(self, token: str) -> dict:
        self._prune(monotonic())
        for tv, room in self._rooms.items():
            if token in (tv, room.phone):
                # Detaching the remote must not tell the TV player to stop.
                del self._rooms[tv]
                return {"ok": True}
        raise HTTPException(410, "投屏连接已断开，请重新配对")


class CastRoute(APIRoute):
    """Check the origin before parsing, and never echo invalid tokens or source URLs."""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def guarded(request: Request):
            headers = request.headers
            host = headers.get("host", "").lower()
            origin = headers.get("origin", "").lower()
            try:
                if (headers.get("x-cinema-action") != "cast" or not host
                        or headers.get("sec-fetch-site", "same-origin") != "same-origin"
                        or (origin and origin not in (f"http://{host}", f"https://{host}"))):
                    raise HTTPException(403, "请从同一影院页面发起投屏")
                if headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
                    raise HTTPException(415, "请使用 JSON 请求")
                response = await handle(request)
            except RequestValidationError:
                response = JSONResponse({"detail": "请检查投屏请求内容"}, status_code=422)
            except HTTPException as exc:
                response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return guarded


router = APIRouter(prefix="/api/cinema/cast", tags=["cinema"], route_class=CastRoute)


@router.post("/open")
async def open_tv(body: Open, request: Request):
    return request.app.state.casting.open()


@router.post("/join")
async def join(body: Join, request: Request):
    return request.app.state.casting.join(body.code)


@router.post("/sync")
async def sync(body: Sync, request: Request):
    return request.app.state.casting.sync(body)


@router.post("/state")
async def state(body: Token, request: Request):
    if body.token.startswith("dlna."):
        return await request.app.state.native.state(body.token)
    return request.app.state.casting.state(body.token)


@router.post("/command")
async def command(body: Command, request: Request):
    if body.token.startswith("dlna."):
        return await request.app.state.native.command(body)
    return request.app.state.casting.command(body, request.app.state.jellyfin)


@router.post("/close")
async def close(body: Token, request: Request):
    if body.token.startswith("dlna."):
        return await request.app.state.native.close(body.token)
    return request.app.state.casting.close(body.token)
