"""Match TMDB titles against a configured Jellyfin library and relay original video."""
import asyncio
import json
import os
import re
import secrets
from collections import OrderedDict
from collections.abc import AsyncIterator
from time import monotonic

import httpx2
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from .media_types import Choice, Selection, Source

router = APIRouter(prefix="/api/cinema/play", tags=["cinema"])
INDEX_SECONDS = 60
TICKET_SECONDS = 6 * 3600
MAX_TICKETS = 8192
PAGE_SIZE = 500
PAGE_BYTES = 4 * 1024 * 1024
GUID = re.compile(r"[0-9a-fA-F]{32}|[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")


class IndexChanged(ValueError):
    """An active library scan changed the result set while paging through it."""


def _item_id(row: dict) -> str:
    value = row.get("Id")
    if not isinstance(value, str) or not GUID.fullmatch(value):
        raise ValueError("Invalid Jellyfin item")
    return value


def _available(row: dict) -> bool:
    return (
        row.get("LocationType") != "Virtual" and row.get("PlayAccess", "Full") == "Full"
        and not any(row.get(flag) for flag in ("IsMissing", "IsMissingEpisode", "IsPlaceHolder", "IsVirtualItem"))
    )


class Jellyfin:
    def __init__(self, *, transport: httpx2.AsyncBaseTransport | None = None):
        base = os.getenv("JELLYFIN_URL", "").strip()
        key = os.getenv("JELLYFIN_API_KEY", "").strip()
        self.user = os.getenv("JELLYFIN_USER_ID", "").strip()
        self.client: httpx2.AsyncClient | None = None
        self.configured = bool(base or key or self.user)
        self._index: dict[str, tuple[float, dict[str, str]]] = {}
        self._locks = {"Movie": asyncio.Lock(), "Series": asyncio.Lock()}
        self._tickets: OrderedDict[str, tuple[float, str]] = OrderedDict()
        if not base or not key or (self.user and not GUID.fullmatch(self.user)):
            return
        try:
            url = httpx2.URL(base)
            if url.scheme not in ("http", "https") or not url.host or url.userinfo or url.query or url.fragment:
                return
            if not re.fullmatch(r"[a-zA-Z0-9._~-]+", key):
                return
            self.client = httpx2.AsyncClient(
                base_url=url, transport=transport, timeout=3, follow_redirects=False, trust_env=False,
                headers={
                    "Authorization": (
                        'MediaBrowser Client="Smart Home", Device="Server", '
                        f'DeviceId="smart-home", Version="1.0", Token="{key}"'
                    ),
                    "Accept-Encoding": "identity",
                },
            )
        except (httpx2.InvalidURL, ValueError):
            return

    def can_cast(self, url: str) -> bool:
        prefix = "/api/cinema/play/"
        entry = self._tickets.get(url[len(prefix):]) if url.startswith(prefix) else None
        return self.client is not None and entry is not None and entry[0] > monotonic()

    async def close(self):
        if self.client:
            await self.client.aclose()
        self._tickets.clear()
        self._index.clear()

    async def _page(self, path: str, params: dict) -> dict:
        assert self.client is not None
        async with self.client.stream("GET", path, params=params) as response:
            if response.status_code != 200 or response.headers.get("Content-Encoding", "identity") != "identity":
                raise ValueError("Unexpected Jellyfin response")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > PAGE_BYTES:
                    raise ValueError("Oversized Jellyfin response")
                body.extend(chunk)
        data = json.loads(body)
        if not isinstance(data, dict) or not isinstance(data.get("Items"), list):
            raise ValueError("Invalid Jellyfin response")
        return data

    async def _rows(self, path: str, **params) -> AsyncIterator[dict]:
        params.update(enableImages=False, enableUserData=False, limit=PAGE_SIZE)
        if self.user:
            params["userId"] = self.user
            params["fields"] = f'{params["fields"]},PlayAccess' if "fields" in params else "PlayAccess"
        start = 0
        expected = None
        while True:
            data = await self._page(path, {**params, "startIndex": start})
            rows = data["Items"]
            total = data.get("TotalRecordCount")
            if type(total) is not int or total < start + len(rows) or (not rows and start < total):
                raise IndexChanged("Incomplete Jellyfin page")
            if data.get("StartIndex", start) != start or (expected is not None and expected != total):
                raise IndexChanged("Inconsistent Jellyfin pages")
            expected = total
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("Type"), str):
                    raise ValueError("Invalid Jellyfin item")
                yield row
            start += len(rows)
            if start == total:
                break

    async def _titles(self, kind: str) -> dict[str, str]:
        # Jellyfin's Items endpoint supports HasTmdbId, not an exact provider-ID filter.
        # Publish only a complete index, so a failed page cannot trigger an external search.
        async with self._locks[kind]:
            cached = self._index.get(kind)
            if cached and cached[0] > monotonic():
                return cached[1]
            found = {}
            async for row in self._rows(
                "Items", recursive=True, includeItemTypes=kind, fields="ProviderIds",
                hasTmdbId=True, collapseBoxSetItems=False, sortBy="SortName",
            ):
                if row["Type"] != kind or (kind == "Movie" and not _available(row)):
                    continue
                providers = row.get("ProviderIds")
                if not isinstance(providers, dict):
                    raise ValueError("Missing Jellyfin provider data")
                tmdb = providers.get("Tmdb") or providers.get("TMDB")
                if tmdb:
                    found.setdefault(str(tmdb), _item_id(row))
            self._index[kind] = (monotonic() + INDEX_SECONDS, found)
            return found

    def _choice(self, item_id: str, label: str) -> Choice:
        ticket = secrets.token_urlsafe(24)
        self._tickets[ticket] = (monotonic() + TICKET_SECONDS, item_id)
        if len(self._tickets) > MAX_TICKETS:
            self._tickets.popitem(last=False)
        return Choice(label=label, url=f"/api/cinema/play/{ticket}", provider="Jellyfin")

    async def _episodes(self, series_id: str, paths: set[str] | None = None) -> list[Choice]:
        episodes = {}
        seen_paths = set()
        params = {"fields": "Path"} if paths else {}
        async for row in self._rows(f"Shows/{series_id}/Episodes", isMissing=False, **params):
            if row["Type"] != "Episode" or not _available(row):
                continue
            if paths and row.get("Path") not in paths:
                continue
            if row.get("SeriesId", series_id) != series_id:
                continue
            season, index = row.get("ParentIndexNumber"), row.get("IndexNumber")
            if type(season) is not int or type(index) is not int or season < 0 or index < 0:
                continue
            if paths:
                seen_paths.add(row["Path"])
            prefix = f"第 {season} 季" if season else "特别篇"
            episodes.setdefault(_item_id(row), (season, index, f"{prefix} · 第 {index} 集"))
        if paths and seen_paths != paths:
            return []
        if len(episodes) > MAX_TICKETS:
            raise ValueError("Too many episodes for a single playback session")
        ordered = sorted(episodes.items(), key=lambda entry: entry[1])
        return [self._choice(item_id, numbers[2]) for item_id, numbers in ordered]

    async def lookup(self, selection: Selection) -> Source:
        if not self.client:
            return Source(status="error" if self.configured else "unconfigured")
        kind = "Movie" if selection.kind == "movie" else "Series"
        try:
            async with asyncio.timeout(5):
                item_id = (await self._titles(kind)).get(str(selection.tmdb_id))
                if not item_id:
                    return Source(status="empty")
                if kind == "Movie":
                    return Source(status="found", items=[self._choice(item_id, "正片")])
                items = await self._episodes(item_id)
                return Source(status="found" if items else "empty", items=items)
        except (httpx2.HTTPError, httpx2.InvalidURL, OSError, ValueError, RecursionError):
            return Source(status="error")

    async def refresh(self, kind: str, location: str) -> None:
        """Register only explicitly opted-in libraries. Never edit an existing one."""
        if not self.client:
            raise ValueError("Missing library")
        if os.getenv("JELLYFIN_CREATE_LIBRARIES", "").lower() == "true":
            response = await self.client.get("Library/VirtualFolders")
            response.raise_for_status()
            folders = response.json()
            if not isinstance(folders, list):
                raise ValueError("Invalid library list")
            collection = "movies" if kind == "movie" else "tvshows"
            name = "网盘电影" if kind == "movie" else "网盘剧集"
            if not any(location in (entry.get("Locations") or []) for entry in folders):
                if any(entry.get("Name") == name for entry in folders):
                    raise ValueError("Library name in use")
                response = await self.client.post("Library/VirtualFolders", params={
                    "name": name, "collectionType": collection, "paths": location, "refreshLibrary": False,
                }, json={"LibraryOptions": {"EnableRealtimeMonitor": False, "EnableInternetProviders": False}})
                if response.status_code != 204:
                    raise ValueError("Library creation failed")
        response = await self.client.post("Library/Refresh")
        if response.status_code != 204:
            raise ValueError("Library refresh failed")
        self._index.clear()

    async def mounted(self, selection: Selection, paths: set[str]) -> list[Choice]:
        """Bypass the normal index and confirm the exact new files in this user's library."""
        kind = "Movie" if selection.kind == "movie" else "Series"
        async for row in self._rows("Items", recursive=True, includeItemTypes=kind,
                                    fields="ProviderIds,Path", hasTmdbId=True, collapseBoxSetItems=False):
            providers = row.get("ProviderIds") or {}
            if (row["Type"] != kind or not _available(row)
                    or not isinstance(providers, dict)
                    or str(providers.get("Tmdb") or providers.get("TMDB")) != str(selection.tmdb_id)):
                continue
            if kind == "Movie":
                if row.get("Path") not in paths:
                    continue
                choices = [self._choice(_item_id(row), "正片")]
            else:
                choices = await self._episodes(_item_id(row), paths)
                if len(choices) != len(paths):
                    continue
            async with self._locks[kind]:
                self._index.pop(kind, None)
            return choices
        return []

    async def open_stream(self, ticket: str, method: str, byte_range: str | None) -> httpx2.Response:
        entry = self._tickets.get(ticket)
        if not self.client or not entry or entry[0] <= monotonic():
            raise HTTPException(404, "播放地址已失效，请重新选片")
        headers = {}
        if byte_range is not None:
            if not re.fullmatch(r"bytes=(?:[0-9]+-[0-9]*|-[0-9]+)", byte_range):
                raise HTTPException(416, "不支持该播放范围")
            headers["Range"] = byte_range
        try:
            request = self.client.build_request(
                method, f"Videos/{entry[1]}/stream", params={"static": True}, headers=headers,
                timeout=httpx2.Timeout(30, connect=4),
            )
            return await self.client.send(request, stream=True)
        except (httpx2.HTTPError, httpx2.InvalidURL, OSError, ValueError):
            raise HTTPException(502, "无法连接家庭片库") from None


