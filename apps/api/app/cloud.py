"""Browse only explicitly shared WebDAV directories. Paths never cross the browser boundary."""
import hashlib
import json
import secrets
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic

import httpx2
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from . import webdav
from .jellyfin import relay
from .settings import setting, using
from .transfer_types import Drive, name_key

TICKET_SECONDS = 4 * 3600
MAX_TICKETS = webdav.MAX_ITEMS * 2


def dav_values(drive: Drive) -> dict[str, str]:
    """Never inherit a transfer destination, account or another drive's share."""
    prefix = f"CLOUD_{drive.upper()}_"
    return {
        "CINEMA_DAV_URL": setting(prefix + "URL"),
        "CINEMA_DAV_USER": setting(prefix + "USER"),
        "CINEMA_DAV_PASSWORD": setting(prefix + "PASSWORD"),
        **{key: setting(prefix + "PATH") if other == drive else "" for other, key in webdav.PATHS.items()},
    }


def enabled(drive: Drive) -> bool:
    with using(dav_values(drive)):
        return webdav.configured(drive)


def _scope(drive: Drive) -> bytes:
    # Never keep a credential in the ticket table.
    return hashlib.sha256(json.dumps(dav_values(drive)).encode()).digest()


@dataclass(frozen=True, repr=False)
class _Entry:
    drive: Drive
    folder: bool
    parent: str
    name: str
    scope: bytes
    expires: float

    @property
    def path(self):
        return self.parent + "/" + self.name if self.parent else self.name


class Cloud:
    def __init__(self, *, transport: httpx2.AsyncBaseTransport | None = None):
        self.transport = transport
        self._tickets: OrderedDict[str, _Entry] = OrderedDict()
        self.versions = dict.fromkeys(webdav.PATHS, 0)

    def revoke(self, drive: Drive):
        # A disable and re-enable of the same account must not revive old links.
        self.versions[drive] += 1
        self._tickets = OrderedDict((key, item) for key, item in self._tickets.items() if item.drive != drive)

    def issue(self, drive: Drive, parent: str, entries: dict[str, bool]):
        items = []
        scope = _scope(drive)
        expires = monotonic() + TICKET_SECONDS
        for name, folder in sorted(entries.items(), key=lambda row: (not row[1], name_key(row[0]))):
            if not folder and not name.lower().endswith(webdav.VIDEO):
                continue
            token = secrets.token_urlsafe(24)
            self._tickets[token] = _Entry(drive, folder, parent, name, scope, expires)
            if len(self._tickets) > MAX_TICKETS:
                self._tickets.popitem(last=False)
            items.append({"id": token, "kind": "folder" if folder else "video", "name": name})
        return items

    def lookup(self, token: str, *, folder_on: Drive | None = None) -> _Entry:
        entry = self._tickets.get(token)
        if (not entry or entry.expires <= monotonic() or entry.folder != (folder_on is not None)
                or (folder_on and entry.drive != folder_on) or entry.scope != _scope(entry.drive)):
            raise HTTPException(410, "目录或播放地址已失效，请重新打开网盘")
        return entry


class _CloudRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def guarded(request: Request):
            try:
                if request.method == "POST":
                    headers = request.headers
                    host = headers.get("host", "").lower()
                    origin = headers.get("origin", "").lower()
                    if (not host or headers.get("x-smart-home") != "1"
                            or headers.get("sec-fetch-site", "same-origin") != "same-origin"
                            or (origin and origin not in (f"http://{host}", f"https://{host}"))):
                        raise HTTPException(403, "请从同一影院页面打开网盘")
                    if headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
                        raise HTTPException(415, "请使用 JSON 请求")
                    # Snapshot before the first await, including reading the POST body.
                    request.state.drive_versions = request.app.state.cloud.versions.copy()
                response = await handle(request)
            except RequestValidationError:
                response = JSONResponse({"detail": "请检查网盘和目录"}, status_code=422)
            except HTTPException as exc:
                response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
            except webdav.InvalidRange:
                response = Response(status_code=416)
            except webdav.AccessDenied:
                response = JSONResponse({"detail": "网盘授权或目录权限已失效，请管理员重新授权"}, status_code=502)
            except FileNotFoundError:
                response = JSONResponse({"detail": "文件或目录不存在，请刷新网盘"}, status_code=404)
            except (ValueError, OSError, httpx2.HTTPError, httpx2.InvalidURL):
                response = JSONResponse({"detail": "暂时无法读取网盘，请稍后再试"}, status_code=502)
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return guarded


router = APIRouter(prefix="/api/cinema/cloud", tags=["cinema"], route_class=_CloudRoute)


class Directory(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    drive: Drive
    folder: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{32}$")


@asynccontextmanager
async def _reader(cloud: Cloud, drive: Drive):
    with using(dav_values(drive)):
        dav = webdav.WebDAV(transport=cloud.transport)
    try:
        if drive not in dav.paths:
            raise HTTPException(404, "管理员尚未共享此网盘")
        yield dav
    finally:
        await dav.close()


@router.get("")
async def drives():
    return {"drives": [drive for drive in webdav.PATHS if enabled(drive)]}


@router.post("/list")
async def browse(request: Request, body: Directory):
    cloud: Cloud = request.app.state.cloud
    path = cloud.lookup(body.folder, folder_on=body.drive).path if body.folder else ""
    async with _reader(cloud, body.drive) as dav:
        entries = await dav.entries(body.drive, path)
    if request.state.drive_versions[body.drive] != cloud.versions[body.drive]:
        raise HTTPException(410, "共享目录已更改，请重新打开网盘")
    return {"items": cloud.issue(body.drive, path, entries)}


async def _stream(request: Request, ticket: str) -> AsyncIterator[httpx2.Response]:
    cloud: Cloud = request.app.state.cloud
    item = cloud.lookup(ticket)
    if len(request.headers.getlist("range")) > 1:
        raise webdav.InvalidRange()
    async with _reader(cloud, item.drive) as dav:
        upstream = await dav.open_stream(item.drive, item.path, request.method, request.headers.get("range"))
        try:
            # The administrator may have withdrawn this share while connecting.
            cloud.lookup(ticket)
            if upstream.status_code in (401, 403):
                raise webdav.AccessDenied()
            if upstream.status_code == 404:
                raise FileNotFoundError()
            yield upstream
        finally:
            await upstream.aclose()


@router.get("/play/{ticket}")
@router.head("/play/{ticket}", include_in_schema=False)
async def play(request: Request, upstream: httpx2.Response = Depends(_stream)) -> Response:
    try:
        return relay(request, upstream)
    except HTTPException:
        raise HTTPException(502, "网盘暂时无法播放该视频") from None
