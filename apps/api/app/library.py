"""Browse the configured Jellyfin library independently of TMDB."""
import asyncio
import re
import secrets
from collections import OrderedDict
from dataclasses import dataclass
from time import monotonic
from typing import Literal

import httpx2
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .cinema import Film, _text
from .jellyfin import Jellyfin, _available, _item_id
from .media_types import Source

router = APIRouter(prefix="/api/cinema/library", tags=["cinema"])
PAGE_SIZE = 24
TICKET_SECONDS = 30 * 60
MAX_TICKETS = 4096
ART_BYTES = 4 * 1024 * 1024
_TYPES = {"movie": "Movie", "tv": "Series", "all": "Movie,Series"}
_FAILURES = (httpx2.HTTPError, httpx2.InvalidURL, OSError, ValueError, RecursionError)
_PRIVATE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


class Browse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    query: str = Field(default="", max_length=120, pattern=r"^[^\x00-\x1f\x7f]*$")
    kind: Literal["all", "movie", "tv"] = "all"
    start: int = Field(default=0, ge=0, le=2_147_483_647)


class Page(BaseModel):
    status: Literal["found", "empty", "error", "unconfigured"]
    items: list[Film] = Field(default_factory=list)
    total: int = 0
    next: int | None = None


class Pick(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(max_length=128)


@dataclass(frozen=True)
class _Ticket:
    expires: float
    item: str
    kind: str
    poster: bool
    backdrop: bool


class Library:
    def __init__(self, jellyfin: Jellyfin):
        self.jellyfin = jellyfin
        self._tickets: OrderedDict[str, _Ticket] = OrderedDict()
        self._private = []
        if jellyfin.client:
            # Metadata is untrusted. Suppress fields echoing private server details.
            auth = jellyfin.client.headers.get("Authorization", "")
            secret = re.search(r'Token="([^"]+)"', auth)
            private = (jellyfin.client.base_url.host, jellyfin.user, secret[1] if secret else "")
            self._private = [value.casefold() for value in private if value]

    def _label(self, value: object, limit: int = 300) -> str:
        text = _text(value)
        folded = text.casefold()
        if any(secret in folded for secret in self._private):
            return ""
        return " ".join(text.split())[:limit]

    def _params(self, kinds: str) -> dict:
        params = {"includeItemTypes": kinds, "recursive": True, "collapseBoxSetItems": False,
                  "enableUserData": False, "fields": "Genres,OriginalTitle,Overview"}
        if self.jellyfin.user:
            params["userId"] = self.jellyfin.user
            params["fields"] += ",PlayAccess"
        return params

    def _allowed(self, row: object, kinds: str) -> bool:
        return (isinstance(row, dict) and row.get("Type") in kinds.split(",") and _available(row)
                and row.get("PlayAccess", None if self.jellyfin.user else "Full") == "Full")

    def _film(self, row: dict, item: str) -> Film | None:
        title = self._label(row.get("Name"))
        if not title:
            return None
        year = row.get("ProductionYear")
        rating = row.get("CommunityRating")
        genres = row.get("Genres")
        tags, wide = row.get("ImageTags"), row.get("BackdropImageTags")
        ticket = secrets.token_urlsafe(24)
        entry = _Ticket(monotonic() + TICKET_SECONDS, item, row["Type"],
                        isinstance(tags, dict) and bool(_text(tags.get("Primary"))),
                        isinstance(wide, list) and bool(wide) and bool(_text(wide[0])))
        self._tickets[ticket] = entry
        if len(self._tickets) > MAX_TICKETS:
            self._tickets.popitem(last=False)
        art = f"/api/cinema/library/art/{ticket}/"
        return Film(
            id="library-" + ticket, kind="movie" if entry.kind == "Movie" else "tv", title=title,
            original=self._label(row.get("OriginalTitle")) or title,
            year=str(year) if type(year) is int and 1000 <= year <= 9999 else "",
            genres=[name for value in genres[:12] if (name := self._label(value, 60))] if isinstance(genres, list) else [],
            overview=self._label(row.get("Overview"), 2000),
            rating=round(rating, 1) if type(rating) in (int, float) and 0 < rating <= 10 else None,
            poster=art + "poster" if entry.poster else None, backdrop=art + "backdrop" if entry.backdrop else None,
        )

    async def browse(self, body: Browse) -> Page:
        if not self.jellyfin.client:
            return Page(status="error" if self.jellyfin.configured else "unconfigured")
        kinds = _TYPES[body.kind]
        params = self._params(kinds)
        params.update(enableImages=True, imageTypeLimit=1, enableImageTypes="Primary,Backdrop",
                      sortBy="SortName", sortOrder="Ascending", limit=PAGE_SIZE)
        if body.query:
            params["searchTerm"] = body.query
        data = await self.jellyfin._page("Items", {**params, "startIndex": body.start})
        rows, total = data["Items"], data.get("TotalRecordCount")
        # Advance by upstream rows even when missing titles or access rules hide some.
        offset = body.start + len(rows)
        if (type(total) is not int or not 0 <= total <= 2_147_483_647 or len(rows) > PAGE_SIZE
                or data.get("StartIndex", body.start) != body.start
                or (rows and offset > total) or (not rows and offset < total)):
            return Page(status="error")
        items = {}
        for row in rows:
            if not self._allowed(row, kinds):
                continue
            try:
                item = _item_id(row)
            except ValueError:
                continue
            if item not in items and (film := self._film(row, item)):
                items[item] = film
        return Page(status="found" if items else "empty", items=list(items.values()), total=total,
                    next=offset if offset < total else None)

    def ticket(self, key: str) -> _Ticket:
        entry = self._tickets.get(key)
        if not entry or entry.expires <= monotonic():
            raise HTTPException(410, "片库页面已过期，请刷新后重试", headers=_PRIVATE)
        return entry

    async def select(self, film_id: str) -> Source:
        entry = self.ticket(film_id.removeprefix("library-") if film_id.startswith("library-") else "")
        # Do not mint a playback URL after the item disappears or access is revoked.
        params = self._params(entry.kind)
        data = await self.jellyfin._page("Items", {**params, "ids": entry.item, "enableImages": False})
        rows = data["Items"]
        if (len(rows) != 1 or data.get("TotalRecordCount") != 1 or not self._allowed(rows[0], entry.kind)
                or rows[0].get("Id") != entry.item):
            return Source(status="empty")
        if entry.kind == "Movie":
            choices = [self.jellyfin._choice(entry.item, "正片")]
        else:
            choices = await self.jellyfin._episodes(entry.item)
        return Source(status="found" if choices else "empty", items=choices)

    async def image(self, key: str, kind: str) -> Response:
        entry = self.ticket(key)
        client = self.jellyfin.client
        if not client or not (entry.poster if kind == "poster" else entry.backdrop):
            raise HTTPException(404, "暂无图片", headers=_PRIVATE)
        image, width = ("Primary", 500) if kind == "poster" else ("Backdrop", 1280)
        async with client.stream("GET", f"Items/{entry.item}/Images/{image}",
                                 params={"maxWidth": width}, follow_redirects=False) as response:
            mime = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
            if (response.status_code != 200 or response.headers.get("Content-Encoding", "identity") != "identity"
                    or mime not in ("image/jpeg", "image/png", "image/webp")):
                raise ValueError
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > ART_BYTES:
                    raise ValueError
                body.extend(chunk)
        if not ((mime == "image/jpeg" and body.startswith(b"\xff\xd8\xff"))
                or (mime == "image/png" and body.startswith(b"\x89PNG\r\n\x1a\n"))
                or (mime == "image/webp" and body.startswith(b"RIFF") and body[8:12] == b"WEBP")):
            raise ValueError
        return Response(bytes(body), media_type=mime, headers=_PRIVATE)


@router.post("")
async def browse(body: Browse, request: Request, response: Response) -> Page:
    response.headers.update(_PRIVATE)
    try:
        async with asyncio.timeout(5):
            return await request.app.state.library.browse(body)
    except _FAILURES:
        return Page(status="error")


@router.post("/select")
async def select(body: Pick, request: Request, response: Response) -> Source:
    response.headers.update(_PRIVATE)
    try:
        async with asyncio.timeout(5):
            return await request.app.state.library.select(body.id)
    except _FAILURES:
        return Source(status="error")


@router.get("/art/{ticket}/{kind}")
async def art(ticket: str, kind: Literal["poster", "backdrop"], request: Request) -> Response:
    try:
        async with asyncio.timeout(5):
            return await request.app.state.library.image(ticket, kind)
    except _FAILURES:
        raise HTTPException(502, "无法获取片库图片", headers=_PRIVATE) from None
