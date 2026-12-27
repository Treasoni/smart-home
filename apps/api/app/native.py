"""Phone -> DLNA control point, plus narrowly scoped, password-free media for TVs."""
import asyncio
import ipaddress
import os
import re
import secrets
from collections import OrderedDict, deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

import httpx2
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field

from . import cast, dlna, jellyfin, lan
from .settings import setting

router = APIRouter(prefix="/api/cinema/cast", tags=["cinema"], route_class=cast.CastRoute)
media = APIRouter(prefix="/api/cinema/receiver", include_in_schema=False)
SOCKET = Path("/run/dlna/discovery.sock")
PREFIX = "/api/cinema/receiver/"
LOCAL = "/api/cinema/play/"
FORMATS = {
    "video/mp4": "mp4", "video/x-m4v": "m4v", "video/quicktime": "mov",
    "video/x-matroska": "mkv", "video/x-msvideo": "avi", "video/webm": "webm",
    "video/mp2t": "ts", "video/mpeg": "mpeg",
}
ONLINE = {".mp4": "video/mp4", ".webm": "video/webm", ".m3u8": "application/vnd.apple.mpegurl"}


class Choice(cast.Open):
    id: str = Field(min_length=1, max_length=80)


class AirPlay(cast.Open):
    url: str = Field(max_length=256, repr=False)


def _origin() -> str:
    # Never use the request Host or a phone-supplied address for a renderer.
    base = os.getenv("CINEMA_DLNA_ORIGIN", "").strip().rstrip("/")
    if not base:
        host = setting("CINEMA_LAN_IP")
        port = os.getenv("CINEMA_LAN_PORT", "8090")
        base = f"http://{host}:{port}"
    try:
        addr = urlsplit(base)
        if (addr.scheme in ("http", "https") and addr.hostname and addr.port != 0
                and not (addr.path or addr.query or addr.fragment or addr.username is not None)
                and re.fullmatch(r"[a-zA-Z0-9.-]+(?::[0-9]+)?", addr.netloc)
                and addr.hostname != "localhost"):
            if not re.fullmatch(r"[0-9.]+", addr.hostname):
                return base
            ip = ipaddress.IPv4Address(addr.hostname)
            if ip.is_private and not (ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_reserved):
                return base
    except ValueError:
        pass
    raise HTTPException(503, "请配置电视可访问的影院地址")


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
    expires: float
    url: str = ""
    title: str = ""
    label: str = ""
    resumed: bool = True
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    actions: deque[float] = field(default_factory=deque)
    reads: deque[float] = field(default_factory=deque)