async def _stream(request: Request, ticket: str) -> AsyncIterator[httpx2.Response]:
    # Request-scoped cleanup also runs on HEAD, rejected responses and client disconnect.
    upstream = await request.app.state.jellyfin.open_stream(ticket, request.method, request.headers.get("range"))
    try:
        yield upstream
    finally:
        await upstream.aclose()


@router.get("/{ticket}")
@router.head("/{ticket}", include_in_schema=False)
async def play(request: Request, upstream: httpx2.Response = Depends(_stream)) -> Response:
    return relay(request, upstream)


def relay(request: Request, upstream: httpx2.Response) -> Response:
    status = upstream.status_code
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff", "X-Accel-Buffering": "no"}
    content_range = upstream.headers.get("Content-Range", "")
    if status == 416:
        if re.fullmatch(r"bytes \*/[0-9]+", content_range):
            headers["Content-Range"] = content_range
        return Response(status_code=416, headers=headers)
    mime = upstream.headers.get("Content-Type", "").partition(";")[0].strip().lower()
    if (status not in (200, 206) or not re.fullmatch(r"video/[a-z0-9.+-]+|application/(?:octet-stream|mp4)", mime)
            or upstream.headers.get("Content-Encoding", "identity") != "identity"):
        raise HTTPException(502, "家庭片库暂时无法播放该视频")
    if status == 206:
        if not re.fullmatch(r"bytes [0-9]+-[0-9]+/(?:[0-9]+|\*)", content_range):
            raise HTTPException(502, "家庭片库返回的播放范围无效")
        headers["Content-Range"] = content_range
    if upstream.headers.get("Accept-Ranges") == "bytes":
        headers["Accept-Ranges"] = "bytes"
    length = upstream.headers.get("Content-Length", "")
    if re.fullmatch(r"[0-9]+", length):
        headers["Content-Length"] = length
    headers["Content-Type"] = mime
    if request.method == "HEAD":
        return Response(status_code=status, headers=headers)
    return StreamingResponse(upstream.aiter_bytes(), status_code=status, headers=headers)
