"""DLNA control for authenticated online playback. Receivers fetch the original HTTPS video."""
import asyncio
import hashlib
import os
import secrets
from collections import OrderedDict, deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from typing import Annotated, Literal

import httpx2
from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import dlna, providers, setup
from .fnos_requests import guard_origin

SOCKET = Path("/run/dlna/discovery.sock")
SESSION_SECONDS = 6 * 3600
ONLINE_URL_SECONDS = 15 * 60
MAX_SESSIONS = 16
MAX_URLS = 8192
ONLINE = {".mp4": "video/mp4", ".webm": "video/webm", ".m3u8": "application/vnd.apple.mpegurl"}


Text = Annotated[str, Field(max_length=512, pattern=r"^[^\x00-\x1f\x7f]*$")]
Seconds = Annotated[float, Field(ge=0, le=7 * 86400)]


class Open(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Token(Open):
    token: str = Field(min_length=1, max_length=128, repr=False)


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


class Choice(Open):
    id: str = Field(min_length=1, max_length=80)


def audience(request: Request) -> bytes:
    # Ports share browser cookies. The family gateway strips admin cookies and
    # the admin gateway strips Basic credentials. Bind grants to that sign-in.
    if setup._signed_in(request):
        principal = request.cookies[request.app.state.setup_cookie]
    elif request.app.state.setup.combined:
        principal = setup.home_session(request)
    else:
        principal = request.headers.get("authorization", "")
    return hashlib.sha256((request.headers["host"] + "\0" + principal).encode()).digest()


def _guard(request: Request, response: Response):
    # State polling has its own rate limit; it must not starve online searches.
    guard_origin(request, "cast")
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(prefix="/api/cinema/cast", dependencies=[Depends(_guard)])


async def _scan(locations: list[str]) -> list[dlna.Renderer]:
    """Docker bridge networks don't reliably deliver SSDP multicast to TVs."""
    interface = os.getenv("CINEMA_DLNA_INTERFACE", "").strip()
    if interface or not SOCKET.is_socket():
        return await dlna.discover(interface, locations)
    try:
        transport = httpx2.AsyncHTTPTransport(uds=str(SOCKET), trust_env=False)
        async with httpx2.AsyncClient(transport=transport, timeout=7, trust_env=False) as client:
            result = await client.post("http://localhost/discover")
            result.raise_for_status()
            found = [dlna.Renderer(**row) for row in result.json()]
    except (httpx2.HTTPError, OSError, ValueError, TypeError):
        if not locations:
            raise HTTPException(503, "无法使用电视发现服务，请检查服务器网卡") from None
        found = []
    if locations:
        found.extend(await dlna.discover("", locations))
    return found


@dataclass(repr=False)
class Session:
    renderer: dlna.Renderer
    audience: bytes
    expires: float
    url: str = ""
    title: str = ""
    label: str = ""
    resumed: bool = True
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    actions: deque[float] = field(default_factory=deque)
    reads: deque[float] = field(default_factory=deque)


class Native:
    def __init__(self):
        self._allowed: OrderedDict[tuple[bytes, bytes], float] = OrderedDict()
        self._devices: dict[str, dlna.Renderer] = {}
        self._scanned = -100.0
        self._scan_lock = asyncio.Lock()
        self._sessions: dict[str, Session] = {}
        self._connections: deque[float] = deque()

    def reset_sources(self):
        self._allowed.clear()

    def allow(self, owner: bytes, urls: Iterable[str]):
        # Entries expire together in insertion order. Store hashes, not signed query strings.
        now = monotonic()
        while self._allowed and next(iter(self._allowed.values())) <= now:
            self._allowed.popitem(last=False)
        for url in urls:
            key = (owner, hashlib.sha256(url.encode()).digest())
            self._allowed[key] = now + ONLINE_URL_SECONDS
            self._allowed.move_to_end(key)
            if len(self._allowed) > MAX_URLS:
                self._allowed.popitem(last=False)

    async def devices(self) -> dict:
        locations = [v.strip() for v in os.getenv("CINEMA_DLNA_LOCATIONS", "").split(",") if v.strip()]
        if not (locations or SOCKET.is_socket() or os.getenv("CINEMA_DLNA_INTERFACE", "").strip()):
            return {"enabled": False, "devices": []}
        async with self._scan_lock:
            if monotonic() - self._scanned >= 3:
                try:
                    async with asyncio.timeout(11):
                        results = await _scan(locations[:12])
                except (TimeoutError, OSError, dlna.DLNAError):
                    raise HTTPException(503, "无法搜索电视，请检查投屏配置") from None
                by_url = {item.control: item for item in results}
                old = {device: key for key, device in self._devices.items()}
                self._devices = {old.get(item) or secrets.token_urlsafe(18): item for item in by_url.values()}
                self._scanned = monotonic()
        return {"enabled": True, "devices": [
            {"id": key, "name": device.name} for key, device in self._devices.items()
        ]}

    def connect(self, owner: bytes, key: str) -> dict:
        device = self._devices.get(key)
        now = monotonic()
        if not device or now - self._scanned >= 120:
            raise HTTPException(410, "请刷新设备列表")
        _limit(self._connections, now, 30, 60)
        for token, session in list(self._sessions.items()):
            if session.expires <= now or session.renderer.control == device.control:
                if session.lock.locked():
                    raise HTTPException(409, "电视正在处理其他请求")
                del self._sessions[token]
        if len(self._sessions) >= MAX_SESSIONS:
            raise HTTPException(429, "连接的电视过多")
        token = "dlna." + secrets.token_urlsafe(32)
        self._sessions[token] = Session(device, owner, now + SESSION_SECONDS)
        return {"token": token}

    def _session(self, owner: bytes, token: str) -> Session:
        session = self._sessions.get(token)
        if not session or session.audience != owner:
            raise HTTPException(410, "请重新选择电视")
        if session.expires <= monotonic():
            self._sessions.pop(token, None)
            raise HTTPException(410, "请重新选择电视")
        return session

    async def close(self, owner: bytes, token: str) -> dict:
        session = self._session(owner, token)
        async with session.lock:
            # Disconnect leaves the receiver playing directly from its source.
            self._sessions.pop(token, None)
        return {"ok": True}

    async def _load(self, session: Session, body: Load) -> dict:
        key = (session.audience, hashlib.sha256(body.url.encode()).digest())
        if self._allowed.get(key, 0) <= monotonic():
            raise HTTPException(422, "请重新搜索片源")
        parsed = providers._link(body.url)
        if not parsed or parsed.scheme != "https":
            raise HTTPException(422, "请选择支持投屏的 HTTPS 视频")
        mime = next((value for ext, value in ONLINE.items() if parsed.path.lower().endswith(ext)), None)
        if not mime:
            raise HTTPException(422, "电视不支持该地址")
        result = await dlna.send(session.renderer, "load", url=body.url, title=body.title,
                                 mime=mime, position=body.position)
        session.title, session.label, session.url = body.title, body.label, body.url
        session.resumed = result.get("resumed", True)
        return {"ok": True, "resumed": session.resumed}

    async def command(self, owner: bytes, body: Command) -> dict:
        session = self._session(owner, body.token)
        _limit(session.actions, monotonic(), 8)
        async with session.lock:
            if self._sessions.get(body.token) is not session:
                raise HTTPException(410, "请重新选择电视")
            try:
                if isinstance(body, Load):
                    return await self._load(session, body)
                if not session.url:
                    raise HTTPException(409, "请先选择影片")
                await dlna.send(session.renderer, body.action, position=getattr(body, "position", 0))
            except (dlna.DLNAError, TimeoutError, OSError):
                raise HTTPException(502, "电视未接受指令，请检查网络和片源格式") from None
            if body.action == "stop":
                session.url = session.title = session.label = ""
                session.resumed = True
            return {"ok": True}

    async def state(self, owner: bytes, token: str) -> dict:
        session = self._session(owner, token)
        _limit(session.reads, monotonic(), 8)
        async with session.lock:
            if self._sessions.get(token) is not session:
                raise HTTPException(410, "请重新选择电视")
            data = {"device": session.renderer.name, "online": True, "title": session.title,
                    "label": session.label, "phase": "idle", "position": 0, "duration": 0,
                    "resumed": session.resumed}
            if not session.url:
                return data
            try:
                status = await dlna.send(session.renderer, "state")
            except (dlna.DLNAError, TimeoutError, OSError):
                return {**data, "online": False, "phase": "error"}
            if status.get("url") and status["url"] != session.url:
                # Another controller replaced the media. Don't expose its URI or control it.
                self._sessions.pop(token, None)
                raise HTTPException(410, "电视已切换片源")
            return {**data, **{key: status[key] for key in ("phase", "position", "duration")}}


@router.post("/devices")
async def devices(body: Open, request: Request):
    return await request.app.state.native.devices()


@router.post("/connect")
async def connect(body: Choice, request: Request):
    return request.app.state.native.connect(audience(request), body.id)


@router.post("/command")
async def command(body: Command, request: Request):
    return await request.app.state.native.command(audience(request), body)


@router.post("/state")
async def state(body: Token, request: Request):
    return await request.app.state.native.state(audience(request), body.token)


@router.post("/close")
async def close(body: Token, request: Request):
    return await request.app.state.native.close(audience(request), body.token)