class Native:
    def __init__(self, casting: cast.Casting, library: jellyfin.Jellyfin):
        self.casting = casting
        self.library = library
        self._receivers: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._issued: deque[float] = deque()
        self._devices: dict[str, dlna.Renderer] = {}
        self._scanned = -100.0
        self._scan_lock = asyncio.Lock()
        self._sessions: dict[str, Session] = {}
        self._connections: deque[float] = deque()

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

    def connect(self, key: str) -> dict:
        device = self._devices.get(key)
        now = monotonic()
        if not device or now - self._scanned >= 120:
            raise HTTPException(410, "请刷新设备列表")
        cast._limit(self._connections, now, 30, 60)
        for token, session in list(self._sessions.items()):
            if session.expires <= now or session.renderer.control == device.control:
                if session.lock.locked():
                    raise HTTPException(409, "电视正在处理其他请求")
                del self._sessions[token]
        if len(self._sessions) >= cast.MAX_ROOMS:
            raise HTTPException(429, "连接的电视过多")
        token = "dlna." + secrets.token_urlsafe(32)
        self._sessions[token] = Session(device, now + cast.SESSION_SECONDS)
        return {"token": token}

    def _session(self, token: str) -> Session:
        session = self._sessions.get(token)
        if not session or session.expires <= monotonic():
            self._sessions.pop(token, None)
            raise HTTPException(410, "请重新选择电视")
        return session

    async def close(self, token: str) -> dict:
        session = self._session(token)
        async with session.lock:
            # The TV may keep fetching ranges after the controller disconnects.
            self._sessions.pop(token, None)
        return {"ok": True}

    async def issue(self, url: str) -> tuple[str, str]:
        if not self.library.can_cast(url):
            raise HTTPException(422, "请选择有效的片库视频")
        cast._limit(self._issued, monotonic(), 60, 60)
        ticket = url.removeprefix(LOCAL)
        # The extension and DIDL MIME help receivers which don't probe the stream.
        try:
            async with asyncio.timeout(3):
                upstream = await self.library.open_stream(ticket, "HEAD", None)
                try:
                    mime = upstream.headers.get("content-type", "").split(";")[0].lower().strip()
                    if upstream.status_code not in (200, 206, 405):
                        raise HTTPException(502, "无法获取视频信息")
                    if mime not in FORMATS:
                        mime = "video/mp4"
                finally:
                    await upstream.aclose()
        except TimeoutError:
            raise HTTPException(502, "读取片库视频信息超时") from None
        key = secrets.token_urlsafe(32) + "." + FORMATS[mime]
        self._receivers[key] = (monotonic() + cast.SESSION_SECONDS, ticket)
        while len(self._receivers) > 512:
            self._receivers.popitem(last=False)
        return PREFIX + key, mime

    def ticket(self, key: str) -> str:
        entry = self._receivers.get(key)
        if not entry or entry[0] <= monotonic() or not self.library.can_cast(LOCAL + entry[1]):
            self._receivers.pop(key, None)
            raise HTTPException(404, "播放地址已失效")
        return entry[1]

    def _revoke(self, url: str):
        path = urlsplit(url).path
        if path.startswith(PREFIX):
            self._receivers.pop(path.removeprefix(PREFIX), None)

    async def _load(self, session: Session, body: cast.Load) -> dict:
        local = body.url.startswith(LOCAL)
        if local:
            origin = _origin()
            path, mime = await self.issue(body.url)
            url = origin + path
        else:
            if not self.casting.valid_source(body.url, self.library):
                raise HTTPException(422, "请重新搜索片源")
            url = body.url
            suffix = urlsplit(url).path.lower()
            mime = next((value for ext, value in ONLINE.items() if suffix.endswith(ext)), "")
            if not mime:
                raise HTTPException(422, "电视不支持该地址")
        try:
            result = await dlna.send(session.renderer, "load", url=url, title=body.title,
                                     mime=mime, position=body.position)
        except (dlna.DLNAError, TimeoutError, OSError):
            if local:
                self._revoke(url)
            raise
        self._revoke(session.url)
        session.title, session.label, session.url = body.title, body.label, url
        session.resumed = result.get("resumed", True)
        return {"ok": True, "resumed": session.resumed}

    async def command(self, body: cast.Command) -> dict:
        session = self._session(body.token)
        cast._limit(session.actions, monotonic(), 8)
        async with session.lock:
            if self._sessions.get(body.token) is not session:
                raise HTTPException(410, "请重新选择电视")
            try:
                if isinstance(body, cast.Load):
                    return await self._load(session, body)
                if not session.url:
                    raise HTTPException(409, "请先选择影片")
                await dlna.send(session.renderer, body.action, position=getattr(body, "position", 0))
            except (dlna.DLNAError, TimeoutError, OSError):
                raise HTTPException(502, "电视未接受指令，请检查网络和片源格式") from None
            if body.action == "stop":
                self._revoke(session.url)
                session.url = session.title = session.label = ""
                session.resumed = True
            return {"ok": True}

    async def state(self, token: str) -> dict:
        session = self._session(token)
        cast._limit(session.reads, monotonic(), 8)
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
async def devices(body: cast.Open, request: Request):
    return await request.app.state.native.devices()


@router.post("/connect")
async def connect(body: Choice, request: Request):
    return request.app.state.native.connect(body.id)


@router.post("/airplay")
async def airplay(body: AirPlay, request: Request):
    path, _ = await request.app.state.native.issue(body.url)
    return {"url": path}


async def _stream(request: Request, key: str) -> AsyncIterator[httpx2.Response]:
    if request.headers.get("x-cinema-receiver") == "lan" and not lan.enabled():
        raise HTTPException(403, "影院入口未启用")
    ticket = request.app.state.native.ticket(key)
    upstream = await request.app.state.jellyfin.open_stream(ticket, request.method, request.headers.get("range"))
    try:
        yield upstream
    finally:
        await upstream.aclose()


@media.get("/{key}")
@media.head("/{key}")
async def receive(request: Request, upstream: httpx2.Response = Depends(_stream)):
    response = jellyfin.relay(request, upstream)
    response.headers.update({
        "transferMode.dlna.org": "Streaming",
        "contentFeatures.dlna.org": "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000",
        "Referrer-Policy": "no-referrer",
    })
    return response
